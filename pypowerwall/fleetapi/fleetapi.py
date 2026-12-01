# pyPowerWall - Tesla FleetAPI Class
# -*- coding: utf-8 -*-
"""
 Tesla FleetAPI Class
 
 This module allows you to access the Tesla FleetAPI to manage
 your Powerwall. It has a CLI that can be run in setup mode to
 walk you through the steps to get access to the Tesla FleetAPI. 

 Class:
    FleetAPI - Tesla FleetAPI Class

 Functions:
    poll(api, action, data) - poll FleetAPI
    getsites() - get sites
    site_name() - get site name
    ... Get 
    get_live_status() - get the current power information for the site
    get_site_info() - get site info
    get_tariff() - get utility tariff from site info
    get_battery_reserve() - get battery reserve level
    get_operating_mode() - get operating mode
    get_history() - get energy history
    get_calendar_history() - get calendar history
    get_grid_charging() - get allow grid charging mode
    get_grid_export() - get grid export mode
    solar_power() - get solar power
    grid_power() - get grid power
    battery_power() - get battery power
    load_power() - get load power
    battery_level() - get battery level
    energy_left() - get energy left
    total_pack_energy() - get total pack energy
    grid_status() - get grid status
    island_status() - get island status
    firmware_version() - get firmware version
    ... Set
    set_battery_reserve(reserve) - set battery reserve level (percent)
    set_operating_mode(mode) - set operating mode (self_consumption or autonomous)
    set_grid_charging(mode) - set grid charging mode (on or off)
    set_grid_export(mode) - set grid export mode (battery_ok, pv_only, or never)
    set_time_of_use_settings(payload) - update site time-of-use tariff settings

 Author: Jason A. Cox
 Date: 18 Feb 2024
 For more information see https://github.com/jasonacox/pypowerwall

 Transport

    All HTTP calls use HTTP/2 (TLS 1.3 preferred) via httpx when available,
    falling back to HTTP/1.1 via requests. Tesla requires HTTP/2 for Fleet API
    endpoints as of June 2026.

    Set the environment variable PW_FLEETAPI_HTTP=1.1 to force HTTP/1.1 for
    every FleetAPI request (escape hatch for HTTP/2 connection-reuse issues,
    issue #433) - the code then bypasses httpx and uses requests, which never
    upgrades to HTTP/2.

    Concurrency (issue #433): the proxy serves each dashboard poller on its
    own thread, so a shared cache expiry makes every thread miss at the same
    moment. Three guards keep that from becoming a request storm against
    Tesla's rate limit:
      * single-flight coalescing - concurrent identical GETs share one
        in-flight request
      * 429 backoff - Tesla's "Retry in N seconds" guidance (Retry-After
        header or body) pauses all FleetAPI reads via one shared window
      * cache expiry jitter - endpoints cached together in a burst don't all
        expire on the same future tick

    HTTP/2 helpers (internal):
       _httpx_auth_verify() - build SSL context pinned to TLS 1.3 when possible
       _HTTP2Response       - requests.Response-compatible wrapper for httpx responses
       _http2_request()     - unified HTTP/2 request helper with HTTP/1.1 fallback

 Requirements

 * Register your application https://developer.tesla.com/
 * Before running this script, you must first run create_pem_key.py
   to create a PEM key and register it with Tesla. Put the public
   key in {site}/.well-known/appspecific/com.tesla.3p.public-key.pem
 * Python: pip install requests httpx[http2]

 Tesla FleetAPI Reference: https://developer.tesla.com/docs/fleet-api
"""

# FleetAPI Class

import os
import email.utils
import json
import math
import logging
import random
import re
import sys
import threading
import time
import ssl
import urllib.parse
import requests

# Optional HTTP/2 support for Tesla Fleet API (required as of June 2026)
try:
    import httpx
    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False

# Defaults
CONFIGFILE = ".pypowerwall.fleetapi"
SCOPE = "openid offline_access energy_device_data energy_cmds"
SETUP_TIMEOUT = 15   # Time in seconds to wait for setup related API response
REFRESH_TIMEOUT = 60 # Time in seconds to wait for refresh token response
API_TIMEOUT = 10     # Time in seconds to wait for FleetAPI response


def _httpx_auth_verify(verify=True):
    """Return an httpx-compatible verify setting pinned to TLS 1.3 when possible."""
    if verify is False:
        return False
    if isinstance(verify, (str, bytes)):
        return verify
    if isinstance(verify, ssl.SSLContext):
        return verify
    if hasattr(ssl, 'TLSVersion') and hasattr(ssl.TLSVersion, 'TLSv1_3'):
        try:
            ctx = ssl.create_default_context()
            ctx.minimum_version = ssl.TLSVersion.TLSv1_3
            ctx.maximum_version = ssl.TLSVersion.TLSv1_3
            return ctx
        except Exception:
            pass
    return verify


class _HTTP2Response:
    """Wrapper to make httpx.Response compatible with requests.Response API."""

    def __init__(self, resp):
        self._resp = resp
        self.status_code = resp.status_code
        self.reason = resp.reason_phrase
        self._content = resp.content
        self.headers = resp.headers  # case-insensitive, like requests (Retry-After)

    @property
    def text(self):
        return self._resp.text

    def json(self, **kwargs):
        return json.loads(self._content, **kwargs)

    def raise_for_status(self):
        if 400 <= self.status_code < 500:
            raise requests.exceptions.HTTPError(
                f"{self.status_code} Client Error: {self.reason}",
                response=self)
        elif 500 <= self.status_code < 600:
            raise requests.exceptions.HTTPError(
                f"{self.status_code} Server Error: {self.reason}",
                response=self)


# Shared httpx client - creating a client per request means a full TLS
# handshake every call. httpx.Client is thread-safe, so one lazily created
# client is reused for all requests (recreated if it was closed).
_http2_client = None
_http2_client_lock = threading.Lock()


def _get_http2_client():
    """Lazily create (or recreate if closed) the shared HTTP/2 client."""
    global _http2_client
    with _http2_client_lock:
        if _http2_client is None or _http2_client.is_closed:
            _http2_client = httpx.Client(http2=True,
                                         verify=_httpx_auth_verify(True),
                                         follow_redirects=True)
        return _http2_client


def _requests_fallback(method, url, headers, data, json_data, params, timeout, verify):
    """HTTP/1.1 fallback via requests."""
    if method == 'GET':
        return requests.get(url, headers=headers, params=params,
                            timeout=timeout, verify=verify)
    return requests.post(url, headers=headers, data=data,
                         json=json_data, params=params,
                         timeout=timeout, verify=verify)


