"""Offline tests for the authorized clients (paired keys) path.

These exercise TEDAPI.get_authorized_clients / find_authorized_client /
remove_authorized_client against the real generated protobufs (no gateway): the
list and remove request bytes validated on hardware, the response parse for
each transport, matching a key in any form to the listed one, the guard against
removing the key a connection signs with, and that descriptions stay out of
default output and logs.
"""
import base64
import hashlib
import logging
import threading
import warnings
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from pypowerwall.tedapi import TEDAPI
from pypowerwall.tedapi.auth_mode import AuthMode
from pypowerwall.tedapi.authorized_clients import (AuthorizedClient, AuthorizedClients, enum_label,
                                                   fingerprint, public_key_forms, same_key)
from pypowerwall.tedapi.protobuf.V2024_06 import tedapi_combined_pb2 as combined_pb2
from pypowerwall.tedapi.tedapi_v1r import TEDAPIv1r

try:
    from pypowerwall.tedapi.protobuf.V2026_06 import tedapi_v2_transport_pb2 as _tx  # noqa
    from pypowerwall.tedapi.protobuf.V2026_06 import tedapi_v2_energy_device_pb2 as _ed  # noqa
    HAVE_V2026 = True
except Exception:
    HAVE_V2026 = False

v2026_only = pytest.mark.skipif(not HAVE_V2026, reason='V2026_06 protos require protobuf>=6.33.6')

DIN = '1538000-45-D--GF225311003KW7'
DESCRIPTION = "Alice's iPhone"
IDENTIFIER = 'alice@example.com'

_OWN = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OWN_DER = _OWN.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.PKCS1)
OTHER_DER = _OTHER.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.PKCS1)
OWN_SPKI = _OWN.public_key().public_bytes(serialization.Encoding.DER,
                                          serialization.PublicFormat.SubjectPublicKeyInfo)
OWN_PEM = _OWN.public_key().public_bytes(serialization.Encoding.PEM,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)
OTHER_SPKI = _OTHER.public_key().public_bytes(serialization.Encoding.DER,
                                              serialization.PublicFormat.SubjectPublicKeyInfo)
OTHER_PEM = _OTHER.public_key().public_bytes(serialization.Encoding.PEM,
                                             serialization.PublicFormat.SubjectPublicKeyInfo)
OTHER_PRIVATE_PEM = _OTHER.private_bytes(serialization.Encoding.PEM,
                                         serialization.PrivateFormat.TraditionalOpenSSL,
                                         serialization.NoEncryption())
_EC = ec.generate_private_key(ec.SECP256R1()).public_key()
EC_PEM = _EC.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
EC_SPKI = _EC.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
EC_POINT = _EC.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

# The bare MessageEnvelope that listed the clients on a Powerwall 3 (firmware
# 26.34.3, signed v1r and Gateway Wi-Fi basic, 2026-11-14): deliveryChannel
# LOCAL_HTTPS, sender.local INSTALLER, recipient.din, and an empty
# authorization.list_authorized_clients_request (envelope field 12 -> tag 0x62;
# AuthorizationMessages field 5 -> tag 0x2a, length 0).
PINNED_LIST_ENVELOPE = (b'\x08\x01'
                        b'\x12\x02\x18\x01'
                        b'\x1a\x1e\x0a\x1c' + DIN.encode() +
                        b'\x62\x02\x2a\x00')
PINNED_LIST_MESSAGE = (b'\x0a' + bytes([len(PINNED_LIST_ENVELOPE)]) + PINNED_LIST_ENVELOPE
                       + b'\x12\x02\x08\x01')
# Signed command envelope (as the TEG writes): deliveryChannel HERMES_COMMAND,
# sender.authorizedClient CUSTOMER_MOBILE_APP, recipient.din. Add and remove in
# this shape were accepted by a Powerwall 3 (firmware 26.34.3, signed v1r,
# 2026-11-14); only the key bytes differ from the pinned tests below.
COMMAND_HEADER = (b'\x08\x02'
                  b'\x12\x02\x20\x01'
                  b'\x1a\x1e\x0a\x1c' + DIN.encode())


