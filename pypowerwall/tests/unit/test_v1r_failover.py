"""Unit tests for v1r LAN-down failover behavior.

Covers the fail-fast / failover paths for TEDAPI v1r mode with a WiFi
fallback host configured:

  1. Session retry policy: the v1r LAN and WiFi-fallback sessions mount
     fail-fast adapters (total=1) so a dead host fails in ~2x timeout
     instead of wedging API-lock holders; the basic/bearer session keeps
     its 5-retry policy.
  2. Cold-start failover: TEDAPI._connect_v1r() falls back to WiFi TEDAPI
     when the LAN login fails at connect time (DIN adopted over WiFi,
     lan_failed entered immediately) instead of returning None.
  3. Recovery probe: _post_tedapi() keeps routing via WiFi (not 'resumed')
     when the recovery reconnect comes back over the fallback path, and
     the LAN retry backoff keeps doubling.
  4. LAN recovery: _lan_reset() forgets the sticky WiFi native-API host, so
     get_native_api() prefers the LAN again, even with a fetch in flight.
"""
import logging
import threading
import time
from http import HTTPStatus
from unittest.mock import MagicMock, patch

from pypowerwall.tedapi import TEDAPI


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_tedapi():
    """Build a TEDAPI instance with all network I/O mocked out."""
    with patch('pypowerwall.tedapi.TEDAPI.connect', return_value='TEST_DIN'):
        ted = TEDAPI(gw_pwd='testpassword')
    ted.gw_ip = '10.42.1.1'
    ted.v1r = True
    return ted


def _din_response(din='WIFI_DIN'):
    """Fake requests.Response for GET /tedapi/din."""
    resp = MagicMock()
    resp.status_code = HTTPStatus.OK
    resp.content = din.encode('utf-8')
    return resp


# ---------------------------------------------------------------------------
# Tests: fail-fast session retry policy
# ---------------------------------------------------------------------------

class TestFailfastRetryPolicy:
    """Dead hosts must fail fast so API-lock holders are released quickly."""

    def test_v1r_session_uses_single_retry(self):
        from pypowerwall.tedapi.tedapi_v1r import TEDAPIv1r
        transport = TEDAPIv1r.__new__(TEDAPIv1r)
        transport.poolmaxsize = 10
        session = transport._init_session()
        adapter = session.get_adapter('https://example.com')
        assert adapter.max_retries.total == 1

    def test_basic_session_retry_policy_unchanged(self):
        # Basic (WiFi) and bearer users ride out flaky links on these
        # retries; the v1r fail-fast change must not reach them.
        ted = _make_tedapi()
        ted.v1r = False
        session = ted._init_session()
        adapter = session.get_adapter('https://example.com')
        assert adapter.max_retries.total == 5
        assert adapter.max_retries.backoff_factor == 1

    def test_wifi_session_uses_single_retry(self):
        ted = _make_tedapi()
        ted.wifi_host = '192.168.1.39'
        ted._init_wifi_session('testpassword')
        adapter = ted.wifi_session.get_adapter('https://example.com')
        assert adapter.max_retries.total == 1


# ---------------------------------------------------------------------------
# Tests: TEDAPI._connect_v1r() — cold-start failover
# ---------------------------------------------------------------------------

