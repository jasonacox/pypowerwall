# pyPowerwall - TEDAPI authorized clients (paired keys) model
# -*- coding: utf-8 -*-
"""
 Tesla TEDAPI Authorized Clients

 Model for the gateway's authorized clients: the public keys (Tesla app,
 vehicles, v1r clients such as pypowerwall) that may send signed commands.

 The data comes from the ``authorization`` TEDAPI messages (see
 ``protobuf/V2024_06/tedapi_combined.proto``).

 Keys are DER encoded; RSA keys are PKCS#1, the encoding v1r_register.py
 registers and the gateway lists back. The SHA-256 fingerprint of that DER is
 the same fingerprint 'python -m pypowerwall register' and the v1r transport
 print for a key.

 Privacy:
    Descriptions (often a device or person's name) and identifiers are only
    returned with ``details=True`` and are kept out of the model's ``repr``.

 Classes:
    AuthorizedClient - One authorized client record
    AuthorizedClients - All records plus the gateway's line-switch flag

 Functions:
    fingerprint(public_key) - SHA-256 hex fingerprint of a DER public key
    public_key_forms(key) - The bytes a key given as PEM / DER / base64 may be listed as
    same_key(listed, forms) - Whether listed key bytes are the key with those forms

 Author: Jason A. Cox
 For more information see https://github.com/jasonacox/pypowerwall
"""
import base64
import binascii
import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Union

from .protobuf.V2024_06 import tedapi_combined_pb2 as combined_pb2

KeyInput = Union[bytes, bytearray, str]

# Enum name prefixes, stripped for display (``AUTHORIZED_STATE_VERIFIED`` ->
# ``VERIFIED``, as in the README's key-state table and v1r_register.py).
_PREFIXES = {
    'AuthorizedClientType': 'AUTHORIZED_CLIENT_TYPE_',
    'AuthorizedKeyType': 'AUTHORIZED_KEY_TYPE_',
    'AuthorizationRole': 'AUTHORIZATION_ROLE_',
    'AuthorizedState': 'AUTHORIZED_STATE_',
    'AuthorizedVerificationType': 'AUTHORIZED_VERIFICATION_TYPE_',
}


def enum_label(enum_type, value: int) -> str:
    """Short name of a protobuf enum value (``VERIFIED``), or
    ``"UNKNOWN (<value>)"`` for a value this schema does not define."""
    try:
        name = enum_type.Name(value)
    except ValueError:
        return f'UNKNOWN ({value})'
    prefix = _PREFIXES.get(enum_type.DESCRIPTOR.name, '')
    return name[len(prefix):] if name.startswith(prefix) else name


def fingerprint(public_key: bytes) -> Optional[str]:
    """SHA-256 hex fingerprint of DER public key bytes, or None when empty."""
    if not public_key:
        return None
    return hashlib.sha256(bytes(public_key)).hexdigest()


def _as_bytes(key: KeyInput) -> bytes:
    if isinstance(key, (bytes, bytearray)):
        return bytes(key)
    if isinstance(key, str):
        return key.strip().encode('ascii', errors='strict')
    raise ValueError('public key must be bytes or str')


def _is_pem(data: bytes) -> bool:
    return data.lstrip().startswith(b'-----BEGIN ')