# PW_FLEETAPI_HTTP=1.1 forces HTTP/1.1 for every FleetAPI request - escape
# hatch for the intermittent HTTP/2 connection-reuse corruption seen in
# issue #433. requests never upgrades to HTTP/2, so the requests path is a
# clean, deterministic HTTP/1.1 transport instead of riding the httpx
# failure-path fallback.
_FORCE_HTTP11_VALUES = ('1.1', '1', 'http1.1', 'http/1.1')


def _force_http11():
    """True when PW_FLEETAPI_HTTP requests deterministic HTTP/1.1 transport."""
    return os.environ.get('PW_FLEETAPI_HTTP', '').strip().lower() in _FORCE_HTTP11_VALUES


# Tesla 429 bodies carry guidance like "Retry in 10 seconds" / "Please retry
# in 10 seconds" - honor it instead of retrying straight back into the wall
# (issue #433)
_RETRY_SECONDS_RE = re.compile(r'retry[^0-9]{0,20}(\d{1,5})\s*(?:seconds?|s)\b',
                               re.IGNORECASE)


def _parse_retry_after(response, default=10, cap=60):
    """Extract a retry delay in seconds from a 429 response.

    Prefers the standard Retry-After header (delay-seconds, or an HTTP-date
    converted to the seconds remaining), then the 'Retry in N seconds' phrase
    Tesla puts in the response body, then a conservative default. Capped so a
    malformed value can't wedge the client.
    """
    delay = None
    val = None
    try:
        val = response.headers.get('Retry-After')
    except AttributeError:
        pass
    if val:
        try:
            delay = int(float(val))
        except (TypeError, ValueError, OverflowError):
            delay = None
        if delay is None:
            try:
                retry_at = email.utils.parsedate_to_datetime(val)
                delay = math.ceil(retry_at.timestamp() - time.time())
            except (TypeError, ValueError, OverflowError, IndexError, AttributeError):
                delay = None
    if delay is None:
        match = _RETRY_SECONDS_RE.search(getattr(response, 'text', '') or '')
        if match:
            delay = int(match.group(1))
    if delay is None:
        delay = default
    return max(0, min(delay, cap))


class _InflightRequest:
    """Single-flight holder: one leader thread performs a coalesced FleetAPI
    fetch while concurrent cache-missing threads wait on `event` and then
    share `result` (None when the leader's request failed)."""

    __slots__ = ('event', 'result')

    def __init__(self):
        self.event = threading.Event()
        self.result = None


def _http2_request(method, url, *, headers=None, data=None, json_data=None,
                   params=None, timeout=API_TIMEOUT, verify=True):
    """Make an HTTP/2 request via httpx, falling back to requests on failure.

    Returns a response object that is either a requests.Response or an
    _HTTP2Response wrapper — both implement .status_code, .text, .json(),
    and .raise_for_status(). Returns None when a POST fails after it may
    already have been transmitted (retrying could duplicate the operation,
    e.g. set a battery reserve twice) — callers treat None like any other
    request failure.
    """
    if not HAS_HTTPX or _force_http11():
        # No httpx available, or PW_FLEETAPI_HTTP forces HTTP/1.1 — use
        # requests (HTTP/1.1)
        if _force_http11():
            log.debug('PW_FLEETAPI_HTTP set - using HTTP/1.1 via requests')
        return _requests_fallback(method, url, headers, data, json_data,
                                  params, timeout, verify)

    request_kwargs = {'headers': headers or {}, 'timeout': timeout,
                      'follow_redirects': True}
    if params:
        request_kwargs['params'] = params
    if json_data is not None:
        request_kwargs['json'] = json_data
    if data is not None:
        if isinstance(data, dict):
            request_kwargs['data'] = data  # httpx form-encoded
        elif isinstance(data, (bytes, bytearray)):
            request_kwargs['content'] = data
        else:
            request_kwargs['content'] = data.encode() if isinstance(data, str) else data

    try:
        if verify is True:
            client = _get_http2_client()
            resp = client.request(method, url, **request_kwargs)
        else:
            # Non-default verify settings are rare (setup paths) - use a
            # one-off client rather than polluting the shared one
            with httpx.Client(http2=True, verify=_httpx_auth_verify(verify)) as client:
                resp = client.request(method, url, **request_kwargs)
        log.debug('FleetAPI HTTP/2 %s %s → HTTP %d (protocol=%s)',
                  method, url, resp.status_code, resp.http_version)
        if resp.status_code >= 400:
            log.error('FleetAPI HTTP %d body: %s', resp.status_code, resp.text[:600])
        return _HTTP2Response(resp)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        # Connection was never established - the request cannot have reached
        # the server, so an HTTP/1.1 retry is safe for any method
        log.warning('HTTP/2 connection failed, falling back to HTTP/1.1: %s', exc)
        return _requests_fallback(method, url, headers, data, json_data,
                                  params, timeout, verify)
    except Exception as exc:
        if method == 'GET':
            # GETs are idempotent - safe to retry over HTTP/1.1
            log.warning('HTTP/2 request failed, falling back to HTTP/1.1: %s', exc)
            return _requests_fallback(method, url, headers, data, json_data,
                                      params, timeout, verify)
        # POST may already have been transmitted (e.g. read timeout after the
        # request was sent) - retrying could silently duplicate the operation.
        # Report failure instead and let the caller's error path handle it.
        log.error('HTTP/2 %s request failed (no fallback to avoid duplicate '
                  'POST): %s', method, exc)
        return None

fleet_api_urls = {
    "North America, Asia-Pacific": "https://fleet-api.prd.na.vn.cloud.tesla.com",
    "Europe, Middle East, Africa": "https://fleet-api.prd.eu.vn.cloud.tesla.com",
    "China": "https://fleet-api.prd.cn.vn.cloud.tesla.cn"
}

# Set up logging
log = logging.getLogger(__name__)