class TestConnectV1rColdFailover:
    """_connect_v1r() serves WiFi immediately when LAN is down at connect."""

    def test_cold_failover_adopts_wifi_din(self, caplog):
        ted = _make_tedapi()
        mock_transport = MagicMock()
        mock_transport.login.return_value = False
        ted.v1r_transport = mock_transport
        ted.wifi_session = MagicMock()
        ted.wifi_session.get.return_value = _din_response()
        ted.wifi_host = '192.168.1.39'

        with caplog.at_level(logging.WARNING):
            result = ted._connect_v1r()

        assert result == 'WIFI_DIN'
        assert ted.din == 'WIFI_DIN'
        assert ted.lan_failed is True
        assert ted.lan_fail_count == 3
        assert ted.lan_recover_after > 0
        assert ted.wifi_available is True
        assert any('fallback' in r.message for r in caplog.records)

    def test_no_wifi_session_returns_none(self):
        ted = _make_tedapi()
        mock_transport = MagicMock()
        mock_transport.login.return_value = False
        ted.v1r_transport = mock_transport
        ted.wifi_session = None

        assert ted._connect_v1r() is None
        assert ted.lan_failed is False

    def test_dead_wifi_returns_none(self):
        ted = _make_tedapi()
        mock_transport = MagicMock()
        mock_transport.login.return_value = False
        ted.v1r_transport = mock_transport
        ted.wifi_session = MagicMock()
        ted.wifi_session.get.side_effect = TimeoutError('timed out')
        ted.wifi_host = '192.168.1.39'

        assert ted._connect_v1r() is None
        assert ted.lan_failed is False

    def test_cold_failover_on_din_failure(self):
        ted = _make_tedapi()
        mock_transport = MagicMock()
        mock_transport.login.return_value = True
        mock_transport.get_din.return_value = None
        ted.v1r_transport = mock_transport
        ted.wifi_session = MagicMock()
        ted.wifi_session.get.return_value = _din_response()
        ted.wifi_host = '192.168.1.39'

        assert ted._connect_v1r() == 'WIFI_DIN'
        assert ted.lan_failed is True

    def test_cold_failover_on_exception(self, caplog):
        ted = _make_tedapi()
        mock_transport = MagicMock()
        mock_transport.login.side_effect = ConnectionError('gone')
        ted.v1r_transport = mock_transport
        ted.wifi_session = MagicMock()
        ted.wifi_session.get.return_value = _din_response()
        ted.wifi_host = '192.168.1.39'

        with caplog.at_level(logging.ERROR):
            assert ted._connect_v1r() == 'WIFI_DIN'
        assert ted.lan_failed is True

    def test_cold_failover_non_ok_status_returns_none(self):
        ted = _make_tedapi()
        mock_transport = MagicMock()
        mock_transport.login.return_value = False
        ted.v1r_transport = mock_transport
        ted.wifi_session = MagicMock()
        resp = MagicMock()
        resp.status_code = HTTPStatus.FORBIDDEN
        ted.wifi_session.get.return_value = resp
        ted.wifi_host = '192.168.1.39'

        assert ted._connect_v1r() is None
        assert ted.lan_failed is False

    def test_cold_failover_decode_error_returns_none(self):
        ted = _make_tedapi()
        mock_transport = MagicMock()
        mock_transport.login.return_value = False
        ted.v1r_transport = mock_transport
        ted.wifi_session = MagicMock()
        resp = MagicMock()
        resp.status_code = HTTPStatus.OK
        resp.content = b'\xff\xfe\x00bad'
        ted.wifi_session.get.return_value = resp
        ted.wifi_host = '192.168.1.39'

        assert ted._connect_v1r() is None
        assert ted.lan_failed is False

    def test_cold_failover_empty_din_returns_none(self):
        ted = _make_tedapi()
        mock_transport = MagicMock()
        mock_transport.login.return_value = False
        ted.v1r_transport = mock_transport
        ted.wifi_session = MagicMock()
        ted.wifi_session.get.return_value = _din_response('   ')
        ted.wifi_host = '192.168.1.39'

        assert ted._connect_v1r() is None
        assert ted.lan_failed is False

    def test_lan_success_still_clears_state(self):
        ted = _make_tedapi()
        ted.lan_failed = True
        ted.lan_fail_count = 3
        mock_transport = MagicMock()
        mock_transport.login.return_value = True
        mock_transport.get_din.return_value = 'LAN_DIN'
        mock_transport.get_config_v1r.return_value = {'vin': 'GW--123'}
        mock_transport.pending_verification = False
        ted.v1r_transport = mock_transport
        ted.wifi_session = None

        assert ted._connect_v1r() == 'LAN_DIN'
        assert ted.lan_failed is False
        assert ted.lan_fail_count == 0


