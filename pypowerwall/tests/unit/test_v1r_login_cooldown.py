"""Unit tests for v1r login rate-limit cooldown and single-flight re-login (#501).

A gateway that rate-limits logins (429/503) must not be re-logged-in on every
request: after one rate-limited login, further logins pause for a cooldown
(Retry-After when sane, else 60s), concurrent 401s trigger one login, and a
successful login clears the cooldown.
"""
import threading
import time
from http import HTTPStatus
from unittest.mock import MagicMock

from pypowerwall.tedapi.tedapi_v1r import TEDAPIv1r


def _response(status, json_data=None, headers=None):
    resp = MagicMock()
    resp.status_code = status
    if json_data is not None:
        resp.json.return_value = json_data
    resp.headers = headers or {}
    resp.text = ''
    resp.content = b''
    return resp


def _transport():
    """TEDAPIv1r built without network or key files."""
    t = TEDAPIv1r.__new__(TEDAPIv1r)
    t.host = '10.42.1.1'
    t.password = 'testpassword'
    t.timeout = 5
    t.token = None
    t.din = 'TEST_DIN'
    t.session = MagicMock()
    return t


class TestLoginCooldown:
    def test_rate_limited_login_starts_cooldown(self):
        t = _transport()
        t.session.post.return_value = _response(HTTPStatus.TOO_MANY_REQUESTS,
                                                headers={'Retry-After': '30'})
        assert t.login() is False
        assert t._login_cooldown_until > time.monotonic()
        # Retry-After honored
        assert 25 < t._login_cooldown_until - time.monotonic() <= 30

    def test_requests_during_cooldown_make_one_login_attempt(self):
        # 10 requests against a gateway that answers 401 to requests and
        # 429 to logins: exactly one login POST, not ten (#501).
        t = _transport()
        login_calls = []

        def post(url, **kwargs):
            if 'login' in url:
                login_calls.append(url)
                return _response(HTTPStatus.TOO_MANY_REQUESTS)
            return _response(HTTPStatus.UNAUTHORIZED)

        def get(url, **kwargs):
            return _response(HTTPStatus.UNAUTHORIZED)

        t.session.post.side_effect = post
        t.session.get.side_effect = get
        for _ in range(10):
            assert t.api_get('/api/system_status/soe') is None
        assert len(login_calls) == 1

    def test_logins_resume_after_cooldown(self):
        t = _transport()
        t._login_cooldown_until = time.monotonic() - 1  # cooldown expired
        t.session.post.return_value = _response(HTTPStatus.OK, {'token': 'tok'})
        assert t.login() is True
        assert t.token == 'tok'

    def test_successful_login_clears_cooldown(self):
        t = _transport()
        t.session.post.return_value = _response(HTTPStatus.TOO_MANY_REQUESTS)
        assert t.login() is False
        assert t._login_cooldown_until > 0
        # Cooldown expires (deadline passes), then a successful login clears state
        t._login_cooldown_until = time.monotonic() - 1
        t.session.post.return_value = _response(HTTPStatus.OK, {'token': 'tok'})
        assert t.login() is True
        assert t._login_cooldown_until == 0.0

    def test_wrong_password_keeps_behavior_no_cooldown(self):
        t = _transport()
        t.session.post.return_value = _response(HTTPStatus.UNAUTHORIZED)
        assert t.login() is False
        assert t._login_cooldown_until == 0.0
        # and a retry is attempted (not skipped)
        t.session.post.return_value = _response(HTTPStatus.OK, {'token': 'tok'})
        assert t.login() is True

    def test_retry_after_falls_back_to_60s_when_insane(self):
        t = _transport()
        t.session.post.return_value = _response(
            HTTPStatus.TOO_MANY_REQUESTS, headers={'Retry-After': '99999'})
        assert t.login() is False
        assert 55 < t._login_cooldown_until - time.monotonic() <= 60

    def test_503_also_triggers_cooldown(self):
        t = _transport()
        t.session.post.return_value = _response(HTTPStatus.SERVICE_UNAVAILABLE)
        assert t.login() is False
        assert t._login_cooldown_until > time.monotonic()


class TestSingleFlightRelogin:
    def test_two_threads_expired_token_login_once(self):
        t = _transport()
        t.token = 'stale'
        login_posts = []
        barrier = threading.Barrier(2)

        def post(url, **kwargs):
            if 'login' in url:
                login_posts.append(url)
                return _response(HTTPStatus.OK, {'token': 'fresh'})
            return _response(HTTPStatus.UNAUTHORIZED)

        def get(url, headers=None, timeout=None):
            if headers and headers.get('Authorization') == 'Bearer fresh':
                return _response(HTTPStatus.OK, {'soe': 75})
            return _response(HTTPStatus.UNAUTHORIZED)

        t.session.post.side_effect = post
        t.session.get.side_effect = get

        results = {}

        def worker(name):
            barrier.wait()  # both threads hit the 401 together
            results[name] = t.api_get('/api/system_status/soe')

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        # Both requests succeed on the shared fresh token; only ONE login POST.
        assert results == {0: {'soe': 75}, 1: {'soe': 75}}
        assert len(login_posts) == 1

    def test_late_401_reuses_a_login_that_already_finished(self):
        # Both requests leave with the stale token, but B's 401 arrives after A
        # has logged in and released the lock.
        t = _transport()
        t.token = 'stale'
        b_sent, a_done, logins = threading.Event(), threading.Event(), []

        def post(url, **kwargs):
            logins.append(url)
            return _response(HTTPStatus.OK, {'token': 'fresh'})

        def get(url, headers=None, timeout=None):
            if headers.get('Authorization') == 'Bearer fresh':
                return _response(HTTPStatus.OK, {'soe': 75})
            if threading.current_thread().name == 'B':
                b_sent.set()
                assert a_done.wait(5)
            else:
                assert b_sent.wait(5)
            return _response(HTTPStatus.UNAUTHORIZED)

        t.session.post.side_effect = post
        t.session.get.side_effect = get
        results = {}

        def worker():
            name = threading.current_thread().name
            results[name] = t.api_get('/api/system_status/soe')
            if name == 'A':
                a_done.set()

        threads = [threading.Thread(target=worker, name=n) for n in 'AB']
        for th in threads:
            th.start()
        for th in threads:
            th.join(10)
        assert results == {'A': {'soe': 75}, 'B': {'soe': 75}}
        assert len(logins) == 1

    def test_waiting_threads_share_a_failed_login(self):
        # Otherwise each waiter repeats the timeout, one after the other.
        t = _transport()
        t.token = 'stale'
        barrier, logins = threading.Barrier(4), []

        def post(url, **kwargs):
            logins.append(url)
            time.sleep(0.05)
            raise OSError('timed out')

        def get(url, **kwargs):
            barrier.wait(5)
            return _response(HTTPStatus.UNAUTHORIZED)

        t.session.post.side_effect = post
        t.session.get.side_effect = get
        results = []
        threads = [threading.Thread(target=lambda: results.append(t.api_get('/x'))) for _ in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(10)
        assert results == [None] * 4
        assert len(logins) == 1