def _b64decode(data: bytes) -> bytes:
    try:
        return base64.b64decode(b''.join(data.split()), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError('public key is not PEM, DER or base64') from exc


def _load_public_key(data: bytes):
    """A cryptography public key object for PEM (public or private, the latter
    reduced to its public half) or DER (PKCS#1 or SubjectPublicKeyInfo)."""
    from cryptography.hazmat.primitives import serialization
    if _is_pem(data):
        if b'PRIVATE KEY-----' in data:
            return serialization.load_pem_private_key(data, password=None).public_key()
        return serialization.load_pem_public_key(data)
    return serialization.load_der_public_key(data)


def _key_forms(public_key) -> List[bytes]:
    """The encodings the gateway may list ``public_key`` in: PKCS#1 DER for an
    RSA key (what v1r_register.py registers), otherwise SubjectPublicKeyInfo
    DER, plus the uncompressed X9.62 point for an EC key."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    if isinstance(public_key, rsa.RSAPublicKey):
        return [public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.PKCS1)]
    forms = [public_key.public_bytes(serialization.Encoding.DER,
                                     serialization.PublicFormat.SubjectPublicKeyInfo)]
    if isinstance(public_key, ec.EllipticCurvePublicKey):
        forms.append(public_key.public_bytes(serialization.Encoding.X962,
                                             serialization.PublicFormat.UncompressedPoint))
    return forms


def _parsed_forms(data: bytes) -> List[bytes]:
    """_key_forms() of PEM or DER ``data``; empty when it isn't a key
    cryptography can read."""
    from cryptography.exceptions import UnsupportedAlgorithm
    try:
        return _key_forms(_load_public_key(data))
    except (ValueError, TypeError, UnsupportedAlgorithm):
        return []


def public_key_forms(key: KeyInput) -> List[bytes]:
    """The byte strings ``key`` may be listed as, to find it among the
    gateway's clients: its bytes as given (decoded, for base64) and, for a key
    that parses, its canonical encodings, so an RSA key given as
    SubjectPublicKeyInfo still matches its PKCS#1 listing.

    ``key`` may be a PEM public key, a PEM private key (only its public half is
    used; nothing is kept), DER bytes, a base64 string, or the bytes of a file
    holding base64 (such as a listed ``public_key`` saved to a file). Raises
    ValueError for empty input, a string that isn't base64, or a PEM that
    can't be read."""
    data = _as_bytes(key)
    if not data:
        raise ValueError('public key is empty')
    if _is_pem(data):
        forms = _parsed_forms(data)
        if not forms:
            raise ValueError('public key could not be read (expected a PEM, DER or base64 key)')
        return forms
    if isinstance(key, str):
        raws = [_b64decode(data)]
        if not raws[0]:
            raise ValueError('public key is empty')
    else:
        raws = [data]
        try:
            raws.append(_b64decode(data))
        except ValueError:
            pass
    forms = []
    for raw in raws:
        for form in [raw] + _parsed_forms(raw):
            if form and form not in forms:
                forms.append(form)
    return forms


def same_key(listed: bytes, forms: Sequence[bytes]) -> bool:
    """Whether ``listed`` (a key as the gateway lists it) is the key whose
    public_key_forms() are ``forms``."""
    if not listed:
        return False
    return any(form in forms for form in public_key_forms(bytes(listed)))


def _timestamp(value) -> Optional[datetime]:
    if not value.seconds and not value.nanos:
        return None
    return datetime.fromtimestamp(value.seconds + value.nanos / 1e9, tz=timezone.utc)


@dataclass
class AuthorizedClient:
    """One authorized client record. Enum fields hold the raw protobuf values;
    ``to_dict`` renders their short names. The description and identifier are
    excluded from ``repr`` so they do not end up in debug logs."""
    public_key: bytes = field(default=b'', repr=False)
    type: int = 0                                  # AuthorizedClientType
    key_type: int = 0                              # AuthorizedKeyType
    roles: List[int] = field(default_factory=list)  # AuthorizationRole
    state: int = 0                                 # AuthorizedState
    verification: int = 0                          # AuthorizedVerificationType
    added_time: Optional[datetime] = None
    authorized_by_public_key: bytes = field(default=b'', repr=False)
    description: str = field(default='', repr=False)
    identifier: str = field(default='', repr=False)

    @classmethod
    def from_proto(cls, record) -> 'AuthorizedClient':
        """Build from a parsed ``AuthorizationRecord`` protobuf message."""
        return cls(
            public_key=bytes(record.public_key),
            type=record.type,
            key_type=record.key_type,
            roles=list(record.roles),
            state=record.state,
            verification=record.verification,
            added_time=_timestamp(record.added_time) if record.HasField('added_time') else None,
            authorized_by_public_key=bytes(record.authorized_by_public_key),
            description=record.description,
            identifier=record.identifier,
        )

    @property
    def fingerprint(self) -> Optional[str]:
        """SHA-256 fingerprint of the client's public key."""
        return fingerprint(self.public_key)

    @property
    def state_name(self) -> str:
        """Short AuthorizedState name, e.g. ``VERIFIED``."""
        return enum_label(combined_pb2.AuthorizedState, self.state)

    def to_dict(self, details: bool = False, current_key: Optional[bytes] = None) -> Dict[str, Any]:
        """Render the JSON-safe payload for this client. ``current_key`` (the
        DER key this connection signs with, if any) sets ``current_key``, in
        whichever encoding the gateway lists this client's key; without it the
        value is None. ``details`` adds the description, identifier and base64
        public key."""
        if current_key is None:
            is_current = None
        else:
            is_current = bool(current_key) and same_key(self.public_key, public_key_forms(current_key))
        data: Dict[str, Any] = {
            'fingerprint': self.fingerprint,
            'type': enum_label(combined_pb2.AuthorizedClientType, self.type),
            'key_type': enum_label(combined_pb2.AuthorizedKeyType, self.key_type),
            'roles': [enum_label(combined_pb2.AuthorizationRole, role) for role in self.roles],
            'state': self.state_name,
            'verification': enum_label(combined_pb2.AuthorizedVerificationType, self.verification),
            'added_time': self.added_time.isoformat() if self.added_time else None,
            'authorized_by': fingerprint(self.authorized_by_public_key),
            'current_key': is_current,
        }
        if details:
            data['description'] = self.description or None
            data['identifier'] = self.identifier or None
            data['public_key'] = base64.b64encode(self.public_key).decode('ascii') if self.public_key else None
        return data


@dataclass
class AuthorizedClients:
    """All authorized client records, in the gateway's order, and the
    gateway's ``enable_line_switch_off`` flag (meaning not documented)."""
    clients: List[AuthorizedClient] = field(default_factory=list)
    enable_line_switch_off: bool = False

    @classmethod
    def from_proto(cls, response) -> 'AuthorizedClients':
        """Build from a parsed ``AuthorizationAPIListAuthorizedClientsResponse``."""
        return cls(clients=[AuthorizedClient.from_proto(r) for r in response.clients],
                   enable_line_switch_off=response.enable_line_switch_off)

    def to_dict(self, details: bool = False, current_key: Optional[bytes] = None) -> Dict[str, Any]:
        """Render the ``get_authorized_clients()`` payload."""
        return {
            'clients': [c.to_dict(details=details, current_key=current_key) for c in self.clients],
            'enable_line_switch_off': self.enable_line_switch_off,
        }