class TestConnectV1rWifiProbe:
    """A LAN connect never waits for the WiFi follower path probe
    (jasonacox/pypowerwall-server#221)."""

    @staticmethod
    def _lan_tedapi(get):
        ted = _make_tedapi()
        mock_transport = MagicMock()
        mock_transport.login.return_value = True
        mock_transport.get_din.return_value = 'LAN_DIN'
        mock_transport.get_config_v1r.return_value = {'vin': 'GW--123'}
        ted.v1r_transport = mock_transport
        ted.wifi_session = MagicMock()
        ted.wifi_session.get.side_effect = get
        ted.wifi_host = '192.168.91.1'
        return ted

    @staticmethod
    def _join_probe():
        for thread in threading.enumerate():
            if thread.name == 'tedapi-wifi-probe':
                thread.join(5)

    def test_unreachable_wifi_does_not_hold_up_connect(self):
        release, finished = threading.Event(), threading.Event()

        def unreachable(*args, **kwargs):
            release.wait(5)
            finished.set()
            raise TimeoutError('connect timeout')

        ted = self._lan_tedapi(unreachable)
        try:
            assert ted._connect_v1r() == 'LAN_DIN'
            assert not finished.is_set()  # connect returned mid-probe
        finally:
            release.set()
            self._join_probe()
        assert ted.wifi_available is False

    def test_reachable_wifi_is_verified_in_background(self, caplog):
        ted = self._lan_tedapi(lambda *args, **kwargs: _din_response())

        with caplog.at_level(logging.INFO):
            assert ted._connect_v1r() == 'LAN_DIN'
            self._join_probe()

        assert ted.wifi_available is True
        assert any('WiFi follower path verified' in r.message for r in caplog.records)