def _make_api(v1r=False, auth_mode=AuthMode.BASIC, key=OWN_DER):
    with patch('pypowerwall.tedapi.TEDAPI.connect', return_value='TEST_DIN'):
        api = TEDAPI('test_password', pwcacheexpire=50)
    api.din = DIN
    api.v1r = v1r
    api.auth_mode = auth_mode
    if v1r:
        transport = TEDAPIv1r.__new__(TEDAPIv1r)
        transport._public_key_der = key
        transport.post_v1r = MagicMock()
        api.v1r_transport = transport
    return api


def _record(record, key, state=combined_pb2.AUTHORIZED_STATE_VERIFIED, added=1730000000, by=b''):
    record.type = combined_pb2.AUTHORIZED_CLIENT_TYPE_CUSTOMER_MOBILE_APP
    record.description = DESCRIPTION
    record.key_type = combined_pb2.AUTHORIZED_KEY_TYPE_RSA
    record.public_key = key
    record.roles.append(combined_pb2.AUTHORIZATION_ROLE_CUSTOMER)
    record.state = state
    record.verification = combined_pb2.AUTHORIZED_VERIFICATION_TYPE_PRESENCE_PROOF
    if added:
        record.added_time.seconds = added
    record.identifier = IDENTIFIER
    record.authorized_by_public_key = by
    return record


def _list_envelope():
    env = combined_pb2.MessageEnvelope()
    reply = env.authorization.list_authorized_clients_response
    _record(reply.clients.add(), OWN_DER)
    _record(reply.clients.add(), OTHER_DER, state=combined_pb2.AUTHORIZED_STATE_PENDING_VERIFICATION_TIMEOUT,
            added=0, by=OWN_DER)
    return env


def _wrap(envelope, bare):
    if bare:
        return envelope.SerializeToString()
    message = combined_pb2.Message()
    message.message.CopyFrom(envelope)
    message.tail.value = 1
    return message.SerializeToString()


def _error_envelope(code=12, message='Not implemented'):
    env = combined_pb2.MessageEnvelope()
    env.common.error_response.status.code = code
    env.common.error_response.status.message = message
    return env


# ── list request ────────────────────────────────────────────────────────────

def test_list_request_bytes_are_pinned():
    api = _make_api()
    with patch.object(api, '_post_tedapi', return_value=None) as post:
        assert api.get_authorized_clients() is None
    assert post.call_args[0][0] == PINNED_LIST_MESSAGE
    assert api._envelope_bytes(PINNED_LIST_MESSAGE) == PINNED_LIST_ENVELOPE


@v2026_only
def test_list_request_matches_the_v2026_schema():
    pb = _tx.Message()
    pb.message.deliveryChannel = _ed.DELIVERY_CHANNEL_LOCAL_HTTPS
    pb.message.sender.local = _ed.LOCAL_PARTICIPANT_INSTALLER
    pb.message.recipient.din = DIN
    pb.message.authorization.listAuthorizedClientsRequest.SetInParent()
    pb.tail.value = 1
    assert pb.SerializeToString() == PINNED_LIST_MESSAGE


@pytest.mark.parametrize('v1r,auth_mode,bare', [
    (False, AuthMode.BASIC, False),
    (False, AuthMode.BEARER, True),
    (True, AuthMode.BASIC, True),
])
def test_list_parses_each_transport(v1r, auth_mode, bare):
    api = _make_api(v1r=v1r, auth_mode=auth_mode)
    with patch.object(api, '_post_tedapi', return_value=_wrap(_list_envelope(), bare)):
        result = api.get_authorized_clients()
    assert result['enable_line_switch_off'] is False
    own, other = result['clients']
    assert own == {
        'fingerprint': hashlib.sha256(OWN_DER).hexdigest(),
        'type': 'CUSTOMER_MOBILE_APP',
        'key_type': 'RSA',
        'roles': ['CUSTOMER'],
        'state': 'VERIFIED',
        'verification': 'PRESENCE_PROOF',
        'added_time': '2024-10-27T03:33:20+00:00',
        'authorized_by': None,
        'current_key': True if v1r else None,
    }
    assert other['state'] == 'PENDING_VERIFICATION_TIMEOUT'
    assert other['added_time'] is None
    assert other['authorized_by'] == fingerprint(OWN_DER)
    assert other['current_key'] is (False if v1r else None)


