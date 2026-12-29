## pyPowerwall Proxy Release Notes

### Proxy t123 (29 Dec 2026)

* Upgraded to pyPowerwall v0.28.5 - see the library release notes. With `PW_TEDAPI_AUTH_MODE=bearer` (solar-only Tesla inverters), requests share one login when it expires, and logins pause when the gateway limits them. Other connection modes are unchanged.

### Proxy t122 (18 Dec 2026)

* Upgraded to pyPowerwall v0.28.4 - see the library release notes. Solar strings, inverter power, per-Powerwall energy and grid readings are back on gateway firmware 27.2.0. Other firmware is unchanged.

### Proxy t121 (18 Dec 2026)

* Upgraded to pyPowerwall v0.28.3 - see the library release notes. Powerwall 3 vitals survive a blank solar string reading (seen on gateway firmware 26.42.2), the off-grid status is read again on 27.2.0, and a rate-limited v1r login is followed by a pause instead of a login with every request.
* `/pod` per-Powerwall energy fields no longer go null on firmware 27.2.0: null TEPOD vitals `POD_nom_*` values were overwriting the good `system_status.battery_blocks` values. A non-null vitals value still wins, as before (jasonacox/pypowerwall-server#226, reported by @youzer-name).

### Proxy t120 (13 Dec 2026)

* Upgraded to pyPowerwall v0.28.2 - see the library release notes. A `PW_WIFI_HOST` that stays unreachable no longer stalls requests each time it is re-tested. Powerwall 2 temperatures, most vitals and the off-grid status no longer depend on data that gateway firmware 27.2.0 stopped sending (not yet tested on a 27.2.0 gateway).

### Proxy t119 (11 Dec 2026)

* Upgraded to pyPowerwall v0.28.1 - see the library release notes. A v1r connect no longer waits on the `PW_WIFI_HOST` check, so startup isn't held up when that host doesn't answer.

### Proxy t118 (6 Dec 2026)

* Upgraded to pyPowerwall v0.28.0 - see the library release notes. No proxy-visible changes: the new authorized clients methods and the network status diagnostics fix are library API only.

### Proxy t117 (1 Dec 2026)

* Upgraded to pyPowerwall v0.27.0 - see the library release notes. No proxy-visible changes: the new `get_calendar_history()` timeout is library API only.

### Proxy t116 (28 Nov 2026)

* Upgraded to pyPowerwall v0.26.0 - see the library release notes. Proxy-visible changes, in v1r mode only:
  * A request the gateway answers with a request-level fault (busy, timeout, unsupported command and similar) no longer counts toward the LAN->WiFi failover, so a healthy LAN isn't moved to `PW_WIFI_HOST` for 8 minutes (#477).
  * A reply whose data happens to contain "authorization not verified" is no longer taken for a key error, and key-error warnings no longer log the payload (#477).

### Proxy t115 (11 Nov 2026)

* `/pod` status flags (`POD_ActiveHeating`, `POD_ChargeComplete`, `POD_ChargeRequest`, `POD_DischargeComplete`, `POD_PermanentlyFaulted`, `POD_PersistentlyFaulted`, `POD_enable_line`) are `null` when the gateway gives no value, instead of `0`. TEDAPI/v1r vitals have no source for them, so the `0` read like a measured "not faulted" (#179). Values the gateway does report are unchanged. Telegraf skips `null` fields, and no Powerwall-Dashboard panel uses these flags.

### Proxy t114 (9 Nov 2026)

* Upgraded to pyPowerwall v0.25.0 - see the library release notes. Proxy-visible changes, both in TEDAPI/v1r modes:
  * `/aggregates` and `/api/meters/aggregates` include a `generator` section again when the gateway config declares a generator meter, so Dashboard's `generator_*` fields fill in after switching from local mode. Other sites are unchanged (#473).
  * `/api/status` reports `start_time` and `up_time_seconds` on gateways that leave `SYNC_Uptime` null, such as a Backup Gateway 2 with Powerwall 2s, by reading the gateway's native `/api/status` (#474).

### Proxy t113 (8 Nov 2026)

* Upgraded to pyPowerwall v0.24.0 - see the library release notes. Proxy-visible change:
  * When a TEDAPI read times out waiting for its API lock, the library serves its cached data only while it is under a minute old (with default settings), then fails. After the proxy's own `PW_CACHE_TTL` cache (30 s by default) also runs out, endpoints report the gap (`null`, or `0` in the CSV routes) instead of frozen values, and the TEDAPI probe can run recovery. Before, a gateway that stalled while holding the lock could look healthy forever (#468, #454).

### Proxy t112 (7 Nov 2026)

* Upgraded to pyPowerwall v0.23.2 - see the library release notes. Proxy-visible changes:
  * In TEDAPI modes, the lifetime `energy_imported` / `energy_exported` values in `/aggregates` and `/api/meters/aggregates` no longer drop to 0 for one poll when the gateway's local API fetch fails. Home Assistant read that dip as a meter reset (#463).
  * In local mode, a failed re-login after the gateway session expires logs an error naming the cause, such as a rejected password, instead of a generic `Unexpected error ... LoginError` warning on each request (#465).
  * A `grid_status()` failure is logged with its real exception, not a `TypeError` (#464).

### Proxy t111 (30 Oct 2026)

* Upgraded to pyPowerwall v0.23.1 - see the library release notes. Proxy-visible changes:
  * `/api/system_status/soe` (the Tesla App scale) no longer goes negative when the battery drops under the 5% reserve; it stops at `0.0`, like the Tesla App (#460).
  * After a failover to cloud, a TEDAPI recovery attempt that fails in every mode keeps the working cloud connection (and `/stats` keeps `cloudmode: true`), instead of leaving an unauthenticated client that failed every call (#458, #454).
  * When the proxy can't connect at startup, the final error names why the configured mode failed, e.g. a missing RSA key (#457, #373).

### Proxy t110 (28 Oct 2026)

* Upgraded to pyPowerwall v0.23.0 - see the library release notes.
* Fix: `PW_HTTPS=yes` failed to start in Docker images since v0.15.0, which left out the bundled `localhost.pem`. The images ship it again, and the health check uses HTTPS when `PW_HTTPS=yes`.
* New `PW_HTTPS_CERT` / `PW_HTTPS_KEY` use your own certificate, as in pypowerwall-server. The bundled certificate stays the default, so existing setups that trust it keep working; its private key is public, so the proxy now logs a warning when it's in use. See the README to make your own.

### Proxy t109 (26 Oct 2026)

* Upgraded to pyPowerwall v0.22.1 - see the library release notes. Proxy-visible changes:
  * FleetAPI mode: no more request storms and 429 cascades (#436, #433). Concurrent identical FleetAPI requests from the proxy's poller threads share one in-flight request, Tesla's retry guidance opens one shared backoff window (cache-missing reads return no data during it instead of waiting), and cache expiry is jittered.
  * New `PW_FLEETAPI_HTTP=1.1` setting forces HTTP/1.1 for all FleetAPI requests, an escape hatch for intermittent HTTP/2 connection-reuse errors (`COMPRESSION_ERROR`, h2 state errors). Reported in `/stats` under `config`.
  * `/api/system_status` in TEDAPI mode on Powerwall 2: `instantaneous_max_charge_power` / `instantaneous_max_discharge_power` are filled (they were `0`), and `/vitals` `TEPOD--` blocks carry `POD_available_charge_power` / `POD_available_dischg_power` (#429).
* The library's new battery dispatch and signed Wi-Fi v1r failover are not exposed by the proxy.

### Proxy t108 (19 Oct 2026)

* `/stats` and `/help` no longer show account details or file paths to anyone on the network (both pages are unauthenticated). When set, these values show as `**********`, as in pypowerwall-server: `PW_EMAIL`, `PW_SITEID`, `PW_AUTH_PATH`, `PW_CACHE_FILE` and `PW_RSA_KEY_PATH` under `config`, and the top-level `siteid` (the connected Tesla site) and `cf` (the auth cache file). Passwords and secrets show a fixed `**********` instead of one `*` per character, which revealed their length. Unset values stay `null`, and every key is still there. The power-flow page (`/`) no longer puts `PW_EMAIL` in its HTML. Behavior change: tools that read those values from `/stats` get the mask instead. Powerwall-Dashboard's `verify.sh` shows the site ID this way (it already does with pypowerwall-server). New `proxy/tests/test_stats_masking.py`.

### Proxy t107 (18 Oct 2026)

* Upgraded to pyPowerwall v0.21.0 - see the library release notes. Proxy-visible changes:
  * `/vitals` and `/pw/vitals`: Powerwall 2 per-Powerwall values that were `null` (lifetime charged/discharged energy, inverter state and heatsink temperature on each `TEPINV--` block, `THC_State` on `TETHC--`, and `SYNC_ExternallyPowered` / `SYNC_SiteSwitchEnabled` on `TESYNC--`). Powerwall 3 sites with a SYNC device report those two `TESYNC--` values too (`false` instead of `null`). (#416)
  * `/api/system_status` in TEDAPI mode: `max_charge_power`, `max_discharge_power` and `max_apparent_power` are filled the way the gateway's local API reports them (the site nameplate, capped at the inverters' usable power), and `inverter_nominal_usable_power` reports the inverters' usable power instead of `0` where the inverters report it. (#423)
* New `PW_FAILOVER` setting (default `yes`). Set `PW_FAILOVER=no` to pin the configured transports: the v1r leader stays on the wired LAN instead of switching to `PW_WIFI_HOST`, a failed request returns no data instead of being rerouted, and the proxy never falls back from local to FleetAPI or Cloud mode. Reported in `/stats` under `config`. Requested by @BJReplay (#427, #402).
* TEDAPI recovery no longer gets stuck on Tesla cloud after a gateway outage: with cloud credentials present, recovery could fall back to cloud, report "recovered" and stop probing until restart. It now counts recovery only when the connection is back in TEDAPI mode (#425, #424).

### Proxy t106 (11 Oct 2026)

* Upgraded to pyPowerwall v0.20.0 - see the library release notes. Proxy-visible changes:
  * `/vitals` and `/pw/vitals`: Powerwall 3 battery health on each `TEPOD--` block (lifetime kWh/Ah discharged, capacity average, cycle and over-discharge counters, self-discharge rate, safety disconnect state) and inverter, rapid-shutdown and battery-aggregate detail on each `TEPINV--` block; `SYNC_Uptime` on the `TESYNC--` block. PVAC blocks no longer pick up `PVS_String*_Connected` after a `/strings` call.
  * `/api/status`: `start_time` and `up_time_seconds` report when the gateway last started, in the gateway's formats (TEDAPI with a Backup Gateway sync board; `null` otherwise), `git_hash` is filled, and the commission/installation date has its own key.
  * `/api/site_info` is filled in TEDAPI mode (it returned `null` for every field).
### Proxy t105 (10 Oct 2026)

* Upgraded to pyPowerwall v0.19.0 - see the library release notes. Proxy-visible changes:
  * `/aggregates` (`/api/meters/aggregates`): Wi-Fi Tesla Remote Meter (`trm_wifi`) sites hold the last solar reading through short `SolarMeterComms` dropouts instead of dropping solar to 0, and no longer return an error when the gateway reports a voltage but no power for a location.
  * `/vitals` and `/aggregates` no longer fail on a gateway restarted mid re-commissioning (`config.meters` / `config.vin` null).
  * `/fans` and `/fans/pw` report Powerwall 2/+ and solar-inverter PVAC fan speeds under `PW_TEDAPI_API_VERSION=V2026_06`. `get_reserve()` no longer crashes on solar-only gateways.
  * v1r with a WiFi fallback host goes back to the wired LAN for the gateway's native API after failover recovery.
  * The library's protobufs are namespaced, so the proxy image's Python environment can also load other Tesla protobuf libraries. Responses are unchanged.

### Proxy t104 (26 Sep 2026)

* Upgraded to pyPowerwall v0.18.2 (Powerwall 3 fan speeds and the `get_battery_block()` fix - see library release notes)
* `/fans` and `/fans/pw` report Powerwall 3 fans (both returned `{}` on PW3). `/fans` adds a `TEPINV--<din>` object per PW3 inverter with `PCH_FanSpeed_A`/`_B` (RPM) and `PCH_FanDuty_A`/`_B` (%). `/fans/pw` numbers two fans per PW3 after any PW2 fans, leader first (as in `/pod`): `FANn_actual` is the measured RPM, `FANn_target` is `null` (PW3 has no target-RPM signal), and the new `FANn_duty` is the duty cycle in percent. `/vitals` carries the same four signals on each PW3 `TEPINV--` block. Powerwall 2/+ output is unchanged. PW3 fans need the default `PW_TEDAPI_API_VERSION=V2024_06` (the V2026_06 signed query can't request them; there PW3 output stays `{}`). New `proxy/tests/test_fans.py`

### Proxy t103 (26 Sep 2026)

* Upgraded to pyPowerwall v0.18.1 (Tesla tariff API, v1r LAN-down failover to the WiFi host, race-free failover recovery, and the new `failover` option — see library release notes)
* `/health` `transports.v1r_lan` no longer reports `"ok"` while the leader's queries have failed over to the WiFi host: a known DIN stopped meaning the LAN is up (the library keeps it, or reads it from the WiFi host, while the LAN is down). The block also adds `failover` (the library setting), `failed_over`, and `lan_retry_in_seconds` while failed over. Additive; existing keys and status values are unchanged. New `proxy/tests/test_transport_health.py`

### Proxy t102 (25 Sep 2026)

* Upgraded to pyPowerwall v0.17.4 (Powerwall 3 temperatures and Tesla Remote Meter — see library release notes)
* `/temps` and `/temps/pw` now report Powerwall 3 battery-pack temperatures (the hottest reading per Powerwall 3 and expansion pack; they returned `{}` on PW3 before). `PWn` numbering in `/temps/pw` matches `/pod`, with `null` in place for a battery without a reading. `/vitals` carries the full PW3 breakdown on `TEPOD--`/`TEPINV--` blocks: pack max/min, shunt, inverter ambient and heatsink temperatures, and over-temperature event counters
* Tesla Remote Meter (`trm_mb`) installs: `/vitals` gains `TRM--<din>` blocks, and `/aggregates` falls back to the remote meter for site and solar readings. Installs without a remote meter do no extra gateway fetches
* New `/temps/pw` tests in `proxy/tests/test_api_endpoints.py` pin the PW3 `PWn` numbering

### Proxy t101 (4 Sep 2026)

* New firmware change tracking in logs (#854): a `firmware-watchdog` daemon thread polls `pw.version()` every `PW_FIRMWARE_CHECK_INTERVAL` seconds (default 300, minimum 30) and logs a line whenever the gateway firmware version changes — handy for correlating behavior shifts after Tesla OTA updates. Covers all modes (Cloud/FleetAPI/local/TEDAPI/v1r); `None` responses (e.g. during 429/503 cooldown) are skipped silently. Firmware version strings are sanitized before logging to match the proxy's log-forging posture. The current version and check interval are reported in `/stats`
* New `proxy/tests/test_firmware_tracking.py` (9 tests — tracking logic, sanitization, interval wiring, and `/stats` reporting)

### Proxy t100 (9 Aug 2026)

* Upgraded to pyPowerwall v0.16.5 (TEDAPI bearer authentication mode — see library release notes)
* New `PW_TEDAPI_AUTH_MODE=basic|bearer` environment variable (default `basic`): `basic` uses HTTP Basic Auth against `192.168.91.1`, which is only reachable over the Gateway's Wi-Fi; `bearer` logs in via `/api/login/Basic` and wraps queries in an AuthEnvelope, which also works over the Gateway's wired LAN IP. Pair `bearer` with `PW_TEDAPI_API_VERSION=V2026_06` — the bearer transport expects the Tesla-signed GraphQL query set. Bearer works on solar-only gateways but **not** Powerwall 2 or Powerwall 3; PW3 wired access remains v1r mode (`PW_RSA_KEY_PATH`).
* Applies to full TEDAPI mode (`PW_GW_PWD` set, `PW_PASSWORD` blank); hybrid and v1r modes always use their own transport. An unrecognized value warns at startup and falls back to `basic` instead of failing into a restart loop.
* The active auth mode is reported in `/stats` and `/health`, taken from the live TEDAPI client rather than the env var, and a warning is logged when the requested mode differs from the active one (e.g. hybrid mode always speaks basic). `PW_TEDAPI_API_VERSION` and `PW_TEDAPI_AUTH_MODE` now appear in the `/stats` config dump.
* New `proxy/tests/test_tedapi_auth_mode.py` (7 tests — env wiring and `/stats`/`/health` reporting; the lenient-coercion behavior itself lives in the library as `AuthMode.coerce(..., default=)` and is tested there)

### Proxy t99 (8 Aug 2026)

* **Maintenance mode notice.** New feature development on the proxy has moved to [pypowerwall-server](https://github.com/jasonacox/pypowerwall-server) — a from-scratch rewrite with multi-gateway support, orchestrated polling, a management console, and graceful degradation built in from the start (tracked in [#254](https://github.com/jasonacox/pypowerwall/issues/254); raised as a concern by [@Nexarian](https://github.com/Nexarian) in [#359](https://github.com/jasonacox/pypowerwall/pull/359#issuecomment-5205063644))
* This proxy is **not** being removed and will keep receiving critical and security fixes — it remains a drop-in replacement for existing deployments (same environment variables, same API surface). New features (multi-inverter/multi-gateway metric naming, MQTT publishing, etc.) are being built in pypowerwall-server instead, not backported here
* Added a maintenance-mode banner to `proxy/README.md`, the module docstring, the proxy startup log line, and the `/help` status page — no functional/API changes

### Proxy t98 (8 Aug 2026)

* Fixed TEDAPI auto-recovery sometimes stopping after a failed attempt, leaving the proxy wedged in SolarOnly fallback until restart (issue [#366](https://github.com/jasonacox/pypowerwall/issues/366))
* Root cause was in the library: a fully-failed `pw.connect(retry=False)` left `pw.tedapi=False` behind, and the recovery loop's `pw.tedapi` gate then short-circuited every iteration — no further attempt, no log line at any level, `last_recovery_attempt` frozen at attempt #1. Fixed in `Powerwall.connect()` (tedapi state is now part of the snapshot/restore) and hardened in the proxy: the gate no longer applies while in fallback mode, so this class of wedge is structurally impossible even if `pw.tedapi` is corrupted again
* New observability fields in `/health` and `/stats` under `"fallback_mode"`: `next_attempt_at` (timestamp the next recovery attempt is due) and `recovery_thread_alive` — operators can now spot a stalled recovery directly instead of inferring it from a frozen `recovery_attempts` counter

### Proxy t97 (18 Jul 2026)

* Added TEDAPI SolarOnly fallback mode tracking and auto-recovery (issue [#360](https://github.com/jasonacox/pypowerwall/issues/360))
* Previously, when TEDAPI dropped mid-session (e.g. a gateway 403 after a firmware update or route loss), the proxy silently entered SolarOnly mode and stayed there until restarted
* `is_fallback_mode` is now a distinct proxy state, separate from `is_degraded` (transient transport failures) — SolarOnly fallback is a semantic condition that needs recovery work, not just a health metric
* A lightweight background thread (`tedapi-recovery`) probes TEDAPI health every `PW_TEDAPI_PROBE_INTERVAL` seconds (default 30s); after `TEDAPI_FALLBACK_THRESHOLD` (3) consecutive None results, the proxy logs a warning and enters fallback mode
* The recovery thread then calls `pw.connect()` periodically with exponential backoff (60s → up to 300s) until TEDAPI data flows again; on success it logs recovery and resets backoff; on failure it logs the attempt and stays in SolarOnly — no restart needed and no data gap created
* Fallback state is exposed in `/health` and `/stats` under `"fallback_mode"`: `is_fallback_mode`, `fallback_since`, `fallback_duration_seconds`, `recovery_attempts`, `last_recovery_attempt`, `recovery_enabled`
* `/health/reset` also clears the fallback mode state
* New environment variables: `PW_TEDAPI_RECOVERY=yes/no` (default `yes`), `PW_TEDAPI_PROBE_INTERVAL=N` (default `30`)
* Only active when TEDAPI mode is configured — no overhead for Cloud, FleetAPI, or local-only modes
* Runtime-reconnect trade-off: `pw.connect()` swaps `pw.client` and transiently mutates `pw.mode`/`cloudmode`/`fleetapi` while handler threads may be live. In practice this is bounded — requests were already failing when recovery fires, the swap is atomic, and worst case a few in-flight requests see a transient wrong-mode branch before recovery completes
* Hybrid-mode note: the probe gate is `pw.tedapi` which includes hybrid mode (v1r + WiFi fallback). In hybrid, `pw.version()` may be served by the local API, so a WiFi TEDAPI outage might not be detected by the probe; monitoring is best-effort for hybrid, with full coverage for pure TEDAPI modes
* 429-cooldown interaction: a rate-limited gateway causes `pw.version()` to return None, driving the probe into fallback — the 60→300s recovery backoff bounds reconnect attempts to roughly once per cooldown window
* Fixed edge case: `/health/reset` fired during a recovery backoff sleep could cause one stale `recovery_attempts` write after state was cleared; the recovery thread now re-checks `is_fallback_mode` after the backoff sleep before writing state or calling `pw.connect()`

### Proxy t96 (12 Jul 2026)

* Added built-in `HEALTHCHECK` instruction to `Dockerfile` and `Dockerfile.beta` using `curl` (already installed) instead of `wget`
* Fixes the "unhealthy - wget missing" issue ([#346](https://github.com/jasonacox/pypowerwall/issues/346)): the switch from Alpine to Debian-slim in t94 removed `wget`, but many compose files still referenced it in their healthcheck definition
* The image now reports its own health via `curl -sf http://localhost:8675/health`, which works out of the box without requiring compose-level healthcheck configuration
* Compose-level healthchecks still override this if defined

### Proxy t95 (4 Jul 2026)

* Upgraded to pyPowerwall v0.16.0 (code review sweep — see library release notes)
* Added `regression_test.py` — A/B comparison tool that sweeps all 76 non-control endpoints between two running proxies (e.g. a release candidate and a production build) and flags structural drift while tolerating live-data jitter; used to hardware-verify this release across TEDAPI WiFi, v1r+WiFi hybrid, Cloud, and FleetAPI modes (76/76 clean in each)
* Security: DISABLED/ALLOWLIST endpoint matching is no longer bypassable with a query string, and unallowlisted `/api/*` paths are no longer forwarded to the gateway with the proxy's credentials attached (web app asset passthrough unchanged)
* Security: GET `/control/max_backup` no longer auto-cancels expired backup events without a valid `token` (tokenless GET stays read-only); control token comparison is constant-time; `/control` POST bodies capped at 4KB; `/help` page escapes request paths (stored XSS)
* Fixed graceful-degradation cache crash: `/csv` and `/json` failed with `AttributeError` during gateway outages when the cache held the JSON-string form of `/aggregates` (cache keys now namespaced by format)
* Fixed unhandled exceptions during outages in the gateway passthrough and the `/tedapi/*`, `/cloud/*`, `/fleetapi/*` routes (now return `null` like other endpoints)
* Fixed `TypeError` in `/csv` and `/aggregates` when the gateway reports JSON-null `instant_power` fields
* `/stats` and `/help` no longer hold the stats lock across a network call (stalled all request threads during outages); URI stats are query-stripped and capped at 100 entries (unbounded memory growth over long uptimes)
* `Content-Length` now counts encoded bytes (non-ASCII payloads were truncated by strict clients)
* Replaced `ssl.wrap_socket` (removed in Python 3.12) with `ssl.SSLContext` for `PW_HTTPS=yes`
* Guard against missing `pw.client` (failed backend init) in the cookie handout path and the `/cloud/*` and `/fleetapi/*` routes — previously raised AttributeError out of the handler instead of returning an error response

### Proxy t94 (29 Jun 2026)

* Fixed accumulation of zombie (`<defunct>`) child processes when the proxy runs as PID 1 in the Docker container
* The container `HEALTHCHECK` spawns a `wget` every 30s as a child of PID 1; `server.py` previously installed no `SIGCHLD` handler, so each terminated `wget` was left unreaped and zombies built up over the container's lifetime (eventually able to exhaust the PID table)
* `server.py` now installs a `SIGCHLD` reaper (`os.waitpid(-1, WNOHANG)` loop); guarded for platforms without `SIGCHLD` (e.g. Windows)
* Dockerfiles now use `tini` as the entrypoint init as defense-in-depth, so orphaned children are reaped and signals forwarded regardless of how the image is run

### Proxy t89 (6 Mar 2026)

* Added `/control/max_backup` endpoint for scheduling, cancelling, and querying max backup events over v1r LAN
* Uses TEGMessages protobuf commands (fields 45-50) — same mechanism as the Tesla app's Storm Watch
* Auto-cancels existing events before scheduling new ones; auto-cleans expired events on GET queries

### Proxy t88 (6 Jan 2026)

* Upgraded to pyPowerwall v0.14.6 with support for firmware 25.42.2+ gzip-compressed TEDAPI responses
* Added gzip decompression support for Gateway firmware 25.42.2 and later
* Improved error handling for UnicodeDecodeError in DIN decode operations
* Maintains backward compatibility with older firmware versions

### Proxy t87 (29 Dec 2025)

* Updated Proxy power flow animation to match Powerflow Dashboard color scheme.

| Swatch | Hex | RGB | Use Case |
|------|------|------|---------|
| <img width="50" height="50" alt="image" src="https://github.com/user-attachments/assets/194e3871-151a-4e28-afec-3fe907e3c646" /> | `#FADE2A` | `rgb(250, 222, 42)` | Solar |
| <img width="50" height="50" alt="image" src="https://github.com/user-attachments/assets/b8175f7d-ca73-493e-81a8-5a005c9bd621" />  | `#73BF69` | `rgb(115, 191, 105)` | Powerwall Metrics (Note `#00D000` used for energy flow.) |
| <img width="50" height="50" alt="image" src="https://github.com/user-attachments/assets/32815264-0170-48d6-9189-f6395ff4a4c2" /> | `#5794F2` | `rgb(87, 148, 242)` | Home |
| <img width="50" height="50" alt="image" src="https://github.com/user-attachments/assets/b1cf5a13-68e5-4437-b5a2-66b46c42542a" /> | `#B877D9` | `rgb(184, 119, 217)` | Grid |

### Proxy t86 (20 Dec 2025)

* **Performance Caching System**:
  - Added comprehensive performance caching layer for high-impact API routes
  - Implemented `cached_route_handler()` pattern for consistent cache management across endpoints
  - Added performance caching to: `/aggregates`, `/api/meters/aggregates`, `/vitals`, `/strings`, `/temps/pw`, `/alerts/pw`, `/freq`, `/pod`, `/json`, `/csv`, `/csv/v2` endpoints
  - Shared cache optimization: `/aggregates` and `/api/meters/aggregates` use same cache key for identical payloads
  - Optimized `/csv` and `/json` endpoints from 9 API calls to 6 calls (33% reduction) using aggregates consolidation
  - Eliminated 400-600ms overhead from redundant `get_components()` fallback calls
  - Typical performance improvements: 99.6% faster cached responses (764ms → 2.9ms for `/aggregates`)
  - Cache memory monitoring added to `/stats` endpoint with detailed memory usage breakdown
  - Average overall response time improvement: 58% reduction (165.7ms → 70.2ms)

**Performance Metrics Comparison:**

| API Route | Before (ms) | After (ms) | Improvement | Usage Count | Impact Reduction |
|-----------|-------------|------------|-------------|-------------|------------------|
| `/api/meters/aggregates` | 821.5 | 151.3 | **81.6%** ⚡ | 7,992 | 5,355 seconds saved |
| `/aggregates` | 764.8 | 150.7 | **80.3%** ⚡ | 3,880 | 2,383 seconds saved |
| `/strings` | 545.7 | 37.3 | **93.2%** ⚡ | 3,945 | 2,006 seconds saved |
| `/vitals` | 339.3 | 33.9 | **90.0%** ⚡ | 3,946 | 1,205 seconds saved |
| `/alerts/pw` | 382.9 | 87.8 | **77.1%** 🚀 | 3,881 | 1,145 seconds saved |
| `/temps/pw` | 266.0 | 253.6 | **4.7%** ✅ | 3,880 | 48 seconds saved |

*Total Impact Reduction: ~12,142 seconds (3.4 hours) of response time saved per 8-hour period*

* **Performance Testing Tool**:
  - Added `perf_test.py` script for comprehensive API performance testing and analysis
  - Tests 27 production API routes with impact scoring (response_time × usage_frequency)
  - Provides min/max/average response times with color-coded performance indicators

* **Bug Fixes**:
  - Fixed undefined variable `cache_ttl_seconds` error in graceful degradation system
  - Fixed TypeError in `/csv/v2` endpoint: removed invalid `force=False` parameter from `level()`, `grid_status()`, and `get_reserve()` calls
  - Fixed variable shadowing bug in `grid_status()` method where `type` parameter shadowed Python's built-in `type()` function
  - Renamed `type` parameter to `output_type` throughout codebase for consistency and correctness

* **Code Quality & Maintainability**:
  - Centralized cache logic in reusable helper functions for improved consistency
  - Improved error handling and logging in `safe_pw_call()` wrapper
  - Added unit tests for CSV endpoints (`TestCSVEndpoints` class with 7 test cases)
  - Enhanced error tracking with network error summaries and endpoint statistics
  - Enhanced documentation with comprehensive performance testing guide

### Proxy t85 (1 Dec 2025)

* **Fix Expansion Pack Energy Data** ([#239](https://github.com/jasonacox/pypowerwall/pull/239)):
  - Removed complex subtraction-based energy calculation logic (83 lines) from `/pod` endpoint
  - Expansion packs now automatically appear via TEPOD entries from `vitals()` with accurate energy data
  - Simplified implementation relies on improved TEDAPI `get_pw3_vitals()` function that processes all BMS components
  - Better accuracy and reduced complexity for systems with battery expansion packs

* Credit: @rlerdorf for expansion pack energy fix implementation

### Proxy t84 (29 Nov 2025)

* **Powerwall 3 Battery Expansion Pack Support** ([#227](https://github.com/jasonacox/pypowerwall/issues/227), [#236](https://github.com/jasonacox/pypowerwall/pull/236)):
  - **Enhanced `/pod` endpoint**: Now detects and reports PW3 battery expansion packs (battery-only units without inverters)
  - Uses `get_blocks()` TEDAPI method to identify expansion packs with `Type: "BatteryExpansion"`
  - Calculates expansion pack energy by subtracting known battery values from system totals
  - For single expansion: displays individual energy metrics (`PW{N}_POD_nom_energy_remaining`, `PW{N}_POD_nom_full_pack_energy`)
  - For multiple expansions: first entry shows combined totals with "(combined)" suffix, additional entries show `null` values (individual data not exposed by Tesla)
  - Expansion pack entries include part number, serial number, and placeholder status fields

* **TEMSA/MSA Grid Meter Support for Powerwall 3** ([#236](https://github.com/jasonacox/pypowerwall/pull/236)):
  - **Enhanced `/vitals` endpoint**: Added support for PW3 TEMSA/MSA backup switch grid meter data
  - PW3 fallback logic: reads MSA data from `components.msa` when `esCan.bus.MSA` is unavailable
  - Automatic signals array format conversion to expected dictionary structure
  - Voltage reference mapping: converts PW3 ground-referenced voltages (VL1G/VL2G/VL3G) to neutral-referenced (VL1N/VL2N/VL3N) for consistency
  - TEMSA block includes grid voltage, current, and instantaneous power readings for monitoring backup switch/grid connection

* Credit: @rlerdorf for battery expansion pack and TEMSA/MSA grid meter implementation

### Proxy t83 (5 Oct 2025)

* dd curl to Dockerfiles to use in healthchecks instead of wget by @goodoldme in http://github.com/jasonacox/pypowerwall/pull/223.

### Proxy t82 (6 Sep 2025)

* **Enhanced Control API**: Added new `/control` routes for grid charging and export management
  - **GET `/control/grid_charging`**: Retrieve current grid charging configuration and status
  - **POST `/control/grid_charging`**: Enable/disable grid charging with configurable parameters
  - **GET `/control/grid_export`**: Get current grid export settings and state
  - **POST `/control/grid_export`**: Control grid export behavior and limits
  - Provides comprehensive control over Powerwall grid interaction modes for advanced energy management

### Proxy t81 (9 Aug 2025)

* Improve error logging: show poll() target URI on bad payload (TypeError) instead of generic message.
* Build descriptive function/endpoint name only when an error occurs (no added overhead on success path).
* Refactor safe_pw_call exception handlers to remove redundant code. No API or config changes.

### Proxy t80 (24 Jul 2025)

* **Connection Health Robustness Fix** ([#651](https://github.com/jasonacox/Powerwall-Dashboard/issues/651#issuecomment-3114228456)):
  - Fixed issue where `consecutive_failures` in connection health tracking could reset to zero even when the Powerwall connection was not restored.
  - Now, health tracking only resets on true, fresh connection success (not when returning cached or fallback responses).
  - Prevents misleading health status and ensures degraded mode is only exited after real network/API recovery.
  - Improves reliability of `/health` and monitoring endpoints under extended network outages or degraded conditions.

* **Internal Refactoring**:
  - Audited and updated health tracking logic in `safe_pw_call` and `safe_endpoint_call` wrappers to ensure correct behavior.
  - No user-facing API changes, but improved accuracy for health metrics and logs.

* **Documentation**:
  - Updated release notes to clarify health tracking behavior and robustness improvements for network error handling.


### Proxy t79 (16 Jul 2025)

* **Enhanced Health Endpoint**: Added pypowerwall version and proxy build information to `/health` endpoint for better version tracking and debugging
  - Health response now includes: `"pypowerwall": "0.13.2 Proxy t79"` combining version and build info in consistent format

* **Code Quality**: Added flake8 configuration (`.flake8`) and cleaned up trailing whitespace issues
  - Configured to ignore common acceptable lint errors (E501, W503, E722)
  - Fixed trailing whitespace issues throughout proxy codebase

### Proxy t78 (14 Jul 2025)

* Power flow animation update: Show an image of a Powerwall 3 instead of a Powerwall 2 if it is a PW3 by @JEMcats in https://github.com/jasonacox/pypowerwall/pull/193

### Proxy t77 (11 Jul 2025)

* **TEDAPI Lock Optimization and Error Handling**: Enhanced proxy stability and performance with comprehensive fixes for TEDAPI-related issues.
  - **Fixed KeyError exceptions** in proxy server when status response missing `version` or `git_hash` keys by implementing defensive key access with `.get()` method
  - **Fixed KeyError exceptions** when auth dictionary missing `AuthCookie` or `UserRecord` keys in cookie mode, now uses safe fallbacks
  - **TEDAPI Performance Improvements**: Optimized core TEDAPI functions (`get_config`, `get_status`, `get_device_controller`, `get_firmware_version`, `get_components`, `get_battery_block`) with cache-before-lock pattern to reduce lock contention
  - **Removed redundant API calls** in TEDAPI wrapper functions to improve response times
  - **Enhanced multi-threading support** for concurrent proxy requests with reduced lock timeout errors
  - **Improved error resilience** for different connection modes (local vs TEDAPI) that return varying data structures

* **Enhanced Health Monitoring**: Added comprehensive endpoint statistics tracking for better observability and debugging.
  - **Endpoint Call Statistics**: Added tracking of successful and failed API calls per endpoint with success rate calculations
  - **Enhanced `/health` endpoint**: Now includes detailed statistics showing:
    - Total calls, successful calls, and failed calls per endpoint
    - Success rate percentage for each endpoint
    - Time since last success and last failure for each endpoint
    - Overall proxy response counters (total_gets, total_posts, total_errors, total_timeouts)
  - **Improved `/health/reset` endpoint**: Now also clears endpoint statistics along with health counters and cache
  - **Automatic tracking**: All endpoints using `safe_endpoint_call()` automatically tracked (includes `/aggregates`, `/soe`, `/vitals`, `/strings`, etc.)

### Proxy t76 (6 Jul 2025)

* **Advanced Network Robustness Features**: Added comprehensive connection health monitoring and graceful degradation for improved reliability under poor network conditions, especially for frequent polling scenarios (e.g., telegraf every 5s).

  - **Connection Health Monitoring** (`PW_HEALTH_CHECK=yes`, default enabled):
    - Tracks consecutive failures, total error/success counts, and connection status
    - Automatically enters "degraded mode" after 5 consecutive failures
    - Exits degraded mode after 3 consecutive successes
    - Provides health status via `/health` endpoint for external monitoring

  - **Fail-Fast Mode** (`PW_FAIL_FAST=yes`, default disabled):
    - When connection is in degraded state, immediately returns cached/empty data
    - Prevents timeout delays for rapid polling scenarios
    - Reduces system load during extended network outages

  - **Graceful Degradation** (`PW_GRACEFUL_DEGRADATION=yes`, default enabled):
    - Maintains cache of last successful responses (TTL: 5 minutes)
    - Returns cached data when fresh data is unavailable
    - Ensures telegraf and other pollers receive valid data structures even during outages
    - Automatic cache size management (max 50 entries)

  - **Telegraf-Optimized Fallbacks**:
    - `/aggregates` returns minimal valid power structure on failure
    - `/soe` returns `{"percentage": 0}` on failure
    - CSV endpoints return zero values instead of empty responses
    - Maintains data type consistency for monitoring tools

  - **Enhanced API Endpoints**:
    - `/health` - Connection health status and feature configuration
    - `/health/reset` - Reset health counters and clear cache
    - `/stats` - Now includes connection health metrics when enabled

  - **Improved Error Handling**:
    - Enhanced `safe_pw_call()` with health tracking integration
    - New `safe_endpoint_call()` wrapper with automatic caching for JSON endpoints
    - Better separation of network vs API errors for targeted handling

  - **Configuration Options**:
    - `PW_FAIL_FAST=yes/no` - Enable fail-fast mode (default: no)
    - `PW_GRACEFUL_DEGRADATION=yes/no` - Enable cached fallbacks (default: yes)  
    - `PW_HEALTH_CHECK=yes/no` - Enable health monitoring (default: yes)

  - **Operational Benefits**:
    - Reduced timeout delays during network issues (fail-fast mode)
    - Improved telegraf reliability with consistent data structures
    - Better visibility into connection issues via health endpoints
    - Automatic recovery detection and logging
    - Memory-efficient caching with automatic cleanup

* **Weak WiFi / Network Error Optimization**: Added specialized handling for environments with poor network connectivity.
  - **Enhanced Exception Coverage**: Now catches all requests and urllib3 timeout/connection exceptions (ReadTimeout, ConnectTimeout, MaxRetryError, etc.)
  - **Rate Limiting**: Network errors are rate-limited to prevent log spam (default: 5 errors per minute per function)
  - **Summary Reporting**: Periodic summary reports (every 5 minutes) show network error counts instead of individual error logs
  - **Configurable Suppression**: 
    - `PW_SUPPRESS_NETWORK_ERRORS=yes` - Completely suppress individual network error logs (summary only)
    - `PW_NETWORK_ERROR_RATE_LIMIT=N` - Set max network errors logged per minute per function (default: 5)
  - **Thread Safety**: Added proper locking for all global statistics and error tracking
  - **Log Level Optimization**: Network errors use INFO level, API errors use WARNING level to reduce noise

* **Enhanced Error Handling**: Implemented global exception handling for all pypowerwall function calls to provide clean error logging instead of deep stack traces.
  - Added `safe_pw_call()` wrapper function that catches and handles pypowerwall-specific exceptions
  - Catches connection errors (ConnectionError, TimeoutError, OSError) and logs descriptive messages
  - Catches pypowerwall API exceptions (InvalidConfigurationParameter, TEDAPI, FleetAPI errors)
  - Maintains API functionality through graceful error responses (returns "TIMEOUT!" for failed calls)
  - Improves debugging with clean, descriptive error messages identifying the failing function
  - Error Statistics: Automatically increments `proxystats['errors']` for API errors and `proxystats['timeout']` for connection/timeout errors
  - Example log messages: `"Powerwall API Error in poll: Connection timeout"`, `"Connection Error in vitals: Network unreachable"`

### Proxy t75 (12 Jun 2025)

* Fix errant API base URL check - This PR fixes an API base URL check by removing an unreachable validation branch.

### Proxy t74 (12 May 2025)

* Add additional data elements to `/json` route:

```json
{
  "grid": 2423,
  "home": 3708.5000000000005,
  "solar": 1307,
  "battery": -26,
  "soe": 70.88757396449705,
  "grid_status": 1,
  "reserve": 70.0,
  "time_remaining_hours": 8.076041526223541,
  "full_pack_energy": 42250,
  "energy_remaining": 29950.000000000004,
  "strings": {
    "A": {
      "State": "Pv_Active",
      "Voltage": 188,
      "Current": 1.5999999999999996,
      "Power": 300.79999999999995,
      "Connected": true
    },
    "B": {
      "State": "Pv_Active",
      "Voltage": 318,
      "Current": 1.2999999999999998,
      "Power": 413.3999999999999,
      "Connected": true
    },
    "C": {
      "State": "Pv_Active",
      "Voltage": 152,
      "Current": 1.7499999999999998,
      "Power": 265.99999999999994,
      "Connected": true
    },
    "D": {
      "State": "Pv_Active",
      "Voltage": 190,
      "Current": 1.7499999999999998,
      "Power": 332.49999999999994,
      "Connected": true
    },
    "E": {
      "State": "Pv_Active",
      "Voltage": 0,
      "Current": 0.09999999999999964,
      "Power": 0.0,
      "Connected": true
    },
    "F": {
      "State": "Pv_Active_Parallel",
      "Voltage": 0,
      "Current": 0,
      "Power": 0,
      "Connected": true
    }
  }
}
```

### Proxy t73 (10 May 2025)

* Add `/json` route to return basic metrics:

```json
{
    "grid": -3,
    "home": 917.5,
    "solar": 5930,
    "battery": -5030,
    "soe": 61.391932759907306,
    "grid_status": 1,
    "reserve": 20,
    "time_remaining_hours": 17.03651226158038
}
```

### Proxy t72 (16 Apr 2025)

* Add routes to map library functions into `/pw/` APIs (e.g. /pw/power)

### Proxy t71 (6 Apr 2025)

* Add routes for fan speeds: `/fans` and `/fans/pw` (simple enumerated values for dashboard)
* Add API routes /pw/* to expose Powerwall() API methods (e.g. /pw/power) by @JohnJ9ml in https://github.com/jasonacox/pypowerwall/pull/166

### Proxy t70 (25 Mar 2025)

pyPowerwall v0.12.9:
* Add PVAC fan speeds to TEDAPI vitals monitoring (PVAC_Fan_Speed_Actual_RPM and PVAC_Fan_Speed_Target_RPM).
* Avoid divide by zero when nominalFullPackEnergyWh is zero by @rlpm in #150
* Add thread locking to TEDAPI by @Nexarian in #148

Proxy:
* Add PROXY_BASE_URL option for reverse proxying by @mccahan in https://github.com/jasonacox/pypowerwall/pull/155
* Fix issue with visualization showing blank with multiple tabs by @mccahan in https://github.com/jasonacox/pypowerwall/pull/156

### Proxy t69 (15 Mar 2025)

* pyPowerwall v0.12.7 - Added new data features (Neurio Vitals, Aggregates Data) and fixed a critical issue (SystemConnectedToGrid Fix) while normalizing Alerts.
* Add option to get CSV headers by @mccahan in https://github.com/jasonacox/pypowerwall/pull/149

```bash
curl http://localhost:8675/csv/v2?headers
curl http://localhost:8675/csv?headers
```

### Proxy t68 (20 Jan 2025)

* pyPowerwall v0.12.3 - Adds Custom GW IP for TEDAPI. 
* Add new API /csv/v2 which extends /csv by adding grids status (1/0) and battery reserve (%)setting:

```python
# Grid,Home,Solar,Battery,Battery_Level,Grid_Status,Reserve
```

### Proxy t67 (26 Dec 2024)

* pyPowerwall v0.12.2 - Fix bug in cache timeout code that was not honoring pwcacheexpire setting. Raised by @erikgiesele in https://github.com/jasonacox/pypowerwall/issues/122 - PW_CACHE_EXPIRE=0 not possible? (Proxy)
* Add WARNING log in proxy for settings below 5s.

### Proxy t66

* pyPowerwall v0.12.0

### Proxy t65 (22 Nov 2024)

* Add `PW_NEG_SOLAR` config option and logic to remove negative solar values for /aggregates and /csv APIs
* Update http://pypowerwall:8675/stats and http://pypowerwall:8675/help to show config data.
* PR https://github.com/jasonacox/pypowerwall/pull/113

### Proxy t64 (1 Sep 2024)

* Add PW3 features for pypowerwall v0.11.0

Updated APIs with PW3 payloads: 
* http://localhost:8675/vitals
* http://localhost:8675/help (pw3 flag True/False) 
* http://localhost:8675/tedapi/components
* http://localhost:8675/tedapi/battery  

### Proxy t63 (15 Jun 2024)

* Address pyLint code cleanup and minor command mode fixes.

### Proxy t62 (13 Jun 2024)

* Add battery full_pack and remaining energy data to `/pod` API call for all cases.

### Proxy t61 (9 Jun 2024)

* Fix 404 bug that would throw error when user requested non-supported URI.
* Add TEDAPI mode to stats.

### Proxy t60 (9 Jun 2024)

* Add error handling for `/csv` API to accommodate `None` data points.

### Proxy t59 (8 Jun 2024)

* Minor fix to send less ambiguous debug information during client disconnects.
* Update Neurio block to include correct location and adjust RealPower based on power scale factor.

### Proxy t58 (2 Jun 2024)

* Add support for pypowerwall v0.10.0 and TEDAPI with environmental variable `PW_GW_PWD` for Gateway Password. This unlocks new device vitals metrics (as seen with `/vitals`). It requires the user to have access to the Powerwall Gateway at 192.168.91.1, either via WiFi for by adding a route to their host or network. 
* Add FleetAPI, Cloud and TEDAPI specific GET calls, `/fleetapi`, `/cloud`, and `/tedapi` respectively.

### Proxy t57 (15 May 2024)

* Add pypowerwall v0.9.0 capabilities, specifically supporting Tesla FleetAPI for cloud connections (main data and control).

### Proxy t56 (14 May 2024)

* Fix error with site_name on Solar Only systems.

### Proxy t55 (4 May 2024)

* Fix `/pod` API to add `time_remaining_hours` and `backup_reserve_percent` for cloud mode.
* Replaced t54 - Move control to POST see https://github.com/jasonacox/pypowerwall/issues/87
* Added GET APIs to retrieve backup reserve and operating mode settings
* Added POST command APIs to set backup reserve and operating mode settings. **Requires setting `PW_CONTROL_SECRET` for the proxy. Use with caution.**

```bash
# Set Mode
export MODE=self_consumption
export RESERVE=20
export PW_CONTROL_SECRET=mySecretKey

curl -X POST -d "value=$MODE&token=$PW_CONTROL_SECRET" http://localhost:8675/control/mode

# Set Reserve
curl -X POST -d "value=$RESERVE&token=$PW_CONTROL_SECRET" http://localhost:8675/control/reserve

# Read Settings
curl http://localhost:8675/control/mode
curl http://localhost:8675/control/reserve
```

### Proxy t53 (11 Apr 2024)

* Add DISABLED API handling logic.

### Proxy t52 (5 Apr 2024)

*  Update to pyPowerwall proxy v0.8.1

### Proxy t51 (18 Mar 2024)

* Update to pypowerwall 0.8.0
* Minor bug fixes.

### Proxy t43 (17 Mar 2024)

* Update to pypowerwall 0.7.12 and add `/api/solar_powerwall` to ALLOWLIST. Using new API, proxy is able to produce `/alerts/` list and some `/strings` data for newer Firmware version (>23.44) that no longer support the vitals API.

### Proxy t42 (3 Mar 2024)

* Add Power Flow Animation style (set `PW_STYLE="solar"`) for Solar-Only display. Removes the Powerwall image and related text to display a Grid + Solar + Home powerflow animation.

<img width="443" alt="image" src="https://github.com/jasonacox/Powerwall-Dashboard/assets/836718/37fa7f7b-d4f9-4240-82bc-a81ba2f798c7">

### Proxy t41 (25 Feb 2024)

* Bug fixes for Solar-Only systems using `cloud mode` (see https://github.com/jasonacox/Powerwall-Dashboard/issues/437).

### Proxy t40 (20 Jan 2024)

* Use /api/system_status battery blocks data to augment /pod and /freq macro data APIs.

### Proxy t39 (12 Jan 2024)

* Fix Critical Bug - 404 HTTP Status Code Handling (Issue https://github.com/jasonacox/pypowerwall/issues/65).

### Proxy t36 (30 Dec 2023)

* Add `PW_AUTH_PATH` to set location for cloud auth and site files.

### Proxy t35 (29 Dec 2023)

* Add `cloudmode` support for pypowerwall v0.7.1. 

### Proxy t32 (20 Dec 2023)

* Fix "flashing animation" problem by matching `hash` variable in index.html to firmware version `git_hash`.

### Proxy t29 (16 Dec 2023)

* Default page rendered by proxy (http://pypowerwall/) will render Powerflow Animation
* Animation assets (html, css, js, images, fonts, svg) will render from local filesystem instead of pulling from Powerwall TEG portal.
* Start prep for possible API removals from Powerwall TEG portal (see NOAPI settings)

### Proxy t28 (14 Oct 2023)

* Add a `grafana-dark` style for `PW_STYLE` settings to accommodate placing as iframe in newer Grafana versions (e.g. v9.4.14). See https://github.com/jasonacox/Powerwall-Dashboard/discussions/371.

### Proxy t27 (23 Sep 2023)

* Add Add Graceful Exit with SIGTERM to fix condition where container does not stop gracefully as raised in https://github.com/jasonacox/pypowerwall/pull/49 by @rcasta74 .

### Proxy t26 (4 May 2023)

* Update default `PW_POOL_MAXSIZE` from 10 to 15 to help address "Connection pool is full" errors reported by @jgleigh in https://github.com/jasonacox/Powerwall-Dashboard/discussions/261 - May the 4th be with you!

### Proxy t25 (21 Mar 2023)

* Fix Cache-Control no-cache header and added option to set max-age, fixes #31 by @dkerr64 in https://github.com/jasonacox/pypowerwall/pull/32

### Proxy t24 (16 Jan 2023)

* Added new alerts endpoint ('/alerts/pw') for retrieving the data in dictionary/object format (helps with telegraf usage).

### Proxy t23 (8 Jan 2023)

* Updated to Python 3.10

### Proxy t22 (23 Nov 2022)

* Added Powerwall Firmware version display to Power Flow Animation

### Proxy t20 t21 (23 Nov 2022)

* Added cache logic to better handle Powerwall firmware upgrades.

### Proxy t19 (15 Oct 2022)

* Fix `clear.js` (and others) to hide the compliance link button in the animation caused by the latest Powerwall firmware upgrade (22.26.1-foxtrot)

### Proxy t18 (8 Oct 2022)

* Fix Bug with `/version` for version numbers with alpha characters. #24
* Added error handling for socket error when sending response.
* Added uptime field for stats ('/stats') API.
* Enhanced help API ('/help') to provide HTML stats page and link to API documentation.
* Improved logging with timestamps.

### Proxy t17 (26 July 2022)

* Released with pyPowerwall v0.6.0 Enhancement
* Added HTTP persistent connections for API requests to Powerwall Gateway by @mcbirse in #21
* Requests to Gateway will now re-use persistent http connections which reduces load and increases response time.
* Added env PW_POOL_MAXSIZE to proxy server to allow this to be controlled (persistent connections disabled if set to zero).
* Added env PW_TIMEOUT to proxy server to allow timeout on requests to be adjusted.

### Proxy t16 (3 July 2022)

* Add support for specifying a bind address by @zi0r in https://github.com/jasonacox/pypowerwall/pull/16
* Add shebang for direct execution by @zi0r in https://github.com/jasonacox/pypowerwall/pull/17

### Proxy t15

* Breaking update to /api/system_status/soe endpoint that now provides the 95% scaled values.  This was important to make sure the Power Flow animation matches the Tesla App.  The /soe shortcut URL will continue to provide actual battery level (unscaled). See Issue https://github.com/jasonacox/Powerwall-Dashboard/issues/37

### Proxy t14

* Bug fix to remove scrollbars from web view (see https://github.com/jasonacox/pypowerwall/pull/15 and https://github.com/jasonacox/Powerwall-Dashboard/issues/29) thanks to @danisla.

### Proxy t13

* Added ability to change the style of the power flow animation background color: `clear` (default), `black`, `white`, `grafana` gray, and `dakboard` black.  Set using `PW_STYLE` environment variable:

    ```bash
    export PW_STYLE="clear"
    ```

### Proxy t12

* Added ability to proxy Powerwall web interface for power flow animation (by @danisla). #14
* Added optional HTTPS support for iframe compatibility via `PW_HTTPS` environment variable:

    ```bash
    # Turn on experimental HTTPS mode
    export PW_PORT="8676"
    export PW_PASSWORD="password"
    export PW_EMAIL="name@example.com"
    export PW_HOST="10.0.1.73"
    export PW_TIMEZONE="America/Los_Angeles"
    export PW_CACHE_EXPIRE="5"
    export PW_DEBUG="no"
    export PW_HTTPS="yes"

    python3 server.py
    ```

### Proxy t11

* Removed memory leak debug function.

### Proxy t10

* Bug Fix - ThreadingHTTPServer daemon_threads related memory leak fix. #13
* Proxy server memory metrics added to /stats response.

### Proxy t9

* Cleaned up /freq macro to better handle vitals response with missing ISLAND or METER metrics.

### Proxy t8

* Backup Switch: Added frequency, current and voltage for Backup Switch device.

### Proxy t7

* Bug Fix: Debug logging continued even when disable.
* Force exit added for faster termination instead of waiting on connections to drain.

### Proxy t6

* Added /pod to provide battery state information (e.g. ActiveHeating, ChargeComplete, PermanentlyFaulted) with boolean values as integers (1/0). 
* Added /version to provide Powerwall TEG Firmware Version in string and integer value calculated from the semantic version (e.g. 21.1.1 = 210101). 

### Proxy t5

* Added /alerts to provide list of alerts across devices.  
* Added /freq to provide Frequency, Current and Voltage data for Home, Grid, Powerwall.  

### Proxy t4

* Added /temps (raw) and /temps/pw (aliased) to provide temperature data for Powerwalls.
* Added /help to provide link to this page.

### Proxy t3

* Bug fix in NoneType for error counter.

### Proxy t2

* Added support for *allow list* of Powerwall API calls.

### Proxy t1

* Added multi-threading to HTTP handling using python ThreadingHTTPServer library.
