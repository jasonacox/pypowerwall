# pyPowerWall - TEDAPIv1r Transport Class
# -*- coding: utf-8 -*-
"""
TEDAPIv1r — RSA-signed transport for Powerwall 3 LAN TEDapi (/tedapi/v1r)

This module provides authenticated access to the Tesla Powerwall TEDAPI
over the wired LAN using RSA-4096 signed protobuf messages. Unlike the
WiFi-only /tedapi/v1 endpoint (HTTP Basic auth), /tedapi/v1r uses RSA
signatures embedded in RoutableMessage protobufs for authentication.

Requires a pre-registered RSA-4096 key pair (see v1r_register.py).
"""

import hashlib
import json
import logging
import math
import os
import shlex
import struct
import threading
import time
import uuid
import warnings
from typing import Optional

import requests
import urllib3
from urllib3.exceptions import InsecureRequestWarning

from pypowerwall.helpers import validate_battery_dispatch

from .protobuf.V2024_06 import tedapi_combined_pb2 as combined_pb2

urllib3.disable_warnings(InsecureRequestWarning)

log = logging.getLogger(__name__)


def _decode_payload_preview(raw: bytes, max_len: int = 200) -> str:
    """Return a human-readable preview of a raw gateway response for diagnostics."""
    try:
        text = raw.decode('utf-8', errors='replace').strip()
        if text and any(32 <= ord(c) < 127 for c in text[:20]):
            return repr(text[:max_len])
    except Exception:
        pass
    return raw[:max_len].hex()


# The plain-text error a gateway sends in place of the inner protobuf while a
# registered key waits for its physical verification ("v1r: client
# authorization not verified").
AUTH_NOT_VERIFIED = b'authorization not verified'

# Faults the gateway returns about one request it received and refused or could
# not complete (an unsupported request, a sub-device that didn't answer). The
# gateway answered, so they say nothing about the LAN path; key, signature and
# clock faults affect every signed request and are not in this set.
REQUEST_FAULTS = frozenset({
    combined_pb2.MESSAGEFAULT_ERROR_BUSY,
    combined_pb2.MESSAGEFAULT_ERROR_TIMEOUT,
    combined_pb2.MESSAGEFAULT_ERROR_INVALID_COMMAND,
    combined_pb2.MESSAGEFAULT_ERROR_DECODING,
    combined_pb2.MESSAGEFAULT_ERROR_INTERNAL,
    combined_pb2.MESSAGEFAULT_ERROR_BAD_PARAMETER,
    combined_pb2.MESSAGEFAULT_ERROR_REMOTE_SERVICE_REQUEST_NOT_SUPPORTED,
})


def _plain_text(payload: bytes, max_len: int = 512) -> Optional[str]:
    """``payload`` as text when it is a short plain-text message (printable
    ASCII and whitespace only), else None.

    The gateway's plain-text errors are short ASCII strings. A protobuf payload
    always carries field tags and length bytes outside that range, so text that
    a reply happens to contain (a Wi-Fi SSID, a key description) never makes
    the whole payload read as plain text."""
    if not payload or len(payload) > max_len:
        return None
    if all(32 <= b < 127 or b in (9, 10, 13) for b in payload):
        return payload.decode('ascii').strip()
    return None


def _envelope_preview(resp_msg) -> str:
    """Preview of a RoutableMessage for diagnostics, without its inner payload.

    The inner payload can hold private data (the network status reply carries
    the Wi-Fi SSID and password), so previews never include it: only the
    envelope's own fields and the payload's size."""
    try:
        envelope = combined_pb2.RoutableMessage()
        envelope.CopyFrom(resp_msg)
        size = len(envelope.protobuf_message_as_bytes)
        envelope.ClearField('protobuf_message_as_bytes')
        preview = _decode_payload_preview(envelope.SerializeToString())
        return f"{preview} (inner payload: {size} bytes, not shown)" if size else preview
    except Exception:  # pylint: disable=broad-except
        return '(unavailable)'


REGISTER_KEY_FILENAME = 'tedapi_rsa_private.pem'  # the key file `pypowerwall register` reuses


def reregister_hint(rsa_key_path: Optional[str]) -> str:
    """The command that re-registers the key at ``rsa_key_path``.

    `python -m pypowerwall register` reuses <authpath>/tedapi_rsa_private.pem and
    silently generates a new key pair when that file is absent, so pointing it at
    the configured key's directory is what keeps it the same key."""
    if not isinstance(rsa_key_path, str) or not rsa_key_path:
        return "python -m pypowerwall register"
    key_dir = os.path.dirname(os.path.abspath(rsa_key_path))
    hint = f"python -m pypowerwall register -authpath {shlex.quote(key_dir)}"
    name = os.path.basename(rsa_key_path)
    if name != REGISTER_KEY_FILENAME:
        hint += f" (it reuses {REGISTER_KEY_FILENAME} there: rename {name} to that first)"
    return hint