def test_default_output_has_no_descriptions_identifiers_or_keys():
    api = _make_api()
    with patch.object(api, '_post_tedapi', return_value=_wrap(_list_envelope(), False)):
        result = api.get_authorized_clients()
    text = repr(result)
    assert DESCRIPTION not in text and IDENTIFIER not in text
    assert all('public_key' not in c and 'description' not in c for c in result['clients'])


def test_details_add_description_identifier_and_key():
    api = _make_api()
    with patch.object(api, '_post_tedapi', return_value=_wrap(_list_envelope(), False)):
        result = api.get_authorized_clients(details=True)
    own = result['clients'][0]
    assert own['description'] == DESCRIPTION
    assert own['identifier'] == IDENTIFIER
    assert base64.b64decode(own['public_key']) == OWN_DER


def test_descriptions_never_reach_debug_logs(caplog):
    api = _make_api()
    caplog.set_level(logging.DEBUG)
    with patch.object(api, '_post_tedapi', return_value=_wrap(_list_envelope(), False)):
        api.get_authorized_clients(details=True)
    assert DESCRIPTION not in caplog.text and IDENTIFIER not in caplog.text
    assert base64.b64encode(OWN_DER).decode() not in caplog.text


def test_list_is_cached_and_failures_are_not():
    api = _make_api()
    with patch.object(api, '_post_tedapi', return_value=None) as post:
        assert api.get_authorized_clients() is None
        assert api.get_authorized_clients() is None
    assert post.call_count == 2
    with patch.object(api, '_post_tedapi', return_value=_wrap(_list_envelope(), False)) as post:
        first = api.get_authorized_clients()
        second = api.get_authorized_clients()
        api.get_authorized_clients(force=True)
    assert first == second
    assert post.call_count == 2


def test_list_error_response_is_logged(caplog):
    api = _make_api()
    with patch.object(api, '_post_tedapi', return_value=_wrap(_error_envelope(), False)):
        assert api.get_authorized_clients() is None
    assert 'gateway returned error 12: Not implemented' in caplog.text


def test_list_unexpected_and_undecodable_replies(caplog):
    api = _make_api()
    env = combined_pb2.MessageEnvelope()
    env.common.SetInParent()
    with patch.object(api, '_post_tedapi', return_value=_wrap(env, False)):
        assert api.get_authorized_clients() is None
    assert 'unexpected response' in caplog.text
    with patch.object(api, '_post_tedapi', return_value=b'\xff\xff\xff'):
        assert api.get_authorized_clients(force=True) is None
    assert 'undecodable response' in caplog.text


def test_list_not_connected():
    api = _make_api()
    api.din = None
    with patch.object(api, 'connect', return_value=None):
        assert api.get_authorized_clients() is None


@v2026_only
def test_list_reply_built_with_the_v2026_schema_parses():
    env = _ed.MessageEnvelope()
    rec = env.authorization.listAuthorizedClientsResponse.clients.add()
    rec.type = 1
    rec.keyType = 1
    rec.publicKey = OTHER_DER
    rec.roles.append(1)
    rec.state = 3
    rec.verification = 4
    rec.addedTime.seconds = 1730000000
    rec.authorizedByPublicKey = OWN_DER
    env.authorization.listAuthorizedClientsResponse.enableLineSwitchOff = True
    api = _make_api(v1r=True)
    with patch.object(api, '_post_tedapi', return_value=env.SerializeToString()):
        result = api.get_authorized_clients()
    client = result['clients'][0]
    assert result['enable_line_switch_off'] is True
    assert (client['state'], client['verification']) == ('VERIFIED', 'HERMES_COMMAND')
    assert client['authorized_by'] == fingerprint(OWN_DER)
    assert client['current_key'] is False


