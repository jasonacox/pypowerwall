import base64
import json
import logging
import math
import os
import re
import threading
import time
from typing import Optional, Union, List

from pypowerwall.cloud.teslapy import Tesla, Battery, SolarPanel

from pypowerwall.cloud.decorators import not_implemented_mock_data
from pypowerwall.cloud.exceptions import * # pylint: disable=unused-wildcard-import
from pypowerwall.cloud.mock_data import *  # pylint: disable=unused-wildcard-import
from pypowerwall.cloud.stubs import *
from pypowerwall.helpers import lookup
from pypowerwall.pypowerwall_base import PyPowerwallBase
from pypowerwall import __version__

log = logging.getLogger(__name__)

AUTHFILE = ".pypowerwall.auth"  # Stores auth session information
SITEFILE = ".pypowerwall.site"  # Stores site id
COUNTER_MAX = 64  # Max counter value for SITE_DATA API
SITE_CONFIG_TTL = 59  # Site config cache TTL in seconds
SITE_RECOVERY_COOLDOWN = 60  # Minimum seconds between stale-site recovery attempts


def set_debug(debug=False, quiet=False, color=True):
    logging.basicConfig(format='%(levelname)s: %(message)s')
    if not quiet:
        log.setLevel(logging.INFO)
        if color:
            logging.basicConfig(format='\x1b[31;1m%(levelname)s: %(message)s\x1b[0m')
        if debug:
            log.setLevel(logging.DEBUG)
    else:
        log.setLevel(logging.NOTSET)


# lookup() is re-exported here for backward compatibility - the shared
# None-safe implementation lives in pypowerwall.helpers