# pylint: disable=too-many-public-methods
class FleetAPI:
    def __init__(self, configfile=CONFIGFILE, debug=False, site_id=None,
                 pwcacheexpire: int = 5, timeout: int = API_TIMEOUT):
        self.CLIENT_ID = ""
        self.CLIENT_SECRET = ""
        self.DOMAIN = ""
        self.REDIRECT_URI = ""
        self.AUDIENCE = ""
        self.partner_token = ""
        self.partner_account = {}
        self.access_token = ""
        self.refresh_token = ""
        self.site_id = ""
        self.debug = debug
        self.configfile = configfile
        self.pwcachetime = {}  # holds the cached data timestamps for api
        self.pwcacheexpire = pwcacheexpire  # seconds to expire cache
        self.pwcache = {}  # holds the cached data for api
        self.refresh_lock = threading.Lock()  # prevents concurrent token refreshes
        self.timeout = timeout
        # Concurrency guards for the proxy's threaded pollers (issue #433):
        # one shared FleetAPI instance serves every dashboard poller thread.
        self._inflight = {}  # api -> _InflightRequest (single-flight coalescing)
        self._inflight_lock = threading.Lock()
        self._backoff_until = 0.0  # epoch time until which cache-missing reads fail fast (429)
        self._backoff_lock = threading.Lock()

        if debug:
            log.setLevel(logging.DEBUG)
        if configfile:
            self.configfile = configfile
        self.load_config()
        if site_id:
            self.site_id = site_id
        if not self.site_id:
            log.debug("No site_id set or returned by FleetAPI - Run Setup.")

    # Honor Tesla's 429 retry guidance (shared across all threads)
    def _rate_backoff_remaining(self):
        """Seconds left in the shared 429 backoff window (issue #433), or 0.

        Reads never sleep inside the library: while the window is armed a
        cache-missing GET fails fast with None, so worker threads stay
        available (pypowerwall-server's executor pool, the proxy's poller
        threads) while the whole process still honors Tesla's
        "Retry in N seconds" guidance at once.
        """
        with self._backoff_lock:
            return max(0.0, self._backoff_until - time.time())

    # Function to return a random string of characters and numbers
    def random_string(self, length):
        import string
        return ''.join(random.choice(string.ascii_letters + string.digits) for _ in range(length))

    # Return key value from data or None
    def keyval(self, data, key):
        return data.get(key) if data and key else None

    # Load Configuration
    def load_config(self):
        if os.path.isfile(self.configfile):
            with open(self.configfile, 'r') as f:
                config = json.loads(f.read())
            # Set the global variables
            self.CLIENT_ID = config.get('CLIENT_ID')
            self.CLIENT_SECRET = config.get('CLIENT_SECRET')
            self.DOMAIN = config.get('DOMAIN')
            self.REDIRECT_URI = config.get('REDIRECT_URI')
            self.AUDIENCE = config.get('AUDIENCE')
            self.partner_token = config.get('partner_token')
            self.partner_account = config.get('partner_account')
            self.access_token = config.get('access_token')
            self.refresh_token = config.get('refresh_token')
            self.site_id = config.get('site_id')
            # Check for valid site_id
            if not self.site_id:
                # getsites() returns the products list which can be None (API error)
                # and can mix in vehicles - select the first energy site
                sites = self.getsites() or []
                energy_sites = [s for s in sites if isinstance(s, dict)
                                and s.get('energy_site_id') is not None]
                if energy_sites:
                    self.site_id = energy_sites[0]['energy_site_id']
                else:
                    log.error("No energy sites found in FleetAPI products list - site_id not set")
            log.debug(f"Configuration loaded: {self.configfile}")
            return config
        else:
            log.debug(f"Configuration file not found: {self.configfile}")
            return False

    # Save Configuration
    def save_config(self):
        # Copy the global variables to the config dictionary
        config = {
            "CLIENT_ID": self.CLIENT_ID,
            "CLIENT_SECRET": self.CLIENT_SECRET,
            "DOMAIN": self.DOMAIN,
            "REDIRECT_URI": self.REDIRECT_URI,
            "AUDIENCE": self.AUDIENCE,
            "partner_token": self.partner_token,
            "partner_account": self.partner_account,
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "site_id": self.site_id
        }
        # Save the config dictionary to the file - contains client secret and
        # tokens, so create with 0o600 (owner-only) permissions at open time
        with open(os.open(self.configfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as f:
            f.write(json.dumps(config, indent=4))

    # Refresh Token
    def new_token(self):
        #  Lock to prevent multiple refreshes - if another thread is already
        #  refreshing, return immediately (matches the previous flag behavior)
        if not self.refresh_lock.acquire(blocking=False):
            return
        try:
            log.info("Token expired, refreshing token")
            data = {
                'grant_type': 'refresh_token',
                'client_id': self.CLIENT_ID,
                'refresh_token': self.refresh_token
            }
            headers = {
                'Content-Type': 'application/x-www-form-urlencoded'
            }
            response = _http2_request('POST', 'https://auth.tesla.com/oauth2/v3/token',
                            data=data, headers=headers, timeout=REFRESH_TIMEOUT)
            # Verify response before attempting to parse the body
            if response is None or response.status_code != 200:
                code = getattr(response, 'status_code', None)
                log.error(f"Unable to refresh token. Response code: {code}")
                return
            try:
                body = response.json()
            except Exception as exc:
                log.error(f"Unable to refresh token. Invalid JSON response: {exc}")
                return
            # Extract access_token and refresh_token from this response
            access = body.get('access_token')
            refresh = body.get('refresh_token')
            # If access or refresh token is None return
            if not access or not refresh:
                log.error(f"Unable to refresh token. Response code: {response.status_code}")
                return
            self.access_token = access
            self.refresh_token = refresh
            log.info("Token refreshed - saving.")
            log.debug(f"  Response Code: {response.status_code}")
            # Never log token values - length only
            log.debug(f"  Access Token: [redacted] (len={len(self.access_token)})")
            log.debug(f"  Refresh Token: [redacted] (len={len(self.refresh_token)})")
            # Update config
            self.save_config()
        finally:
            self.refresh_lock.release()

    # Poll FleetAPI
    def poll(self, api="api/1/products", action="GET", data=None, recursive=False, force=False,
             timeout=None):
        url = f"{self.AUDIENCE}/{api}"
        # Per-call override of the connection timeout (e.g. a large history)
        request_timeout = self.timeout if timeout is None else timeout
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + self.access_token
        }
        inflight = None  # set when this call leads a coalesced single-flight fetch
        try:
            if action == "POST":
                # Post to FleetAPI with json data payload
                log.debug(f"POST: {url} {json.dumps(data)}")
                # Check for timeout exception
                try:
                    response = _http2_request('POST', url, headers=headers,
                                             data=json.dumps(data), timeout=request_timeout)
                except requests.exceptions.Timeout:
                    log.error(f"Timeout error posting to {url}")
                    return None
            else:
                # Check if we have a cached response
                if not force and api in self.pwcachetime:
                    if time.time() - self.pwcachetime[api] < self.pwcacheexpire:
                        log.debug(f"Using cached data for {api}")
                        return self.pwcache[api]
                # Honor Tesla's 429 retry guidance before touching the
                # network - one shared backoff window for every poller
                # thread. Fail fast: a cache-missing GET during the window
                # returns None without sleeping and without a request, so
                # no library call ever parks a worker thread.
                if self._rate_backoff_remaining() > 0:
                    # debug: the 429 itself already logged the window, and
                    # every poller would repeat this line until it ends
                    log.debug("FleetAPI backoff window active - failing "
                              "fast for %s", api)
                    return None
                # Single-flight coalescing (issue #433): when the cache
                # expires, every poller thread misses at the same moment. The
                # first thread leads one network fetch; concurrent identical
                # GETs wait for and share its result. The recursive 401-retry
                # below re-enters on the leader's own thread and must skip
                # this - it would otherwise wait on itself. Forced reads
                # (re-reads after a write) skip it too and send their own
                # request, so they never share a fetch that started before
                # the write. So do calls with their own timeout: a shared
                # fetch would run on the leader's timeout, not theirs.
                if not recursive and not force and timeout is None:
                    joined = None
                    cached = None
                    in_backoff = False
                    with self._inflight_lock:
                        # Recheck cache freshness under the lock (respecting
                        # force): a caller that missed the cache, paused
                        # before this election, and resumed after another
                        # thread filled it must share that result instead of
                        # issuing a duplicate GET.
                        if not force and api in self.pwcachetime:
                            if time.time() - self.pwcachetime[api] < self.pwcacheexpire:
                                cached = self.pwcache[api]
                        if cached is None:
                            entry = self._inflight.get(api)
                            if entry is not None:
                                joined = entry
                            elif self._rate_backoff_remaining() > 0:
                                # Recheck the 429 window too: a caller that
                                # passed the backoff check, paused, and resumed
                                # after another leader's 429 must not start a
                                # new GET during the window.
                                in_backoff = True
                            else:
                                inflight = _InflightRequest()
                                self._inflight[api] = inflight
                    if cached is not None:
                        log.debug("Using cached data for %s (rechecked under "
                                  "the in-flight lock)", api)
                        return cached
                    if in_backoff:
                        log.debug("FleetAPI backoff window active - failing "
                                  "fast for %s", api)
                        return None
                    if joined is not None:
                        # Bounded wait: with backoff failing fast the leader
                        # never pauses mid-flight, so its worst case is one
                        # GET, a 401 token refresh, and the retry GET. Each
                        # can take two timeouts (HTTP/2, then the HTTP/1.1
                        # fallback in _http2_request).
                        wait_limit = 2 * REFRESH_TIMEOUT + 4 * max(self.timeout, 1)
                        if not joined.event.wait(timeout=wait_limit):
                            log.warning("FleetAPI coalesced fetch of %s timed out "
                                        "waiting for the in-flight request", api)
                        return joined.result
                log.debug(f"GET: {url}")
                try:
                    response = _http2_request('GET', url, headers=headers, timeout=request_timeout)
                except requests.exceptions.Timeout:
                    log.error(f"Timeout error polling {url}")
                    return None
            if response is None:
                # Request failed without a usable response (e.g. a POST that may
                # already have been transmitted - never retried to avoid duplicates)
                log.error(f"No response from FleetAPI for {api}")
                data = None
            elif response.status_code == 401 and not recursive:
                # Token expired, refresh token and try again
                self.new_token()
                data = self.poll(api, action, data, True, timeout=timeout)
            elif response.status_code == 401:
                log.error("Token expired, refresh token failed")
                data = None
            elif response.status_code == 429:
                # Rate limited - honor Tesla's retry guidance with one shared
                # backoff window across all FleetAPI requests instead of
                # letting each thread retry into the same wall (issue #433)
                delay = _parse_retry_after(response)
                with self._backoff_lock:
                    self._backoff_until = max(self._backoff_until,
                                              time.time() + delay)
                log.error(f"Code 429: {response.text}")
                log.warning("FleetAPI rate limited - backing off all requests for "
                            "%ds per Tesla retry guidance", delay)
                data = None
            elif response.status_code != 200:
                log.error(f"Code {response.status_code}: {response.text}")
                data = None
            else:
                data = response.json()
            if action == "GET" and data is not None and '?' not in api:
                # Cache successful responses only - caching errors (None) would
                # serve failures from cache. Parameterized history URLs (unique
                # timestamped query strings) are never cached, otherwise each call
                # would add a permanent entry and grow pwcache without bound.
                # The stamp is backdated by a small random jitter so endpoints
                # cached together in a burst don't all expire on the same
                # future tick and re-create a synchronized miss (issue #433).
                self.pwcachetime[api] = time.time() - random.uniform(
                    0, min(self.pwcacheexpire * 0.25, 10.0))
                self.pwcache[api] = data
            return data
        finally:
            if inflight is not None:
                # Publish the leader's outcome (None on failure - errors are
                # never cached) and wake the waiting threads. Drop the entry
                # so the next cache miss starts a fresh fetch.
                inflight.result = data if action == "GET" else None
                with self._inflight_lock:
                    if self._inflight.get(api) is inflight:
                        self._inflight.pop(api, None)
                inflight.event.set()

    def get_live_status(self, force=False):
        # Get the current power information for the site.
        """
        {
            'response': {
            'solar_power': 0,
            'percentage_charged': 46.6731017783813,
            'backup_capable': True,
            'battery_power': 780,
            'load_power': 780,
            'grid_status': 'Active',
            'grid_services_active': False,
            'grid_power': 0,
            'grid_services_power': 0,
            'generator_power': 0,
            'island_status': 'on_grid',
            'storm_mode_active': False,
            'timestamp': '2024-05-12T00:18:19-07:00',
            'wall_connectors': []
            }
        }
        """
        payload = self.poll(f"api/1/energy_sites/{self.site_id}/live_status", force=force)
        log.debug(f"get_live_status: {payload}")
        return self.keyval(payload, "response")

    def get_site_info(self, force=False):
        # Get site info
        """
        {
            'id': '1234000-00-E--TG12345678904G',
            'site_name': 'TeslaEnergyGateway',
            'backup_reserve_percent': 20,
            'default_real_mode': 'self_consumption',
            'installation_date': '2021-09-25T15: 53: 47-07: 00',
            'user_settings': {
                'go_off_grid_test_banner_enabled': False,
                'storm_mode_enabled': False,
                'powerwall_onboarding_settings_set': True,
                'powerwall_tesla_electric_interested_in': False,
                'vpp_tour_enabled': True,
                'sync_grid_alert_enabled': True,
                'breaker_alert_enabled': False
            },
            'components': {
                'solar': True,
                'solar_type': 'pv_panel',
                'battery': True,
                'grid': True,
                'backup': True,
                'gateway': 'teg',
                'load_meter': True,
                'tou_capable': True,
                'storm_mode_capable': True,
                'flex_energy_request_capable': False,
                'car_charging_data_supported': False,
                'off_grid_vehicle_charging_reserve_supported': True,
                'vehicle_charging_performance_view_enabled': False,
                'vehicle_charging_solar_offset_view_enabled': False,
                'battery_solar_offset_view_enabled': True,
                'solar_value_enabled': True,
                'energy_value_header': 'EnergyValue',
                'energy_value_subheader': 'EstimatedValue',
                'energy_service_self_scheduling_enabled': True,
                'show_grid_import_battery_source_cards': True,
                'set_islanding_mode_enabled': True,
                'wifi_commissioning_enabled': True,
                'backup_time_remaining_enabled': True,
                'battery_type': 'solar_powerwall',
                'configurable': True,
                'grid_services_enabled': False,
                'gateways': [
                    {
                        'device_id': 'xxxxxxxx-xxxxx-xxx-xxxx-xxxxxxxxxxxx',
                        'din': '1232100-00-E--TG12345678904G',
                        'serial_number': 'TG12345678904G',
                        'part_number': '1232100-00-E',
                        'part_type': 10,
                        'part_name': 'TeslaBackupGateway2',
                        'is_active': True,
                        'site_id': 'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxxx',
                        'firmware_version': '24.4.00fe780c9',
                        'updated_datetime': '2024-05-11T09: 20: 26.225Z'
                    }
                ],
                'batteries': [
                    {
                        'device_id': 'xxxxxxxx-xxxxx-xxx-xxxx-xxxxxxxxxxxx',
                        'din': '2012170-25-E--TG12345678904G',
                        'serial_number': 'TG12345678904G',
                        'part_number': '2012170-25-E',
                        'part_type': 2,
                        'part_name': 'Powerwall2',
                        'nameplate_max_charge_power': 5400,
                        'nameplate_max_discharge_power': 5400,
                        'nameplate_energy': 13500
                    },
                    {
                        'device_id': 'xxxxxxxx-xxxxx-xxx-xxxx-xxxxxxxxxxxx',
                        'din': '3012170-05-B--TG12345678904G',
                        'serial_number': 'TG12345678904G',
                        'part_number': '3012170-05-B',
                        'part_type': 2,
                        'part_name': 'Powerwall2',
                        'nameplate_max_charge_power': 5400,
                        'nameplate_max_discharge_power': 5400,
                        'nameplate_energy': 13500
                    }
                ],
                'inverters': [
                    {
                        'device_id': 'xxxxxxxx-xxxxx-xxx-xxxx-xxxxxxxxxxxx',
                        'din': '1530000-00-F--CN12345678901J',
                        'part_number': '1538100-00-F',
                        'part_type': 7,
                        'part_name': 'Non-TeslaInverter',
                        'is_active': True,
                        'site_id': 'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxxx',
                    }
                ],
                'edit_setting_permission_to_export': True,
                'edit_setting_grid_charging': True,
                'edit_setting_energy_exports': True,
                'system_alerts_enabled': True
            },
            'version': '24.4.00fe780c9',
            'battery_count': 2,
            'tariff_content': {}
        }
        """
        payload = self.poll(f"api/1/energy_sites/{self.site_id}/site_info", force=force)
        log.debug(f"get_site_info: {payload}")
        return self.keyval(payload, "response")

    def get_tariff(self, force=False):
        """Return the site's configured utility tariff."""
        site_info = self.get_site_info(force=force)
        if not isinstance(site_info, dict):
            return None
        return site_info.get("tariff_content")

    def set_time_of_use_settings(self, payload):
        """Update the site's Time-of-Use tariff through Tesla Fleet API."""
        if not isinstance(payload, dict):
            log.error("Invalid time_of_use_settings payload: expected dict")
            return None
        result = self.poll(
            f"api/1/energy_sites/{self.site_id}/time_of_use_settings",
            "POST",
            payload,
        )
        self.pwcachetime.pop(f"api/1/energy_sites/{self.site_id}/site_info", None)
        return result

    def get_site_status(self, force=False):
        # Get site status
        """
        {
            'response': {
            'resource_type': 'battery',
            'site_name': 'Tesla Energy Gateway',
            'gateway_id': '1234000-00-E--TG12345678904G',
            'percentage_charged': 46.6731017783813,
            'battery_type': 'ac_powerwall',
            'backup_capable': True,
            'battery_power': 820,
            'go_off_grid_test_banner_enabled': None,
            'storm_mode_enabled': False,
            'powerwall_onboarding_settings_set': True,
            'powerwall_tesla_electric_interested_in': None,
            'vpp_tour_enabled': None,
            'sync_grid_alert_enabled': True,
            'breaker_alert_enabled': True
            }
        }
        """
        payload = self.poll(f"api/1/energy_sites/{self.site_id}/site_status", force=force)
        log.debug(f"get_site_status: {payload}")
        return self.keyval(payload, "response")

    def get_backup_time_remaining(self, force=False):
        # Get backup time remaining
        """
        {'response': {'time_remaining_hours': 9.863332186566478}}
        """
        payload = self.poll(f"api/1/energy_sites/{self.site_id}/backup_time_remaining", force=force)
        log.debug(f"get_backup_time_remaining: {payload}")
        return self.keyval(payload, "response")

    def get_products(self, force=False):
        # Get list of Tesla products assigned to user
        """
        {
            "response": [
            {
            "id": 100021,
            "user_id": 429511308124,
            "vehicle_id": 99999,
            "vin": "5YJ3000000NEXUS01",
            "color": null,
            "access_type": "OWNER",
            "display_name": "Owned",
            "option_codes": "TEST0,COUS",
            "cached_data": null,
            "granular_access": {
                "hide_private": false
            },
            "tokens": [
                "4f993c5b9e2b937b",
                "7a3153b1bbb48a96"
            ],
            "state": null,
            "in_service": false,
            "id_s": "100021",
            "calendar_enabled": false,
            "api_version": null,
            "backseat_token": null,
            "backseat_token_updated_at": null,
            "command_signing": "off"
            },
            {
            "energy_site_id": 429124,
            "resource_type": "battery",
            "site_name": "My Home",
            "id": "STE12345678-12345",
            "gateway_id": "1112345-00-E--TG0123456789",
            "energy_left": 35425,
            "total_pack_energy": 39362,
            "percentage_charged": 90,
            "battery_power": 1000
            }
            ],
            "count": 2
            }
        """
        payload = self.poll("api/1/products", force=force)
        log.debug(f"get_products: {payload}")
        return self.keyval(payload, "response")

    def get_calendar_history(self, kind=None, duration=None, time_zone=None, 
                             start=None, end=None, timeout=None):
        """ Get energy history 
        kind: power, soe, energy, backup, self_consumption, 
              time_of_use_energy, savings
        duration: day, week, month, year, lifetime
        time_zone: America/Los_Angeles
        start: 2024-05-01T00:00:00-07:00 (RFC3339 format)
        end: 2024-05-01T23:59:59-07:00
        timeout: seconds for this request (default: the connection's timeout)
        """
        return self.get_history(kind, duration, time_zone, 
                                start, end, "calendar_history", timeout=timeout)
    
    def get_history(self, kind=None, duration=None, time_zone=None, 
                    start=None, end=None, history="history", timeout=None):
        """ Get energy history 
        kind: power, energy, backup, self_consumption
        duration: day, week, month, year, lifetime
        time_zone: America/Los_Angeles
        start: 2024-05-01T00:00:00-07:00 (RFC3339 format) or datetime object
        end: 2024-05-01T23:59:59-07:00 (RFC3339 format) or datetime object
        timeout: seconds for this request (default: the connection's timeout)
        """
        if not self.site_id:
            return None
        # Convert datetime objects to RFC3339 format strings
        if start and hasattr(start, 'isoformat'):
            start = start.isoformat()
        if end and hasattr(end, 'isoformat'):
            end = end.isoformat()
        arg_kind = f"kind={kind}&" if kind else ""
        arg_duration = f"period={duration}&" if duration else ""
        arg_time_zone = f"time_zone={time_zone}" if time_zone else ""
        arg_start = f"start_date={start}&" if start else ""
        arg_end = f"end_date={end}&" if end else ""
        h = self.poll(f"api/1/energy_sites/{self.site_id}/{history}?{arg_kind}{arg_duration}{arg_time_zone}{arg_start}{arg_end}",
                      timeout=timeout)
        return self.keyval(h, "response")

    def get_grid_charging(self, force=False):
        """ Get allow grid charging allowed mode (True or False) """
        components = self.get_site_info(force=force).get("components") or {}
        state = self.keyval(components, "disallow_charge_from_grid_with_solar_installed") or False
        return not state

    def get_grid_export(self, force=False):
        """ Get grid export mode (battery_ok, pv_only, or never) """
        components = self.get_site_info(force=force).get("components") or {}
        # Check to see if non_export_configured - pre-PTO setting
        if self.keyval(components, "non_export_configured"):
            return "never"
        mode = self.keyval(components, "customer_preferred_export_rule") or "battery_ok"
        return mode

    def set_battery_reserve(self, reserve: int):
        """ Set battery reserve level (percent) """
        if reserve < 0 or reserve > 100:
            log.debug(f"Invalid reserve level: {reserve}")
            return False
        data = {"backup_reserve_percent": reserve}
        # 'https://fleet-api.prd.na.vn.cloud.tesla.com/api/1/energy_sites/{energy_site_id}/backup'
        payload = self.poll(f"api/1/energy_sites/{self.site_id}/backup", "POST", data)
        # Invalidate cache
        self.pwcachetime.pop(f"api/1/energy_sites/{self.site_id}/site_info", None)
        return payload

    def set_operating_mode(self, mode: str):
        """ Set operating mode (self_consumption, backup or autonomous) """
        data = {"default_real_mode": mode}
        if mode not in ["self_consumption", "autonomous", "backup"]:
            log.debug(f"Invalid mode: {mode}")
            return False
        # 'https://fleet-api.prd.na.vn.cloud.tesla.com/api/1/energy_sites/{energy_site_id}/operation'
        payload = self.poll(f"api/1/energy_sites/{self.site_id}/operation", "POST", data)
        # Invalidate cache
        self.pwcachetime.pop(f"api/1/energy_sites/{self.site_id}/site_info", None)
        return payload

    def set_grid_charging(self, mode: str):
        """ Set allow grid charging mode (True or False)

        Mode will show up in get_site_info() under components:
         * False
            "disallow_charge_from_grid_with_solar_installed": true,
         * True
            No entry
        """
        if mode in ["on", "yes"] or mode is True:
            mode = False
        elif mode in ["off", "no"] or mode is False:
            mode = True
        else:
            log.debug(f"Invalid mode: {mode}")
            return False
        data = {"disallow_charge_from_grid_with_solar_installed": mode}
        # 'https://fleet-api.prd.na.vn.cloud.tesla.com/api/1/energy_sites/{energy_site_id}/grid_import_export'
        payload = self.poll(f"api/1/energy_sites/{self.site_id}/grid_import_export", "POST", data)
        # Invalidate cache
        self.pwcachetime.pop(f"api/1/energy_sites/{self.site_id}/site_info", None)
        return payload

    def set_grid_export(self, mode: str):
        """ Set grid export mode (battery_ok, pv_only, or never) 
        
        Mode will show up in get_site_info() under components:
         * never
            "non_export_configured": true,
            "customer_preferred_export_rule": "never",
         * pv_only
            "customer_preferred_export_rule": "pv_only"
         * battery_ok
            "customer_preferred_export_rule": "battery_ok"
            or not set
        """
        if mode not in ["battery_ok", "pv_only", "never"]:
            log.debug(f"Invalid mode: {mode} - must be battery_ok, pv_only, or never")
            return False
        data = {"customer_preferred_export_rule": mode}
        # 'https://fleet-api.prd.na.vn.cloud.tesla.com/api/1/energy_sites/{energy_site_id}/grid_import_export'
        payload = self.poll(f"api/1/energy_sites/{self.site_id}/grid_import_export", "POST", data)
        # Invalidate cache
        self.pwcachetime.pop(f"api/1/energy_sites/{self.site_id}/site_info", None)
        return payload

    def get_operating_mode(self, force=False):
        return self.keyval(self.get_site_info(force=force), "default_real_mode")

    def get_battery_reserve(self, force=False):
        return self.keyval(self.get_site_info(force=force), "backup_reserve_percent")

    def getsites(self, force=False):
        payload = self.poll("api/1/products", force=force)
        return self.keyval(payload, "response")

    # Macros for common data
    def solar_power(self):
        return self.keyval(self.get_live_status(), "solar_power")
    def grid_power(self):
        return self.keyval(self.get_live_status(), "grid_power")
    def battery_power(self):
        return self.keyval(self.get_live_status(), "battery_power")
    def load_power(self):
        return self.keyval(self.get_live_status(), "load_power")
    def home_power(self):
        return self.keyval(self.get_live_status(), "load_power")
    def site_name(self):
        return self.keyval(self.get_site_info(), "site_name")
    def battery_level(self, force=False):
        return self.keyval(self.get_live_status(force=force), "percentage_charged")
    def battery_reserve(self):
        return self.get_battery_reserve()
    def operating_mode(self):
        return self.get_operating_mode()
    def energy_left(self, force=False):
        return self.keyval(self.get_site_status(force=force), "energy_left") # FIXME: This is not in the API
    def total_pack_energy(self, force=False):
        return self.keyval(self.get_site_status(force=force), "total_pack_energy")  # FIXME: This is not in the API
    def grid_status(self):
        return self.keyval(self.get_live_status(), "grid_status")
    def island_status(self):
        return self.keyval(self.get_live_status(), "island_status")
    def firmware_version(self):
        return self.keyval(self.get_site_info(), "firmware_version")

    # Setup Environment
    def setup(self):
        # Print Header
        print("\nTesla FleetAPI Setup")
        print("--------------------")
        print()
        print("Step 1 - Register your application at https://developer.tesla.com/")
        print("Step 2 - Run create_pem_key.py to create a PEM key file for your website.")
        print("         Put the public key in {site}/.well-known/appspecific/com.tesla.3p.public-key.pem")
        print("Step 3 - Run this script to generate a partner token, register your partner account,")
        print("         generate a user token, and get the site_id and live data for your Tesla Powerwall.")
        print()

        current_audience = 0
        # Display current configuration if we have it
        config = self.load_config()
        if config:
            print(f"Current Configuration - Loaded: {self.configfile}:")
            for item in config:
                val = config[item]
                if isinstance(val, dict):
                    continue
                if isinstance(val, str) and len(val) > 50:
                    val = val[:50] + "..." + val[-5:]
                print(f"  {item}: {val}")
            # Ask user if they wish to overwrite the configuration
            overwrite = input("\nDo you want to overwrite this configuration? [y/N]: ")
            if not overwrite.lower().startswith("y"):
                print("Exiting...")
                return False
        else:
            print(f"No configuration found - Creating: {self.configfile}")
        # Get the client_id and client_secret from the userl
        print("\nStep 3 - Enter your Tesla FleetAPI credentials...")
        client_id = input(f"  Enter Client ID [{self.CLIENT_ID}]: ")
        if client_id:
            self.CLIENT_ID = client_id
        client_secret = input(f"  Enter Client Secret [{self.CLIENT_SECRET}]: ")
        if client_secret:
            self.CLIENT_SECRET = client_secret
        domain = input(f"  Enter Domain [{self.DOMAIN}]: ")
        if domain:
            self.DOMAIN = domain
        redirect_uri = f"https://{self.DOMAIN}/access"
        if self.REDIRECT_URI:
            redirect_uri = self.REDIRECT_URI
        r = input(f"  Enter Redirect URI [{redirect_uri}]: ")
        if r:
            self.REDIRECT_URI = r
        else:
            self.REDIRECT_URI = redirect_uri
        # Select AUDIENCE from region list
        if not self.AUDIENCE:
            self.AUDIENCE = list(fleet_api_urls.values())[0]
            current_audience = 1
        print("  Select your region:")
        for i, region in enumerate(fleet_api_urls):
            if self.AUDIENCE == fleet_api_urls[region]:
                print(f"   * {i+1}. {region} [{fleet_api_urls[region]}] (current)")
                current_audience = i+1
            else:
                print(f"     {i+1}. {region} [{fleet_api_urls[region]}]")
        region = input(f"  Enter Region [{current_audience}]: ")
        if region:
            self.AUDIENCE = list(fleet_api_urls.values())[int(region)-1]
        print()
        # Save the configuration
        self.save_config()
        print("  Configuration saved")
        print()

        # Generate Partner Token
        print("Step 3A - Generating a partner authentication token...")
        # Verify that the PEM key file exists
        print("  Verifying PEM Key file...")
        verify_url = f"https://{self.DOMAIN}/.well-known/appspecific/com.tesla.3p.public-key.pem"
        response = _http2_request('GET', verify_url, timeout=SETUP_TIMEOUT)
        if response.status_code != 200:
            print(f"ERROR: Could not verify PEM key file at {verify_url}")
            print("       Make sure you have created the PEM key file and uploaded it to your website.")
            print()
            print("Run create_pem_key.py to create a PEM key file for your website.")
            return False
        print(f"   * Success: PEM Key file verified at {verify_url}.")
        print()
        # Check to see if already cached
        if self.partner_token:
            print("  Using cached token.")
            log.debug(f"Cached partner token: [redacted] (len={len(self.partner_token)})")
        else:
            # If not cached, generate a new token
            data = {
                'grant_type': 'client_credentials',
                'client_id': self.CLIENT_ID,
                'client_secret': self.CLIENT_SECRET,
                'scope': SCOPE,
                'audience': self.AUDIENCE
            }
            headers = {
                'Content-Type': 'application/x-www-form-urlencoded'
            }
            # Redact the client secret from the debug log
            log.debug(f"POST: https://auth.tesla.com/oauth2/v3/token {json.dumps({**data, 'client_secret': '[redacted]'})}")
            response = _http2_request('POST', 'https://auth.tesla.com/oauth2/v3/token',
                            data=data, headers=headers, timeout=SETUP_TIMEOUT)
            if response is None:
                print("ERROR: No response from Tesla auth endpoint - try again.")
                return False
            log.debug(f"Response Code: {response.status_code}")
            partner_token = response.json().get("access_token")
            self.partner_token = partner_token
            print("   Partner token obtained")
            log.debug(f"Partner Token: [redacted] (len={len(partner_token) if partner_token else 0})")
            # Save the configuration
            self.save_config()
            print("  Configuration saved")
        print()

        # Register Partner Account
        print("Step 3B - Registering your partner account...")
        if self.partner_account:
            print("  Already registered. Skipping...")
        else:
            # If not registered, register
            url = f"{self.AUDIENCE}/api/1/partner_accounts"
            headers = {
                'Content-Type': 'application/json',
                'Authorization': 'Bearer ' + self.partner_token
            }
            data = {
                'domain': self.DOMAIN,
            }
            log.debug(f"POST: {url} {json.dumps(data)}")
            response = _http2_request('POST', url, headers=headers,
                                     data=json.dumps(data), timeout=SETUP_TIMEOUT)
            if response is None:
                print("ERROR: No response registering partner account - try again.")
                return False
            log.debug(f"  Response Code: {response.status_code}")
            self.partner_account = response.json()
            log.debug(f"Partner Account: {json.dumps(self.partner_account, indent=4)}\n")
            # Save the configuration
            self.save_config()
            print("  Configuration saved")
        print()

        # Generate User Token
        print("Step 3C - Generating a one-time authentication token...")
        if self.access_token and self.refresh_token:
            print("  Replacing cached tokens...")
        scope = urllib.parse.quote(SCOPE)
        state = self.random_string(64)
        url = f"https://auth.tesla.com/oauth2/v3/authorize?&client_id={self.CLIENT_ID}&locale=en-US&prompt=login&redirect_uri={self.REDIRECT_URI}&response_type=code&scope={scope}&state={state}"
        # Prompt user to login to Tesla account and authorize access
        print("  Login to your Tesla account to authorize access.")
        print(f"  Go to this URL: {url}")
        # If on Mac, automatically open the URL in the default browser
        if sys.platform == 'darwin':
            import subprocess
            subprocess.call(['open', url])
        print("\nAfter authorizing access, copy the code from the URL and paste it below.")
        code = input("  Enter the code: ")
        # Check to see if user pasted URL or just the code
        if code.startswith("http"):
            code = code.split("code=")[1].split("&")[0]
        print()
        log.debug(f"Code: [redacted] (len={len(code)})")

        # Step 3D - Exchange the authorization code for a token
        #   The access_token will be used as the Bearer token
        #   in the Authorization header when making API requests.
        print("Step 3D - Exchange the authorization code for a token")
        data = {
            'grant_type': 'authorization_code',
            'client_id': self.CLIENT_ID,
            'client_secret': self.CLIENT_SECRET,
            'code': code,
            'audience': self.AUDIENCE,
            'redirect_uri': self.REDIRECT_URI,
            'scope': SCOPE
        }
        headers = {
            'Content-Type': 'application/x-www-form-urlencoded'
        }
        # Redact the client secret and one-time auth code from the debug log
        log.debug(f"POST: https://auth.tesla.com/oauth2/v3/token "
                  f"{json.dumps({**data, 'client_secret': '[redacted]', 'code': '[redacted]'})}")
        response = _http2_request('POST', 'https://auth.tesla.com/oauth2/v3/token',
                        data=data, headers=headers, timeout=SETUP_TIMEOUT)
        if response is None:
            print("ERROR: No response exchanging authorization code - try again.")
            return False
        log.debug(f"Response Code: {response.status_code}")
        # Extract access_token and refresh_token from this response
        access_token = response.json().get('access_token')
        refresh_token = response.json().get('refresh_token')
        self.access_token = access_token
        self.refresh_token = refresh_token
        # Save the configuration
        self.save_config()
        print("  Configuration saved")
        print("  Tokens generated and saved to " + self.configfile)
        print()

        # Select Site ID
        print("Step 4 - Select site_id for your Tesla Powerwall...")
        if self.site_id:
            print(f"  Previous site_id: {self.site_id}")
        # Get list of sites and filter out those without energy_site_id
        raw_sites = self.getsites()
        if not raw_sites:
            print("  ERROR: Unable to retrieve sites from Tesla Fleet API.")
            print("         This usually means:")
            print("           1. Your partner account is not registered in the current region")
            print("           2. Your access token does not have the required permissions")
            print("           3. Your Tesla account has no energy sites")
            print()
            print("         Try deleting your Fleet API config file and re-running setup:")
            print(f'           rm "{self.configfile}"')
            print("           python3 -m pypowerwall setup -fleetapi")
            return False
        sites = [s for s in raw_sites if s.get('energy_site_id') is not None]
        if not sites:
            print("  ERROR: No energy sites with a Powerwall found in your Tesla account.")
            print("         Your Tesla account may have vehicles but no Powerwall energy sites.")
            print()
            print("         Try deleting your Fleet API config file and re-running setup:")
            print(f'           rm "{self.configfile}"')
            print("           python3 -m pypowerwall setup -fleetapi")
            return False
        sel = 0
        # If not set, pick first site
        if not self.site_id and sites:
            self.site_id = sites[0]['energy_site_id']
            sel = 1
        log.debug(sites)
        print("  Sites:")
        for i, site in enumerate(sites):
            site_id = site.get('energy_site_id', None)
            site_name = site.get('site_name', None)
            if self.site_id == site_id:
                print(f"   * {i+1}. {site_id} - {site_name} (current)")
                sel = i+1
            else:
                print(f"     {i+1}. {site_id} - {site_name}")
        # If only one site, use it
        if len(sites) == 1:
            print(f"  Using site: {sites[0]['energy_site_id']}")
            self.site_id = sites[0]['energy_site_id']
            sel = 1
        elif sites:
            site = input(f"  Enter Site ID [{sel}]: ")
            if site:
                self.site_id = sites[int(site)-1]['energy_site_id']
        print()
        log.debug(f"Site ID: {self.site_id}")
        # Save the configuration
        self.save_config()
        print("  Configuration saved")
        print()

        # Get Site Info
        print("Step 5 - Verifying Access...")
        site_info = self.get_site_info()
        # List all the site info
        print()
        print("  Site Info:")
        for key in site_info:
            print(f"   * {key}: {site_info[key]}")
        print()
        print("  Live Status:")
        live_status = self.get_live_status()
        for key in live_status:
            print(f"   * {key}: {live_status[key]}")
        print()
        print("Setup complete.")
        print("You can now use this script to manage your Tesla Powerwall.")
        print()
        return True

# End of FleetAPI Class