# ── find / remove ───────────────────────────────────────────────────────────

def _remove_reply():
    env = combined_pb2.MessageEnvelope()
    env.authorization.remove_authorized_client_response.SetInParent()
    return env.SerializeToString()


def _listing(*keys):
    """A list reply with one client per key, in order."""
    env = combined_pb2.MessageEnvelope()
    for key in keys:
        _record(env.authorization.list_authorized_clients_response.clients.add(), key)
    return env


def _listed(api, env=None):
    """The gateway lists ``env``: by default OWN_DER (the key the connection
    signs with) and OTHER_DER."""
    return patch.object(api, '_post_tedapi', return_value=_wrap(env or _list_envelope(), True))


def _removing(api):
    api.v1r_transport.post_v1r.return_value = _remove_reply()
    return api


def _sent_key(api):
    sent = combined_pb2.MessageEnvelope()
    sent.ParseFromString(api.v1r_transport.post_v1r.call_args[0][0])
    return sent.authorization.remove_authorized_client_request.public_key


def test_remove_command_bytes_are_pinned():
    api = _removing(_make_api(v1r=True))
    with _listed(api, _listing(b'\x01\x02\x03')):
        assert api.remove_authorized_client(b'\x01\x02\x03') is True
    # AuthorizationMessages field 3 (tag 0x1a) carrying public_key (tag 0x0a).
    assert api.v1r_transport.post_v1r.call_args[0][0] == COMMAND_HEADER + b'\x62\x07\x1a\x05\x0a\x03\x01\x02\x03'


@pytest.mark.parametrize('key', [OTHER_DER, OTHER_SPKI, OTHER_PEM, OTHER_PEM.decode(), OTHER_PRIVATE_PEM,
                                 base64.b64encode(OTHER_DER).decode(), base64.b64encode(OTHER_SPKI).decode(),
                                 base64.b64encode(OTHER_DER) + b'\n', fingerprint(OTHER_DER)[:8].upper()],
                         ids=['pkcs1-der', 'spki-der', 'pem', 'pem-str', 'private-pem', 'listed-base64',
                              'spki-base64', 'base64-file', 'fingerprint'])
def test_remove_sends_the_listed_key_for_any_form(key):
    api = _removing(_make_api(v1r=True))
    with _listed(api):
        assert api.remove_authorized_client(key) is True
    assert _sent_key(api) == OTHER_DER


def test_remove_sends_the_key_as_the_gateway_lists_it():
    api = _removing(_make_api(v1r=True))
    with _listed(api, _listing(OWN_DER, OTHER_SPKI)):
        assert api.remove_authorized_client(OTHER_DER) is True
    assert _sent_key(api) == OTHER_SPKI


@pytest.mark.parametrize('listed', [EC_POINT, EC_SPKI], ids=['x962-point', 'spki'])
def test_remove_finds_an_ec_key_from_its_pem(listed):
    api = _removing(_make_api(v1r=True))
    with _listed(api, _listing(OWN_DER, listed)):
        assert api.remove_authorized_client(EC_PEM) is True
    assert _sent_key(api) == listed


@pytest.mark.parametrize('key', [b'\x01\x02\x03', EC_PEM, base64.b64encode(EC_SPKI).decode(), '00000000'],
                         ids=['raw-bytes', 'ec-pem', 'ec-base64', 'fingerprint'])
def test_remove_sends_nothing_for_an_unlisted_key(key, caplog):
    api = _removing(_make_api(v1r=True))
    with _listed(api):
        assert api.remove_authorized_client(key) is False
    api.v1r_transport.post_v1r.assert_not_called()
    assert 'matches 0 listed clients (need exactly 1)' in caplog.text


