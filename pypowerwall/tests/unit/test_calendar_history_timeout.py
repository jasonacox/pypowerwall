"""get_calendar_history(timeout=...): a per-call timeout for one large history
request (e.g. duration="lifetime"), without a second connection that has its own
longer timeout (pypowerwall-server#209)."""
import json
from unittest.mock import MagicMock, patch

import pytest

import pypowerwall.fleetapi.fleetapi as fleetapi_module
from pypowerwall.cloud.pypowerwall_cloud import PyPowerwallCloud
from pypowerwall.cloud.teslapy import Tesla
from pypowerwall.fleetapi.fleetapi import FleetAPI


@pytest.fixture(name="tesla")
def fixture_tesla():
    tesla = Tesla('test@example.com', cache_loader=dict, cache_dumper=lambda cache: None, timeout=5)
    tesla.fetch_token = MagicMock()
    tesla.request = MagicMock(return_value={"response": {}})
    return tesla


def test_teslapy_request_timeout_overrides_session_timeout(tesla):
    tesla.api('CALENDAR_HISTORY_DATA', {'site_id': 1}, request_timeout=20, kind='energy')
    _, kwargs = tesla.request.call_args
    assert kwargs['timeout'] == 20
    assert kwargs['params'] == {'kind': 'energy'}  # not sent to Tesla as a parameter


def test_teslapy_default_leaves_timeout_to_the_session(tesla):
    tesla.api('CALENDAR_HISTORY_DATA', {'site_id': 1}, kind='energy')
    _, kwargs = tesla.request.call_args
    assert 'timeout' not in kwargs  # request() then uses the session timeout


@pytest.fixture(name="cloud")
def fixture_cloud(tmp_path):
    cloud = PyPowerwallCloud(email='test@example.com', authpath=str(tmp_path))
    cloud.tesla = MagicMock()
    cloud.site = MagicMock()
    cloud.site.api.return_value = {"response": {"n": 1}}
    return cloud


def test_cloud_passes_timeout_to_the_request(cloud):
    assert cloud.get_calendar_history(kind="energy", duration="lifetime", timeout=20) == {"n": 1}
    cloud.site.api.assert_called_once_with(
        "CALENDAR_HISTORY_DATA", kind="energy", period="lifetime", request_timeout=20)


def test_cloud_lock_wait_uses_the_call_timeout(cloud):
    lock = MagicMock()
    lock.acquire.return_value = True
    cloud._api_locks["CALENDAR_HISTORY_DATA"] = lock
    cloud.get_calendar_history(kind="energy", timeout=20)
    lock.acquire.assert_called_once_with(timeout=20)


def _fleet(tmp_path):
    configfile = tmp_path / 'config.fleetapi'
    configfile.write_text(json.dumps({
        'CLIENT_ID': 'cid', 'CLIENT_SECRET': 'secret', 'DOMAIN': 'example.com',
        'REDIRECT_URI': 'https://example.com', 'AUDIENCE': 'aud',
        'partner_token': 'pt', 'partner_account': {}, 'access_token': 'at',
        'refresh_token': 'rt', 'site_id': 'SITE123',
    }))
    return FleetAPI(configfile=str(configfile), timeout=5)


def _ok(payload):
    resp = MagicMock()
    resp.status_code = 200
    resp.text = json.dumps(payload)
    resp.json.return_value = payload
    return resp


@pytest.mark.parametrize("timeout, expected", [(20, 20), (None, 5)])
def test_fleetapi_calendar_history_timeout(tmp_path, timeout, expected):
    fleet = _fleet(tmp_path)
    with patch.object(fleetapi_module, '_http2_request',
                      return_value=_ok({"response": {"n": 1}})) as req:
        assert fleet.get_calendar_history(kind="energy", duration="lifetime",
                                          timeout=timeout) == {"n": 1}
    assert req.call_args.kwargs['timeout'] == expected


def test_fleetapi_timeout_survives_the_token_refresh_retry(tmp_path):
    fleet = _fleet(tmp_path)
    expired = MagicMock(status_code=401, text='expired')
    with patch.object(fleetapi_module, '_http2_request',
                      side_effect=[expired, _ok({"response": {"n": 1}})]) as req, \
            patch.object(fleet, 'new_token'):
        assert fleet.get_calendar_history(kind="energy", timeout=20) == {"n": 1}
    assert [c.kwargs['timeout'] for c in req.call_args_list] == [20, 20]


def test_fleetapi_own_timeout_never_joins_a_shared_fetch(tmp_path):
    """A call with its own timeout must not wait on a default-timeout fetch of
    the same URL already in flight: that request would time out at 5 s."""
    fleet = _fleet(tmp_path)
    api = "api/1/energy_sites/SITE123/calendar_history?kind=energy&"
    leader = fleetapi_module._InflightRequest()
    fleet._inflight[api] = leader  # a default-timeout fetch of the same URL
    # bound a wrong join to ~4 s instead of the real wait limit
    with patch.object(fleetapi_module, 'REFRESH_TIMEOUT', 0), \
            patch.object(fleetapi_module, '_http2_request',
                         return_value=_ok({"response": {"n": 1}})) as req:
        assert fleet.get_calendar_history(kind="energy", timeout=20) == {"n": 1}
    assert req.call_args.kwargs['timeout'] == 20
    assert fleet._inflight.get(api) is leader  # left alone for its own followers
