"""Tests for hybrid TEDAPI host selection in PyPowerwallLocal.

Hybrid TEDAPI normally talks to GW_IP (192.168.91.1) for TEDAPI while using
host for the local JSON API. A transparent WiFi bridge can serve TEDAPI at a
different address; wifi_host supplies that address without changing the
existing GW_IP behavior for other hosts.
"""
from unittest.mock import patch

from pypowerwall.local.pypowerwall_local import PyPowerwallLocal


def _make_local(tmp_path, host='192.168.180.32', gw_pw='GATEWAY', wifi_host=None):
    return PyPowerwallLocal(
        host=host, password='password', email='test@example.com', timezone='UTC',
        timeout=5, pwcacheexpire=5, poolmaxsize=0, authmode='cookie',
        cachefile=str(tmp_path / '.powerwall'), gw_pw=gw_pw, wifi_host=wifi_host)


def test_hybrid_uses_gateway_ip_when_host_is_gw_ip(tmp_path):
    """Existing host=192.168.91.1 keeps calling TEDAPI(gw_pw) unchanged."""
    client = _make_local(tmp_path, host='192.168.91.1')
    with patch.object(PyPowerwallLocal, '_get_session'), \
            patch('pypowerwall.local.pypowerwall_local.TEDAPI') as mock_tedapi:
        mock_tedapi.return_value.connect.return_value = True
        mock_tedapi.return_value.pw3 = True
        client.authenticate()

    mock_tedapi.assert_called_once_with('GATEWAY')
    assert mock_tedapi.call_args.kwargs == {}
    assert client.tedapi is mock_tedapi.return_value
    assert client.pw3 is True


def test_hybrid_uses_gateway_ip_with_explicit_443_port(tmp_path):
    """host=192.168.91.1:443 keeps the existing TEDAPI(gw_pw) call."""
    client = _make_local(tmp_path, host='192.168.91.1:443')
    with patch.object(PyPowerwallLocal, '_get_session'), \
            patch('pypowerwall.local.pypowerwall_local.TEDAPI') as mock_tedapi:
        mock_tedapi.return_value.connect.return_value = True
        client.authenticate()

    mock_tedapi.assert_called_once_with('GATEWAY')
    assert mock_tedapi.call_args.kwargs == {}


def test_hybrid_uses_configured_wifi_host_for_other_host(tmp_path):
    """A bridge in wifi_host enables hybrid TEDAPI when host is the local API."""
    client = _make_local(tmp_path, host='192.168.180.2', wifi_host='192.168.180.32')
    with patch.object(PyPowerwallLocal, '_get_session'), \
            patch('pypowerwall.local.pypowerwall_local.TEDAPI') as mock_tedapi:
        mock_tedapi.return_value.connect.return_value = True
        mock_tedapi.return_value.pw3 = True
        client.authenticate()

    mock_tedapi.assert_called_once_with('GATEWAY', host='192.168.180.32')
    assert client.tedapi is mock_tedapi.return_value
    assert client.pw3 is True


def test_hybrid_gateway_host_ignores_wifi_host_to_preserve_behavior(tmp_path):
    """Existing GW_IP configs keep using GW_IP even if wifi_host is also set."""
    client = _make_local(tmp_path, host='192.168.91.1', wifi_host='192.168.180.32')
    with patch.object(PyPowerwallLocal, '_get_session'), \
            patch('pypowerwall.local.pypowerwall_local.TEDAPI') as mock_tedapi:
        mock_tedapi.return_value.connect.return_value = True
        client.authenticate()

    mock_tedapi.assert_called_once_with('GATEWAY')
    assert mock_tedapi.call_args.kwargs == {}


def test_hybrid_gateway_host_with_443_ignores_wifi_host_to_preserve_behavior(tmp_path):
    """Existing GW_IP:443 configs also keep using GW_IP when wifi_host is set."""
    client = _make_local(tmp_path, host='192.168.91.1:443', wifi_host='192.168.180.32')
    with patch.object(PyPowerwallLocal, '_get_session'), \
            patch('pypowerwall.local.pypowerwall_local.TEDAPI') as mock_tedapi:
        mock_tedapi.return_value.connect.return_value = True
        client.authenticate()

    mock_tedapi.assert_called_once_with('GATEWAY')
    assert mock_tedapi.call_args.kwargs == {}


def test_hybrid_local_host_with_nonstandard_port_uses_wifi_host(tmp_path):
    """A local API host on a non-standard port can still use a bridge for TEDAPI."""
    client = _make_local(tmp_path, host='192.168.180.2:8443', wifi_host='192.168.180.32')
    with patch.object(PyPowerwallLocal, '_get_session'), \
            patch('pypowerwall.local.pypowerwall_local.TEDAPI') as mock_tedapi:
        mock_tedapi.return_value.connect.return_value = True
        client.authenticate()

    mock_tedapi.assert_called_once_with('GATEWAY', host='192.168.180.32')


def test_hybrid_without_wifi_host_on_other_host_does_not_try_tedapi(tmp_path):
    """Non-GW_IP local hosts without wifi_host keep today's local-only behavior."""
    client = _make_local(tmp_path, host='192.168.180.2')
    with patch.object(PyPowerwallLocal, '_get_session'), \
            patch('pypowerwall.local.pypowerwall_local.TEDAPI') as mock_tedapi:
        client.authenticate()

    mock_tedapi.assert_not_called()
    assert client.tedapi is None
    assert client.pw3 is False


def test_hybrid_wifi_host_connect_failure_falls_back_to_local(tmp_path):
    """A failed bridge TEDAPI connection leaves the local client running."""
    client = _make_local(tmp_path, host='192.168.180.2', wifi_host='192.168.180.32')
    with patch.object(PyPowerwallLocal, '_get_session'), \
            patch('pypowerwall.local.pypowerwall_local.TEDAPI') as mock_tedapi:
        mock_tedapi.return_value.connect.return_value = False
        client.authenticate()

    mock_tedapi.assert_called_once_with('GATEWAY', host='192.168.180.32')
    assert client.tedapi is None
    assert client.pw3 is False


def test_local_only_with_wifi_host_does_not_start_tedapi(tmp_path):
    """wifi_host alone must not start TEDAPI (no gw_pw means local-only mode)."""
    client = _make_local(tmp_path, host='192.168.180.2', gw_pw=None, wifi_host='192.168.180.32')
    with patch.object(PyPowerwallLocal, '_get_session'), \
            patch('pypowerwall.local.pypowerwall_local.TEDAPI') as mock_tedapi:
        client.authenticate()

    mock_tedapi.assert_not_called()
    assert client.tedapi is None


def test_hybrid_wifi_host_with_port_is_passed_through(tmp_path):
    """An explicit port on wifi_host is preserved for the bridge address."""
    client = _make_local(tmp_path, host='192.168.180.2', wifi_host='192.168.180.32:443')
    with patch.object(PyPowerwallLocal, '_get_session'), \
            patch('pypowerwall.local.pypowerwall_local.TEDAPI') as mock_tedapi:
        mock_tedapi.return_value.connect.return_value = True
        client.authenticate()

    mock_tedapi.assert_called_once_with('GATEWAY', host='192.168.180.32:443')


def test_positional_constructor_without_wifi_host_is_unchanged(tmp_path):
    """Existing positional callers keep working; wifi_host defaults to None."""
    client = PyPowerwallLocal(
        '192.168.91.1', 'password', 'test@example.com', 'UTC', 5, 5, 0,
        'cookie', str(tmp_path / '.powerwall'), 'GATEWAY')
    assert client.gw_pw == 'GATEWAY'
    assert client.wifi_host is None