def test_remove_needs_a_unique_match(caplog):
    api = _removing(_make_api(v1r=True))
    with _listed(api, _listing(OWN_DER, OTHER_DER, OTHER_DER)):
        assert api.remove_authorized_client(fingerprint(OTHER_DER)[:8]) is False
        assert api.remove_authorized_client(OTHER_SPKI) is False
    api.v1r_transport.post_v1r.assert_not_called()
    assert 'the fingerprint prefix matches 2 listed clients' in caplog.text
    assert 'the key matches 2 listed clients' in caplog.text
    with patch.object(api, '_post_tedapi', return_value=None):
        assert api.remove_authorized_client(OTHER_DER) is False
    api.v1r_transport.post_v1r.assert_not_called()
    assert 'could not read the list to find the client' in caplog.text


@pytest.mark.parametrize('key', [OWN_DER, OWN_SPKI, base64.b64encode(OWN_SPKI).decode(), OWN_PEM,
                                 base64.b64encode(OWN_DER) + b'\n', fingerprint(OWN_DER)[:12]],
                         ids=['pkcs1-der', 'spki-der', 'spki-base64', 'pem', 'base64-file', 'fingerprint'])
def test_remove_refuses_the_current_key_in_any_form(key, caplog):
    api = _removing(_make_api(v1r=True))
    with _listed(api):
        assert api.remove_authorized_client(key) is False
    api.v1r_transport.post_v1r.assert_not_called()
    assert 'refusing to remove the key this connection signs with' in caplog.text


def test_remove_refuses_the_current_key_read_from_a_file(tmp_path):
    """What ``-remove_client key.b64`` does with the listed base64 key saved
    to a file."""
    from pypowerwall.tedapi.__main__ import _read_key_argument
    key_file = tmp_path / 'key.b64'
    key_file.write_text(base64.b64encode(OWN_DER).decode() + '\n')
    api = _removing(_make_api(v1r=True))
    with _listed(api):
        assert api.remove_authorized_client(_read_key_argument(str(key_file))) is False
    api.v1r_transport.post_v1r.assert_not_called()


def test_current_key_is_recognised_in_either_listed_encoding():
    api = _removing(_make_api(v1r=True))
    with _listed(api, _listing(OWN_SPKI, OTHER_DER)):
        assert [c['current_key'] for c in api.get_authorized_clients(force=True)['clients']] == [True, False]
        assert api.remove_authorized_client(OWN_DER) is False
    api.v1r_transport.post_v1r.assert_not_called()


def test_remove_current_key_when_allowed():
    api = _removing(_make_api(v1r=True))
    with _listed(api):
        assert api.remove_authorized_client(OWN_SPKI, allow_current_key=True) is True
    assert _sent_key(api) == OWN_DER


@pytest.mark.parametrize('key', ['', b'', '   ', 'not base64!', '====', '==',
                                 '-----BEGIN PUBLIC KEY-----\nxx\n-----END PUBLIC KEY-----', 42])
def test_bad_keys_raise_before_reading_the_gateway(key):
    """An invalid argument raises ValueError, as the other setters do."""
    api = _removing(_make_api(v1r=True))
    with patch.object(api, '_post_tedapi') as post:
        with pytest.raises(ValueError):
            api.remove_authorized_client(key)
        with pytest.raises(ValueError):
            api.find_authorized_client(key)
    post.assert_not_called()
    api.v1r_transport.post_v1r.assert_not_called()


def test_find_is_read_only_and_works_without_v1r():
    api = _make_api()
    with patch.object(api, '_post_tedapi', return_value=_wrap(_list_envelope(), False)):
        client = api.find_authorized_client(OTHER_SPKI)
    assert client['fingerprint'] == fingerprint(OTHER_DER)
    assert client['description'] == DESCRIPTION
    assert base64.b64decode(client['public_key']) == OTHER_DER
    assert client['current_key'] is None


def test_lookup_reads_through_the_locked_getter():
    """The lookup is a get_authorized_clients() read under its API lock, like
    the other TEDAPI reads, not an unlocked fetch."""
    api = _removing(_make_api(v1r=True))
    with _listed(api), patch.object(api, '_api_lock', wraps=api._api_lock) as lock:
        assert api.remove_authorized_client(OTHER_DER) is True
    assert [getattr(c.args[0], '__name__', None) for c in lock.call_args_list] == ['get_authorized_clients']


