import json
import logging
import math
from typing import Optional, Union

from pypowerwall import __version__
from pypowerwall.pypowerwall_base import PyPowerwallBase
from pypowerwall.tedapi import GW_IP, TEDAPI, _bus_missing, _parse_gateway_time, lookup, \
    msa_grid_connected, PW2_POD_POWER_SIGNAL_NAMES
from pypowerwall.tedapi.api_version import TEDAPIApiVersion
from pypowerwall.tedapi.auth_mode import AuthMode
from pypowerwall.tedapi.decorators import not_implemented_mock_data
from pypowerwall.tedapi.exceptions import *  # pylint: disable=unused-wildcard-import
from pypowerwall.tedapi.mock_data import *  # pylint: disable=unused-wildcard-import
from pypowerwall.tedapi.stubs import *

log = logging.getLogger(__name__)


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

# Formats of a real gateway's /api/status start_time and up_time_seconds, which
# strict clients parse exactly (#418)
GATEWAY_START_TIME_FORMAT = "%Y-%m-%d %H:%M:%S %z"

def go_duration(milliseconds) -> str:
    """Milliseconds as Go's time.Duration.String() writes them ("398h29m44.192s"),
    the gateway's up_time_seconds format."""
    ms = int(round(milliseconds))
    if ms <= 0:
        return "0s"
    if ms < 1000:
        return f"{ms}ms"
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, frac = divmod(rem, 1000)
    sec = f"{seconds}.{frac:03d}".rstrip("0") if frac else str(seconds)
    if hours:
        return f"{hours}h{minutes}m{sec}s"
    if minutes:
        return f"{minutes}m{sec}s"
    return f"{sec}s"


# Compute the line-to-line voltage of single, two and three phase legs
def compute_LL_voltage(v1n=0, v2n=0, v3n=0):
    """
    Compute the line-to-line voltage for various electrical system configurations.
    
    This function handles single-phase, split-phase, and three-phase electrical systems
    by analyzing voltage magnitudes and applying appropriate calculations based on the
    number of legs with significant voltage (above 100V threshold).
    
    Args:
        v1n (float): Line 1 to neutral voltage (default: 0)
        v2n (float): Line 2 to neutral voltage (default: 0) 
        v3n (float): Line 3 to neutral voltage (default: 0)
    
    Returns:
        float: Calculated line-to-line voltage based on system configuration:
               - Sum of all 3 if no significant voltages detected (low voltage scenario)
               - Single voltage value for single-phase systems (one active leg)
               - Sum of voltages for split-phase systems (two active legs, 180° out of phase)
               - Average of all line-to-line voltages for three-phase systems (120° out of phase)
    
    Note:
        Uses 100V threshold to distinguish significant voltages from residual voltages
        that may appear on inactive legs in single-phase systems.
    """
    # Define a threshold for significant voltage
    SIGNIFICANT_VOLTAGE = 100

    # Check for single leg line voltage (UK)
    active_voltages = [v for v in (v1n, v2n, v3n) if v and abs(v) > SIGNIFICANT_VOLTAGE]
    if not active_voltages:
        # Low voltage scenario - return the sum of all voltages (handle None values)
        return (v1n or 0) + (v2n or 0) + (v3n or 0)
    if len(active_voltages) == 1:
        # single phase voltage - one leg, active leg
        return active_voltages[0]
    if len(active_voltages) == 2:
        # split phase voltage - two legs, 180 degrees out of phase
        return active_voltages[0] + active_voltages[1]
    else:
        # three phase voltage - 120 degrees out of phase
        # Ensure None values are converted to 0 for arithmetic operations
        v1 = v1n or 0
        v2 = v2n or 0
        v3 = v3n or 0
        v12 = math.sqrt(v1**2 + v2**2 + v1 * v2)
        v23 = math.sqrt(v2**2 + v3**2 + v2 * v3)
        v31 = math.sqrt(v3**2 + v1**2 + v3 * v1)
        avg_ll_voltage = (v12 + v23 + v31) / 3
        return avg_ll_voltage

# Gateway SOLAR aggregate at or below this (watts) counts as "missing" while
# SolarMeterComms is active. Usually exactly 0, but observed as 1 W three times in
# two days (2026-09-29/30) on the same site - the hold must not miss those.
SOLAR_METER_HOLD_ZERO_W = 10

# Seconds a retained Tesla Remote Meter reading may be from the gateway's system
# time (older, or newer - see _hold_solar_through_meter_comms) to be held through a
# SolarMeterComms dropout. Observed dropouts last 8-28 s; anything older is stale.
SOLAR_METER_HOLD_MAX_AGE = 60