class TestWifiRetest:
    """Only the first follower query waits for a WiFi path test; a re-test of a
    failed path never holds one up (jasonacox/pypowerwall-server#221)."""

    @staticmethod
    def _wifi_tedapi():
        ted = _make_tedapi()
        ted.wifi_session = MagicMock()
        ted.wifi_host = '192.168.91.1'
        ted.wifi_session.post.return_value = _din_response('ok')
        return ted

    @staticmethod
    def _join_probe():
        TestConnectV1rWifiProbe._join_probe()

    def test_first_query_waits_for_the_test_in_flight(self):
        ted = self._wifi_tedapi()
        release = threading.Event()

        def slow(*args, **kwargs):
            release.wait(5)
            return _din_response()

        ted.wifi_session.get.side_effect = slow
        ted._start_wifi_test()  # what connect does
        threading.Timer(0.1, release.set).start()

        assert ted._post_tedapi_wifi(b'req') == b'ok'
        ted.wifi_session.get.assert_called_once()

    def test_test_failing_as_the_query_starts_is_not_repeated(self):
        ted = self._wifi_tedapi()
        release = threading.Event()

        def unreachable(*args, **kwargs):
            release.wait(5)
            raise TimeoutError('connect timeout')

        ted.wifi_session.get.side_effect = unreachable
        test = ted._start_wifi_test()

        class FailsOnRelease:
            """_wifi_lock; the test in flight fails once the query lets go of it."""
            lock, depth = ted._wifi_lock, 0

            def __enter__(self):
                self.lock.acquire()
                self.depth += 1

            def __exit__(self, *exc):
                self.depth -= 1
                self.lock.release()
                if not self.depth and threading.current_thread() is not test and not release.is_set():
                    release.set()
                    test.join(5)

        ted._wifi_lock = FailsOnRelease()
        assert ted._post_tedapi_wifi(b'req') is None
        self._join_probe()
        ted.wifi_session.get.assert_called_once()
        assert ted.wifi_fail_count == 1

    def test_failed_test_starts_the_backoff(self):
        ted = self._wifi_tedapi()
        ted.wifi_session.get.side_effect = TimeoutError('connect timeout')

        ted._start_wifi_test().join(5)

        assert ted.wifi_fail_count == 1
        assert 100 < ted.wifi_cooldown - time.time() <= 120
        assert ted._post_tedapi_wifi(b'req') is None
        ted.wifi_session.get.assert_called_once()  # no second test

    def test_rejected_test_starts_the_backoff(self):
        ted = self._wifi_tedapi()
        ted.wifi_session.get.return_value.status_code = HTTPStatus.FORBIDDEN

        ted._start_wifi_test().join(5)

        assert ted.wifi_available is False
        assert ted.wifi_fail_count == 1

    def test_retest_does_not_hold_up_the_query(self):
        ted = self._wifi_tedapi()
        ted.wifi_fail_count = 1  # failed before, backoff expired
        release, finished = threading.Event(), threading.Event()

        def unreachable(*args, **kwargs):
            release.wait(5)
            finished.set()
            raise TimeoutError('connect timeout')

        ted.wifi_session.get.side_effect = unreachable
        try:
            assert ted._post_tedapi_wifi(b'req') is None
            assert ted._post_tedapi_wifi(b'req') is None
            assert not finished.is_set()  # both returned mid-test
        finally:
            release.set()
            self._join_probe()
        ted.wifi_session.get.assert_called_once()
        assert ted.wifi_fail_count == 2
        assert 200 < ted.wifi_cooldown - time.time() <= 240
        ted.wifi_session.post.assert_not_called()

    def test_recovered_path_serves_the_next_query(self):
        ted = self._wifi_tedapi()
        ted.wifi_fail_count = 1
        ted.wifi_session.get.side_effect = lambda *a, **k: _din_response()

        ted._post_tedapi_wifi(b'req')
        self._join_probe()

        assert ted._post_tedapi_wifi(b'req') == b'ok'
        assert ted.wifi_fail_count == 0

    def test_failed_request_is_retested_after_the_backoff(self):
        for failure in (TimeoutError('read timeout'), MagicMock(status_code=500)):
            ted = self._wifi_tedapi()
            ted.wifi_available = True
            ted.wifi_session.post.side_effect = [failure]
            ted.wifi_session.get.side_effect = TimeoutError('connect timeout')

            assert ted._post_tedapi_wifi(b'req') is None
            assert ted.wifi_available is False
            assert ted.wifi_fail_count == 1

            for failures in (2, 3):  # a new test each time the backoff expires
                ted.wifi_cooldown = 0
                assert ted._post_tedapi_wifi(b'req') is None
                self._join_probe()
                assert ted.wifi_fail_count == failures

    def test_failures_in_one_burst_count_once(self):
        ted = self._wifi_tedapi()
        ted._wifi_failed()
        ted._wifi_failed()
        assert ted.wifi_fail_count == 1


# ---------------------------------------------------------------------------
# Tests: _post_tedapi() recovery probe over fallback
# ---------------------------------------------------------------------------