def test_remove_drops_the_cached_list():
    api = _make_api(v1r=True)
    api.v1r_transport.post_v1r.return_value = None
    with _listed(api):
        assert api.remove_authorized_client(OTHER_DER) is False
    assert 'authorized_clients' not in api.pwcache


def test_remove_never_matches_a_cached_list(caplog):
    """A held API lock makes the getter serve its cache; the lookup drops the
    cache first, so nothing is matched and nothing is sent."""
    api = _removing(_make_api(v1r=True))
    api.timeout = 0.05
    with _listed(api) as post:
        assert api.get_authorized_clients() is not None        # the list is cached
        post.reset_mock()
        lock = api._api_lock(TEDAPI.get_authorized_clients.__wrapped__)
        with lock:                                              # another read is stalled
            assert api.get_authorized_clients(force=True) is not None   # ordinary reads keep the cache
            assert api.remove_authorized_client(OTHER_DER) is False
            assert api.find_authorized_client(OTHER_DER) is None
        post.assert_not_called()
    api.v1r_transport.post_v1r.assert_not_called()
    assert 'no recent cached data' in caplog.text
    assert 'could not read the list to find the client' in caplog.text


def test_remove_needs_v1r_and_reports_errors(caplog):
    api = _make_api()
    with patch.object(api, '_post_tedapi') as post:
        assert api.remove_authorized_client(OTHER_DER) is False
        assert api.remove_authorized_client('abcdef12') is False   # no lookup read either
    post.assert_not_called()
    assert 'remove_authorized_client requires v1r transport' in caplog.text
    api = _make_api(v1r=True)
    api.v1r_transport.post_v1r.return_value = _error_envelope(5, 'not found').SerializeToString()
    with _listed(api):
        assert api.remove_authorized_client(OTHER_DER) is False
        assert 'gateway returned error 5: not found' in caplog.text
        api.v1r_transport.post_v1r.side_effect = RuntimeError('boom')
        assert api.remove_authorized_client(OTHER_DER) is False
        assert 'remove_authorized_client failed: boom' in caplog.text
    with patch.object(api, 'find_authorized_client', side_effect=RuntimeError('lookup')):
        assert api.remove_authorized_client(OTHER_DER) is False
    assert 'remove_authorized_client failed: lookup' in caplog.text


def test_remove_without_write_transport_or_connection(caplog):
    api = _make_api(v1r=True)
    with _listed(api), patch.object(api, '_v1r_write_transport', return_value=None):
        assert api.remove_authorized_client(OTHER_DER) is False
    assert 'requires an available signed-v1r transport' in caplog.text
    with _listed(api):
        found = api.find_authorized_client(OTHER_DER)
    # Disconnected between the lookup and the command.
    api.din = None
    with patch.object(api, 'find_authorized_client', return_value=found), \
            patch.object(api, 'connect', return_value=None):
        assert api.remove_authorized_client(OTHER_DER) is False
    assert 'Not connected - unable to remove_authorized_client' in caplog.text


def test_current_key_comes_from_either_v1r_transport():
    api = _make_api(v1r=True)
    api.v1r_transport = None
    assert api._current_public_key() is None
    wifi = TEDAPIv1r.__new__(TEDAPIv1r)
    wifi._public_key_der = OTHER_DER
    api.wifi_v1r_transport = wifi
    assert api._current_public_key() == OTHER_DER
    assert wifi.public_key_der == OTHER_DER


# ── transport ───────────────────────────────────────────────────────────────

def test_send_authorization_message_without_din_or_with_bad_reply(caplog):
    transport = TEDAPIv1r.__new__(TEDAPIv1r)
    transport.post_v1r = MagicMock(return_value=b'\xff\xff')
    message = combined_pb2.AuthorizationMessages()
    message.list_authorized_clients_request.SetInParent()
    assert transport.send_authorization_message('', message) is None
    assert 'send_authorization_message: no DIN' in caplog.text
    assert transport.send_authorization_message(DIN, message) is None
    assert 'send_authorization_message: failed to parse response' in caplog.text
    transport.post_v1r.return_value = None
    assert transport.send_authorization_message(DIN, message) is None