# pylint: disable=too-many-public-methods
# noinspection PyMethodMayBeStatic
class PyPowerwallCloud(PyPowerwallBase):
    def __init__(self, email: Optional[str], pwcacheexpire: int = 5, timeout: int = 5, siteid: Optional[int] = None,
                 authpath: str = ""):
        super().__init__(email)
        self.site = None
        self.tesla = None
        self.apilock = {}  # legacy flag dict (kept for compat - no longer load-bearing)
        self._api_locks = {}  # per-API-name threading.Lock for _site_api
        self._api_locks_guard = threading.Lock()  # guards creation of per-name locks
        self._site_recovery_lock = threading.Lock()
        self._site_recovery_last_attempt = float("-inf")
        self.pwcachetime = {}  # holds the cached data timestamps for api
        self.pwcacheexpire = pwcacheexpire  # seconds to expire cache
        self.siteindex = 0  # site index to use
        self.siteid = siteid  # site id to use
        self.counter = 0  # counter for SITE_DATA API
        self.authpath = os.path.expanduser(authpath)  # path to cloud auth and site files
        self.timeout = timeout
        self.authfile = os.path.join(self.authpath, AUTHFILE)
        self.sitefile = os.path.join(self.authpath, SITEFILE)
        self.poll_api_map = self.init_poll_api_map()
        self.post_api_map = self.init_post_api_map()

        if self.siteid is None:
            # Check for site file
            if os.path.exists(self.sitefile):
                with open(self.sitefile) as file:
                    try:
                        self.siteid = int(file.read())
                    except Exception as exc:
                        # Leave siteid as None so connect() can auto-select the first site;
                        # a bogus default like 0 would hard-fail the connection
                        log.debug(f"Unable to determine siteid from sitefile, will auto-select site: {exc}")
                        self.siteid = None
            else:
                self.siteindex = 0
        log.debug(f" -- cloud: Using site {self.siteid} for {self.email}")

    def init_post_api_map(self) -> dict:
        return {
            "/api/operation": self.post_api_operation,
            "/api/tesla/time_of_use_settings": self.set_time_of_use_settings,
        }

    def init_poll_api_map(self) -> dict:
        # API map for local to cloud call conversion
        return {
            # Somewhat Real Actions
            "/api/devices/vitals": self.get_api_devices_vitals,
            "/api/meters/aggregates": self.get_api_meters_aggregates,
            "/api/operation": self.get_api_operation,
            "/api/site_info": self.get_api_site_info,
            "/api/site_info/site_name": self.get_api_site_info_site_name,
            "/api/tesla/tariff_rate": self.get_api_tariff_rate,
            "/api/status": self.get_api_status,
            "/api/system_status": self.get_api_system_status,
            "/api/system_status/grid_status": self.get_api_system_status_grid_status,
            "/api/system_status/soe": self.get_api_system_status_soe,
            "/vitals": self.get_vitals,
            # Possible Actions
            "/api/login/Basic": self.api_login_basic,
            "/api/logout": self.api_logout,
            # Mock Actions
            "/api/auth/toggle/supported": self.get_api_auth_toggle_supported,
            "/api/customer": self.get_api_customer,
            "/api/customer/registration": self.get_api_customer_registration,
            "/api/installer": self.get_api_installer,
            "/api/meters": self.get_api_meters,
            "/api/meters/readings": self.get_api_unimplemented_timeout,
            "/api/meters/site": self.get_api_meters_site,
            "/api/meters/solar": self.get_unimplemented_api,
            "/api/networks": self.get_api_unimplemented_timeout,
            "/api/powerwalls": self.get_api_powerwalls,
            "/api/site_info/grid_codes": self.get_api_unimplemented_timeout,
            "/api/sitemaster": self.get_api_sitemaster,
            "/api/solar_powerwall": self.get_api_solar_powerwall,
            "/api/solars": self.get_api_solars,
            "/api/solars/brands": self.get_api_solars_brands,
            "/api/synchrometer/ct_voltage_references": self.get_api_synchrometer_ct_voltage_references,
            "/api/system/update/status": self.get_api_system_update_status,
            "/api/system_status/grid_faults": self.get_api_system_status_grid_faults,
            "/api/troubleshooting/problems": self.get_api_troubleshooting_problems,
        }

    def authenticate(self):
        log.debug('Tesla cloud mode enabled')
        # Check to see if we can connect to the cloud
        if not self.connect():
            err = "Unable to connect to Tesla Cloud - run pypowerwall setup"
            log.debug(err)
            raise ConnectionError(err)
        self.auth = {'AuthCookie': 'local', 'UserRecord': 'local'}

    @staticmethod
    def _http_status_from_error(err):
        """Extract an HTTP status code from an API exception when available."""
        response = getattr(err, "response", None)
        if response is not None:
            status = getattr(response, "status_code", None)
            if status is not None:
                return status

        message = str(err)
        match = re.match(r"^(\d{3}) (?:Client|Server) Error", message)
        if match:
            status = int(match.group(1))
            if status in (400, 401, 403, 404, 409, 422, 429, 500, 502, 503, 504):
                return status
        return None

    def connect(self):
        """
        Connect to Tesla Cloud via teslapy
        """
        # Check for auth file
        if not os.path.exists(self.authfile):
            msg = f"Missing auth file {self.authfile} - run setup"
            log.debug(msg)
            raise PyPowerwallCloudNoTeslaAuthFile(msg)

        # Create Tesla instance
        self.tesla = Tesla(self.email, cache_file=self.authfile, timeout=self.timeout)

        # If the auth file has no access_token (user skipped AT in setup -headless,
        # or auth file predates the AT requirement), attempt a refresh here.
        # NOTE: owner-api.teslamotors.com requires a code-exchange AT to bootstrap
        # the session on first connect ("cold start"). A refresh with no prior
        # code-exchange AT in the session returns 403. Once bootstrapped, normal
        # RT-based refresh works fine — see the 401-retry logic below.
        if (self.tesla.token.get('refresh_token') and
                not self.tesla.token.get('access_token')):
            log.debug("connect: access_token empty, refreshing via teslapy…")
            try:
                rt = self.tesla.token['refresh_token']
                self.tesla.refresh_token(
                    self.tesla.auto_refresh_url,
                    refresh_token=rt,
                    **self.tesla.auto_refresh_kwargs
                )
                new_at = self.tesla.token.get('access_token', '')
                log.debug("connect: token refresh succeeded, access_token length=%d", len(new_at))
                # Warn: owner-api.teslamotors.com rejects refreshed ATs with 403.
                # Only code-exchange ATs (from setup/authtoken with WebView) work.
                # Check if this looks like a refreshed AT (lacks x-enc or owner-api aud).
                if new_at:
                    try:
                        payload = new_at.split('.')[1]
                        at_claims = json.loads(base64.urlsafe_b64decode(
                            payload + '=' * (-len(payload) % 4)))
                        has_xenc = 'x-enc' in at_claims
                        at_aud = at_claims.get('aud', [])
                        has_owner_api_aud = any('owner-api' in str(a) for a in at_aud)
                        if not (has_owner_api_aud and has_xenc):
                            log.warning("Refreshed AT missing owner-api aud or x-enc — likely to get 403.")
                    except Exception:
                        pass
            except Exception as err:
                log.error("Token refresh failed: %s", repr(err))
                # Log safe error fields from response — never raw body (may contain tokens)
                resp_obj = getattr(err, 'response', None)
                if resp_obj is not None:
                    try:
                        body = resp_obj.text if hasattr(resp_obj, 'text') else str(getattr(resp_obj, 'content', ''))
                        try:
                            err_data = json.loads(body)
                            log.error("Token refresh error: %s", err_data.get('error', 'unknown'))
                            if err_data.get('error_description'):
                                log.error("  description: %s", err_data['error_description'])
                        except (json.JSONDecodeError, ValueError):
                            log.error("Token refresh response: [non-JSON response, %d bytes]", len(body))
                    except Exception:
                        pass
                log.error("Tip: run 'python -m pypowerwall cloudcheck' for environment diagnostics")
                log.error("     See pypowerwall/cloud/AUTH.md Section 7 for root cause analysis")
                return False

        # Check to see if we have a cached token
        if not self.tesla.authorized:
            # Login to Tesla account and cache token
            state = self.tesla.new_state()
            code_verifier = self.tesla.new_code_verifier()
            try:
                self.tesla.fetch_token(
                    authorization_response=self.tesla.authorization_url(state=state, code_verifier=code_verifier)
                )
            except Exception as err:
                log.error("Login failure - %s" % repr(err))
                return False
        # Get site info — call battery_list/solar_list directly so we can
        # detect and handle 401 (expired AT) and 403 (rejected AT) explicitly.
        def _fetch_sites():
            return self.tesla.battery_list() + self.tesla.solar_list()

        def _log_403_reauth():
            log.error("Access token rejected (403 Forbidden).")
            log.error("owner-api.teslamotors.com only accepts code-exchange ATs "
                      "from a WebView PKCE login.")
            log.error("Run 'python -m pypowerwall authtoken' on your local Mac,")
            log.error("then 'python -m pypowerwall setup -headless' to save the new AT.")

        try:
            sites = _fetch_sites()
        except Exception as err:
            _status = self._http_status_from_error(err)
            if _status == 401:
                # AT expired — attempt refresh then retry once
                log.warning("connect: got 401 (token expired) — attempting token refresh…")
                _rt = self.tesla.token.get('refresh_token', '')
                if not _rt:
                    log.error("No refresh token available — run 'python -m pypowerwall setup'.")
                    return False
                try:
                    self.tesla.refresh_token(
                        self.tesla.auto_refresh_url,
                        refresh_token=_rt,
                        **self.tesla.auto_refresh_kwargs
                    )
                    log.debug("connect: token refresh succeeded — retrying site list…")
                except Exception as ref_err:
                    log.error("Token refresh failed: %s", repr(ref_err))
                    return False
                try:
                    sites = _fetch_sites()
                except Exception as retry_err:
                    if self._http_status_from_error(retry_err) == 403:
                        _log_403_reauth()
                    else:
                        log.error("Failed to retrieve sitelist after refresh: %s", repr(retry_err))
                    return False
            elif _status == 403:
                _log_403_reauth()
                return False
            else:
                log.error("Failed to retrieve sitelist: %s", repr(err))
                return False

        if sites is None or len(sites) == 0:
            log.error("No sites found for %s" % self.email)
            return False
        # Find siteindex - Lookup energy_site_id in sites
        if self.siteid is None:
            self.siteid = sites[0]['energy_site_id']  # default to first site
            self.siteindex = 0
        else:
            found = False
            for idx, site in enumerate(sites):
                if site['energy_site_id'] == self.siteid:
                    self.siteindex = idx
                    found = True
                    break
            if not found:
                log.error("Site %r not found for %s" % (self.siteid, self.email))
                return False
        # Set site
        self.site = sites[self.siteindex]
        site_name = sites[self.siteindex].get('site_name') or 'Unknown'
        log.debug(f"Connected to Tesla Cloud - Site {self.siteid} "
                  f"({site_name}) for {self.email}")
        return True

    # Function to map Powerwall API to Tesla Cloud Data
    def poll(self, api: str, force: bool = False,
             recursive: bool = False, raw: bool = False) -> Optional[Union[dict, list, str, bytes]]:
        """
        Map Powerwall API to Tesla Cloud Data
        """
        if self.tesla is None:
            raise PyPowerwallCloudTeslaNotConnected
        # API Map - Determine what data we need based on Powerwall APIs
        log.debug(f" -- cloud: Request for {api}")

        func = self.poll_api_map.get(api)
        if func:
            kwargs = {
                'force': force,
                'recursive': recursive,
                'raw': raw
            }
            return func(**kwargs)
        else:
            # raise PyPowerwallCloudNotImplemented(api)
            # or pass a custom error response:
            return {"ERROR": f"Unknown API: {api}"}

    def post(self, api: str, payload: Optional[dict], din: Optional[str],
             recursive: bool = False, raw: bool = False) -> Optional[Union[dict, list, str, bytes]]:
        """
        Map Powerwall API to Tesla Cloud Data
        """
        if self.tesla is None:
            raise PyPowerwallCloudTeslaNotConnected
        # API Map - Determine what data we need based on Powerwall APIs
        log.debug(f" -- cloud: Request for {api}")

        func = self.post_api_map.get(api)
        if func:
            kwargs = {
                'payload': payload,
                'din': din
            }
            res = func(**kwargs)
            if res:
                # invalidate appropriate read cache on (more or less) successful call to writable API
                super()._invalidate_cache(api)
            return res
        else:
            # raise PyPowerwallCloudNotImplemented(api)
            # or pass a custom error response:
            return {"ERROR": f"Unknown API: {api}"}

    def getsites(self) -> Optional[List[Union[Battery, SolarPanel]]]:
        """
        Get list of Tesla Energy sites
        """
        if self.tesla is None:
            return None
        try:
            sitelist = self.tesla.battery_list() + self.tesla.solar_list()
        except Exception as err:
            log.error(f"Failed to retrieve sitelist - {repr(err)}")
            return None
        return sitelist

    def change_site(self, siteid):
        """
        Change the site to the one that matches the siteid
        """
        # Check that siteid is a valid number
        try:
            siteid = int(siteid)
        except Exception as err:
            log.error("Invalid siteid - %s" % repr(err))
            return False
        # Check for valid site index
        sites = self.getsites()
        if sites is None or len(sites) == 0:
            log.error("No sites found for %s" % self.email)
            return False
        # Set siteindex - Find siteid in sites
        for idx, site in enumerate(sites):
            if site.get('energy_site_id') != siteid:
                continue
            self.siteid = siteid
            self.siteindex = idx
            self.site = site
            site_name = site.get('site_name', 'Unknown')
            log.debug(f"Changed site to {self.siteid} ({site_name}) for {self.email}")
            return True
        log.error("Site %d not found for %s" % (siteid, self.email))
        return False

    def _persist_siteid(self, siteid: int) -> bool:
        """Persist a recovered Tesla site ID atomically for future restarts."""
        temp_sitefile = f"{self.sitefile}.tmp"
        try:
            site_dir = os.path.dirname(self.sitefile)
            if site_dir:
                os.makedirs(site_dir, exist_ok=True)
            with open(temp_sitefile, "w", encoding="utf-8") as site_file:
                site_file.write(str(siteid))
            os.replace(temp_sitefile, self.sitefile)
            return True
        except Exception as err:
            log.error("Unable to persist recovered Tesla site %s - %s", siteid, repr(err))
            try:
                if os.path.exists(temp_sitefile):
                    os.remove(temp_sitefile)
            except OSError:
                pass
            return False

    def _recover_stale_site(self) -> bool:
        """Refresh the site list and switch away from a site ID Tesla no longer exposes."""
        if self.tesla is None:
            return False

        if not self._site_recovery_lock.acquire(blocking=False):
            log.debug("Tesla stale-site recovery already in progress")
            return False

        try:
            now = time.monotonic()
            if now - self._site_recovery_last_attempt < SITE_RECOVERY_COOLDOWN:
                log.debug("Tesla stale-site recovery suppressed by cooldown")
                return False
            self._site_recovery_last_attempt = now

            try:
                sites = self.tesla.battery_list() + self.tesla.solar_list()
            except Exception as err:
                log.error("Unable to refresh Tesla site list after 404 - %s", repr(err))
                return False

            if not sites:
                log.error("Unable to recover stale Tesla site - no sites found for %s", self.email)
                return False

            # A 404 may be endpoint-specific. Only change sites when the current
            # energy_site_id has actually disappeared from the fresh site list.
            current_siteid = self.siteid
            for site in sites:
                if site.get("energy_site_id") == current_siteid:
                    log.debug("Tesla site %s is still present; not treating 404 as stale site", current_siteid)
                    return False

            current_gateway_id = self.site.get("gateway_id") if self.site else None
            current_site_name = self.site.get("site_name") if self.site else None

            replacement_index = None
            if current_gateway_id:
                for idx, site in enumerate(sites):
                    if site.get("gateway_id") == current_gateway_id:
                        replacement_index = idx
                        break

            if replacement_index is None and current_site_name:
                name_matches = [
                    idx for idx, site in enumerate(sites)
                    if site.get("site_name") == current_site_name
                ]
                if len(name_matches) == 1:
                    replacement_index = name_matches[0]

            # Fall back to the only site on a single-site account (historical
            # behavior). With several sites and no identity match, don't guess: a
            # wrong switch would send later calls - including TOU writes - to a
            # different installation.
            if replacement_index is None:
                if len(sites) != 1:
                    log.error(
                        "Tesla site %s is no longer available and none of the %d sites matches "
                        "its gateway or name - set the site ID explicitly (siteid=...)",
                        current_siteid, len(sites))
                    return False
                replacement_index = 0

            replacement = sites[replacement_index]
            replacement_id = replacement.get("energy_site_id")
            if replacement_id is None:
                log.error("Unable to recover stale Tesla site - replacement has no energy_site_id")
                return False

            if not self._persist_siteid(replacement_id):
                return False

            log.warning(
                "Tesla site %s is no longer available; switching to site %s (%s)",
                current_siteid,
                replacement_id,
                replacement.get("site_name") or "Unknown",
            )

            self.siteid = replacement_id
            self.siteindex = replacement_index
            self.site = replacement

            # Cached site-scoped data belongs to the previous site. Invalidate like
            # _invalidate_cache (value -> None, timestamps kept) rather than
            # clearing: a concurrent _site_api fast path reads pwcachetime[name]
            # after seeing a cached value, and must not hit a missing key.
            for key in list(self.pwcache):
                self.pwcache[key] = None
            return True
        finally:
            self._site_recovery_lock.release()

    def _call_site_api(self, name: str, **kwargs):
        """Call a Tesla site API, recovering once if the selected site became stale."""
        failing_siteid = self.siteid
        try:
            return self.site.api(name, **kwargs)
        except Exception as err:
            if self._http_status_from_error(err) == 404:
                recovered = self._recover_stale_site()
                # Another thread may have completed recovery while this caller's
                # non-blocking recovery attempt was skipped.
                if recovered or self.siteid != failing_siteid:
                    log.warning("Retrying %s once after Tesla site recovery", name)
                    return self.site.api(name, **kwargs)
            raise

    def _site_api(self, name: str, ttl: int, force: bool, **kwargs):
        """
        Private function to get site data from Tesla Cloud using
        TeslaPy API.  This function uses a lock to prevent threads
        from sending multiple requests to Tesla Cloud at the same time.
        It also caches the data for ttl seconds.

        Arguments:
            name - TeslaPy API name
            ttl - Cache expiration time in seconds
            force - If True skip cache
            kwargs - Variable arguments to pass to API call

        Returns (response, cached)
            response - TeslaPy API response
            cached - True if cached data was returned
        """
        if self.tesla is None:
            log.debug(" -- cloud: No connection to Tesla Cloud")
            return None, False
        # Fast path: return fresh cached data without touching the lock
        if self.pwcache.get(name) is not None and not force:
            if self.pwcachetime[name] > time.perf_counter() - ttl:
                log.debug(f" -- cloud: Returning cached {name} data")
                return self.pwcache[name], True
        # Per-name real lock (the old boolean-flag "lock" was racy - two
        # threads could both pass the check and send duplicate Tesla calls)
        with self._api_locks_guard:
            lock = self._api_locks.setdefault(name, threading.Lock())
        if not lock.acquire(timeout=self.timeout):
            log.debug(f" -- cloud: Timeout waiting for {name} (unable to acquire lock)")
            # Another thread likely just refreshed the cache - serve it if present
            if self.pwcache.get(name) is not None:
                return self.pwcache[name], True
            return None, False
        try:
            # Double-checked cache read under the lock - another thread may
            # have fetched the data while we were waiting
            if self.pwcache.get(name) is not None and not force:
                if self.pwcachetime[name] > time.perf_counter() - ttl:
                    log.debug(f" -- cloud: Returning cached {name} data")
                    return self.pwcache[name], True
            response = None
            try:
                # Set legacy flag (kept for compat - not used for locking)
                self.apilock[name] = True
                response = self._call_site_api(name, **kwargs)
            except Exception as err:
                log.error(f"Failed to retrieve {name} - {repr(err)}")
            else:
                log.debug(f" -- cloud: Retrieved {name} data")
                self.pwcache[name] = response
                self.pwcachetime[name] = time.perf_counter()
            finally:
                self.apilock[name] = False
            return response, False
        finally:
            lock.release()

    def get_battery(self, force: bool = False):
        """
        Get site battery data from Tesla Cloud

            "response": {
                "resource_type": "battery",
                "site_name": "Tesla Energy Gateway",
                "gateway_id": "1232100-00-E--TGxxxxxxxxxxxx",
                "energy_left": 21276.894736842103,
                "total_pack_energy": 25939,
                "percentage_charged": 82.02665768472995,
                "battery_type": "ac_powerwall",
                "backup_capable": true,
                "battery_power": -220,
                "go_off_grid_test_banner_enabled": null,
                "storm_mode_enabled": false,
                "powerwall_onboarding_settings_set": true,
                "powerwall_tesla_electric_interested_in": null,
                "vpp_tour_enabled": null,
                "sync_grid_alert_enabled": true,
                "breaker_alert_enabled": true
            }
        """
        # GET api/1/energy_sites/{site_id}/site_status
        (response, _) = self._site_api("SITE_SUMMARY", self.pwcacheexpire, language="en", force=force)
        return response

    def get_site_power(self, force: bool = False):
        """
        Get site power data from Tesla Cloud

            "response": {
                "solar_power": 1290,
                "energy_left": 21276.894736842103,
                "total_pack_energy": 25939,
                "percentage_charged": 82.02665768472995,
                "backup_capable": true,
                "battery_power": -220,
                "load_power": 1070,
                "grid_status": "Active", # Solar Only will use "Unknown"
                "grid_services_active": false,
                "grid_power": 0,
                "grid_services_power": 0,
                "generator_power": 0,
                "island_status": "on_grid",
                "storm_mode_active": false,
                "timestamp": "2023-12-17T14:23:31-08:00",
                "wall_connectors": []
            }
        """
        # GET api/1/energy_sites/{site_id}/live_status?counter={counter}&language=en
        (response, cached) = self._site_api("SITE_DATA", self.pwcacheexpire, counter=self.counter + 1,
                                            language="en", force=force)
        if not cached:
            self.counter = (self.counter + 1) % COUNTER_MAX
        return response

    def get_site_config(self, force: bool = False):
        """
        Get site configuration data from Tesla Cloud

        Args:
            force:     if True, skip cache
        "response": {
            "id": "1232100-00-E--TGxxxxxxxxxxxx",
            "site_name": "Tesla Energy Gateway",
            "backup_reserve_percent": 80,
            "default_real_mode": "self_consumption",
            "installation_date": "xxxx-xx-xx",
            "user_settings": {
                "go_off_grid_test_banner_enabled": false,
                "storm_mode_enabled": false,
                "powerwall_onboarding_settings_set": true,
                "powerwall_tesla_electric_interested_in": false,
                "vpp_tour_enabled": true,
                "sync_grid_alert_enabled": true,
                "breaker_alert_enabled": false
            },
            "components": {
                "solar": true,
                "solar_type": "pv_panel",
                "battery": true,
                "grid": true,
                "backup": true,
                "gateway": "teg",
                "load_meter": true,
                "tou_capable": true,
                "storm_mode_capable": true,
                "flex_energy_request_capable": false,
                "car_charging_data_supported": false,
                "off_grid_vehicle_charging_reserve_supported": true,
                "vehicle_charging_performance_view_enabled": false,
                "vehicle_charging_solar_offset_view_enabled": false,
                "battery_solar_offset_view_enabled": true,
                "solar_value_enabled": true,
                "energy_value_header": "Energy Value",
                "energy_value_subheader": "Estimated Value",
                "energy_service_self_scheduling_enabled": true,
                "show_grid_import_battery_source_cards": true,
                "set_islanding_mode_enabled": true,
                "wifi_commissioning_enabled": true,
                "backup_time_remaining_enabled": true,
                "rate_plan_manager_supported": true,
                "battery_type": "solar_powerwall",
                "configurable": true,
                "grid_services_enabled": false,
                "inverters": [
                    {
                        "device_id": "xxxxxxxxxxxxxxxxxx",
                        "din": "xxxxxxxxx",
                        "is_active": true,
                        "site_id": "xxxxxxxxxxxxxxxxxx",
                    }
                ],
                "edit_setting_permission_to_export": true,
                "edit_setting_grid_charging": true,
                "edit_setting_energy_exports": true
            },
            "version": "23.28.2 27626f98",
            "battery_count": 2,
            "tariff_content": { # removed for brevity
            },
            "tariff_id": "SCE-TOU-PRIME",
            "nameplate_power": 10800,
            "nameplate_energy": 27000,
            "installation_time_zone": "America/Los_Angeles",
            "off_grid_vehicle_charging_reserve_percent": 65,
            "max_site_meter_power_ac": 1000000000,
            "min_site_meter_power_ac": -1000000000,
            "geolocation": {
                "latitude": XX.XXXXXXX,
                "longitude": XX.XXXXXXX,
                "source": "Site Address Preference"
            },
            "address": {
                "address_line1": "xxxxxx",
                "city": "xxxxxx",
                "state": "xx",
                "zip": "xxxxx",
                "country": "xx"
            },
            "vpp_backup_reserve_percent": 80
        }
    }
        """
        # GET api/1/energy_sites/{site_id}/site_info
        (response, _) = self._site_api("SITE_CONFIG", SITE_CONFIG_TTL, language="en", force=force)
        return response

    def get_calendar_history(self, kind=None, duration=None, time_zone=None,
                             start=None, end=None, timeout=None) -> Optional[dict]:
        """
        Get site history from Tesla Cloud (``calendar_history``)

        Same arguments and return value as FleetAPI's ``get_calendar_history()``.
        Always a live request: each kind, duration and range is a different
        query, so the result is not cached.

        Arguments:
            kind - energy, power, soe, backup, self_consumption,
                   time_of_use_energy or savings
            duration - day, week, month, year or lifetime
            time_zone - e.g. America/Los_Angeles
            start, end - RFC3339 strings (2024-05-01T00:00:00-07:00) or datetimes
            timeout - seconds for this request (default: the connection's
                   timeout), e.g. for a large ``lifetime`` history

        Returns:
            Tesla's ``response`` object, or None if not connected or the
            request failed.
        """
        if self.tesla is None:
            log.debug(" -- cloud: No connection to Tesla Cloud")
            return None
        params = {"kind": kind, "period": duration, "time_zone": time_zone,
                  "start_date": start, "end_date": end}
        params = {key: (value.isoformat() if hasattr(value, "isoformat") else value)
                  for key, value in params.items() if value is not None}
        name = "CALENDAR_HISTORY_DATA"
        wait = self.timeout if timeout is None else timeout
        if timeout is not None:
            params["request_timeout"] = timeout
        # Same per-name lock as _site_api, so only one request is in flight
        with self._api_locks_guard:
            lock = self._api_locks.setdefault(name, threading.Lock())
        if not lock.acquire(timeout=wait):
            log.debug(f" -- cloud: Timeout waiting for {name} (unable to acquire lock)")
            return None
        try:
            response = self._call_site_api(name, **params)
        except Exception as err:
            log.error(f"Failed to retrieve {name} - {repr(err)}")
            return None
        finally:
            lock.release()
        if isinstance(response, dict):
            return response.get("response")
        return None

    def get_time_remaining(self, force: bool = False) -> Optional[float]:
        """
        Get backup time remaining from Tesla Cloud

        {'response': {'time_remaining_hours': 7.909122698326978}}
        """
        # GET api/1/energy_sites/{site_id}/backup_time_remaining
        (response, _) = self._site_api("ENERGY_SITE_BACKUP_TIME_REMAINING", self.pwcacheexpire, language="en",
                                       force=force)

        # {'response': {'time_remaining_hours': 7.909122698326978}}
        if response is None or not isinstance(response, dict):
            return None
        # response['response'] can be None - guard the membership test
        if 'time_remaining_hours' in (response.get('response') or {}):
            return response['response']['time_remaining_hours']

        return 0.0

    def get_api_system_status_soe(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        battery = self.get_battery(force=force)
        if battery is None:
            data = None
        else:
            percentage_charged = lookup(battery, ("response", "percentage_charged"))
            if isinstance(percentage_charged, bool) or \
                    not isinstance(percentage_charged, (int, float)) or \
                    (isinstance(percentage_charged, float)
                     and not math.isfinite(percentage_charged)):
                # No level reported (solar-only site, partial payload): say so
                # instead of inventing one. The old "or 0" turned a missing
                # level into a raw 5%, indistinguishable from an empty battery.
                return None
            # percentage_charged is scaled to keep 5% buffer at bottom
            soe = (percentage_charged + (5 / 0.95)) * 0.95
            data = {
                "percentage": soe
            }
        return data

    def get_api_status(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        config = self.get_site_config(force=force)
        if config is None:
            data = None
        else:
            # The Tesla site API has no gateway start time, uptime, git hash or sync type (#418)
            data = {
                "din": lookup(config, ("response", "id")),  # 1232100-00-E--TGxxxxxxxxxxxx
                "start_time": None,
                "up_time_seconds": None,
                "is_new": False,
                "version": lookup(config, ("response", "version")),  # 23.28.2 27626f98
                "git_hash": None,
                "commission_count": 0,
                "device_type": lookup(config, ("response", "components", "gateway")),  # teg
                "teg_type": "unknown",
                "sync_type": "unknown",
                "cellular_disabled": False,
                "can_reboot": True,
                "installation_date": lookup(config, ("response", "installation_date")),
            }
        return data

    def get_api_system_status_grid_status(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        power = self.get_site_power(force=force)
        if power is None:
            data = None
        else:
            if lookup(power, ("response", "grid_status")) in ["Active", "Unknown"]:
                grid_status = "SystemGridConnected"
            elif not lookup(power, ("response", "grid_status")):
                # If no grid_status, assume on_grid
                grid_status = "SystemGridConnected"
            else:  # off_grid or off_grid_unintentional
                grid_status = "SystemIslandedActive"
            data = {
                "grid_status": grid_status,  # SystemIslandedActive or SystemTransitionToGrid
                "grid_services_active": lookup(power, ("response", "grid_services_active"))
                # true when participating in VPP event
            }
        return data

    def get_api_tariff_rate(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        """Retrieve the current Tesla tariff from Owner API."""
        force = kwargs.get("force", False)

        response, _ = self._site_api(
            "SITE_TARIFF",
            ttl=self.pwcacheexpire,
            force=force,
        )

        if response is None:
            return None

        return self._unwrap_tesla_response(response)

    # pylint: disable=unused-argument
    def set_time_of_use_settings(
        self,
        payload: Optional[dict],
        din: Optional[str] = None,
        **kwargs,
    ) -> Optional[Union[dict, list, str, bytes]]:
        """Update Tesla Time-of-Use tariff settings via Owner API."""
        if self.site is None:
            log.error("Unable to update TIME_OF_USE_SETTINGS - no Tesla site selected")
            return None

        if not isinstance(payload, dict):
            log.error("Unable to update TIME_OF_USE_SETTINGS - payload must be a dict")
            return None

        try:
            response = self._call_site_api(
                "TIME_OF_USE_SETTINGS",
                **payload,
            )
            return self._unwrap_tesla_response(response)
        except Exception as err:
            log.error(f"Failed to update TIME_OF_USE_SETTINGS - {repr(err)}")
            return None

    def get_api_site_info_site_name(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        config = self.get_site_config(force=force)
        if config is None:
            data = None
        else:
            sitename = lookup(config, ("response", "site_name"))
            tz = lookup(config, ("response", "installation_time_zone"))
            data = {
                "site_name": sitename,
                "timezone": tz
            }
        return data

    def get_api_site_info(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        config = self.get_site_config(force=force)
        if config is None:
            data = None
        else:
            nameplate_power = int(lookup(config, ("response", "nameplate_power")) or 0) / 1000
            nameplate_energy = int(lookup(config, ("response", "nameplate_energy")) or 0) / 1000
            max_site_meter_power_ac = lookup(config, ("response", "max_site_meter_power_ac"))
            min_site_meter_power_ac = lookup(config, ("response", "min_site_meter_power_ac"))
            utility = lookup(config, ("response", "tariff_content", "utility"))
            sitename = lookup(config, ("response", "site_name"))
            tz = lookup(config, ("response", "installation_time_zone"))
            data = {
                "max_system_energy_kWh": nameplate_energy,
                "max_system_power_kW": nameplate_power,
                "site_name": sitename,
                "timezone": tz,
                "max_site_meter_power_kW": max_site_meter_power_ac,
                "min_site_meter_power_kW": min_site_meter_power_ac,
                "nominal_system_energy_kWh": nameplate_energy,
                "nominal_system_power_kW": nameplate_power,
                "panel_max_current": None,
                "grid_code": {
                    "grid_code": None,
                    "grid_voltage_setting": None,
                    "grid_freq_setting": None,
                    "grid_phase_setting": None,
                    "country": None,
                    "state": None,
                    "utility": utility
                }
            }
        return data

    # pylint: disable=unused-argument
    # noinspection PyUnusedLocal
    def get_api_devices_vitals(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        # Protobuf payload - not implemented - use /vitals instead
        data = None
        log.warning("Protobuf payload - not implemented for /api/devices/vitals - use /vitals instead")
        return data

    def get_vitals(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        # Simulated Vitals
        force = kwargs.get('force', False)
        config = self.get_site_config(force=force)
        power = self.get_site_power(force=force)
        if config is None or power is None:
            data = None
        else:
            din = lookup(config, ("response", "id"))
            parts = din.split("--")
            if len(parts) == 2:
                part_number = parts[0]
                serial_number = parts[1]
            else:
                part_number = None
                serial_number = None
            version = lookup(config, ("response", "version"))
            # Get grid status
            #    also "grid_status": "Active"
            island_status = lookup(power, ("response", "island_status"))
            if island_status == "on_grid":
                alert = "SystemConnectedToGrid"
            elif island_status == "off_grid_intentional":
                alert = "ScheduledIslandContactorOpen"
            elif island_status == "off_grid":
                alert = "UnscheduledIslandContactorOpen"
            else:
                alert = ""
                if lookup(power, ("response", "grid_status")) in ["Active", "Unknown"]:
                    alert = "SystemConnectedToGrid"
            data = {
                f'STSTSM--{part_number}--{serial_number}': {
                    'partNumber': part_number,
                    'serialNumber': serial_number,
                    'manufacturer': 'Simulated',
                    'firmwareVersion': version,
                    'lastCommunicationTime': int(time.time()),
                    'teslaEnergyEcuAttributes': {
                        'ecuType': 207
                    },
                    'STSTSM-Location': 'Simulated',
                    # Only include the alert when one was determined - an empty
                    # string would otherwise surface as "" in alerts()
                    'alerts': [alert] if alert else []
                }
            }
        return data

    def get_api_meters_aggregates(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        config = self.get_site_config(force=force)
        power = self.get_site_power(force=force)
        if config is None or power is None:
            data = None
        else:
            timestamp = lookup(power, ("response", "timestamp"))
            solar_power = lookup(power, ("response", "solar_power"))
            battery_power = lookup(power, ("response", "battery_power"))
            load_power = lookup(power, ("response", "load_power"))
            grid_power = lookup(power, ("response", "grid_power"))
            battery_count = lookup(config, ("response", "battery_count"))
            inverters = lookup(config, ("response", "components", "inverters"))
            if inverters is not None:
                solar_inverters = len(inverters)
            elif lookup(config, ("response", "components", "solar")):
                solar_inverters = 1
            else:
                solar_inverters = 0
            data = API_METERS_AGGREGATES_STUB()
            data['site'].update({
                "last_communication_time": timestamp,
                "instant_power": grid_power,
            })
            data['battery'].update({
                "last_communication_time": timestamp,
                "instant_power": battery_power,
                "num_meters_aggregated": battery_count,
            })
            data['load'].update({
                "last_communication_time": timestamp,
                "instant_power": load_power,

            })
            data['solar'].update({
                "last_communication_time": timestamp,
                "instant_power": solar_power,
                "num_meters_aggregated": solar_inverters,
            })
        return data

    def get_api_operation(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        config = self.get_site_config(force)
        if config is None:
            data = None
        else:
            default_real_mode = lookup(config, ("response", "default_real_mode"))
            backup_reserve_percent = lookup(config, ("response", "backup_reserve_percent")) or 0
            # backup_reserve_percent is scaled to keep 5% buffer at bottom
            backup = (backup_reserve_percent + (5 / 0.95)) * 0.95
            data = {
                "real_mode": default_real_mode,
                "backup_reserve_percent": backup
            }
        return data

    def get_api_system_status(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        power = self.get_site_power(force=force)
        config = self.get_site_config(force=force)
        battery = self.get_battery(force=force)
        if power is None or config is None or battery is None:
            data = None
        else:
            # timestamp = lookup(power, ("response", "timestamp"))
            solar_power = lookup(power, ("response", "solar_power"))
            # battery_power = lookup(power, ("response", "battery_power"))
            # load_power = lookup(power, ("response", "load_power"))
            grid_services_power = lookup(power, ("response", "grid_services_power"))
            # grid_status = lookup(power, ("response", "grid_status"))
            # grid_services_active = lookup(power, ("response", "grid_services_active"))
            battery_count = lookup(config, ("response", "battery_count"))
            total_pack_energy = lookup(battery, ("response", "total_pack_energy"))
            energy_left = lookup(battery, ("response", "energy_left"))
            nameplate_power = lookup(config, ("response", "nameplate_power"))
            # nameplate_energy = lookup(config, ("response", "nameplate_energy"))
            if lookup(power, ("response", "island_status")) == "on_grid":
                grid_status = "SystemGridConnected"
            else:  # off_grid or off_grid_unintentional
                grid_status = "SystemIslandedActive"
                # "grid_status": "Active"
                if lookup(power, ("response", "grid_status")) in ["Active", "Unknown"]:
                    grid_status = "SystemGridConnected"
            data = API_SYSTEM_STATUS_STUB()  # TODO: see inside API_SYSTEM_STATUS_STUB definition
            data.update({
                "nominal_full_pack_energy": total_pack_energy,
                "nominal_energy_remaining": energy_left,
                "max_charge_power": nameplate_power,
                "max_discharge_power": nameplate_power,
                "max_apparent_power": nameplate_power,
                "grid_services_power": grid_services_power,
                "system_island_state": grid_status,
                "available_blocks": battery_count,
                "solar_real_power_limit": solar_power,
                "blocks_controlled": battery_count,
            })

        return data

    def set_grid_charging(self, mode: str) -> bool:
        """
        Enable/Disable grid charging mode (mode: "on" or "off")
        """
        if mode in ["on", "yes"] or mode is True:
            mode = False
        elif mode in ["off", "no"] or mode is False:
            mode = True
        else:
            log.debug(f"Invalid mode: {mode}")
            return False
        (response, _) = self._site_api("ENERGY_SITE_IMPORT_EXPORT_CONFIG", ttl=SITE_CONFIG_TTL, force=True,
                                   disallow_charge_from_grid_with_solar_installed = mode)
        # invalidate cache
        super()._invalidate_cache("SITE_CONFIG")
        self.pwcachetime["SITE_CONFIG"] = 0
        return response

    def set_grid_export(self, mode: str) -> bool:
        """
        Set grid export mode (battery_ok, pv_only, or never) 
        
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
        # POST api/1/energy_sites/{site_id}/grid_import_export
        (response, _) = self._site_api("ENERGY_SITE_IMPORT_EXPORT_CONFIG", ttl=SITE_CONFIG_TTL, force=True,
                                    customer_preferred_export_rule = mode)
        # invalidate cache
        super()._invalidate_cache("SITE_CONFIG")
        self.pwcachetime["SITE_CONFIG"] = 0
        return response

    def get_grid_charging(self, force=False):
        """ Get allow grid charging allowed mode (True or False) """
        components = self.get_site_config(force=force).get("response").get("components") or {}
        state = components.get("disallow_charge_from_grid_with_solar_installed")
        return not state

    def get_grid_export(self, force=False):
        """ Get grid export mode (battery_ok, pv_only, or never) """
        components = self.get_site_config(force=force).get("response").get("components") or {}
        # Check to see if non_export_configured - pre-PTO setting
        if components.get("non_export_configured"):
            return "never"
        mode = components.get("customer_preferred_export_rule") or "battery_ok"
        return mode

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def api_logout(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return {"status": "ok"}

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def api_login_basic(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return {"status": "ok"}

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_meters_site(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return json.loads(METERS_SITE)

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_unimplemented_api(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return None

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_unimplemented_timeout(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return "TIMEOUT!"

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_auth_toggle_supported(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return {"toggle_auth_supported": True}

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_sitemaster(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return {"status": "StatusUp", "running": True, "connected_to_tesla": True, "power_supply_mode": False,
                "can_reboot": "Yes"}

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_powerwalls(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return json.loads(POWERWALLS)

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_customer_registration(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return json.loads('{"privacy_notice":null,"limited_warranty":null,"grid_services":null,"marketing":null,'
                          '"registered":true,"timed_out_registration":false}')

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_system_update_status(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return json.loads('{"state":"/update_succeeded","info":{"status":["nonactionable"]},'
                          '"current_time":1702756114429,"last_status_time":1702753309227,"version":"23.28.2 27626f98",'
                          '"offline_updating":false,"offline_update_error":"","estimated_bytes_per_second":null}')

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_system_status_grid_faults(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return json.loads('[]')

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_solars(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return json.loads('[{"brand":"Tesla","model":"Solar Inverter 7.6","power_rating_watts":7600}]')

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_solars_brands(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return json.loads(SOLARS_BRANDS)

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_customer(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return {"registered": True}

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_meters(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return json.loads(METERS)

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_installer(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return json.loads(INSTALLER)

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_synchrometer_ct_voltage_references(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return json.loads('{"ct1":"Phase1","ct2":"Phase2","ct3":"Phase1"}')

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_troubleshooting_problems(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return json.loads('{"problems":[]}')

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_solar_powerwall(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return {}

    def setup(self, email=None, token_data=None):
        """
        Set up the Tesla Cloud connection.

        Args:
            email: Tesla account email.
            token_data: Optional dict with full token response from Tesla OAuth.
                       If provided, writes token directly. If None and file exists,
                       skips auth and goes straight to site selection.
        """
        print("\nTesla Account Setup")
        print("-" * 60)
        tuser = ""

        # If token_data provided, write it directly and skip manual auth
        if token_data and email:
            tuser = email.strip()
            self.email = tuser
            # Write token in teslapy-compatible format
            import time
            expires_in = token_data.get("expires_in", 28800)
            expires_at = int(time.time() + expires_in)
            cache = {
                tuser: {
                    "url": "https://auth.tesla.com/",
                    "sso": {
                        "token_type": token_data.get("token_type", "Bearer"),
                        "access_token": token_data.get("access_token", ""),
                        "refresh_token": token_data.get("refresh_token", ""),
                        "expires_at": expires_at,
                        "expires_in": expires_in,
                    }
                }
            }
            dir_name = os.path.dirname(self.authfile)
            if dir_name:
                os.makedirs(dir_name, exist_ok=True)
            with open(self.authfile, "w") as f:
                json.dump(cache, f, indent=2)
            os.chmod(self.authfile, 0o600)
            print(f"  Token saved for {tuser}")
        elif email and os.path.isfile(self.authfile):
            # Using existing file — just set email and connect
            tuser = email.strip()
            self.email = tuser
            print(f"  Using existing auth file for {tuser}")
        else:
            # No token_data, no existing file — manual teslapy flow (fallback)
            if email not in (None, "") and "@" in email:
                tuser = email.strip()
                print(f"\n  Email address: {tuser}")
            else:
                while True:
                    response = input("\n  Email address: ").strip()
                    if "@" not in response:
                        print("  - Error: Invalid email address")
                    else:
                        tuser = response
                        break

            # Update the Tesla User
            self.email = tuser

            # Create Tesla instance
            tesla = Tesla(self.email, cache_file=self.authfile)

            if not tesla.authorized:
                # Login to Tesla account and cache token
                state = tesla.new_state()
                code_verifier = tesla.new_code_verifier()

                try:
                    print("\nOpen the below address in your browser to login.\n")
                    print(tesla.authorization_url(state=state, code_verifier=code_verifier))
                except Exception as err:
                    log.error(f"Connection failure - {repr(err)}")

                print("\nAfter login, paste the URL of the 'Page Not Found' webpage below.\n")

                tesla.close()
                tesla = Tesla(self.email, state=state, code_verifier=code_verifier, cache_file=self.authfile)

                if not tesla.authorized:
                    try:
                        tesla.fetch_token(authorization_response=input("Enter URL after login: "))
                        print("-" * 60)
                    except Exception as err:
                        log.error(f"Connection failure - {repr(err)}")
                        return False

        # Connect to Tesla Cloud
        self.siteid = None
        if not self.connect():
            print("\nERROR: Failed to connect to Tesla Cloud")
            return False

        sites = self.getsites()
        if sites is None or len(sites) == 0:
            print("\nERROR: No sites found for %s" % self.email)
            return False

        print(f"\n{len(sites)} Sites Found (* = default)")
        print("-" * 60)

        # Check for existing site file
        if os.path.isfile(self.sitefile):
            with open(self.sitefile) as file:
                try:
                    self.siteid = int(file.read())
                except Exception as exc:
                    log.debug(f"Unable to read siteid from {self.sitefile}, using '0' instead: {exc}")
                    self.siteid = 0

        idx = 1
        self.siteindex = 0
        siteids = []
        for s in sites:
            if s["energy_site_id"] == self.siteid:
                sitelabel = "*"
                self.siteindex = idx - 1
            else:
                sitelabel = " "
            siteids.append(s["energy_site_id"])
            if "site_name" in s and "resource_type" in s:
                print(" %s%d - %s (%s) - Type: %s" % (sitelabel, idx, s["site_name"],
                                                      s["energy_site_id"], s["resource_type"]))
            else:
                print(" %s%d - %s (%s) - Type: %s" % (sitelabel, idx, "Unknown",
                                                      s["energy_site_id"], "Unknown"))
            idx += 1
        # Ask user to select a site
        while True:
            response = input(f"\n  Select a site [{self.siteindex + 1}]: ").strip()
            if response.isdigit():
                idx = int(response)
                if 1 <= idx < (len(sites) + 1):
                    self.siteindex = idx - 1
                    break
                else:
                    print(f"  - Invalid: {response} is not a valid site number")
            else:
                break
        # Lookup the site id
        self.siteid = siteids[self.siteindex]
        self.site = sites[self.siteindex]
        site_name = sites[self.siteindex].get('site_name') or 'Unknown'
        print("\nSelected site %d - %s (%s)" % (self.siteindex + 1, site_name, self.siteid))
        # Write the site id to the sitefile
        with open(self.sitefile, "w") as f:
            f.write(str(self.siteid))

        return True

    def close_session(self):
        if self.tesla:
            self.tesla.logout()
        else:
            log.error("Tesla cloud not connected")
        self.auth = {}

    def vitals(self) -> Optional[dict]:
        return self.poll('/vitals')

    def post_api_operation(self, **kwargs):
        payload = kwargs.get('payload', {})
        din = kwargs.get('din')

        if payload.get('backup_reserve_percent') is None and payload.get('real_mode') is None:
            raise PyPowerwallCloudInvalidPayload("/api/operation payload missing required parameters. Either "
                                                 "'backup_reserve_percent' or 'real_mode', or both, must be present.")

        if not din:
            log.warning("No valid DIN provided, will adjust the first battery on site.")

        batteries = self.tesla.battery_list()
        log.debug(f"Got batteries: {batteries}")
        for battery in batteries:
            if din and battery.get('gateway_id') != din:
                continue
            resp = {}
            try:
                # Handle each key independently - partial payloads are valid
                if payload.get('backup_reserve_percent') is not None:
                    backup_reserve_percent = payload['backup_reserve_percent']
                    if backup_reserve_percent is False:
                        # Convert False to 0 for Tesla Cloud API
                        backup_reserve_percent = 0
                    op_level = battery.set_backup_reserve_percent(backup_reserve_percent)
                    log.debug(f"Op Level: {op_level}")
                    resp['set_backup_reserve_percent'] = {
                        'backup_reserve_percent': payload['backup_reserve_percent'],
                        'din': din,
                        'result': op_level
                    }
                if payload.get('real_mode') is not None:
                    op_mode = battery.set_operation(payload['real_mode'])
                    log.debug(f"Op Mode: {op_mode}")
                    resp['set_operation'] = {
                        'real_mode': payload['real_mode'],
                        'din': din,
                        'result': op_mode
                    }
                return resp
            except Exception as exc:
                return {'error': f"{exc}"}
        return {
            'set_backup_reserve_percent': {
                'backup_reserve_percent': payload.get('backup_reserve_percent'),
                'din': din,
                'result': 'BatteryNotFound'
            },
            'set_operation': {
                'real_mode': payload.get('real_mode'),
                'din': din,
                'result': 'BatteryNotFound'
            }
        }


if __name__ == "__main__":
    import sys
    # Command Line Debugging Mode
    print(f"pyPowerwall - Powerwall Gateway Cloud Test [v{__version__}]")
    set_debug(quiet=False, debug=True, color=True)

    tesla_user = None
    # Check for .pypowerwall.auth file
    AUTHPATH = os.environ.get('PW_AUTH_PATH', "")
    auth_file = os.path.join(os.path.expanduser(AUTHPATH), AUTHFILE)
    if os.path.isfile(auth_file):
        # Read the json file
        with open(auth_file) as tjson_file:
            # noinspection PyBroadException
            try:
                tdata = json.load(tjson_file)
                tesla_user = list(tdata.keys())[0]
                log.info(f"Using Tesla User: {tesla_user}")
            except Exception:
                tesla_user = None

    while not tesla_user:
        tresponse = input("Tesla User Email address: ").strip()
        if "@" not in tresponse:
            log.info("Invalid email address\n")
        else:
            tesla_user = tresponse
            break

    cloud = PyPowerwallCloud(tesla_user, authpath=AUTHPATH)

    if not cloud.connect():
        log.info("Failed to connect to Tesla Cloud")
        cloud.setup()
        if not cloud.connect():
            log.critical("Failed to connect to Tesla Cloud")
            sys.exit(1)

    log.info("Connected to Tesla Cloud")

    log.info("Site Data")
    tsites = cloud.getsites()
    log.info(tsites)

    items = ['/api/status', '/api/system_status/grid_status', '/api/site_info/site_name',
             '/api/devices/vitals', '/api/system_status/soe', '/api/meters/aggregates',
             '/api/operation', '/api/system_status', '/api/synchrometer/ct_voltage_references',
             '/vitals']
    for i in items:
        log.info(f"poll({i}):")
        log.info(cloud.poll(i))