class TestRecoveryProbeOverFallback:
    """A recovery reconnect served over WiFi must not claim LAN 'resumed'."""

    def test_recovery_over_wifi_routes_via_wifi(self, caplog):
        ted = _make_tedapi()
        ted.lan_failed = True
        ted.lan_recover_after = 0  # recovery window reached
        ted.wifi_session = MagicMock()
        ted.wifi_host = '192.168.1.39'
        with patch.object(
            TEDAPI, '_connect_v1r', return_value='WIFI_DIN',
        ), patch.object(
            TEDAPI, '_post_tedapi_wifi', return_value=None,
        ) as mock_wifi:
            # _connect_v1r mock leaves lan_failed set (cold-failover shape)
            with caplog.at_level(logging.INFO):
                assert ted._post_tedapi(b'pb', din='D') is None
        mock_wifi.assert_called_once()
        assert not any(
            'resuming wired' in r.message for r in caplog.records
        )

    def test_failed_probe_over_wifi_keeps_doubling_backoff(self):
        # LAN still dead, WiFi up: the real _connect_v1r lands in the cold
        # failover, which must escalate the LAN backoff (480s -> 960s)
        # rather than reset it to 480s on every probe.
        ted = _make_tedapi()
        ted.lan_failed = True
        ted.lan_fail_count = 3
        ted.lan_recover_after = 0  # recovery window reached
        mock_transport = MagicMock()
        mock_transport.login.return_value = False
        ted.v1r_transport = mock_transport
        ted.wifi_session = MagicMock()
        ted.wifi_session.get.return_value = _din_response()
        ted.wifi_host = '192.168.1.39'

        with patch.object(TEDAPI, '_post_tedapi_wifi', return_value=None) as mock_wifi:
            before = time.time()
            assert ted._post_tedapi(b'pb', din='D') is None
        mock_wifi.assert_called_once()
        assert ted.din == 'WIFI_DIN'
        assert ted.lan_failed is True
        assert ted.lan_fail_count == 4
        assert ted.lan_recover_after >= before + 960
        mock_transport.post_v1r.assert_not_called()


# ---------------------------------------------------------------------------
# Tests: get_din() with the LAN down
# ---------------------------------------------------------------------------

class TestGetDinOverWifi:
    """get_din() reads the DIN from the WiFi fallback while lan_failed."""

    def test_get_din_uses_wifi_fallback(self):
        ted = _make_tedapi()
        ted.lan_failed = True
        ted.v1r_transport = MagicMock()
        ted.wifi_session = MagicMock()
        ted.wifi_session.get.return_value = _din_response(' WIFI_DIN\n')
        ted.wifi_host = '192.168.1.39'

        assert ted.get_din(force=True) == 'WIFI_DIN'
        ted.v1r_transport.get_din.assert_not_called()

    def test_get_din_wifi_failure_returns_none(self):
        ted = _make_tedapi()
        ted.lan_failed = True
        ted.v1r_transport = MagicMock()
        ted.wifi_session = MagicMock()
        ted.wifi_session.get.side_effect = TimeoutError('timed out')
        ted.wifi_host = '192.168.1.39'

        assert ted.get_din(force=True) is None

    def test_recovery_lan_resumed_routes_via_lan(self, caplog):
        ted = _make_tedapi()
        ted.lan_failed = True
        ted.lan_recover_after = 0  # recovery window reached
        ted.din = 'LAN_DIN'
        mock_transport = MagicMock()
        mock_transport.post_v1r.return_value = b'envelope'
        ted.v1r_transport = mock_transport

        def fake_reconnect(keep_din=False):
            ted.lan_failed = False
            ted.lan_fail_count = 0
            return 'LAN_DIN'

        with patch.object(
            TEDAPI, '_connect_v1r', side_effect=fake_reconnect,
        ), patch.object(
            TEDAPI, '_envelope_bytes', return_value=b'env',
        ), patch.object(
            TEDAPI, '_post_tedapi_wifi',
        ) as mock_wifi:
            with caplog.at_level(logging.INFO):
                assert ted._post_tedapi(b'pb', din='D') == b'envelope'
        mock_wifi.assert_not_called()
        mock_transport.post_v1r.assert_called_once_with(b'env', 'LAN_DIN')
        assert any(
            'resuming wired' in r.message for r in caplog.records
        )


# ---------------------------------------------------------------------------
# Tests: customer-API host stickiness across LAN recovery
# ---------------------------------------------------------------------------