# ── model helpers ───────────────────────────────────────────────────────────

def test_unknown_enum_values_and_repr():
    client = AuthorizedClient(public_key=OTHER_DER, type=9, key_type=7, roles=[5], state=8, verification=6,
                              description=DESCRIPTION, identifier=IDENTIFIER)
    data = client.to_dict()
    assert data['type'] == 'UNKNOWN (9)' and data['state'] == 'UNKNOWN (8)'
    assert data['roles'] == ['UNKNOWN (5)']
    assert DESCRIPTION not in repr(client) and IDENTIFIER not in repr(client)
    assert enum_label(combined_pb2.AuthorizedState, 3) == 'VERIFIED'


def test_empty_added_time_is_none():
    record = combined_pb2.AuthorizationRecord()
    record.added_time.SetInParent()
    assert AuthorizedClient.from_proto(record).added_time is None


def test_key_helpers():
    assert fingerprint(b'') is None
    assert public_key_forms(OTHER_SPKI) == [OTHER_SPKI, OTHER_DER]   # as given, then PKCS#1
    assert public_key_forms(OTHER_PRIVATE_PEM.decode()) == [OTHER_DER]
    assert public_key_forms(EC_PEM) == [EC_SPKI, EC_POINT]
    assert public_key_forms(bytearray(b'\x01')) == [b'\x01']
    assert same_key(OTHER_SPKI, [OTHER_DER]) and same_key(EC_POINT, public_key_forms(EC_PEM))
    assert not same_key(OWN_DER, public_key_forms(OTHER_DER)) and not same_key(b'', [b''])
    with pytest.raises(ValueError):
        public_key_forms('====')


def test_details_copy_is_independent_and_timestamps_are_utc():
    env = _list_envelope()
    clients = AuthorizedClients.from_proto(env.authorization.list_authorized_clients_response)
    assert clients.clients[0].added_time == datetime(2024, 10, 27, 3, 33, 20, tzinfo=timezone.utc)
    data = clients.to_dict(details=True)
    data['clients'][0]['roles'].append('X')
    assert clients.to_dict(details=True)['clients'][0]['roles'] == ['CUSTOMER']


def test_authorization_messages_oneof():
    message = combined_pb2.AuthorizationMessages()
    message.list_authorized_clients_request.SetInParent()
    assert message.WhichOneof('message') == 'list_authorized_clients_request'
    message.remove_authorized_client_request.public_key = b'\x01'
    assert message.WhichOneof('message') == 'remove_authorized_client_request'


# ── refusals: named only when the gateway refused ──────────────────────────

TIMEOUT = combined_pb2.MESSAGEFAULT_ERROR_TIMEOUT


def _refusing(api, fault=TIMEOUT):
    """The v1r transport's last request on this thread got ``fault`` back."""
    api.v1r_transport.post_v1r.return_value = None
    api.v1r_transport._set_request_fault(fault)
    return api


def test_refused_list_over_v1r_is_named(caplog):
    api = _refusing(_make_api(v1r=True))
    assert api.get_authorized_clients() is None
    api.v1r_transport.post_v1r.assert_called_once()
    assert 'Authorized clients: the gateway refused the request over v1r (MESSAGEFAULT_ERROR_TIMEOUT)' in caplog.text


def test_refused_list_over_signed_wifi_v1r_is_named(caplog):
    """After a failover to the opt-in signed Wi-Fi v1r route, the refusal is
    read from that transport, not the LAN one."""
    api = _make_api(v1r=True)
    api.failover = True
    api.wifi_v1r_fallback = True
    api.lan_failed = True
    api.lan_recover_after = float('inf')  # no LAN recovery probe
    wifi = TEDAPIv1r.__new__(TEDAPIv1r)
    wifi.post_v1r = MagicMock(return_value=None)
    wifi._set_request_fault(TIMEOUT)
    api.wifi_v1r_transport = wifi
    assert api.get_authorized_clients() is None
    wifi.post_v1r.assert_called_once()
    api.v1r_transport.post_v1r.assert_not_called()
    assert 'Authorized clients: the gateway refused the request over v1r (MESSAGEFAULT_ERROR_TIMEOUT)' in caplog.text