def _parse_retry_after(headers) -> Optional[float]:
    """Parse a sane Retry-After delay in seconds from response headers.

    Returns None when the header is absent, unparsable (the HTTP-date form is
    not supported), or not sane (non-positive or over an hour), so callers
    fall back to their default cooldown."""
    if headers is None:
        return None
    try:
        value = headers.get('Retry-After')
    except Exception:
        return None
    if value is None:
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if 0 < seconds <= 3600:
        return seconds
    return None


class TEDAPIv1r:
    """RSA-signed transport for Powerwall /tedapi/v1r endpoint."""

    def __init__(self, host: str, password: str, rsa_key_path: str,
                 timeout: int = 5, poolmaxsize: int = 10) -> None:
        self.host = host
        self.password = password
        self.rsa_key_path = rsa_key_path  # for re-registration hints
        self.timeout = timeout
        self.poolmaxsize = poolmaxsize
        # 401/403 always trigger the same re-login/retry as LAN v1r: the
        # session cookie can expire even though requests are RSA-signed.
        self.token: Optional[str] = None
        self.din: Optional[str] = None
        # Tracks key-auth failure state so warnings fire once per session
        self.pending_verification: bool = False
        self.key_unknown: bool = False
        # Guards the flag transitions above (check-then-set from concurrent
        # post_v1r calls); never held across a network call.
        self._flag_lock = threading.Lock()
        # Serializes re-logins so concurrent 401/403 responses trigger one
        # login (single-flight); waiting threads reuse the new token.
        self._login_lock = threading.Lock()
        # Login cooldown state, guarded by _login_lock:
        self._login_cooldown_until = 0.0   # time.monotonic() deadline
        self._token_epoch = 0              # bumped on every successful login

        # Load RSA private key
        from cryptography.hazmat.primitives import serialization
        try:
            with open(rsa_key_path, 'rb') as f:
                self._private_key = serialization.load_pem_private_key(f.read(), password=None)
        except FileNotFoundError:
            raise FileNotFoundError(
                f"RSA private key not found at {rsa_key_path}. "
                "Run v1r_register.py (or: python -m pypowerwall register) to generate and register a key pair."
            )
        # Cache DER-encoded public key for signature identity
        self._public_key_der = self._private_key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.PKCS1
        )
        # SHA-256 fingerprint of the public key in use. Included in key-auth
        # failure messages so users can compare against the fingerprint printed
        # by 'python -m pypowerwall register' — key mismatches from multiple
        # registration attempts are a common root cause (see issue #352).
        self.key_fingerprint = hashlib.sha256(self._public_key_der).hexdigest()
        log.debug(f"v1r RSA public key fingerprint (SHA256): {self.key_fingerprint}")
        # HTTP session (no Basic auth — v1r uses RSA signatures)
        self.session = self._init_session()

    @property
    def public_key_der(self) -> bytes:
        """PKCS#1 DER of this client's public key (the key the gateway lists
        among its authorized clients)."""
        return self._public_key_der

    def _init_session(self) -> requests.Session:
        """Initialize requests session for v1r communication."""
        session = requests.Session()
        if self.poolmaxsize > 0:
            # Fail fast on a dead LAN host: one retry rides out a transient
            # blip. More only hold the caller's API lock while a dead gateway
            # burns timeout after timeout, which delays the WiFi fallback
            # (lan_failed needs 3 completed failures, and a thread abandoned
            # by an outer timeout keeps the lock). urllib3 never retries a
            # POST read timeout, so data queries cost at most 1x timeout on a
            # silent host; only a failed connect, or the DIN/config GETs, get
            # the retry (~2x). It never sleeps before the first retry, so no
            # backoff_factor.
            retries = urllib3.Retry(total=1, raise_on_status=False)
            adapter = requests.adapters.HTTPAdapter(
                max_retries=retries,
                pool_connections=self.poolmaxsize,
                pool_maxsize=self.poolmaxsize,
                pool_block=True,
            )
            session.mount("https://", adapter)
        else:
            session.headers.update({'Connection': 'close'})
        session.verify = False
        return session

    def _lazy_login_state(self) -> None:
        """Create login lock/cooldown state on transports built without
        __init__ (tests, direct __new__ construction)."""
        self.__dict__.setdefault('_login_lock', threading.Lock())
        self.__dict__.setdefault('_login_cooldown_until', 0.0)
        self.__dict__.setdefault('_token_epoch', 0)

    def login(self) -> bool:
        """Login via POST /api/login/Basic to get Bearer token."""
        self._lazy_login_state()
        with self._login_lock:
            return self._login_locked()

    def _login_locked(self) -> bool:
        """login() body; the caller must hold _login_lock.

        After a rate-limited login (429/503), further logins are skipped
        until the cooldown (Retry-After when sane, else 60s) expires, so a
        struggling gateway isn't hammered with logins on every request
        (#501). The cooldown start is logged once, not per request."""
        now = time.monotonic()
        if now < self._login_cooldown_until:
            log.debug("v1r login skipped: rate-limit cooldown active "
                      "(%.1fs left)", self._login_cooldown_until - now)
            return False
        url = f'https://{self.host}/api/login/Basic'
        payload = json.dumps({
            "username": "customer",
            "password": self.password,
            "email": "customer@customer.domain",
            "clientInfo": {"timezone": "America/Chicago"},
        })
        try:
            r = self.session.post(url, data=payload,
                                  headers={'Content-Type': 'application/json'},
                                  timeout=self.timeout)
            if r.status_code in (429, 503):
                retry_after = _parse_retry_after(getattr(r, 'headers', None))
                cooldown = retry_after if retry_after is not None else 60.0
                self._login_cooldown_until = time.monotonic() + cooldown
                log.warning("v1r login rate-limited (%s); pausing v1r logins "
                            "for %.0fs", r.status_code, cooldown)
                return False
            if r.status_code != 200:
                # A wrong password (401 from login) keeps today's behavior
                # and message - no cooldown.
                log.error(f"v1r login failed ({r.status_code}): {r.text}")
                return False
            data = r.json()
            self.token = data.get("token")
            # A successful login clears any cooldown and bumps the token
            # generation so re-login waiters can tell a login happened.
            self._login_cooldown_until = 0.0
            self._token_epoch += 1
            log.debug(f"v1r login successful, token: [redacted] (len={len(self.token) if self.token else 0})")
            return True
        except Exception as e:
            log.error(f"v1r login error: {e}")
            return False

    def _relogin(self, epoch: int) -> bool:
        """Re-login for a 401/403 caller (single-flight).

        The caller records self._token_epoch before calling. If another
        thread already logged in while this one waited on the lock, that
        login's token is used instead of logging in again. Returns True
        when a usable token is available (#501)."""
        self._lazy_login_state()
        with self._login_lock:
            if self._token_epoch != epoch:
                return bool(self.token)
            return self._login_locked()

    def get_din(self) -> Optional[str]:
        """Get DIN via GET /tedapi/din with Bearer auth."""
        url = f'https://{self.host}/tedapi/din'
        headers = {}
        if self.token:
            headers['Authorization'] = f'Bearer {self.token}'
        try:
            r = self.session.get(url, headers=headers, timeout=self.timeout)
            if r.status_code != 200:
                log.error(f"v1r get_din failed ({r.status_code})")
                return None
            # Firmware 25.42.2+ gzips /tedapi/din on the WiFi endpoint (see
            # TEDAPI.get_din); decompress_response is a no-op on plain text.
            from . import decompress_response
            self.din = decompress_response(r.content).decode('utf-8').strip()
            log.debug(f"v1r DIN: {self.din}")
            return self.din
        except Exception as e:
            log.error(f"v1r get_din error: {e}")
            return None

    # ── TLV + RSA Signing ────────────────────────────────────────────

    @staticmethod
    def _to_tlv(tag: int, value_bytes: bytes) -> bytes:
        """Encode a single tag-length-value entry."""
        return bytes([tag]) + bytes([len(value_bytes)]) + value_bytes

    def _build_tlv_payload(self, din: str, expires_at: int,
                           inner_bytes: bytes) -> bytes:
        """Build TLV-encoded payload for RSA signature."""
        return b''.join([
            self._to_tlv(0, bytes([7])),                    # TAG_SIGNATURE_TYPE = RSA (7)
            self._to_tlv(1, bytes([7])),                    # TAG_DOMAIN = ENERGY_DEVICE (7)
            self._to_tlv(2, din.encode()),                  # TAG_PERSONALIZATION = DIN
            self._to_tlv(4, struct.pack('>I', expires_at)), # TAG_EXPIRES_AT
            bytes([255]),                                   # TAG_END (0xFF)
            inner_bytes,                                    # protobuf_message_as_bytes
        ])

    def _sign(self, tlv_payload: bytes) -> bytes:
        """RSA PKCS1v15 + SHA-512 sign the TLV payload."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        return self._private_key.sign(
            data=tlv_payload,
            padding=padding.PKCS1v15(),
            algorithm=hashes.SHA512(),
        )

    # ── v1r POST ─────────────────────────────────────────────────────

    def _key_auth_warning(self, flag: str, msg: str) -> None:
        """Log a key-auth failure and emit a UserWarning once per failure episode.

        The flag ('pending_verification' or 'key_unknown') suppresses repeat
        warnings while the condition persists; it is cleared by post_v1r() on
        the next successful response so a later recurrence is eligible to warn
        again (Python's warning filters may still suppress an identical
        message; the log.error always fires). The check-and-set is atomic, so
        concurrent failures warn once.
        """
        log.error("v1r: %s", msg)
        with self._flag_lock:
            first = not getattr(self, flag)
            setattr(self, flag, True)
        if first:
            warnings.warn(msg, UserWarning, stacklevel=3)

    def _signed_payload(self, envelope_bytes: bytes, din: str) -> bytes:
        """Serialize envelope_bytes in a RoutableMessage signed for ``din``.

        Each call gets a fresh uuid and a signature that expires 12s later."""
        routable = combined_pb2.RoutableMessage()
        routable.to_destination.domain = combined_pb2.DOMAIN_ENERGY_DEVICE
        routable.protobuf_message_as_bytes = envelope_bytes
        routable.uuid = str(uuid.uuid4()).encode()

        # Build TLV and sign
        expires_at = math.ceil(time.time()) + 12
        tlv_payload = self._build_tlv_payload(din, expires_at,
                                              routable.protobuf_message_as_bytes)
        signature = self._sign(tlv_payload)

        # Attach signature to RoutableMessage
        routable.signature_data.signer_identity.public_key = self._public_key_der
        routable.signature_data.rsa_data.expires_at = expires_at
        routable.signature_data.rsa_data.signature = signature
        return routable.SerializeToString()

    def _set_request_fault(self, fault: Optional[int]) -> None:
        # Per thread: concurrent requests on one transport each see their own.
        # Created on first use (some callers build the transport without
        # __init__).
        local = self.__dict__.get('_request_local')
        if local is None:
            local = self.__dict__.setdefault('_request_local', threading.local())
        local.fault = fault

    def request_fault(self) -> Optional[int]:
        """The request-level fault (one of REQUEST_FAULTS) that this thread's
        last post_v1r() call got back, or None.

        A request-level fault means the gateway answered but refused or could
        not complete that one request, for example a Powerwall 2 timing out on
        the network status request. Callers that track LAN health use it to
        tell such an answer from a LAN that doesn't answer: both return None."""
        local = self.__dict__.get('_request_local')
        return getattr(local, 'fault', None) if local is not None else None

    def post_v1r(self, envelope_bytes: bytes, din: str) -> Optional[bytes]:
        """
        Wrap envelope_bytes in a signed RoutableMessage and POST to /tedapi/v1r.

        Args:
            envelope_bytes: Serialized inner protobuf (MessageEnvelope or tedapi_pb2.Message)
            din: Device Identification Number

        Returns:
            Raw protobuf_message_as_bytes from the response RoutableMessage, or None on error.
        """
        self._set_request_fault(None)
        if not din:
            # The DIN personalizes the signature; without one there is nothing
            # valid to send (and din.encode() would raise into the caller).
            log.error("v1r: no DIN (not connected) - unable to sign request")
            return None
        url = f'https://{self.host}/tedapi/v1r'
        headers = {'Content-Type': 'application/octet-stream'}

        try:
            payload = self._signed_payload(envelope_bytes, din)
            r = self.session.post(url, data=payload, headers=headers,
                                  timeout=self.timeout)
            if r.status_code == 401 or r.status_code == 403:
                log.warning(f"v1r auth error ({r.status_code}), attempting re-login")
                if self._relogin(getattr(self, '_token_epoch', 0)):
                    # Retry once after re-login, re-signed: the signature
                    # expires 12s after signing and the first attempt plus
                    # the login can take longer than that.
                    payload = self._signed_payload(envelope_bytes, din)
                    r = self.session.post(url, data=payload, headers=headers,
                                          timeout=self.timeout)
                else:
                    return None
            if r.status_code != 200:
                log.error(f"v1r POST failed ({r.status_code})")
                return None

            response_size = len(r.content)

            # Parse response RoutableMessage
            resp_msg = combined_pb2.RoutableMessage()
            resp_msg.ParseFromString(r.content)

            # Check for message faults
            fault = resp_msg.signed_message_status.message_fault
            if fault != combined_pb2.MESSAGEFAULT_ERROR_NONE:
                fault_name = combined_pb2.MessageFault_E.Name(fault)
                if fault in REQUEST_FAULTS:
                    self._set_request_fault(fault)
                if fault == combined_pb2.MESSAGEFAULT_ERROR_UNKNOWN_KEY_ID:
                    raw_preview = _envelope_preview(resp_msg)
                    msg = (
                        "v1r RSA key is not recognized by the gateway (UNKNOWN_KEY_ID). "
                        "The key file may not match the registered key, or no key has been "
                        "registered. Register or verify the configured key with: "
                        f"{reregister_hint(getattr(self, 'rsa_key_path', None))} - "
                        f"Key fingerprint in use (SHA256): {self.key_fingerprint} "
                        f"Gateway payload ({response_size} bytes): {raw_preview} "
                        "See: https://github.com/jasonacox/pypowerwall/issues/274"
                    )
                    self._key_auth_warning('key_unknown', msg)
                elif fault == combined_pb2.MESSAGEFAULT_ERROR_TIMEOUT:
                    log.debug(f"v1r response fault: {fault_name} (sub-device may not be routable via v1r)")
                else:
                    log.error(f"v1r response fault: {fault_name}")
                return None

            # Extract inner protobuf bytes
            inner = resp_msg.protobuf_message_as_bytes

            # Check for the plain-text authorization error. When the RSA key is
            # registered but not yet verified, the gateway returns HTTP 200 with
            # MESSAGEFAULT_ERROR_NONE and the plain text "v1r: client
            # authorization not verified" in place of the inner protobuf.
            # Only a payload that is entirely plain text counts, and the rest
            # of the envelope is searched without the payload: a valid reply
            # that merely contains the phrase (a Wi-Fi SSID in the network
            # status, a key description) must not be taken for an auth error,
            # and its private data must not reach the warning below.
            inner_text = _plain_text(inner)
            outside = combined_pb2.RoutableMessage()
            outside.CopyFrom(resp_msg)
            outside.ClearField('protobuf_message_as_bytes')
            if ((inner_text is not None and AUTH_NOT_VERIFIED.decode() in inner_text.lower())
                    or AUTH_NOT_VERIFIED in outside.SerializeToString().lower()):
                raw_preview = repr(inner_text) if inner_text is not None else _envelope_preview(resp_msg)
                msg = (
                    "v1r RSA key is registered but not yet VERIFIED by the gateway "
                    "(PENDING_VERIFICATION). "
                    "Within about 10 minutes of registering, switch the Powerwall 3 "
                    "On/Off switch OFF for about 15 seconds, then back ON (or toggle "
                    "one AC breaker). If the key reads state 2 the window has closed: "
                    "re-register the same key with: "
                    f"{reregister_hint(getattr(self, 'rsa_key_path', None))} "
                    "- then repeat the switch. "
                    f"Gateway payload ({response_size} bytes): {raw_preview} "
                    "See: https://github.com/jasonacox/pypowerwall/issues/274"
                )
                self._key_auth_warning('pending_verification', msg)
                return None

            if not inner:
                # Empty inner payload with no recognized fault code — the response
                # may be a plain-text or binary auth rejection the gateway didn't
                # encode as a fault.  Reveal the raw payload so users can troubleshoot.
                raw_preview = _envelope_preview(resp_msg)
                msg = (
                    f"v1r key authentication failed — gateway returned an unexpected "
                    f"response ({response_size} bytes) with no data. "
                    f"Gateway payload: {raw_preview} "
                    "The RSA key may not be registered or recognized by this gateway. "
                    f"Key fingerprint in use (SHA256): {self.key_fingerprint} "
                    "Register or verify the configured key with: "
                    f"{reregister_hint(getattr(self, 'rsa_key_path', None))} - "
                    "See: https://github.com/jasonacox/pypowerwall/issues/274"
                )
                self._key_auth_warning('key_unknown', msg)
                return None

            # Success — if a previous call flagged a key-auth failure, the key
            # has since been verified/recognized (e.g., breaker toggle completed
            # while running). Clear the flags so any future failure warns again.
            with self._flag_lock:
                recovered = self.pending_verification or self.key_unknown
                self.pending_verification = False
                self.key_unknown = False
            if recovered:
                log.info("v1r: key authentication recovered — gateway accepted signed request")

            return inner

        except Exception as e:
            log.error(f"v1r POST error: {e}")
            return None

    def get_config_v1r(self, din: str) -> Optional[dict]:
        """
        Get config.json via v1r using FileStore protobuf format.

        v1r uses a different message format than v1 for config requests:
        - v1:  tedapi_pb2.Message with config.send.file = "config.json"
        - v1r: tedapi_combined_pb2.Message with filestore.readFileRequest
        """
        if not din:
            log.error("v1r: no DIN (not connected) - unable to get config")
            return None
        # Build inner MessageEnvelope for config request
        msg = combined_pb2.Message()
        msg.message.deliveryChannel = combined_pb2.DELIVERY_CHANNEL_HERMES_COMMAND
        msg.message.sender.authorizedClient = 1
        msg.message.recipient.din = din
        msg.message.filestore.readFileRequest.domain = combined_pb2.FILE_STORE_API_DOMAIN_CONFIG_JSON
        msg.message.filestore.readFileRequest.name = 'config.json'

        envelope_bytes = msg.message.SerializeToString()
        inner = self.post_v1r(envelope_bytes, din)
        if not inner:
            return None

        # Parse response — extract JSON from filestore response
        try:
            resp_envelope = combined_pb2.MessageEnvelope()
            resp_envelope.ParseFromString(inner)
            if resp_envelope.HasField('filestore'):
                blob = resp_envelope.filestore.readFileResponse.file.blob
                return json.loads(blob.decode('utf-8'))
        except Exception:
            pass

        # Fallback: find JSON in raw bytes
        try:
            text = inner.decode('utf-8', errors='replace')
            json_start = text.find('{')
            if json_start >= 0:
                # Find matching closing brace
                depth = 0
                for i, ch in enumerate(text[json_start:], json_start):
                    if ch == '{':
                        depth += 1
                    elif ch == '}':
                        depth -= 1
                        if depth == 0:
                            return json.loads(text[json_start:i + 1])
        except Exception as e:
            log.error(f"v1r config parse error: {e}")

        return None

    def write_config_v1r(self, din: str, updates: dict) -> bool:
        """
        Write config.json via v1r using FileStore updateFileRequest (read-modify-write).

        1. Read current config via readFileRequest to get blob + hash
        2. Apply updates (dotted-path keys) to the config dict
        3. Write back via updateFileRequest with the original hash (optimistic lock)

        Args:
            din: Device DIN
            updates: dict of dotted paths to values, e.g. {'site_info.backup_reserve_percent': 5}
        Returns:
            True on success, False on error.
        """
        if not din:
            log.error("write_config_v1r: no DIN (not connected)")
            return False
        # Step 1: Read current config + hash
        msg = combined_pb2.Message()
        msg.message.deliveryChannel = combined_pb2.DELIVERY_CHANNEL_HERMES_COMMAND
        msg.message.sender.authorizedClient = 1
        msg.message.recipient.din = din
        msg.message.filestore.readFileRequest.domain = combined_pb2.FILE_STORE_API_DOMAIN_CONFIG_JSON
        msg.message.filestore.readFileRequest.name = 'config.json'

        envelope_bytes = msg.message.SerializeToString()
        inner = self.post_v1r(envelope_bytes, din)
        if not inner:
            log.error("write_config_v1r: failed to read current config")
            return False

        # Parse response to get blob + hash
        try:
            resp_envelope = combined_pb2.MessageEnvelope()
            resp_envelope.ParseFromString(inner)
            if not resp_envelope.HasField('filestore'):
                log.error("write_config_v1r: no filestore in response")
                return False
            blob = resp_envelope.filestore.readFileResponse.file.blob
            config_hash = resp_envelope.filestore.readFileResponse.hash
            config = json.loads(blob.decode('utf-8'))
        except Exception as e:
            log.error(f"write_config_v1r: failed to parse config response: {e}")
            return False

        # Step 2: Apply updates
        for dotted_path, value in updates.items():
            keys = dotted_path.split('.')
            d = config
            for key in keys[:-1]:
                if key not in d or not isinstance(d[key], dict):
                    d[key] = {}
                d = d[key]
            d[keys[-1]] = value
        log.debug(f"write_config_v1r: applying updates {updates}")

        # Step 3: Write back via updateFileRequest
        write_msg = combined_pb2.Message()
        write_msg.message.deliveryChannel = combined_pb2.DELIVERY_CHANNEL_HERMES_COMMAND
        write_msg.message.sender.authorizedClient = 1
        write_msg.message.recipient.din = din
        update_req = write_msg.message.filestore.updateFileRequest
        update_req.domain = combined_pb2.FILE_STORE_API_DOMAIN_CONFIG_JSON
        update_req.file.name = 'config.json'
        update_req.file.blob = json.dumps(config).encode('utf-8')
        update_req.hash = config_hash

        write_envelope = write_msg.message.SerializeToString()
        write_inner = self.post_v1r(write_envelope, din)
        if not write_inner:
            log.error("write_config_v1r: failed to write config")
            return False

        # Parse write response
        try:
            write_resp = combined_pb2.MessageEnvelope()
            write_resp.ParseFromString(write_inner)
            if write_resp.HasField('filestore'):
                # updateFileResponse means success. Any other filestore reply
                # (e.g. a readFileResponse) is not an acknowledgement of this
                # write; an empty filestore message is accepted as before.
                reply = write_resp.filestore.WhichOneof('message')
                if reply in (None, 'updateFileResponse'):
                    log.info(f"write_config_v1r: config updated successfully: {list(updates.keys())}")
                    return True
                log.error(f"write_config_v1r: unexpected filestore reply: {reply}")
                return False
            # MessageEnvelope has no error field (the old HasField('error')
            # check raised ValueError): anything else is unexpected.
            reply = write_resp.WhichOneof('payload')
            log.error(f"write_config_v1r: unexpected response: {reply}")
            return False
        except Exception as e:
            log.error(f"write_config_v1r: failed to parse write response: {e}")
            return False

    # ── TEGMessages Command ───────────────────────────────────────────

    def send_teg_message(self, din: str, teg_message) -> Optional[combined_pb2.MessageEnvelope]:
        """
        Send a TEGMessages command via v1r, return parsed response envelope.

        Args:
            din: Device DIN (leader)
            teg_message: A populated TEGMessages protobuf instance

        Returns:
            Parsed MessageEnvelope from the response, or None on error.
        """
        return self._send_command(din, 'teg', teg_message, 'send_teg_message')

    def send_authorization_message(self, din: str,
                                   authorization_message) -> Optional[combined_pb2.MessageEnvelope]:
        """
        Send an AuthorizationMessages command (add / remove / list authorized
        clients) via v1r, return the parsed response envelope.

        Args:
            din: Device DIN (leader)
            authorization_message: A populated AuthorizationMessages protobuf instance

        Returns:
            Parsed MessageEnvelope from the response, or None on error.
        """
        return self._send_command(din, 'authorization', authorization_message,
                                  'send_authorization_message')

    def _send_command(self, din: str, payload_field: str, message,
                      name: str) -> Optional[combined_pb2.MessageEnvelope]:
        """Sign and send one command envelope (HERMES_COMMAND channel, sender
        authorizedClient CUSTOMER_MOBILE_APP) carrying ``message`` in the
        MessageEnvelope ``payload_field``; return the parsed response envelope."""
        if not din:
            log.error(f"{name}: no DIN (not connected)")
            return None
        msg = combined_pb2.MessageEnvelope()
        msg.deliveryChannel = combined_pb2.DELIVERY_CHANNEL_HERMES_COMMAND
        msg.sender.authorizedClient = 1  # CUSTOMER_MOBILE_APP
        msg.recipient.din = din
        getattr(msg, payload_field).CopyFrom(message)

        envelope_bytes = msg.SerializeToString()
        inner = self.post_v1r(envelope_bytes, din)
        if not inner:
            return None
        try:
            resp = combined_pb2.MessageEnvelope()
            resp.ParseFromString(inner)
            return resp
        except Exception as e:
            log.error(f"{name}: failed to parse response: {e}")
            return None

    def send_island_mode(self, din: str, mode: int, force: bool = False) -> Optional[dict]:
        """Send Tesla's TEGAPISetIslandModeRequest via the signed v1r path.

        mode 6 + force=True physically opens the grid contactor (intentional
        islanding); mode 1 closes it (grid reconnect). setIslandModeRequest /
        setIslandModeResponse are legacy TEG oneof fields 3/4, carried in the
        vendored tedapi_combined.proto and hardware-validated on PW3. A
        result of 1 was the observed success value; the semantics of other
        values are undocumented, so a non-1 or absent result is logged for
        diagnosis of a non-actuating gateway.
        """
        if mode not in (1, 6):
            raise ValueError("island mode must be 1 (reconnect) or 6 (off-grid)")

        teg = combined_pb2.TEGMessages()
        teg.setIslandModeRequest.mode = mode
        teg.setIslandModeRequest.force = force
        try:
            resp = self.send_teg_message(din, teg)
        except Exception as e:
            log.error(f"send_island_mode error: {e}")
            return None
        if resp is None:
            log.error("send_island_mode: no v1r response")
            return None

        result = None
        if resp.teg.HasField("setIslandModeResponse"):
            result = resp.teg.setIslandModeResponse.result
        if result is None:
            log.warning("send_island_mode: response omitted setIslandModeResponse.result")
        elif result != 1:
            log.warning(f"send_island_mode: gateway returned result={result} "
                        "(1 is the observed success value)")
        return {"mode": mode, "force": force, "result": result}

    def dispatch_battery_power(self, din: str, power_watts: float,
                               duration_seconds: int) -> Optional[dict]:
        """Send a timed setpoint: positive watts discharge, negative charge.

        Use at your own risk: a dispatch overrides the backup reserve and grid
        export settings and could void your warranty (see
        Powerwall.dispatch_battery_power). Each accepted dispatch is logged at
        WARNING.
        """
        validate_battery_dispatch(power_watts, duration_seconds)
        teg = combined_pb2.TEGMessages()
        command = teg.dispatch_battery_power_request.real_power
        command.power_watts = float(power_watts)
        command.duration_seconds = duration_seconds
        if self._send_battery_dispatch(din, teg):
            action = 'discharge' if power_watts > 0 else 'charge' if power_watts < 0 else 'hold'
            log.warning(
                "Battery dispatch accepted: %s %g W for %d s. A dispatch overrides "
                "the backup reserve and grid export settings and could void your "
                "warranty - use at your own risk.",
                action, abs(float(power_watts)), duration_seconds)
            return {'power_watts': float(power_watts), 'duration_seconds': duration_seconds}
        return None

    def resume_battery_operation(self, din: str) -> Optional[dict]:
        """Release a timed dispatch and resume the configured operating mode."""
        teg = combined_pb2.TEGMessages()
        teg.dispatch_battery_power_request.resume_device_mode.SetInParent()
        if self._send_battery_dispatch(din, teg):
            return {'resume_battery_operation': True}
        return None

    def _send_battery_dispatch(self, din: str, teg_message) -> bool:
        """Require the dispatch acknowledgement, including for a resume.

        An ack confirms acceptance, not measured battery power. Firmware
        without the command may return common.error_response, code 12.
        Preserve the library's log-and-return convention on gateway errors.
        """
        try:
            response = self.send_teg_message(din, teg_message)
            if response is None:
                log.error('Battery dispatch: no v1r response')
            elif response.HasField('common') and response.common.HasField('error_response'):
                status = response.common.error_response.status
                log.error('Battery dispatch rejected: %s (status code %s%s)',
                          status.message, status.code,
                          ', not supported by gateway firmware' if status.code == 12 else '')
            elif response.HasField('teg') and response.teg.HasField('dispatch_battery_power_response'):
                return True
            else:
                log.error('Battery dispatch: response omitted dispatch_battery_power_response')
        except Exception as exc:
            log.error('Battery dispatch failed: %s', exc)
        return False

    # ── Standard API (Bearer token) ──────────────────────────────────

    def api_get(self, path: str) -> Optional[dict]:
        """
        Make authenticated GET request to standard Powerwall API endpoints.

        These endpoints work on the wired LAN with Bearer token auth:
        /api/meters/aggregates, /api/system_status/soe, /api/system_status/grid_status, etc.

        Args:
            path: API path (e.g., '/api/meters/aggregates')

        Returns:
            Parsed JSON response dict, or None on error.
        """
        url = f'https://{self.host}{path}'
        headers = {}
        if self.token:
            headers['Authorization'] = f'Bearer {self.token}'
        try:
            r = self.session.get(url, headers=headers, timeout=self.timeout)
            if r.status_code in (401, 403):
                log.warning(f"v1r api_get auth error ({r.status_code}), attempting re-login")
                if self._relogin(getattr(self, '_token_epoch', 0)):
                    headers['Authorization'] = f'Bearer {self.token}'
                    r = self.session.get(url, headers=headers, timeout=self.timeout)
                else:
                    return None
            if r.status_code != 200:
                log.error(f"v1r api_get {path} failed ({r.status_code})")
                return None
            return r.json()
        except Exception as e:
            log.error(f"v1r api_get {path} error: {e}")
            return None

    def build_query_envelope(self, din: str, query_pb_bytes: bytes) -> bytes:
        """
        Build a v1r envelope wrapping an inner tedapi_pb2.Message (status/components/etc).

        For GraphQL-style queries (get_status, get_components, etc.), the inner
        protobuf is identical to the WiFi v1 format (tedapi_pb2.Message with
        ECDSA codes). We just need to wrap it differently for v1r transport.

        The inner tedapi_pb2.Message bytes are placed inside a MessageEnvelope
        using deliveryChannel=HERMES_COMMAND and sender.authorizedClient=1.

        NOTE: This method is not used by the current transport.  The active v1r
        transport path in TEDAPI._post_tedapi() extracts the MessageEnvelope
        directly from a tedapi_pb2.Message rather than building a combined_pb2
        wrapper.  This stub is retained for reference but raises NotImplementedError
        to prevent accidental use with incorrect (empty) output.
        """
        raise NotImplementedError(
            "build_query_envelope is not implemented. "
            "Use TEDAPI._post_tedapi() which extracts the envelope from a "
            "tedapi_pb2.Message directly."
        )