class TestLanResetClearsCustomerHost:
    """After LAN recovery the native API must prefer the LAN host again.

    Regression: get_native_api() sorts 'last host that served us goes
    first'. After a failover customer_host is the WiFi host, and _lan_reset
    left it there — every poll's native overlay then kept hitting WiFi
    forever even with the LAN healthy, since WiFi answers fine.
    """

    def test_lan_reset_forgets_sticky_wifi_host(self):
        ted = _make_tedapi()
        ted.lan_failed = True
        ted.lan_fail_count = 3
        ted.customer_host = '192.168.1.39'  # stuck on WiFi from failover
        ted._lan_reset()
        assert ted.lan_failed is False
        assert ted.lan_fail_count == 0
        assert ted.customer_host is None

    def test_native_api_prefers_lan_after_reset(self):
        ted = _make_tedapi()
        ted.failover = True
        ted.wifi_host = '192.168.1.39'
        ted.customer_host = '192.168.1.39'  # as left behind by a failover
        ted.lan_failed = False  # recovered, but host still sticky (pre-fix)
        tried = []

        def fake_native_get(host, path):
            tried.append(host)
            return {'served_by': host}

        with patch.object(
            TEDAPI, '_customer_password', return_value='x',
        ), patch.object(
            TEDAPI, '_native_get', side_effect=fake_native_get,
        ):
            ted._lan_reset()
            assert ted.get_native_api('/api/meters/aggregates') == {
                'served_by': '10.42.1.1'}
        assert tried[0] == '10.42.1.1'

    def _race_tedapi(self):
        """Failed over and recovered: customer_host still sticky on WiFi.
        Returns (ted, tried, fake_native_get): the fake fetch records each
        host and, like a (re-)login, makes it the sticky host."""
        ted = _make_tedapi()
        ted.failover = True
        ted.wifi_host = '192.168.1.39'
        ted.customer_host = '192.168.1.39'
        tried = []

        def fake_native_get(host, path):
            tried.append(host)
            ted.customer_host = host
            return {'served_by': host}
        return ted, tried, fake_native_get

    def test_reset_waits_for_in_flight_fetch(self):
        # A fetch already on WiFi must not re-stick WiFi after the reset:
        # the reset waits for it (under _customer_lock), then clears.
        ted, tried, fake_native_get = self._race_tedapi()
        in_fetch, release = threading.Event(), threading.Event()

        def blocking_native_get(host, path):
            in_fetch.set()
            release.wait(5)
            return fake_native_get(host, path)

        with patch.object(
            TEDAPI, '_customer_password', return_value='x',
        ), patch.object(
            TEDAPI, '_native_get', side_effect=blocking_native_get,
        ):
            fetch = threading.Thread(
                target=ted.get_native_api, args=('/api/meters/aggregates',))
            fetch.start()
            assert in_fetch.wait(5)
            reset = threading.Thread(target=ted._lan_reset)
            reset.start()
            reset.join(0.2)
            assert reset.is_alive()  # blocked behind the in-flight fetch
            release.set()
            fetch.join(5)
            reset.join(5)
        assert tried == ['192.168.1.39']
        assert ted.customer_host is None
        assert ted.lan_failed is False  # _lan_lock part didn't wait

    def test_host_order_chosen_after_reset_lands(self):
        # A reset landing while a fetch waits for _customer_lock must decide
        # that fetch's host order: chosen inside the lock, not before it.
        ted, tried, fake_native_get = self._race_tedapi()
        lock = ted._customer_lock

        class ResetBeforeAcquire:
            """_customer_lock whose first acquire lets a reset land first."""
            fired = False

            def acquire(self, *args, **kwargs):
                if not self.fired:
                    self.fired = True
                    reset = threading.Thread(target=ted._lan_reset)
                    reset.start()
                    reset.join(5)
                return lock.acquire(*args, **kwargs)

            def release(self):
                lock.release()

            def __enter__(self):
                return self.acquire()

            def __exit__(self, *exc):
                self.release()

        ted._customer_lock = ResetBeforeAcquire()
        with patch.object(
            TEDAPI, '_customer_password', return_value='x',
        ), patch.object(
            TEDAPI, '_native_get', side_effect=fake_native_get,
        ):
            assert ted.get_native_api('/api/meters/aggregates') == {
                'served_by': '10.42.1.1'}
        assert tried == ['10.42.1.1']
        assert ted.customer_host == '10.42.1.1'