# pylint: disable=too-many-public-methods
# noinspection PyMethodMayBeStatic
class PyPowerwallTEDAPI(PyPowerwallBase):
    def __init__(self, gw_pwd: str = "", debug: bool = False, pwcacheexpire: int = 5, timeout: int = 5,
                 pwconfigexpire: int = 5, host: str = GW_IP, poolmaxsize: int = 10,
                 v1r: bool = False, password: str = None, rsa_key_path: str = None,
                 wifi_host: str = None,
                 tedapi_api_version: TEDAPIApiVersion = TEDAPIApiVersion.V2024_06,
                 auth_mode: Union[AuthMode, str] = AuthMode.BASIC,
                 timezone: str = "America/Los_Angeles",
                 failover: bool = True,
                 wifi_v1r_fallback: bool = False) -> None:
        super().__init__("nobody@nowhere.com")
        self.tedapi = None
        self._git_hash = None  # last git_hash seen (get_api_status)
        self.timeout = timeout
        self.pwcacheexpire = pwcacheexpire
        self.pwconfigexpire = pwconfigexpire
        self.poolmaxsize = poolmaxsize
        self.host = host
        self.gw_pwd = gw_pwd
        self.debug = debug
        self.v1r = v1r
        self.auth_mode = AuthMode.coerce(auth_mode)
        self.poll_api_map = self.init_poll_api_map()
        self.post_api_map = self.init_post_api_map()
        self.siteid = None
        self.auth = {'AuthCookie': 'local', 'UserRecord': 'local'}  # Bogus local auth record

        # Initialize TEDAPI
        self.tedapi = TEDAPI(gw_pwd=self.gw_pwd, debug=self.debug, host=self.host,
                             timeout=self.timeout, pwcacheexpire=self.pwcacheexpire,
                             pwconfigexpire=self.pwconfigexpire, poolmaxsize=self.poolmaxsize,
                             v1r=v1r, password=password, rsa_key_path=rsa_key_path,
                             wifi_host=wifi_host, tedapi_api_version=tedapi_api_version,
                             auth_mode=auth_mode, timezone=timezone, failover=failover,
                             wifi_v1r_fallback=wifi_v1r_fallback)
        log.debug(f" -- tedapi: Attempting to connect to {self.host}...")
        if not self.tedapi.connect():
            raise ConnectionError(f"Unable to connect to Tesla TEDAPI at {self.host}")
        log.debug(f" -- tedapi: Connected to {self.host}")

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
            "/vitals": self.get_vitals,  # forwards the force kwarg (vitals() drops it)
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
        log.debug('Tesla tedapi mode enabled')
        # Check to see if we can connect to the cloud
        if not self.connect():
            err = "Unable to connect to TEDAPI - Check network connectivity and Gateway password."
            log.debug(err)
            raise ConnectionError(err)

    def connect(self):
        return self.tedapi.connect()

    # Function to map Powerwall API to Tesla TEDAPI Data
    def poll(self, api: str, force: bool = False,
             recursive: bool = False, raw: bool = False) -> Optional[Union[dict, list, str, bytes]]:
        """
        Map Powerwall API to Tesla TEDAPI Data
        """
        # API Map - Determine what data we need based on Powerwall APIs
        log.debug(f" -- tedapi: Request for {api}")

        func = self.poll_api_map.get(api)
        if func:
            log.debug(f" -- tedapi: Calling {func.__name__} for {api}")
            kwargs = {
                'force': force,
                'recursive': recursive,
                'raw': raw
            }
            return func(**kwargs)
        else:
            log.error(f" -- tedapi: Unknown API: {api}")
            return {"ERROR": f"Unknown API: {api}"}

    def post(self, api: str, payload: Optional[dict], din: Optional[str],
             recursive: bool = False, raw: bool = False) -> Optional[Union[dict, list, str, bytes]]:
        """
        Map Powerwall API to Tesla TEDAPI Data
        """
        # API Map - Determine what data we need based on Powerwall APIs
        log.debug(f" -- tedapi: Request for {api}")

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
            # raise PyPowerwallTEDAPINotImplemented(api)
            # or pass a custom error response:
            return {"ERROR": f"Unknown API: {api}"}

    def getsites(self):
        return None

    def change_site(self, siteid):
        log.debug(f"TEDAPI does not support sites - ignoring siteid: {siteid}")
        return False

    # TEDAPI Functions
    def get_site_info(self):
        """
        Get the site config from the TEDAPI
        """
        return self.tedapi.get_config()

    def get_live_status(self):
        """
        Get the live status from the TEDAPI
        """
        return self.tedapi.get_status()

    def get_time_remaining(self, force: bool = False) -> Optional[float]:
        return self.tedapi.backup_time_remaining(force=force)

    # noinspection PyUnusedLocal
    @not_implemented_mock_data
    def get_api_tariff_rate(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        """TEDAPI does not expose utility tariff data."""
        return json.loads(TESLA_TARIFF_RATE)

    # pylint: disable=unused-argument
    def set_time_of_use_settings(
        self,
        payload: Optional[dict],
        din: Optional[str] = None,
        **kwargs,
    ) -> Optional[Union[dict, list, str, bytes]]:
        """TEDAPI has no Time-of-Use tariff transport. Like other unsupported
        writes (post_api_operation without v1r), fail with None - a
        success-shaped mock would read as a completed write."""
        log.error("set_time_of_use_settings is not supported in TEDAPI mode - "
                  "use Cloud or FleetAPI mode")
        return None

    def get_api_system_status_soe(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        try:
            percentage_charged = self.tedapi.battery_level(force=force)
            if percentage_charged is None:
                log.debug("get_api_system_status_soe: battery_level returned None")
                return None
            data = {
                "percentage": percentage_charged
            }
            return data
        except Exception as e:
            log.error(f"get_api_system_status_soe: Exception {type(e).__name__}: {e}")
            raise

    def get_api_status(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        config = self.tedapi.get_config(force=force)
        firmware = self.tedapi.get_firmware_version(force=force, details=True)
        firmware_version = lookup(firmware, ["system", "version", "text"])
        if config is None:
            data = None
        else:
            # When the gateway last started, in the gateway's formats; None without
            # a sync board. The commission date has its own key (#418).
            uptime = self.tedapi.get_gateway_uptime(force=force)
            start_time = uptime["start_time"].strftime(GATEWAY_START_TIME_FORMAT) if uptime else None
            up_time_seconds = go_duration(uptime["uptime_ms"]) if uptime else None
            if uptime is None:
                # No usable SYNC_Uptime (e.g. a Backup Gateway 2 lists the signal but
                # leaves it null): take both values verbatim from the gateway's native
                # /api/status when the customer login can read it. Still None otherwise.
                native = self.tedapi.get_native_status(force=force)
                if isinstance(native, dict):
                    start_time = native.get("start_time")
                    up_time_seconds = native.get("up_time_seconds")
            # A failed lookup keeps the last hash: the gateway UI reloads the page
            # whenever git_hash changes.
            git_hash = lookup(firmware, ["system", "version", "githash"]) or getattr(self, '_git_hash', None)
            self._git_hash = git_hash
            data = {
                "din": config.get("vin"),
                "start_time": start_time,
                "up_time_seconds": up_time_seconds,
                "is_new": False,
                "version": firmware_version,
                "git_hash": git_hash,
                "commission_count": 0,
                "device_type": None,
                "teg_type": "unknown",
                "sync_type": "unknown",
                "cellular_disabled": False,
                "can_reboot": True,
                "battery_commission_date": lookup(config, ["site_info", "battery_commission_date"]),
            }
        return data

    def extract_grid_status(self, status, controller=None, force=False) -> Optional[str]:
        """Grid status from a status payload, or None when unknown. ``controller`` is the
        DeviceController payload if the caller has it; else it's fetched when needed."""
        if status is None:
            return None
        alerts = lookup(status, ["control", "alerts", "active"]) or []
        if "SystemConnectedToGrid" in alerts:
            return "SystemGridConnected"
        if _bus_missing(status):
            # The controller's msa components carry the same signal
            if controller is None:
                controller = self.tedapi.get_device_controller(force=force)
            grid_state = msa_grid_connected(controller)
        else:
            grid_state = lookup(status, ["esCan", "bus", "ISLANDER", "ISLAND_GridConnection", "ISLAND_GridConnected"])
        if not grid_state:
            log.debug("extract_grid_status: grid_state not found in expected path")
            return None
        if grid_state == "ISLAND_GridConnected_Connected":
            return "SystemGridConnected"
        return "SystemIslandedActive"

    def get_api_system_status_grid_status(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        try:
            status = self.tedapi.get_status(force=force)
            if status is None:
                log.debug("get_api_system_status_grid_status: get_status returned None")
                return None
            grid_status = self.extract_grid_status(status, force=force)
            if grid_status is None:
                log.debug("get_api_system_status_grid_status: extract_grid_status returned None")
                return None
            data = {
                "grid_status": grid_status,
                "grid_services_active": None, # TODO
            }
            return data
        except Exception as e:
            log.error(f"get_api_system_status_grid_status: Exception {type(e).__name__}: {e}")
            raise

    def get_api_site_info_site_name(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        config = self.tedapi.get_config(force=force)
        sitename = lookup(config, ["site_info", "site_name"])
        tz = lookup(config, ["site_info", "timezone"])
        data = {
            "site_name": sitename,
            "timezone": tz
        }
        return data

    def get_api_site_info(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        """/api/site_info from config.json's "site_info" section.

        Example config.json "site_info" section (the source):
        "site_info": {
            "battery_commission_date": "2021-09-25T16:05:08-07:00",
            "backup_reserve_percent": 24,
            "max_site_meter_power_ac": 1000000000,
            "min_site_meter_power_ac": -1000000000,
            "nominal_system_energy_ac": 27,
            "nominal_system_power_ac": 10.8,
            "on_grid_solar_curtailment_enabled": true,
            "tariff_content": {},
            "grid_code": "60Hz_240V_s_UL1741SA:2019_California",
            "country": "United States",
            "state": "California",
            "utility": "Southern California Edison",
            "site_name": "Cox Energy Gateway",
            "timezone": "America/Los_Angeles",
            "ITC_cliff": 0,
            "panel_max_current": 100
        }
        """
        force = kwargs.get('force', False)
        config = self.tedapi.get_config(force=force)
        if not isinstance(config, dict):
            return None
        site_info = config.get("site_info")
        if not isinstance(site_info, dict):
            site_info = {}
        data = {
            "max_system_energy_kWh": site_info.get("nominal_system_energy_ac"),
            "max_system_power_kW": site_info.get("nominal_system_power_ac"),
            "site_name": site_info.get("site_name"),
            "timezone": site_info.get("timezone"),
            "max_site_meter_power_kW": site_info.get("max_site_meter_power_ac"),
            "min_site_meter_power_kW": site_info.get("min_site_meter_power_ac"),
            "nominal_system_energy_kWh": site_info.get("nominal_system_energy_ac"),
            "nominal_system_power_kW": site_info.get("nominal_system_power_ac"),
            "panel_max_current": site_info.get("panel_max_current"),
            "grid_code": {
                "grid_code": site_info.get("grid_code"),
                # config.json has no grid voltage/frequency/phase settings
                "grid_voltage_setting": None,
                "grid_freq_setting": None,
                "grid_phase_setting": None,
                "country": site_info.get("country"),
                "state": site_info.get("state"),
                "utility": site_info.get("utility")
            }
        }
        return data

    # noinspection PyUnusedLocal
    def get_api_devices_vitals(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]: # pylint: disable=unused-argument
        # Protobuf payload - not implemented - use /vitals instead
        data = None
        log.warning("Protobuf payload - not implemented for /api/devices/vitals - use /vitals instead")
        return data

    def get_vitals(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]: # pylint: disable=unused-argument
        return self.tedapi.vitals(force=kwargs.get('force', False))

    def get_api_meters_aggregates(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        """
        Return Powerwall-style /api/meters/aggregates using TEDAPI data.
        Each section (site, load, solar, battery, and generator when config.json
        declares a generator meter) is handled by a helper for clarity.
        A section's power is None when its location is missing from meterAggregates
        (or control is null, as when the gateway's site manager isn't running) while a
        voltage source may still report; its current is then None rather than raising.
        """
        force = kwargs.get('force', False)
        config = self.tedapi.get_config(force=force)
        status = self.tedapi.get_status(force=force)
        if not isinstance(config, dict) or not isinstance(status, dict):
            return None
        timestamp = lookup(status, ("system", "time"))
        data = API_METERS_AGGREGATES_STUB()

        # Fetch the remote-meter hierarchy once and share it with both extractors
        # below - each can independently need it (site as a last-resort fallback,
        # solar for voltage and/or current), and without sharing, force=True would
        # trigger two identical Full-query fetches in one /api/meters/aggregates
        # call. get_remote_meter_readings() already skips the network fetch
        # entirely when config.json declares no remote meter (REMOTE_METER_TYPES:
        # "trm_mb" or "trm_wifi"), so this costs nothing extra for installs
        # without one.
        remote_hierarchy = self.tedapi.get_remote_meter_readings(config=config, force=force)

        # --- Site (Grid) ---
        site_vals = self._extract_site_section(status, config, force, remote_hierarchy=remote_hierarchy)
        data['site'].update(site_vals)

        # --- Load (Home) ---
        load_vals = self._extract_load_section(status, config, force)
        data['load'].update(load_vals)

        # --- Solar ---
        solar_vals = self._extract_solar_section(status, config, force, remote_hierarchy=remote_hierarchy)
        data['solar'].update(solar_vals)

        # --- Remote solar meter dropout (SolarMeterComms) ---
        # Must run after both load and solar are extracted: it corrects the pair.
        # Never allowed to break aggregates - on any error the gateway's values stand.
        try:
            self._hold_solar_through_meter_comms(data, status, remote_hierarchy)
        except Exception as exc:  # pylint: disable=broad-except
            log.debug("SolarMeterComms solar hold skipped after error: %r", exc)

        # --- Battery ---
        battery_vals = self._extract_battery_section(status, config, force)
        data['battery'].update(battery_vals)

        # --- Generator ---
        # Only for sites whose gateway config declares a generator meter. meterAggregates
        # lists a GENERATOR location on sites without one too (realPowerW 0), so its
        # presence alone would add a misleading section everywhere.
        generator_vals = self._extract_generator_section(status, config, force)
        if generator_vals is not None:
            data['generator'] = API_METERS_AGGREGATES_GENERATOR_STUB()
            data['generator'].update(generator_vals)

        # Add timestamp to all
        for section in data.values():
            section['last_communication_time'] = timestamp

        # Merge lifetime energy accumulators from the gateway's local API when
        # available. PW3 firmware still serves /api/meters/aggregates behind the
        # customer login and it carries energy_imported/energy_exported values
        # that the TEDAPI payloads do not (see issue #221).
        native = self.tedapi.get_native_meters_aggregates(force=force)
        if isinstance(native, dict):
            for section in ("site", "battery", "load", "solar", "generator"):
                if section not in data:
                    continue
                native_section = native.get(section)
                if not isinstance(native_section, dict):
                    continue
                merged = False
                for field in ("energy_exported", "energy_imported"):
                    value = native_section.get(field)
                    # bool is an int subclass - exclude it
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        data[section][field] = value
                        merged = True
                if merged:
                    note = "energy from gateway local API"
                    existing = data[section].get("disclaimer")
                    data[section]["disclaimer"] = f"{existing}; {note}" if existing else note

        return data

    def _hold_solar_through_meter_comms(self, data, status, remote_hierarchy) -> None:
        """Hold solar at the Tesla Remote Meter's retained reading through a SolarMeterComms dropout.

        A Tesla Remote Meter (trm_wifi) reports over Wi-Fi, and the gateway misses its
        packet for 8-28 s roughly every 5 minutes. In those samples (observed 2026-09-27
        on 2x Powerwall 3: 28 of 701 samples, every one with the alert,
        and the alert never seen with non-zero solar):
          * control.meterAggregates reports SOLAR realPowerW = 0 and LOAD drops by exactly
            the missing solar, going negative (SOLAR 2852.6 -> 0, LOAD 1194.1 -> -1752.0,
            SITE unchanged) - current_power() passes that straight through;
          * control.alerts.active gains "SolarMeterComms";
          * teslaRemoteMeter.meters[].reading keeps the LAST GOOD reading, its timestamp
            frozen (system time 12:14:52, reading timestamp 12:14:48).
        The alert clears in the same sample the reading resumes.

        So while the alert is active and the gateway reports solar as None or as (near)
        zero - at most SOLAR_METER_HOLD_ZERO_W, since the "missing" value is usually
        exactly 0 but has been seen as 1 W - substitute
        the retained solar reading (sum of solar-located remote CTs' InstRealPower, which
        aggregate_remote_meter_data() has already scaled by real_power_scale_factor) and
        add the missing amount (retained minus whatever the gateway reported) back to
        load - but only if that reading is at most
        SOLAR_METER_HOLD_MAX_AGE seconds older than the gateway's system time. A
        stale or undatable reading, no solar CT, or a retained value <= 0 leaves the
        gateway's numbers exactly as they are (0 solar and negative load pass through).
        Sites without a remote meter, without the alert, or with non-zero solar are
        untouched.

        The alert comes from the basic status query and the reading from the (separately
        cached) Full query, so they can be one cache cycle apart; the age check bounds that.
        The skew runs both ways: get_api_meters_aggregates() fetches the status first and
        the Full query a moment later, timestamps are whole seconds, and the meter's first
        packet after a dropout can land in that gap - then the reading is stamped up to a
        cache cycle NEWER than the status snapshot (observed live 2026-09-28 10:24:45 as a
        missed hold: solar 0, load -116, with the remote meter reporting a fresh value).
        A newer reading is never stale, so it is held too; only a reading more than
        max_age in the future of the gateway clock (clock trouble) is rejected.

        Mutates data['solar'] / data['load'] in place, and only after every value has been
        computed, so an exception leaves data unchanged.
        """
        alerts = lookup(status, ["control", "alerts", "active"]) or []
        if not isinstance(alerts, list) or "SolarMeterComms" not in alerts:
            return
        solar = data["solar"]
        load = data["load"]
        gateway_solar = solar.get("instant_power")
        if gateway_solar is not None and (
                not isinstance(gateway_solar, (int, float)) or isinstance(gateway_solar, bool)
                or not 0 <= gateway_solar <= SOLAR_METER_HOLD_ZERO_W):
            return
        max_age = SOLAR_METER_HOLD_MAX_AGE
        solar_cts = [d for d in (remote_hierarchy or {}).values()
                     if isinstance(d, dict) and d.get("Location") == "solar"]
        if not solar_cts:
            log.debug("SolarMeterComms active with solar 0, but no remote solar CT to hold from")
            return
        retained = sum(d.get("InstRealPower") or 0 for d in solar_cts)
        if retained <= 0:
            log.debug("SolarMeterComms active, retained remote solar reading is %s W - not holding", retained)
            return
        # Age of the retained reading relative to the gateway clock. Every solar CT must be
        # datable; with several (e.g. two meters) the oldest reading governs.
        system_time = _parse_gateway_time(lookup(status, ["system", "time"]))
        ages = []
        for d in solar_cts:
            reading_time = _parse_gateway_time(d.get("Timestamp"))
            if system_time is None or reading_time is None:
                log.debug("SolarMeterComms active, reading age unknown (system time %r, reading %r) - not holding",
                          lookup(status, ["system", "time"]), d.get("Timestamp"))
                return
            ages.append((system_time - reading_time).total_seconds())
        age = max(ages)
        if age > max_age or min(ages) < -max_age:
            log.debug("SolarMeterComms active, retained reading age %.1fs (oldest) / %.1fs (newest) "
                      "outside +/-%ss - not holding", age, min(ages), max_age)
            return

        # Compute everything first, then assign (assignments can't fail).
        solar_updates = {"instant_power": retained}
        v_solar = solar.get("instant_average_voltage")
        if isinstance(v_solar, (int, float)) and v_solar:
            i_solar = retained / v_solar
            solar_updates["instant_average_current"] = i_solar
            solar_updates["instant_total_current"] = i_solar
        # A reading newer than the status snapshot (negative age) is reported as age 0.
        note = f"solar held from remote meter reading during SolarMeterComms (age {max(age, 0):.0f}s)"
        existing = solar.get("disclaimer")
        solar_updates["disclaimer"] = f"{existing}; {note}" if existing else note
        load_updates = {}
        load_power = load.get("instant_power")
        if isinstance(load_power, (int, float)) and not isinstance(load_power, bool):
            # The gateway subtracted exactly the missing solar from load; add it back.
            new_load = load_power + retained - (gateway_solar or 0)
            load_updates["instant_power"] = new_load
            v_load = load.get("instant_average_voltage")
            if isinstance(v_load, (int, float)) and v_load:
                i_load = new_load / v_load
                load_updates["instant_average_current"] = i_load
                load_updates["instant_total_current"] = i_load
        solar.update(solar_updates)
        load.update(load_updates)
        log.debug("SolarMeterComms: held solar at %s W from remote meter reading (age %.1fs); load %s -> %s",
                  retained, age, load_power, load_updates.get("instant_power", load_power))

    def _extract_site_section(self, status, config, force, remote_hierarchy=None):
        """Extract site (grid) section using Meter X, then Meter Z, then Neurio, then a Tesla Remote Meter. Handles 2-phase and 3-phase setups. Sets i_a_current/i_b_current negative if InstRealPower is negative."""
        grid_power = self.tedapi.current_power(force=force, location="site")
        meter_x = lookup(status, ("esCan","bus","SYNC","METER_X_AcMeasurements")) or {}
        meter_z = lookup(status, ("esCan","bus","MSA","METER_Z_AcMeasurements")) or {}
        neurio_readings = lookup(status, ("neurio", "readings"))
        v1n = v2n = v3n = 0
        i1 = i2 = i3 = 0
        used_meter = None
        # Prefer Meter X
        if meter_x and not meter_x.get("isMIA", False):
            v_site = lookup(status, ("esCan","bus","ISLANDER", "ISLAND_AcMeasurements")) or {}
            v1n = v_site.get("ISLAND_VL1N_Main", 0)
            v2n = v_site.get("ISLAND_VL2N_Main", 0)
            v3n = v_site.get("ISLAND_VL3N_Main", 0)
            i1 = meter_x.get("METER_X_CTA_I", 0)
            i2 = meter_x.get("METER_X_CTB_I", 0)
            i3 = meter_x.get("METER_X_CTC_I", 0)
            # Set i1 negative if real power is negative
            inst_real_power_a = meter_x.get("METER_X_CTA_InstRealPower")
            if inst_real_power_a is not None and inst_real_power_a < 0:
                i1 = -abs(i1)
            inst_real_power_b = meter_x.get("METER_X_CTB_InstRealPower")
            if inst_real_power_b is not None and inst_real_power_b < 0:
                i2 = -abs(i2)
            inst_real_power_c = meter_x.get("METER_X_CTC_InstRealPower")
            if inst_real_power_c is not None and inst_real_power_c < 0:
                i3 = -abs(i3)
            used_meter = "Meter X"
        # Fallback to Meter Z
        elif meter_z and not meter_z.get("isMIA", False):
            v_site = lookup(status, ("esCan","bus","ISLANDER", "ISLAND_AcMeasurements")) or {}
            v1n = v_site.get("ISLAND_VL1N_Main", 0)
            v2n = v_site.get("ISLAND_VL2N_Main", 0)
            v3n = v_site.get("ISLAND_VL3N_Main", 0)
            i1 = meter_z.get("METER_Z_CTA_I", 0)
            i2 = meter_z.get("METER_Z_CTB_I", 0)
            i3 = meter_z.get("METER_Z_CTC_I", 0)
            inst_real_power_a = meter_z.get("METER_Z_CTA_InstRealPower")
            if inst_real_power_a is not None and inst_real_power_a < 0:
                i1 = -abs(i1)
            inst_real_power_b = meter_z.get("METER_Z_CTB_InstRealPower")
            if inst_real_power_b is not None and inst_real_power_b < 0:
                i2 = -abs(i2)
            inst_real_power_c = meter_z.get("METER_Z_CTC_InstRealPower")
            if inst_real_power_c is not None and inst_real_power_c < 0:
                i3 = -abs(i3)
            used_meter = "Meter Z"
        # Fallback to Neurio
        elif neurio_readings and len(neurio_readings) > 0:
            neurio_data = self.tedapi.aggregate_neurio_data(
                config_data=config,
                status_data=status,
                meter_config_data=self.tedapi.derive_meter_config(config)
            )
            i = 1
            for d in neurio_data[1].values():
                if d["Location"] != "site":
                    continue
                current = math.copysign(d.get("InstCurrent", 0), d.get("InstRealPower", 0))
                voltage = d.get("InstVoltage", 0)
                if i == 1:
                    i1 = current
                    v1n = voltage
                elif i == 2:
                    i2 = current
                    v2n = voltage
                elif i == 3:
                    i3 = current
                    v3n = voltage
                i += 1
                used_meter = "Neurio"
        # Fallback to a Tesla Remote Meter (wireless CT meter) assigned to the site/grid location -
        # reached both when Meter X/Z/Neurio are all absent, and when Neurio exists but has no CT
        # assigned to "site" (e.g. entirely assigned to solar/load), which the branch above no
        # longer mistakes for "handled" since used_meter only flips to "Neurio" per matching CT.
        if used_meter is None:
            if remote_hierarchy is None:
                remote_hierarchy = self.tedapi.get_remote_meter_readings(config=config, force=force)
            site_cts = [d for d in remote_hierarchy.values() if d.get("Location") == "site"]
            for d in site_cts:
                # Map by the CT's own slot (0/1/2), not iteration order, so a
                # skipped slot (e.g. cts=[True, False, True, False]) still lands
                # on the correct phase instead of shifting into the next one.
                idx = d.get("Index")
                if idx not in (0, 1, 2):
                    continue
                current = math.copysign(d.get("InstCurrent") or 0, d.get("InstRealPower") or 0)
                voltage = d.get("InstVoltage") or 0
                if idx == 0:
                    i1 = current
                    v1n = voltage
                elif idx == 1:
                    i2 = current
                    v2n = voltage
                elif idx == 2:
                    i3 = current
                    v3n = voltage
            if site_cts:
                used_meter = "Remote Meter"
        # Handle 2-phase (single phase) vs 3-phase
        if v3n == 0:
            v3n = None
        vll_site = compute_LL_voltage(v1n, v2n, v3n)
        if vll_site == 0:
            vll_site = None
        i_site = grid_power / vll_site if vll_site and grid_power is not None else None
        return {
            "instant_power": grid_power,
            "instant_average_voltage": vll_site,
            "instant_average_current": i_site,
            "i_a_current": i1,
            "i_b_current": i2,
            "i_c_current": i3,
            "instant_total_current": i_site,
            "num_meters_aggregated": 1,
            "disclaimer": f"site: voltage/current from {used_meter or 'unknown'}"
        }

    def _extract_load_section(self, status, config, force):
        """Extract load (home) section using only ISLAND_AcMeasurements for voltage. No per-phase current available."""
        load_power = self.tedapi.current_power(force=force, location="load")
        v_load = lookup(status, ("esCan","bus","ISLANDER", "ISLAND_AcMeasurements")) or {}
        v1n = v_load.get("ISLAND_VL1N_Load", 0)
        v2n = v_load.get("ISLAND_VL2N_Load", 0)
        v3n = v_load.get("ISLAND_VL3N_Load", 0)
        vll_load = compute_LL_voltage(v1n, v2n, v3n)
        if vll_load == 0:
            vll_load = None
        i_load = load_power / vll_load if vll_load and load_power is not None else None
        return {
            "instant_power": load_power,
            "instant_average_voltage": vll_load,
            "instant_average_current": i_load,
            "i_a_current": 0,
            "i_b_current": 0,
            "i_c_current": 0,
            "instant_total_current": i_load,
            "num_meters_aggregated": 1,
            "disclaimer": "load: voltage from ISLAND_AcMeasurements, current calculated from power",
        }

    def _extract_solar_section(self, status, config, force, remote_hierarchy=None):
        """Extract solar section using PVAC for voltage and Meter Y for current, falling back to a
        Tesla Remote Meter for whichever of voltage/current Meter Y and PVAC did not report. Voltage
        and current sources are independent: a remote meter measuring solar contributes its per-CT
        current even when PVAC already supplied voltage (there is no Meter Y on a remote-metered
        solar circuit, so METER_Y_CT*_I is always 0 in that case)."""
        solar_power = self.tedapi.current_power(force=force, location="solar")
        v_solar_sum = 0
        count_solar = 0
        # Check for PW3 data first
        if self.tedapi.pw3:
            pw3_data = self.tedapi.get_pw3_vitals() or {}
            for p in pw3_data:
                if p.startswith("PVAC--"):
                    v = pw3_data[p].get("PVAC_Vout")
                    if v:
                        v_solar_sum += v
                        count_solar += 1
        # Check for legacy PVAC data
        for p in lookup(status, ['esCan', 'bus', 'PVAC']) or {}:
            if not p['packageSerialNumber']:
                continue
            # PVAC_Vout can be missing/None - only count devices that report a voltage
            # so the average is not dragged down by zeros
            v = lookup(p, ['PVAC_Status', 'PVAC_Vout'])
            if v:
                v_solar_sum += v
                count_solar += 1
        vll_solar = v_solar_sum / count_solar if count_solar else 0
        voltage_source = "PVAC" if vll_solar else None
        meter_y = lookup(status, ("esCan","bus","SYNC","METER_Y_AcMeasurements")) or {}
        yi1 = meter_y.get("METER_Y_CTA_I", 0)
        yi2 = meter_y.get("METER_Y_CTB_I", 0)
        yi3 = meter_y.get("METER_Y_CTC_I", 0)
        current_source = "Meter Y" if (yi1 or yi2 or yi3) else None
        # If no voltage data check METER_Y_AcMeasurements
        if not vll_solar:
            yv1 = meter_y.get("METER_Y_VL1N", 0)
            yv2 = meter_y.get("METER_Y_VL2N", 0)
            yv3 = meter_y.get("METER_Y_VL3N", 0)
            vll_solar = compute_LL_voltage(yv1, yv2, yv3)
            if vll_solar:
                voltage_source = "Meter Y"
        # Fallback to a Tesla Remote Meter (wireless CT meter) for whichever of voltage/current is
        # still missing - independently, since a remote-metered solar circuit has no Meter Y at all.
        if not vll_solar or not current_source:
            if remote_hierarchy is None:
                remote_hierarchy = self.tedapi.get_remote_meter_readings(config=config, force=force)
            solar_cts = [d for d in remote_hierarchy.values() if d.get("Location") == "solar"]
            if solar_cts:
                v1n = v2n = v3n = 0
                currents = [0, 0, 0]
                for d in solar_cts:
                    # Map by the CT's own slot (0/1/2), not iteration order, so a
                    # skipped slot (e.g. cts=[True, False, True, False]) still
                    # lands on the correct phase instead of shifting into the next one.
                    idx = d.get("Index")
                    if idx not in (0, 1, 2):
                        continue
                    currents[idx] = math.copysign(d.get("InstCurrent") or 0, d.get("InstRealPower") or 0)
                    voltage = d.get("InstVoltage") or 0
                    if idx == 0:
                        v1n = voltage
                    elif idx == 1:
                        v2n = voltage
                    elif idx == 2:
                        v3n = voltage
                if not current_source:
                    yi1, yi2, yi3 = currents
                    current_source = "Remote Meter"
                if not vll_solar:
                    if v3n == 0:
                        v3n = None
                    vll_solar = compute_LL_voltage(v1n, v2n, v3n) or 0
                    if vll_solar:
                        voltage_source = "Remote Meter"
        # The no-current-source wording matches the pre-remote-meter fixed string
        # ("...PVAC, calculated current from power") so existing installs' output
        # is unchanged; only cases the old string misdescribed read differently.
        current_desc = (f"current from {current_source}" if current_source
                        else "calculated current from power")
        disclaimer = f"solar: voltage from {voltage_source or 'unknown'}, {current_desc}"
        if vll_solar == 0:
            vll_solar = None
        i_solar = solar_power / vll_solar if vll_solar and solar_power is not None else None
        return {
            "instant_power": solar_power,
            "instant_average_voltage": vll_solar,
            "instant_average_current": i_solar,
            "i_a_current": yi1,
            "i_b_current": yi2,
            "i_c_current": yi3,
            "instant_total_current": i_solar,
            "num_meters_aggregated": count_solar,
            "disclaimer": disclaimer,
        }

    def _extract_battery_section(self, status, config, force):
        """Extract battery section using PINV."""
        battery_power = self.tedapi.current_power(force=force, location="battery")
        sum_vll_battery = 0
        count_battery = 0
        # Check for PW3 data first
        if self.tedapi.pw3:
            pw3_data = self.tedapi.get_pw3_vitals() or {}
            for p in pw3_data:
                if p.startswith("TEPINV--"):
                    v = pw3_data[p].get("PINV_Vout")
                    if v:
                        sum_vll_battery += v
                        count_battery += 1
        # Check for legacy PINV data
        v_battery = lookup(status, ("esCan","bus","PINV")) or []
        for p in range(len(v_battery)):
            v = lookup(v_battery[p], ("PINV_Status", "PINV_Vout")) or 0
            if v:
                sum_vll_battery += v
                count_battery += 1
        vll_battery = sum_vll_battery / count_battery if count_battery else 0
        if vll_battery == 0:
            vll_battery = None
        i_battery = battery_power / vll_battery if vll_battery and battery_power is not None else None
        return {
            "instant_power": battery_power,
            "instant_average_voltage": vll_battery,
            "instant_average_current": i_battery,
            "instant_total_current": i_battery,
            "num_meters_aggregated": count_battery,
            "disclaimer": "battery: voltage from PINV, calculated current from power",
        }

    @staticmethod
    def _has_generator_meter(config) -> bool:
        """True when config.json declares a generator meter (a "meters" entry with location "generator")."""
        meters = config.get("meters") if isinstance(config, dict) else None
        if not isinstance(meters, list):
            return False
        return any(isinstance(m, dict) and str(m.get("location") or "").lower() == "generator" for m in meters)

    def _extract_generator_section(self, status, config, force):
        """Extract the generator section from meterAggregates' GENERATOR location.

        Returns None (no section) when the gateway config declares no generator meter. Lifetime
        energy is merged afterwards from the gateway's native /api/meters/aggregates when it serves
        a generator section there (seen on a Backup Gateway 2, firmware 26.34.2).
        """
        if not self._has_generator_meter(config):
            return None
        generator_power = self.tedapi.current_power(force=force, location="generator")
        return {
            "instant_power": generator_power,
            "disclaimer": "generator: power from meterAggregates, no voltage/current",
        }

    def get_api_operation(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        config = self.tedapi.get_config(force=force)
        if not isinstance(config, dict):
            return None
        else:
            default_real_mode = config.get("default_real_mode")
            backup = lookup(config, ["site_info", "backup_reserve_percent"])
            data = {
                "real_mode": default_real_mode,
                "backup_reserve_percent": backup
            }
        return data

    def get_api_system_status(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        force = kwargs.get('force', False)
        status = self.tedapi.get_status(force=force)
        config = self.tedapi.get_config(force=force)
        if not isinstance(status, dict) or not isinstance(config, dict):
            return None
        controller = self.tedapi.get_device_controller(force=force) or {}
        grid_status = self.extract_grid_status(status, controller)
        total_pack_energy = lookup(status, ["control", "systemStatus", "nominalFullPackEnergyWh"])
        energy_left = lookup(status, ["control", "systemStatus", "nominalEnergyRemainingWh"])
        batteryBlocks = lookup(status, ["control", "batteryBlocks"]) or []
        battery_count = len(batteryBlocks)
        # Inverter usable power: the sum of the active inverters' PINV_Pnom,
        # which the local API reports as inverter_nominal_usable_power. MIA
        # slots and non-positive or non-numeric values are skipped; 0 when no
        # inverter reports one (Powerwall 3 has no esCan PINV values).
        inverter_usable = 0
        for pinv in lookup(status, ["esCan", "bus", "PINV"]) or []:
            if lookup(pinv, ("PINV_PowerCapability", "isMIA")):
                continue
            value = lookup(pinv, ("PINV_PowerCapability", "PINV_Pnom"))
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                inverter_usable += value
        # max_* as the local API reports them: the site nameplate (config
        # nominal_system_power_ac, kW; what Cloud and FleetAPI report) capped
        # at the inverter usable power, e.g. 2x PW2 derated to 4600 W each on
        # single-phase wiring report 9200 against a 10 kW nameplate.
        nominal_kw = lookup(config, ["site_info", "nominal_system_power_ac"])
        nameplate = None
        if isinstance(nominal_kw, (int, float)) and not isinstance(nominal_kw, bool) and nominal_kw > 0:
            nameplate = round(nominal_kw * 1000)
        limits = [v for v in (nameplate, inverter_usable) if v]
        max_power = min(limits) if limits else None
        # Instantaneous available power: the device controller's msa TEPOD
        # components (requested via EXTRA_COMPONENT_TYPES, V2024_06 only) carry
        # each POD module's currently available charge/discharge power - the
        # local API's site values (same-run capture 14000/15570; see
        # PW2_POD_POWER_SIGNAL_NAMES). Serial-less placeholder slots are skipped
        # like in the pairing and vitals walks; a serial can appear on two msa
        # components, so per signal only the last usable value per serial counts.
        # Charge and discharge are judged independently, and a sum is only
        # reported when every POD component supplied a usable value for that
        # signal (a valid 0 counts; missing or unusable stays missing, never 0) -
        # otherwise the stub 0 stays instead of passing off a partial sum. 0 also
        # while no POD reports one (e.g. V2026_06, whose signed query can't carry
        # the TEPOD type).
        charge_signal, discharge_signal = PW2_POD_POWER_SIGNAL_NAMES
        pod_power = {}
        for component in lookup(controller, ["components", "msa"]) or []:
            if not isinstance(component, dict):
                continue
            serial = component.get("serialNumber")
            if not serial:
                continue
            for signal in component.get("signals") or []:
                if not isinstance(signal, dict) or signal.get("name") not in (charge_signal, discharge_signal):
                    continue
                # Register the serial even when the value is unusable: the
                # component is a POD module reporting no measurement, so the
                # signal is missing - not 0 - and its sum stays on fallback.
                pod_power.setdefault(serial, {})
                value = signal.get("value")
                # int is always finite, and math.isfinite() would raise
                # OverflowError on ints beyond float range; floats are checked
                if (isinstance(value, (int, float)) and not isinstance(value, bool)
                        and (isinstance(value, int) or math.isfinite(value)) and value >= 0):
                    pod_power[serial][signal["name"]] = value
        charge_values = [v.get(charge_signal) for v in pod_power.values()]
        discharge_values = [v.get(discharge_signal) for v in pod_power.values()]
        instantaneous_charge = sum(charge_values) if charge_values and None not in charge_values else 0
        instantaneous_discharge = sum(discharge_values) if discharge_values and None not in discharge_values else 0
        data = API_SYSTEM_STATUS_STUB()  # TODO: see inside API_SYSTEM_STATUS_STUB definition
        blocks = self.tedapi.get_blocks(force=force) or {}
        b = []
        for bk in blocks:
            b.append(blocks[bk])
        data.update({
            "nominal_full_pack_energy": total_pack_energy,
            "nominal_energy_remaining": energy_left,
            "max_charge_power": max_power,
            "max_discharge_power": max_power,
            "max_apparent_power": max_power,
            "instantaneous_max_charge_power": instantaneous_charge,
            "instantaneous_max_discharge_power": instantaneous_discharge,
            "inverter_nominal_usable_power": inverter_usable,
            "grid_services_power": None,
            "system_island_state": grid_status,
            "available_blocks": battery_count,
            "solar_real_power_limit": None,
            "blocks_controlled": battery_count,
            "battery_blocks": b
        })
        return data

    # pylint: disable=unused-argument
    # noinspection PyUnusedLocal
    def api_logout(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        """Logout from the Tesla Gateway, ending the bearer session."""
        if self.tedapi is not None and self.auth_mode == AuthMode.BEARER:
            self.tedapi._bearer_logout()
        return {"status": "ok"}

    # noinspection PyUnusedLocal
    def api_login_basic(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        """Login to the Tesla Gateway.

        In bearer mode, delegates to the TEDAPI bearer login which POSTs to
        /api/login/Basic with stored credentials. In basic mode, auth is handled
        via HTTP Basic Auth so this is a no-op.
        """
        if self.auth_mode == AuthMode.BEARER and self.tedapi is not None:
            try:
                self.tedapi._bearer_login()
            except Exception as e:
                log.error(f"api_login_basic: {e}")
                return {"status": "error", "message": str(e)}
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

    def setup(self, email=None):
        """
        Set up the Tesla TEDAPI connection
        """
        return None

    def close_session(self):
        # Close the underlying requests.Session to the Gateway
        if self.tedapi:
            self.tedapi.close_session()
        return True

    def vitals(self, **kwargs) -> Optional[Union[dict, list, str, bytes]]:
        return self.tedapi.vitals()



    def wifi_v1r_ready(self) -> bool:
        """Read-only probe for the opt-in WiFi-v1r fallback."""
        if self.tedapi is None:
            return False
        return self.tedapi.wifi_v1r_ready()

    def post_api_operation(self, **kwargs):
        """Set operation mode and/or backup reserve via LAN config write."""
        if not self.tedapi.v1r:
            log.error("post_api_operation requires v1r transport")
            return None
        payload = kwargs.get('payload', {})
        if not payload:
            return None
        updates = {}
        if 'backup_reserve_percent' in payload:
            level = payload['backup_reserve_percent']
            if level is False:
                level = 0
            # TEDAPI config stores raw scale (5–100% physical), but callers
            # supply Tesla App scale (0–100%).  Reverse the get_reserve(scale=True)
            # formula: raw = app_percent * 0.95 + 5
            level = level * 0.95 + 5
            updates['site_info.backup_reserve_percent'] = level
        if 'real_mode' in payload:
            updates['default_real_mode'] = payload['real_mode']
        if not updates:
            return {"error": "No valid operation parameters"}
        if self.tedapi._write_config(updates):
            result = {}
            if 'site_info.backup_reserve_percent' in updates:
                result['set_backup_reserve_percent'] = {
                    'backup_reserve_percent': updates['site_info.backup_reserve_percent'],
                    'result': {'response': {'Message': 'Backup reserve updated', 'Code': 200}}
                }
            if 'default_real_mode' in updates:
                result['set_operation'] = {
                    'real_mode': updates['default_real_mode'],
                    'result': {'response': {'Message': 'Operation mode updated', 'Code': 200}}
                }
            return result
        return {"error": "Failed to write config"}


    def get_grid_charging(self, force=False) -> Optional[bool]:
        """Get grid charging status from config."""
        config = self.tedapi.get_config(force=force)
        if not isinstance(config, dict):
            return None
        disallow = lookup(config, ["site_info", "disallow_charge_from_grid_with_solar_installed"])
        if disallow is None:
            return True  # Field absent means not disallowed = charging enabled
        return not disallow  # True = charging enabled

    def set_grid_charging(self, mode) -> Optional[bool]:
        """Set grid charging via LAN config write."""
        if not self.tedapi.v1r:
            log.error("set_grid_charging requires v1r transport")
            return None
        enable = bool(mode)
        # Config field is inverted: disallow=True means charging disabled
        updates = {'site_info.disallow_charge_from_grid_with_solar_installed': not enable}
        if self.tedapi._write_config(updates):
            return True
        return None

    def get_grid_export(self, force=False) -> Optional[str]:
        """Get grid export mode from config."""
        config = self.tedapi.get_config(force=force)
        if not isinstance(config, dict):
            return None
        # Field is unset when the site uses Tesla's default export rule - fall
        # back to "battery_ok" to match cloud/fleetapi behavior
        return lookup(config, ["site_info", "customer_preferred_export_rule"]) or "battery_ok"

    def set_grid_export(self, mode: str) -> Optional[bool]:
        """Set grid export mode via LAN config write."""
        if not self.tedapi.v1r:
            log.error("set_grid_export requires v1r transport")
            return None
        if mode not in ('battery_ok', 'pv_only', 'never'):
            log.error(f"Invalid grid export mode: {mode}")
            return None
        updates = {'site_info.customer_preferred_export_rule': mode}
        if self.tedapi._write_config(updates):
            return True
        return None

    def go_off_grid(self) -> Optional[dict]:
        """Request intentional islanding using Tesla's signed v1r command."""
        return self.tedapi.go_off_grid()

    def reconnect_grid(self) -> Optional[dict]:
        """Request grid reconnection using Tesla's signed v1r command."""
        return self.tedapi.reconnect_grid()

    def schedule_max_backup(self, duration_seconds=7200):
        """Schedule manual backup event (max backup / storm watch mode)."""
        return self.tedapi.schedule_max_backup(duration_seconds=duration_seconds)

    def cancel_max_backup(self):
        """Cancel the current manual backup event."""
        return self.tedapi.cancel_max_backup()

    def dispatch_battery_power(self, power_watts: float, duration_seconds: int) -> Optional[dict]:
        """Set battery power temporarily via the signed v1r command.

        Use at your own risk: it overrides the backup reserve and grid export
        settings and could void your warranty (see Powerwall.dispatch_battery_power).
        """
        return self.tedapi.dispatch_battery_power(power_watts, duration_seconds)

    def resume_battery_operation(self) -> Optional[dict]:
        """Release a v1r battery power setpoint."""
        return self.tedapi.resume_battery_operation()

    def get_backup_events(self):
        """Get current backup events."""
        return self.tedapi.get_backup_events()


if __name__ == "__main__":
    import sys

    # Command Line Debugging Mode
    print(f"pyPowerwall - Powerwall Gateway TEDAPI Test [v{__version__}]")
    set_debug(quiet=False, debug=True, color=True)

    # Get the Gateway Password from the command line
    if len(sys.argv) < 2:
        log.error("Usage: python -m pypowerwall.tedapi.pypowerwall_tedapi <gateway_password>")
        sys.exit(1)
    password = sys.argv[1]

    # Create TEDAPI Object and get Configuration and Status
    tedapi = PyPowerwallTEDAPI(password, debug=True)

    if not tedapi.connect():
        log.info("Failed to connect to Tesla TEDAPI")
        sys.exit(1)

    log.info("Connected to Tesla TEDAPI")

    log.info("Site Data")
    items = ['/api/status', '/api/system_status/grid_status', '/api/site_info/site_name',
             '/api/devices/vitals', '/api/system_status/soe', '/api/meters/aggregates',
             '/api/operation', '/api/system_status', '/api/synchrometer/ct_voltage_references',
             '/vitals']
    for i in items:
        log.info(f"poll({i}):")
        log.info(tedapi.poll(i))