def test_list_failure_without_a_refusal_adds_nothing(caplog):
    """No answer without a refusal (a LAN outage, a key problem) is logged by
    the transport; with the LAN failed over, the request went over Wi-Fi and
    the LAN transport's fault is from an earlier request; outside v1r there
    is no fault to report."""
    plain = _make_api(v1r=True)
    failed_over = _refusing(_make_api(v1r=True))
    failed_over.lan_failed = True
    wifi = _make_api()
    for api in (plain, failed_over, wifi):
        with patch.object(api, '_post_tedapi', return_value=None):
            assert api.get_authorized_clients(force=True) is None
    assert 'refused' not in caplog.text


def test_refused_remove_is_named(caplog):
    api = _refusing(_make_api(v1r=True), combined_pb2.MESSAGEFAULT_ERROR_INVALID_COMMAND)
    with _listed(api):
        assert api.remove_authorized_client(OTHER_DER) is False
    assert 'the gateway refused the request (MESSAGEFAULT_ERROR_INVALID_COMMAND)' in caplog.text
    assert 'did not confirm' not in caplog.text


def _gateway(content=None, error=None) -> TEDAPIv1r:
    """A real TEDAPIv1r (no key or socket) whose gateway answers every POST
    with ``content``, or whose LAN raises ``error``."""
    transport = TEDAPIv1r.__new__(TEDAPIv1r)
    transport.pending_verification = False
    transport.key_unknown = False
    transport._flag_lock = threading.Lock()
    transport.host = '10.42.1.1'
    transport.timeout = 5
    transport.din = DIN
    transport.key_fingerprint = 'f' * 64
    transport._private_key = MagicMock()
    transport._private_key.sign.return_value = b'\x00' * 64
    transport._public_key_der = OWN_DER
    transport.session = MagicMock()
    transport.session.post.side_effect = error
    transport.session.post.return_value = MagicMock(status_code=200, content=content)
    return transport


def _fault(fault) -> bytes:
    msg = combined_pb2.RoutableMessage()
    msg.signed_message_status.message_fault = fault
    return msg.SerializeToString()


class TestThroughTheRealTransport:
    """End to end through TEDAPIv1r.post_v1r(): a refusal is named, a LAN
    outage and a key fault (which the transport logs itself) are not."""

    def _run(self, transport, caplog):
        api = _make_api(v1r=True)
        api.v1r_transport = transport
        with warnings.catch_warnings(), caplog.at_level(logging.DEBUG):
            warnings.simplefilter('ignore')
            assert api.get_authorized_clients() is None
            with _listed(api):
                assert api.remove_authorized_client(OTHER_DER) is False
        return caplog.text

    def test_timeout_fault_is_named(self, caplog):
        text = self._run(_gateway(_fault(TIMEOUT)), caplog)
        assert 'Authorized clients: the gateway refused the request over v1r (MESSAGEFAULT_ERROR_TIMEOUT)' in text
        assert 'remove_authorized_client: the gateway refused the request (MESSAGEFAULT_ERROR_TIMEOUT)' in text

    def test_lan_outage_is_not_a_refusal(self, caplog):
        text = self._run(_gateway(error=OSError('no route')), caplog)
        assert 'refused' not in text
        assert 'remove_authorized_client: the gateway did not confirm the request' in text

    def test_key_fault_is_not_a_refusal(self, caplog):
        text = self._run(_gateway(_fault(combined_pb2.MESSAGEFAULT_ERROR_UNKNOWN_KEY_ID)), caplog)
        assert 'refused' not in text
        assert 'remove_authorized_client: the gateway did not confirm the request' in text
