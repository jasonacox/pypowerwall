# pyPowerwall

[![License](https://img.shields.io/github/license/jasonacox/pypowerwall)](https://img.shields.io/github/license/jasonacox/pypowerwall)
[![PyPI version](https://badge.fury.io/py/pypowerwall.svg)](https://badge.fury.io/py/pypowerwall)
[![CI](https://github.com/jasonacox/pypowerwall/actions/workflows/test.yml/badge.svg)](https://github.com/jasonacox/pypowerwall/actions/workflows/test.yml)
[![simtest](https://github.com/jasonacox/pypowerwall/actions/workflows/simtest.yml/badge.svg)](https://github.com/jasonacox/pypowerwall/actions/workflows/simtest.yml)
[![Python Version](https://img.shields.io/pypi/pyversions/pypowerwall)](https://img.shields.io/pypi/pyversions/pypowerwall)
[![PyPI Downloads](https://static.pepy.tech/badge/pypowerwall/month)](https://static.pepy.tech/badge/pypowerwall/month)

pyPowerwall is a Python module to interface with Tesla Energy Gateways for Powerwall and solar power data. It supports local access to Powerwall, Powerwall 2, Powerwall+ and Powerwall 3 systems. It also provides Tesla Owner and FleetAPI cloud access for all systems including Solar-only systems. For Powerwall 3 on the home LAN, wired or as a Wi-Fi client, the v1r TEDAPI mode provides full local access using RSA-signed protobuf messages without connecting to the gateway's Wi-Fi access point.

> ⚠️ **NOTICE:** As of Powerwall Firmware version 25.10.0, network routing to the TEDAPI endpoint (`192.168.91.1`) is no longer supported by Tesla. You must connect directly to the Powerwall's Wi‑Fi access point to access TEDAPI data.

> ⚠️ **CLOUD MODE NOTICE:** As of June 2026, Tesla now requires HTTP/2 for both `auth.tesla.com` token endpoints and `owner-api.teslamotors.com` API calls. If you use **Cloud Mode** (Option 3), you must upgrade to **pypowerwall v0.15.11 or later** — earlier versions will fail with `403 Forbidden` errors during setup and API calls. Install the latest version with `pip install --upgrade pypowerwall`.

## Description

This Python module can be used to monitor and control Tesla Energy Powerwalls. It uses a single class (`Powerwall`) and simple functions to fetch energy data and poll API endpoints on the Gateway.  

pyPowerwall will cache the authentication headers and API call responses to help reduce the number of calls made to the Gateway (useful if you are polling the Powerwall frequently for trending data).

* Works with Tesla Energy Gateways - Powerwall, Powerwall+ and Powerwall 3
* Access provided via Local Gateway APIs, Tesla FleetAPI (official), Tesla Owners API (unofficial), and v1r LAN TEDAPI (Powerwall 3).
* Will cache authentication to reduce load on Powerwall Gateway
* Will cache responses to limit the number of calls to the Powerwall Gateway or cloud (optional/user‑definable)
* Will re-use HTTP connections to the Powerwall Gateway for reduced load and faster response times
* Provides solar string data for Powerwall+ and Powerwall 3 systems.

## Setup

You can clone this repo or install the package with pip.  Once installed, pyPowerwall can scan your local network to find the IP address of your Tesla Powerwall Gateway.

```bash
# Install pyPowerwall
python3 -m pip install pypowerwall

# Option 1 - LOCAL MODE - Scan Network for Powerwalls
python3 -m pypowerwall scan

# Option 2 - FLEETAPI CLOUD MODE - Setup to use the official Tesla FleetAPI - See notes below.
python3 -m pypowerwall setup -fleetapi

# Option 3 - CLOUD MODE - Setup to use Tesla Owners cloud API
python3 -m pypowerwall setup

# Option 4 - TEDAPI MODE - Test this mode (requires extended setup - see below)
python3 -m pypowerwall tedapi

# Option 5 - v1r LAN TEDAPI MODE - Register RSA key for Powerwall 3 wired LAN access
python3 -m pypowerwall setup -v1r
```

### Local Setup - Option 1

The Tesla Powerwall, Powerwall 2 and Powerwall+ have a local LAN based Web Portal and API that you can use to monitor your Powerwall. It requires that you (or your installer) have the IP address (see scan above) and set up *Customer Login* credentials on your Powerwall Gateway. That is all that is needed to connect. 

The Powerwall 3 does not have a traditional Web Portal or API but you can access it via the cloud (see options 2 and 3), via the TEDAPI Wi-Fi access point (option 4), or via the LAN using v1r TEDAPI (option 5), wired or with the Powerwall 3 as a client of your home Wi-Fi.

Locally accessible extended device vitals metrics are available using the TEDAPI method (see options 4 and 5 below).

### FleetAPI Cloud Setup - Option 2

FleetAPI is the official Tesla API for accessing your Tesla products. This setup has some additional setup requirements that you will be prompted to do:

Step 1 - Tesla Partner Account - Sign in to Tesla Developer Portal and make an App Access Request: See [Tesla App Access Request](https://developer.tesla.com/request) - During this process, you will need to set up and remember the following account settings: 

   * CLIENT_ID - This will be provided to you by Tesla when your request is approved.
   * CLIENT_SECRET - Same as above.
   * DOMAIN - The domain name of a website you own and control.
   * REDIRECT_URI - This is the URL that Tesla will direct you to after you authenticate. This landing URL (on your website) will extract the GET variable `code`, which is a one-time use authorization code needed during the pyPowerwall setup. You can use https://pypowerwall.com/code or copy the code from [index.html](./tools/fleetapi/index.html) to your site and update REDIRECT_URI with that URL. Alternatively, you can just copy the URL from the 404 page during the authorization process (the code is in the URL).

Step 2 - Run the [create_pem_key.py](./tools/fleetapi/create_pem_key.py) script and place the **public** key on your website at the URL: https://{DOMAIN}/.well-known/appspecific/com.tesla.3p.public-key.pem

Step 3 - Run `python3 -m pypowerwall fleetapi` - The credentials and tokens will be stored in the `.pypowerwall.fleetapi` file.

### Cloud Mode - Option 3

> ✅ **WORKING AGAIN (v0.15.11+):** Tesla now requires HTTP/2 for `auth.tesla.com` token endpoints and `owner-api.teslamotors.com` API calls. Cloud Mode (Option 3) is functional again as of **pypowerwall v0.15.11** — earlier versions fail with `403 Forbidden` errors. Upgrade with `pip install --upgrade pypowerwall`. Setup now requires both an **Access Token (AT)** and **Refresh Token (RT)** — see the [auth documentation](pypowerwall/cloud/AUTH.md) for details. See [issue #323](https://github.com/jasonacox/pypowerwall/issues/323) and [Powerwall-Dashboard #779](https://github.com/jasonacox/Powerwall-Dashboard/issues/779) for full background.

The unofficial Tesla Owners API allows FleetAPI access (option 2) without having to set up a website and PEM key. Follow the directions given to you by running `python3 -m pypowerwall setup`. The credentials and site_id will be stored in `.pypowerwall.auth` and `.pypowerwall.site`.

If you need to authenticate on a machine without a display (e.g. a Raspberry Pi or remote server over SSH), use the `authtoken` command on your local machine to obtain both a refresh token (RT) and access token (AT), then paste them into the remote session:

```bash
# On your local machine (Mac/Windows/Linux with a display):
python3 -m pypowerwall authtoken

# Follow the Tesla login flow in the popup window.
# Copy both tokens (RT and AT) printed to the terminal.

# Then on the remote machine, run setup in headless mode and paste tokens when prompted:
python3 -m pypowerwall setup -headless
```

> ⚠️ **Windows and macOS Users:** Native Windows Python bundles an OpenSSL build whose TLS 1.3 ClientHello fingerprint is rejected by Tesla during the PKCE token exchange. The token comes back "tainted" — `setup` and `register` fail with `403 Forbidden` on `owner-api.teslamotors.com`. Python on macOS does the same (seen with Homebrew Python 3.14 + OpenSSL 3.6). **pypowerwall automatically caps TLS to 1.2 on Windows (v0.16.1+) and on macOS (v0.23.1+)** to avoid this. If you still see 403 errors on Windows, use one of these alternatives:
> * **[tesla_auth](https://github.com/adriankumpf/tesla_auth/releases) desktop app** — generates RT+AT tokens on Windows without Python TLS issues. Copy both tokens and use `setup -headless`.
> * **Full Linux VM** (e.g. Hyper-V Ubuntu) — not WSL2, which lacks the GTK/WebKit stack needed for the WebView login window.
> * **Another machine** (Mac, Linux, RPi) — run `authtoken` there and paste the tokens into `setup -headless` on Windows.
>
> See [issue #350](https://github.com/jasonacox/pypowerwall/issues/350) for full background.

> 💡 **Alternative:** The [tesla_auth](https://github.com/adriankumpf/tesla_auth/releases) desktop app (Mac/Windows/Linux) can also generate tokens. For iOS users, the [Auth app for Tesla](https://apps.apple.com/us/app/auth-app-for-tesla/id1552058613) provides tokens directly on-device.

### TEDAPI Mode - Option 4

With version v0.10.0+, pypowerwall can access the TEDAPI endpoint on the Gateway over **Wi-Fi**. This API offers additional metrics related to string data, voltages, and alerts. You will need the Gateway Wi‑Fi password (found on the QR sticker on the Powerwall Gateway) and network access to the gateway's TEDAPI address `192.168.91.1` (directly via the Gateway’s Wi‑Fi AP, via a static route from your LAN, or through a transparent Wi‑Fi bridge).

#### Full vs Hybrid TEDAPI

Option 4 operates in two sub-modes depending on which credentials you provide:

* **Full TEDAPI** — Set only `gw_pwd` (leave `password` empty). Uses the full Gateway Wi‑Fi password for HTTP Basic Auth directly to the TEDAPI protobuf endpoint. Works on PW2/+/3.
* **Hybrid TEDAPI** — Set both `password` (last 5 chars) and `gw_pwd`. The customer password authenticates via `/api/login/Basic` for standard JSON API access, while `gw_pwd` enables TEDAPI for supplemental vitals data (string voltages, per‑device alerts, etc.). Useful on PW2/+ where the customer API provides data that TEDAPI does not.
  * When `host` is `192.168.91.1` (or `192.168.91.1:443`), TEDAPI uses that address.
  * When `host` is the gateway's LAN/local-API address, set `wifi_host` (proxy: `PW_WIFI_HOST`) to the gateway Wi‑Fi address or the LAN address of a transparent bridge forwarding to `192.168.91.1:443` (for example an ESP32 Wi‑Fi bridge).

#### Network Requirements (Wi-Fi)

Your machine (or a transparent bridge it connects to) must be able to reach `192.168.91.1`. Options:
* Connect directly to the Gateway’s Wi‑Fi access point
* Add a static route from your LAN through the Gateway’s home-network IP (see examples below)
* For hybrid mode, use a transparent Wi‑Fi bridge forwarding to `192.168.91.1:443`: set `host` to the gateway’s LAN address and `wifi_host` (proxy: `PW_WIFI_HOST`) to the bridge’s LAN address

> **Note:** Some firmware versions (25.10.0+) may block routed access to 192.168.91.1. In that case, connect directly to the Gateway Wi‑Fi.

> **💡 PW3 Direct LAN Access:** Some users have reported success accessing TEDAPI by pointing `host` to the Powerwall 3’s home-network IP (the IP your router/DHCP assigns to the PW3 — whichever subnet your LAN uses, e.g. `192.168.1.x` or `10.0.x.x`) instead of the Gateway address `192.168.91.1`. This can work when the standard Gateway address is unreachable or rate-limited. Use the Gateway Wi‑Fi password as `gw_pwd`. ([Discussion #312](https://github.com/jasonacox/pypowerwall/discussions/312))

> ⚠️ **TEDAPI Limitations:** Grid charging and grid export work locally only in part. `get_grid_charging()` and `get_grid_export()` read the gateway's config, so they work in WiFi TEDAPI mode and v1r LAN mode. `set_grid_charging()` and `set_grid_export()` write that config, which needs v1r LAN mode (Option 5, see [LAN Control (v1r)](#lan-control-v1r)): in WiFi TEDAPI mode they log an error and return `None`. In Local and Hybrid modes all four log an error and return `None`. Cloud mode (Option 3) and FleetAPI (Option 2) support all four.

In the examples below, change **192.168.0.100** to the IP address of the Powerwall Gateway (or Inverter) on your LAN. Also, the **onlink** parameter may be necessary for Linux.

#### Linux Ubuntu and RPi
```bash
# Can add to /etc/rc.local for persistence
sudo ip route add 192.168.91.1 via 192.168.0.100 [onlink]
```

See `examples/network_route.py` for two different approaches to do this programmatically in Python.

#### macOS
```
sudo route add -host 192.168.91.1 192.168.0.100 # Temporary 
networksetup -setadditionalroutes Wi-Fi 192.168.91.1 255.255.255.255 192.168.0.100 # Persistent
```

#### Windows - Using the persistence flag - Administrator Shell
```
route -p add 192.168.91.1 mask 255.255.255.255 192.168.0.100
```

#### Windows Subsystem for Linux (WSL 2–specific)
Follow the instructions for Linux, but you must edit (from the host Windows OS) `%USERPROFILE%\.wslconfig` and add the following settings:
```
[wsl2]
networkingMode=mirrored
```

```bash
# Test WiFi TEDAPI
python3 -m pypowerwall tedapi -gw_pwd ABCDEXXXXX

# Test v1r LAN TEDAPI
python3 -m pypowerwall tedapi -host 10.42.1.40 -v1r -gw_pwd ABCDEXXXXX \
   -rsa_key_path /path/to/tedapi_rsa_private.pem

# Show the gateway's network status (Wi-Fi, Ethernet, cellular) and exit.
# Add -details for MAC, IPv4 settings and Wi-Fi SSID. With only -gw_pwd this
# needs the Gateway Wi-Fi address (192.168.91.1). On a Powerwall 3 it also
# works on the home LAN address with the -v1r options above; a Powerwall 2
# answers it over Gateway Wi-Fi only.
python3 -m pypowerwall tedapi -gw_pwd ABCDEXXXXX -network

# List the keys paired with the gateway (Wi-Fi TEDAPI or v1r)
python3 -m pypowerwall tedapi -gw_pwd ABCDEXXXXX -clients
```

#### TEDAPI Troubleshooting

- Connection refused/timeout: Ensure you’re connected to the Powerwall’s Wi‑Fi or have a working route to 192.168.91.1. Some firmware versions (25.10.0+) block routing; connect directly to the PW Wi‑Fi.
- Auth failures: Use the Gateway Wi‑Fi password from the QR label as `gw_pwd` (case‑sensitive). Customer portal passwords do not work for TEDAPI.
- TLS/certificate warnings: TEDAPI uses a self‑signed cert; most tools need `--insecure` (curl) or `verify=False` (requests). Use only on trusted networks.
- Hybrid mode quirks (PW2/+): If both customer `password`/`email` and `gw_pwd` are provided, TEDAPI data augments local APIs; try removing customer creds if you only need TEDAPI.
- PW3 unreachable or rate-limited (429): Try the alternate PW3 address — if `192.168.91.1` is blocked or returns 429, try the PW3's home-network IP assigned by your router; if the home-network IP is rate-limited, try `192.168.91.1` instead. Either interface may respond to TEDAPI depending on firmware. See [Discussion #312](https://github.com/jasonacox/pypowerwall/discussions/312).
- QNAP/Appliance routing: Static routes from shell may be ignored; use the appliance’s network control panel to add a persistent host route.

### v1r LAN TEDapi Setup - Option 5 (Powerwall 3 Wired LAN)

The Powerwall 3 exposes endpoints on the **wired LAN** (the vendor/third-party Ethernet port) that provide local access to Powerwall data without needing Wi-Fi access to `192.168.91.1`. This is especially useful for always-on monitoring setups. On firmware that answers on the home LAN address, the Powerwall 3's Wi-Fi client address works as well (see Network Requirements below).

Option 5 has two sub-modes:

* **Basic LAN** — Uses `/api/login/Basic` for a Bearer token + standard JSON API endpoints. No FleetAPI setup or RSA keys needed. Provides core power/battery/grid data (3 endpoints).
* **Full v1r** — Uses RSA-4096 signed protobuf messages to the `/tedapi/v1r` endpoint. Requires one-time FleetAPI key registration. Provides full data access (config, firmware, vitals, strings, components) equivalent to Wi-Fi TEDAPI.

#### Network Requirements (Wired LAN)

The Powerwall 3 gateway has a wired Ethernet port on the TEG (Tesla Energy Gateway) unit that operates on an internal vendor subnet — typically `10.42.1.0/24` or `10.45.1.0/24`. This is **not** your home LAN IP.

> **⚠️ DHCP Required:** The Powerwall 3 does **not** have a static IP address on the vendor subnet. It relies on DHCP to obtain an IP. You must run a DHCP server on the vendor subnet (e.g., `dnsmasq` or your Linux NAT router) that hands out addresses in the `10.42.1.x` or `10.45.1.x` range. Without a DHCP server, the Powerwall will not get an IP and the wired LAN endpoints will be unreachable.

To reach this subnet you need a Layer 2 connection to the TEG Ethernet port:
* **SPAN panel** — Provides this natively; the SPAN connects to the TEG Ethernet and bridges it to your home network
* **Network bridge** — A Linux bridge (e.g., `br-tap`) joining the TEG Ethernet interface to your LAN
* **Direct cable** — Ethernet cable from your machine to the TEG port (you will need a static IP on the 10.42.1.x subnet)
* **VLAN** — Managed switch with a VLAN that includes the TEG port

> **Important:** The v1r/Basic LAN endpoints listen on the vendor subnet (10.42.1.x). On many units, requests to the Powerwall’s home LAN IP will not reach these endpoints. Use `ping 10.42.1.x` to verify connectivity before configuration.
>
> Some units answer v1r on their home LAN address as well. Two UK Powerwall 3 units on firmware 26.x returned full config and vitals at their home LAN IP with no vendor-subnet route, VLAN or bridge (see [#354](https://github.com/jasonacox/pypowerwall/issues/354)). Try the home LAN address first; set up the vendor subnet only if it does not answer.
>
> The Wi-Fi client address works too. A Powerwall 3 with a Backup Gateway 2 (firmware 26.34.2) that is on the home network both by Ethernet and as a client of the home Wi-Fi answered v1r on each of its two home LAN addresses, with the same DIN and the same data: config, vitals and the native `/api/meters/aggregates` (see [#387](https://github.com/jasonacox/pypowerwall/issues/387)). This is the Powerwall 3 joined to your home Wi-Fi, not its own `192.168.91.1` access point.

#### Basic LAN Access (No RSA Key Required)

If you only need core power, battery, and grid data over the wired LAN, you can use the standard local mode without RSA key registration. This uses the same `/api/login/Basic` endpoint that the Tesla app uses:

```python
import pypowerwall

pw = pypowerwall.Powerwall(
    host="10.42.1.40",                # Powerwall wired LAN IP (vendor subnet)
    password="XXXXX",                 # Customer password (last 5 of GW password)
    email="user@example.com",
    timezone="America/Los_Angeles"
)

# Basic power data available without RSA:
print(pw.power())       # {site, solar, battery, load} in watts
print(pw.level())       # Battery percentage
print(pw.grid_status()) # Grid connection status
```

This gives you the three core endpoints: `/api/meters/aggregates`, `/api/system_status/soe`, and `/api/system_status/grid_status`. Most other `/api/*` endpoints return 404 on the wired LAN. For full access to vitals, strings, firmware, components, and device-level data, use Full v1r mode below.

##### Getting a Bearer Token (curl / shell)

You can also access these endpoints directly without pypowerwall using a Bearer token:

```bash
# Get a Bearer token using the customer password (last 5 chars of GW password)
TOKEN=$(curl -sk -X POST https://10.0.1.50/api/login/Basic \
  -H 'Content-Type: application/json' \
  -d '{"username":"customer","password":"XXXXX","email":"user@example.com","force_sm_off":false}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['token'])")

# Power data (solar, battery, grid, load)
curl -sk -H "Authorization: Bearer $TOKEN" https://10.0.1.50/api/meters/aggregates

# Battery level (state of energy)
curl -sk -H "Authorization: Bearer $TOKEN" https://10.0.1.50/api/system_status/soe

# Grid connection status
curl -sk -H "Authorization: Bearer $TOKEN" https://10.0.1.50/api/system_status/grid_status
```

**Note:** The token is also returned in the response cookies (`AuthCookie` and `UserRecord`).

#### Full v1r LAN Access (RSA Key Required)

With an RSA key registered via `v1r_register.py`, you get full TEDapi access over the wired LAN — equivalent to what was previously only available over Wi-Fi:

> **Note:** The easiest way to register is using the Tesla Owner API (no developer app required) — just sign in with your Tesla account. Run `python -m pypowerwall register` and select option 1. If you already have FleetAPI set up (Option 2), you can also use those credentials by selecting option 2.

##### Requirements

1. **Network access** to the Powerwall 3: its home LAN address, wired or Wi-Fi client, or the gateway vendor subnet (see Network Requirements above)
2. **RSA-4096 key pair** registered with the Powerwall via Tesla Owner API or Fleet API
3. **Gateway password** (`gw_pwd` — from the QR sticker on the gateway; the last 5 characters are auto-derived for login). With a Backup Gateway 2, use the password on the **Powerwall 3's** QR label: the Backup Gateway 2 label password gets a 401.

##### RSA Key Registration

Use `v1r_register.py` (or `python -m pypowerwall register` after pip install) to generate and register an RSA-4096 key pair with the Powerwall:

```bash
python3 v1r_register.py
```

When prompted, select the registration method:
- **Option 1 — Tesla Owner API** (recommended): Just sign in with your Tesla account. No developer app needed.
- **Option 2 — Tesla Fleet API**: Requires a registered developer application (CLIENT_ID, CLIENT_SECRET, REDIRECT_URI).

The script will then:
1. Generate an RSA-4096 key pair (saves private key to `tedapi_rsa_private.pem`)
2. Walk you through Tesla OAuth to authorize the registration
3. Register the public key with the Powerwall
4. Prompt you to give the physical proof on the unit (if not auto-verified)

The registered key sits in a verification window of about 10 minutes. Within that window, switch the Powerwall 3 On/Off switch (on the left side of the unit, under the red rapid-shutdown flap) **OFF for about 15 seconds, then back ON**. It is a small black rocker with a grey lockout tab, next to a red RAPID SHUTDOWN label. It is **not** the large red rotary knob on the right side: on units that have one, that knob is the solar DC isolator. Turning it off only stops solar production, while the battery keeps running, and the key is not verified. Do not leave it off until the unit powers down: the gateway then drops off the network for several minutes and the window closes before it can report. A 2 second flick is debounced and does nothing. On some units toggling one AC breaker also works. The script polls for confirmation and shows whether the key was authorized; on one unit the key read VERIFIED 62 seconds after the registration call. On a Powerwall 3 with a Backup Gateway 2 (firmware 26.34.2) it read VERIFIED about 3 minutes after the registration call, within 30 seconds of the switch going back ON.

**Powerwall 2:** v1r key registration also works on Powerwall 2 systems. It was confirmed on two Backup Gateway 1 sites, each with four Powerwall 2 units, on firmware 26.34.0 and 26.18.3 ([#409](https://github.com/jasonacox/pypowerwall/discussions/409)). The prompt describes the Powerwall 3 procedure. On Powerwall 2 the physical proof is the external On/Off switch on one Powerwall 2 unit, turned **OFF for about 15 seconds, then back ON**. The Gateway's reset button was not involved. On the first site the key had stayed in state 1 on repeated checks before the switch, and read state 3 (`VERIFIED`) on the first check after it. On the second it read `VERIFIED` 2 minutes 20 seconds after the registration call.

##### Key States

The gateway reports one of these states for the key. The values match `tesla_fleet_api.const.AuthorizedClientState`.

| State | Meaning | What to do |
|---|---|---|
| 1 | `PENDING_VERIFICATION` | Registered. Give the physical proof within the window. |
| 2 | `PENDING_VERIFICATION_TIMEOUT` | The window closed. This key cannot reach 3. Run the tool again: re-registering the **same** public key reopens the window. No new key pair is needed. |
| 3 | `VERIFIED` | Ready for use. |
| 4 | `REMOVED` | The key was removed from the gateway. |

To see every key paired with your gateway and its state, run `python -m pypowerwall tedapi -gw_pwd ABCDEXXXXX -clients` (add `-details` for descriptions and public keys), or call `pw.authorized_clients()`. Over v1r, `current_key` marks the key you are connected with. A stale key (for example one stuck in state 2) can be removed over v1r with `-remove_client <fingerprint prefix>`, which shows the matching client before asking, or `pw.remove_authorized_client(...)`. Removing the key you are connected with is refused (the Python API allows it with `allow_current_key=True`).

State 2 is a timeout, not a stage between 1 and 3. Every "1 → 2" seen after a breaker toggle is the window expiring, not the toggle being noticed. Thanks to [@LAE1990](https://github.com/LAE1990) for working this out on UK Powerwall 3 units, firmware 26.x ([#354](https://github.com/jasonacox/pypowerwall/issues/354)).

**Note (Fleet API only):** Tesla Fleet API requires your application’s public key to be served at `https://{DOMAIN}/.well-known/appspecific/com.tesla.3p.public-key.pem`. A Cloudflare Worker or any static web host can serve this file.

##### Full v1r Python Example

```python
import pypowerwall

pw = pypowerwall.Powerwall(
    host="10.42.1.40",                         # Powerwall wired LAN IP (vendor subnet)
    gw_pwd="ABCDEXXXXX",                       # Full gateway password (last 5 auto-derived)
    email="user@example.com",
    timezone="America/Los_Angeles",
    rsa_key_path="/path/to/tedapi_rsa_private.pem"  # RSA key from v1r_register.py
)

# All standard methods work over v1r:
print(pw.level())       # Battery percentage
print(pw.power())       # {site, solar, battery, load} in watts
print(pw.solar())       # Solar power in watts
print(pw.battery())     # Battery power in watts
print(pw.grid())        # Grid power in watts
print(pw.load())        # Load power in watts
print(pw.version())     # Firmware version
print(pw.vitals())      # Per-device vitals (PVAC, PVS, TEPOD, PINV, etc.)
print(pw.strings())     # Solar string data
print(pw.alerts())      # Active device alerts
print(pw.network_status())  # Gateway Wi-Fi / Ethernet / cellular status and signal strength

# API polling:
pw.poll('/api/meters/aggregates')              # Detailed meter data
pw.poll('/api/system_status/soe')              # Battery state of energy
pw.poll('/api/system_status/grid_status')      # Grid connection status
pw.poll('/api/system_status')                  # Full system status
pw.poll('/api/site_info')                      # Site configuration
pw.poll('/api/operation')                      # Operation mode
```

#### v1r Docker Proxy Setup

For always-on monitoring (e.g., with [Powerwall-Dashboard](https://github.com/jasonacox/Powerwall-Dashboard)), configure the proxy container with these environment variables:

```env
PW_HOST=10.42.1.40                  # Powerwall wired LAN IP (vendor subnet)
PW_GW_PWD=ABCDEXXXXX                # Full gateway password (last 5 auto-derived for login)
PW_TIMEZONE=America/Los_Angeles
PW_RSA_KEY_PATH=/app/.auth/tedapi_rsa_private.pem
```

Mount the RSA private key into the container at the path specified by `PW_RSA_KEY_PATH`.

> **Tip:** You no longer need to set both `PW_PASSWORD` and `PW_GW_PWD`. Just set `PW_GW_PWD` with the full gateway password — the last 5 characters are automatically used for `/api/login/Basic` authentication. Setting `PW_PASSWORD` explicitly still works for backward compatibility.

#### Password Configuration

pyPowerwall accepts the gateway password via `PW_GW_PWD` (the full password from the QR sticker). When v1r mode needs the 5-character customer password for `/api/login/Basic`, it is automatically derived from the last 5 characters of `PW_GW_PWD`. You can still set `PW_PASSWORD` explicitly for backward compatibility.

| Mode | `PW_GW_PWD` | `PW_PASSWORD` | `PW_RSA_KEY_PATH` | `PW_HOST` |
|------|:-----------:|:-------------:|:------------------:|:---------:|
| Option 4 full (WiFi) | required | — | — | 192.168.91.1 |
| Option 4 hybrid (WiFi) | required | required | — | 192.168.91.1 (or `:443`), or gateway LAN IP + `PW_WIFI_HOST` |
| Option 5 basic (LAN) | — | required | — | vendor subnet IP |
| Option 5 v1r (LAN) | required | auto-derived | required | vendor subnet IP |
| Option 1 local API | — | required | — | any |

#### v1r Feature Parity

| Feature | WiFi TEDapi (mode 4) | v1r LAN (mode 5) |
|---------|:--------------------:|:-----------------:|
| Config (site info, batteries) | Yes | Yes |
| Firmware version | Yes | Yes |
| Power (solar/battery/grid/load) | Yes | Yes |
| Battery level (%) | Yes | Yes |
| Grid status | Yes | Yes |
| Site info & operation mode | Yes | Yes |
| Per-device vitals (PVAC/PINV/POD) | Yes | Yes |
| Component queries (PCH/BMS/HVP) | Yes | Yes |
| Solar string data | Yes | Yes |
| Multi-PW follower queries | Yes | With `wifi_host` ([below](#v1r-wifi-fallback)) |
| LAN control (reserve/mode/grid) | No | Yes |

#### v1r WiFi Fallback

Set `wifi_host` (proxy: `PW_WIFI_HOST`) together with `gw_pwd` (`PW_GW_PWD`) to give v1r mode a second route to the gateway: its WiFi TEDAPI access point (normally `192.168.91.1`). pyPowerwall uses it in three ways:

* **Follower Powerwalls** — v1r reaches only the leader, so follower queries always go over the WiFi host. Without `wifi_host`, per-Powerwall data covers only the leader, while site-level data (power, capacity) still covers every Powerwall. Wired v1r has no other route to a follower: as tested on sites with two Powerwall 3s (#478), a follower accepts the v1r handshake on its own address but returns no data, and the leader answers follower-addressed queries with its own data.
* **Failover (default)** — after 3 consecutive wired-LAN failures, the leader's queries move to the WiFi host. A request the gateway answers with a request-level fault (for example a Powerwall 2 timing out on `network_status()`) is not a LAN failure. The LAN is retried after 8 minutes, then at doubling intervals up to about 2 hours, and traffic moves back on the first successful retry. If the LAN is already down when pyPowerwall starts, it starts on the WiFi host.
* **Signed WiFi-v1r failover (opt-in)** — `wifi_v1r_fallback=True` gives the leader a second signed `TEDAPIv1r` transport on `wifi_host`, selected only after the LAN failover is tripped. It is the only leader transport then: config reads/writes, TEGMessages (max backup/backup events), islanding and native `/api/*` reads (`/api/meters/aggregates`) use it, with the same signed request/response shape and 401/403 re-login behavior as LAN v1r, and no fallback to the legacy WiFi TEDAPI path. If signed WiFi-v1r does not answer, that read returns `None` (the next call tries signed WiFi-v1r again) and writes are not dispatched. The read-only `wifi_v1r_ready()` probe gates writes; a dispatched attempt is final. Default `False`.

Without a `wifi_host` there is nothing to fail over to: every request tries the wired LAN, and data resumes as soon as it answers.

To pin the transports (for example, a script that tests which paths work), turn failover off (proxy: `PW_FAILOVER=no`). The leader then always uses the LAN and followers the WiFi host; a failed request returns `None` instead of being rerouted, and `connect()` no longer falls back to FleetAPI or Cloud mode:

```python
pw = pypowerwall.Powerwall(host="10.42.1.40", gw_pwd="ABCDEFGHIJ",
                           rsa_key_path="tedapi_rsa_private.pem",
                           wifi_host="192.168.91.1", failover=False)
```

The proxy `/health` endpoint reports the active transports (e.g., `v1r_lan + wifi_tedapi`) and, under `transports.v1r_lan`, whether the leader has failed over to WiFi (`failed_over`) and when the LAN is retried next (`lan_retry_in_seconds`). The mode string reflects what's active (e.g., `Local (v1r+wifi+control)`).

#### LAN Control (v1r)

In v1r mode, pyPowerwall can control the Powerwall directly over the wired LAN without requiring cloud access. Control commands are sent as config updates via the v1r filestore `updateFileRequest` mechanism (read-modify-write with optimistic locking).

Supported control operations:

| Control | Method | Values |
|---------|--------|--------|
| Backup reserve | `set_reserve(level)` | 0-100 (percentage) |
| Operation mode | `set_mode(mode)` | `self_consumption`, `backup` |
| Grid charging | `set_grid_charging(enable)` | `True` / `False` |
| Grid export | `set_grid_export(mode)` | `battery_ok`, `pv_only`, `never` |
| Timed battery power (**use at your own risk; could void your warranty**) | `dispatch_battery_power(power_watts, duration_seconds)` | Positive W discharge, negative W charge; 1-86400 seconds |
| Resume battery operation | `resume_battery_operation()` | Release the active dispatch |

Battery dispatch uses a signed TEG command rather than a configuration write.
Zero watts requests zero battery power. A new dispatch replaces both the power
and timer; at expiry the gateway resumes its configured operating mode.
`resume_battery_operation()` releases it early. Neither command writes the
backup reserve setting, tariff or `config.json`, or cancels manual backup
events, but a running dispatch ignores the reserve and export settings (see
the warning below).
Use short durations (for example 30 seconds) and renew as needed. The reply
acknowledges acceptance; check `pw.power()` to observe actual battery power.
Gateway limits and firmware support still apply.

> **⚠️ WARNING: USE AT YOUR OWN RISK. IT COULD VOID YOUR WARRANTY.**
>
> `dispatch_battery_power()` takes direct control of your Powerwall's battery
> through an undocumented Tesla command. It is meant only for people who know
> what they are doing.
>
> **Battery dispatch could void or limit your Tesla Powerwall warranty.** The
> Powerwall warranty quoted in [#450](https://github.com/jasonacox/pypowerwall/issues/450) gives unlimited cycles only for
> solar self-consumption, time-based control and backup; any other use is
> limited to 37.8 MWh of total energy throughput. Check your warranty first.
>
> - A **discharge** overrides the backup reserve and the grid export setting.
>   It can drain the battery below your reserve, leaving you **without backup
>   power** if the grid goes down, and it can **export to the grid** even with
>   export set to `pv_only` or `never`, which may conflict with your utility
>   agreement. On a Powerwall 2 (Backup Gateway 1, firmware 26.34.0), a
>   discharge with the reserve at 100% and export `pv_only`/`never` still
>   exported, and the gateway raised `BackfeedLimited` and
>   `BatteryUnexpectedPower` alerts.
> - A **charge** can draw power from the grid at your current rate, and may
>   ignore the grid charging setting (not yet verified).
> - Behavior during a grid outage, and on firmware we haven't tested, is
>   unknown, and any Tesla firmware update could change it.
>
> **We have no idea whether incorrect use could damage your home, your
> Powerwall system or the grid.** pyPowerwall is provided "as is", without
> warranty of any kind (see the [MIT license](LICENSE)), and is not made or
> supported by Tesla. **By calling it, you accept these risks and full
> responsibility for the results.** Each accepted dispatch is logged at
> WARNING.

Observed on Powerwall 3 (v1r LAN; firmware 26.26.4 single unit, 26.26.11 two
units): discharge beyond the home load is exported to the grid (export
`battery_ok`), a charge setpoint charges from the grid when grid charging is
enabled, `0` W holds the battery idle while the home draws from the grid,
requests above 10,000 W discharge are rejected (status code 11), and mode,
reserve, grid charging and export settings are unchanged afterwards. Not yet
verified: behavior during a grid outage, charging with grid charging disabled,
and the reserve and export behavior above on Powerwall 3.

Thanks to [Teslemetry/tesla-protocol](https://github.com/Teslemetry/tesla-protocol)
for documenting the battery dispatch protobuf schema.

> **Cloud/FleetAPI Reserve Limit:** Tesla's cloud APIs enforce a maximum backup reserve of 80%. If you need to set the reserve above 80% (e.g., for a full charge before an outage), use the v1r LAN mode shown below. The `set` CLI will print a warning when you attempt to exceed 80% in cloud or FleetAPI mode.

```python
import pypowerwall

pw = pypowerwall.Powerwall(
    host="10.42.1.40",
    gw_pwd="ABCDEXXXXX",
    rsa_key_path="/path/to/tedapi_rsa_private.pem"
)

# Read current settings
print(pw.get_mode())            # "self_consumption"
print(pw.get_reserve())         # 20
print(pw.get_grid_charging())   # False
print(pw.get_grid_export())     # "pv_only"

# Set new values
pw.set_reserve(30)
pw.set_mode("backup")
pw.set_grid_charging(True)
pw.set_grid_export("battery_ok")

# Max backup (v1r only) - sets reserve to 100% for duration
pw.schedule_max_backup(3600)        # 1 hour
pw.cancel_max_backup()
print(pw.get_backup_events())       # {"manual_backup": {...}, "backup_events": [...]}

# Keys paired with the gateway (any TEDAPI mode); remove a stale one (v1r only)
print(pw.authorized_clients())      # {"clients": [{"fingerprint": "...", "state": "VERIFIED", ...}], ...}
pw.remove_authorized_client("1a2b3c4d")   # unique fingerprint prefix, listed base64 key or PEM

# Charge at 500 W for 30 seconds, then release early if needed
print(pw.dispatch_battery_power(-500, 30))  # {"power_watts": -500.0, "duration_seconds": 30}
print(pw.resume_battery_operation())       # {"resume_battery_operation": True}
```

For proxy usage, set `PW_CONTROL_SECRET` and use the `/control/*` endpoints — no cloud setup needed when using v1r mode:

```env
PW_HOST=10.42.1.40
PW_GW_PWD=ABCDEXXXXX
PW_RSA_KEY_PATH=/app/.auth/tedapi_rsa_private.pem
PW_CONTROL_SECRET=YourSecretToken
```

```bash
# Read settings
curl http://localhost:8675/control/mode
curl http://localhost:8675/control/reserve
curl http://localhost:8675/control/grid_charging
curl http://localhost:8675/control/grid_export
curl http://localhost:8675/control/max_backup

# Set values
curl -X POST -d "value=backup&token=$PW_CONTROL_SECRET" http://localhost:8675/control/mode
curl -X POST -d "value=30&token=$PW_CONTROL_SECRET" http://localhost:8675/control/reserve
curl -X POST -d "value=true&token=$PW_CONTROL_SECRET" http://localhost:8675/control/grid_charging
curl -X POST -d "value=pv_only&token=$PW_CONTROL_SECRET" http://localhost:8675/control/grid_export
curl -X POST -d "value=3600&token=$PW_CONTROL_SECRET" http://localhost:8675/control/max_backup
curl -X POST -d "value=cancel&token=$PW_CONTROL_SECRET" http://localhost:8675/control/max_backup
```

> **Note:** LAN control requires v1r mode (RSA key registered). Basic LAN mode (no RSA key) does not support control operations. WiFi TEDAPI (mode 4) does not support LAN control — use FleetAPI cloud control instead.

### FreeBSD Install

FreeBSD users can install from ports or pkg [FreshPorts](https://www.freshports.org/net-mgmt/py-pypowerwall):

Via pkg:
```bash
# pkg install net-mgmt/py-pypowerwall
```

Via ports:
```bash
# cd /usr/ports/net-mgmt/py-pypowerwall/ && make install clean
```

Note: pyPowerwall installation will attempt to install the required Python packages, including _requests_, _httpx[http2]_, _protobuf_ and _cryptography_ (see [requirements.txt](requirements.txt) for the full list). TeslaPy is bundled with pyPowerwall as a patched fork and is not installed separately.

## Programming with pyPowerwall

After importing pypowerwall, you simply create a handle for your Powerwall device 
and call functions to poll data. A simple example is below or see [example.py](example.py) for an extended version:

```python
import pypowerwall

# Optional: Turn on Debug Mode
# pypowerwall.set_debug(True)

# Select option you wish to use.
OPTION = 5

# Connect to Powerwall based on selected option
if OPTION == 1:
   # Option 1 - LOCAL MODE - Customer Login (Powerwall 2 and Powerwall+ only)
   password="password"
   email="email@example.com"
   host = "10.0.1.123"               # Address of your Powerwall Gateway
   timezone = "America/Los_Angeles"  # Your local timezone
   gw_pwd = None
   rsa_key_path = None

if OPTION == 2:
   # Option 2 - FLEETAPI MODE - Requires Setup (Powerwall & Solar-Only)
   host = password = email = ""
   timezone = "America/Los_Angeles"
   gw_pwd = None
   rsa_key_path = None

if OPTION == 3:
   # Option 3 - CLOUD MODE - Requires Setup (Powerwall & Solar-Only)
   host = password = ""
   email='email@example.com'
   timezone = "America/Los_Angeles"
   gw_pwd = None
   rsa_key_path = None

if OPTION == 4:
   # Option 4 - TEDAPI MODE - Requires access to Gateway (Powerwall 2, Powerwall+, and Powerwall 3)
   host = "192.168.91.1"
   gw_pwd = "ABCDEFGHIJ"
   password = email = ""
   timezone = "America/Los_Angeles"
   rsa_key_path = None
   # Uncomment the following for hybrid mode (Powerwall 2 and +)
   #password="password"
   #email="email@example.com"

if OPTION == 5:
   # Option 5 - v1r LAN TEDAPI MODE - Powerwall 3 wired LAN (requires RSA key registration)
   host = "10.0.1.50"                  # Powerwall wired LAN IP (vendor subnet)
   gw_pwd = "ABCDEXXXXX"              # Full gateway password from QR sticker (last 5 auto-derived)
   password = ""                       # Not needed — auto-derived from gw_pwd
   email = ""
   timezone = "America/Los_Angeles"
   rsa_key_path = "/path/to/tedapi_rsa_private.pem"  # From v1r_register.py

# Note on gw_pwd (Gateway Password)
# - `gw_pwd` is the full Gateway Wi‑Fi password printed on the QR label.
# - Used directly for TEDAPI HTTP Basic Auth in mode 4 (WiFi).
# - In v1r mode (mode 5), the last 5 characters are auto-derived for /api/login/Basic.
# - You only need to set `gw_pwd` — setting `password` separately is optional (backward compatible).
# - If you set `gw_pwd` and leave `password` empty, pyPowerwall will:
#     - Auto-enable full TEDAPI mode (mode 4) if no `rsa_key_path` is set.
#     - Auto-enable v1r mode (mode 5) if `rsa_key_path` is set (derives last 5 chars).
# - On Powerwall 2/+ you can set both `password`/`email` and `gw_pwd` for hybrid mode
#   that combines customer APIs with TEDAPI for supplemental vitals data.
#
# Note on rsa_key_path (v1r LAN TEDapi)
# - Only needed for Powerwall 3 wired LAN access (mode 5) with full protobuf data.
# - Requires RSA-4096 key pair registered via Tesla Owner API or Fleet API (see v1r_register.py).
# - Without rsa_key_path, basic LAN mode still works for core power/battery/grid data.

# Connect to Powerwall - auto_select mode (local, fleetapi, cloud, tedapi, v1r)
pw = pypowerwall.Powerwall(host, password, email, timezone, gw_pwd=gw_pwd,
                           rsa_key_path=rsa_key_path, auto_select=True)

# Some System Info
print("Site Name: %s - Firmware: %s - DIN: %s" % (pw.site_name(), pw.version(), pw.din()))
print("System Uptime: %s\n" % pw.uptime())

# Pull Sensor Power Data
grid = pw.grid()
solar = pw.solar()
battery = pw.battery()
home = pw.home()

# Display Data
print("Battery power level: %0.0f%%" % pw.level())  # Actual level including 5% Tesla reserve
print("Tesla app level: %0.0f%%" % pw.level(scale=True))  # Level as shown in Tesla App
print("Combined power metrics: %r" % pw.power())
print("")

# Display Power in kW
print("Grid Power: %0.2fkW" % (float(grid)/1000.0))
print("Solar Power: %0.2fkW" % (float(solar)/1000.0))
print("Battery Power: %0.2fkW" % (float(battery)/1000.0))
print("Home Power: %0.2fkW" % (float(home)/1000.0))
print("")

# Raw JSON Payload Examples
print("Grid raw: %r\n" % pw.grid(verbose=True))
print("Solar raw: %r\n" % pw.solar(verbose=True))

# Display Device Vitals
print("Vitals: %r\n" % pw.vitals())

# Display String Data
print("String Data: %r\n" % pw.strings())

# Display System Status (e.g. Battery Capacity)
print("System Status: %r\n" % pw.system_status())
```

### pyPowerwall Module Class and Functions 

```
 set_debug(True, color=True)

 Classes
    Powerwall(host, password, email, timezone, pwcacheexpire, timeout, poolmaxsize,
        cloudmode, siteid, authpath, authmode, cachefile, fleetapi, auto_select, retry_modes, gw_pwd,
        rsa_key_path, wifi_host, tedapi_api_version, tedapi_auth_mode, failover, wifi_v1r_fallback)

 Parameters
    host                      # Hostname or IP of the Tesla gateway; may include :port for non-standard HTTPS (e.g. 10.0.1.99:8443); default port is 443 if omitted
    password                  # Customer password for gateway
    email                     # (required) Customer email for gateway / cloud
    timezone                  # Desired timezone
    pwcacheexpire = 5         # Set API cache timeout in seconds
    timeout = 5               # Timeout for HTTPS calls in seconds
    poolmaxsize = 10          # Pool max size for HTTP connection reuse (persistent
                                connections disabled if zero)
    cloudmode = False         # If True, use Tesla cloud for data (default is False)
    siteid = None             # If cloudmode is True, use this siteid (default is None)
    authpath = ""             # Path to cloud auth and site files (default current directory)
    authmode = "cookie"       # "cookie" (default) or "token" - use cookie or bearer token for auth
    cachefile = ".powerwall"  # Path to cache file (default current directory)
    fleetapi = False          # If True, use Tesla FleetAPI for data (default is False)
    auto_select = False       # If True, select the best available mode to connect (default is False)
    retry_modes = False       # If True, retry connection to Powerwall
    gw_pwd = None             # Full gateway password from QR sticker; used for TEDAPI (mode 4)
                                and auto-derived (last 5 chars) for v1r login (mode 5)
    rsa_key_path = None       # Path to RSA-4096 private key for v1r LAN TEDapi (Powerwall 3)
    wifi_host = None          # WiFi TEDAPI host for follower fallback and signed v1r,
                                and for hybrid TEDAPI when host is not
                                192.168.91.1 (or 192.168.91.1:443)
    tedapi_api_version = "V2024_06"  # TEDAPI query/protobuf set: "V2024_06" (default,
                                #   legacy QueryType path) or "V2026_06" (pre-signed
                                #   GraphQL / bearer path)
    tedapi_auth_mode = "basic"  # How TEDAPI authenticates: "basic" (default) HTTP Basic
                                #   Auth to 192.168.91.1, which is only reachable over the
                                #   Gateway's Wi-Fi; or "bearer" to log in via
                                #   /api/login/Basic and wrap queries in an AuthEnvelope,
                                #   which also works over the wired LAN IP. Pair "bearer"
                                #   with V2026_06. Bearer works on solar-only gateways
                                #   but NOT Powerwall 2 or 3 — for PW3
                                #   wired access use v1r mode (rsa_key_path).
    failover = True            # v1r with wifi_host: after 3 LAN failures, move the
                                #   leader's queries to wifi_host; recover to LAN later.
                                #   False pins the configured transport.
    wifi_v1r_fallback = False  # Strict opt-in signed WiFi-v1r route after LAN failover:
                                #   all leader v1r reads/writes use wifi_host; no legacy
                                #   WiFi TEDAPI fallback. Reads return None if it fails;
                                #   writes are gated by wifi_v1r_ready().

 Functions
    connect(retry)            # Connect to Powerwall and select mode (retry=True to keep retrying)
    poll(api, jsonformat, raw, force)   # Return data from Powerwall API (dict by default, JSON string if jsonformat=True, bypass cache force=True)
    post(api, payload, din, jsonformat) # Send payload to Powerwall API (dict by default, JSON string if jsonformat=True)
    get_tariff(force)         # Return the current utility tariff (Cloud/FleetAPI; TEDAPI returns mock data)
    set_tariff(tou_settings)  # Update Time-of-Use tariff settings (Cloud/FleetAPI)
    level(scale)              # Return battery power level percentage (scale=False: actual level, scale=True: Tesla app level)
    power()                   # Return power data returned as dictionary
    site(verbose)             # Return site sensor data (W or raw JSON if verbose=True)
    solar(verbose):           # Return solar sensor data (W or raw JSON if verbose=True)
    battery(verbose):         # Return battery sensor data (W or raw JSON if verbose=True)
    load(verbose)             # Return load sensor data (W or raw JSON if verbose=True)
    grid()                    # Alias for site()
    home()                    # Alias for load()
    vitals(jsonformat)        # Return Powerwall device vitals (dict by default, JSON string if jsonformat=True)
    strings(jsonformat, verbose) # Return solar panel string data
    din()                     # Return DIN
    uptime()                  # Return uptime - string hms format
    version()                 # Return system version
    status(param)             # Return status (JSON) or individual param
    site_name()               # Return site name
    temps()                   # Return Powerwall Temperatures
    alerts()                  # Return array of Alerts from devices
    system_status(json)       # Returns the system status
    battery_blocks(json)      # Returns battery specific information merged from system_status() and vitals()
    grid_status(output_type)  # Return the power grid status, output_type="string" (default), "json", or "numeric"
                              #     - "string": "UP", "DOWN", "SYNCING"
                              #     - "numeric": -1 (Syncing), 0 (DOWN), 1 (UP)
                              #     - (the old `type` parameter is deprecated)
    is_connected()            # Returns True if able to connect and login to Powerwall
    get_reserve(scale)        # Get Battery Reserve Percentage
    get_mode()                # Get Current Battery Operation Mode
    set_reserve(level)        # Set Battery Reserve Percentage (cloud/FleetAPI max 80% - use v1r for higher)
    set_mode(mode)            # Set Current Battery Operation Mode
    get_time_remaining()      # Get the backup time remaining on the battery
    set_operation(level, mode, json)        # Set Battery Reserve Percentage and/or Operation Mode
    set_grid_charging(mode)   # Enable or disable grid charging (mode = True or False)
    set_grid_export(mode)     # Set grid export mode (mode = battery_ok, pv_only, never)
    get_grid_charging()       # Get the current grid charging mode
    get_grid_export()         # Get the current grid export mode
    schedule_max_backup(duration_seconds) # Schedule manual backup event (max backup / storm watch) - v1r mode only
    cancel_max_backup()       # Cancel the current manual backup event - v1r mode only
    dispatch_battery_power(power_watts, duration_seconds) # Timed battery power setpoint - v1r only, use at your own risk (could void your warranty)
    resume_battery_operation() # Release a battery power setpoint - v1r only
    get_backup_events()       # Get current backup events - v1r mode only
    authorized_clients(jsonformat, details) # Keys paired with the gateway and their state - TEDAPI modes
    remove_authorized_client(public_key, allow_current_key) # Remove a paired key - v1r only
    wifi_v1r_ready()          # Read-only probe for opt-in WiFi-v1r writes
    network_status(jsonformat, details) # Gateway Wi-Fi / Ethernet / cellular status and signal strength - TEDAPI modes only
    go_off_grid(confirm)      # Disconnect from the grid (open contactor) - requires confirm=True; cloud/FleetAPI or v1r mode
    reconnect_grid()          # Reconnect to the grid (close contactor) - cloud/FleetAPI or v1r mode
```

> ⚠️ **WARNING — Grid island control (`go_off_grid` / `reconnect_grid`) physically operates your home's grid contactor. Use with extreme care.** Going off-grid causes a brief transition (~30s solar dropout) and leaves your home running on battery + solar alone until you reconnect — if the battery depletes while islanded, your home loses power. Do not automate these commands without understanding the failure modes; test only when someone is present, and verify grid status after each command rather than assuming success. As of v0.17.3 these also work locally in v1r mode (PW3 wired LAN with RSA key) with no cloud dependency.

## Tools

The following are some useful tools based on pypowerwall:

* [Powerwall Proxy](proxy) - Use this caching proxy to handle authentication to the Powerwall Gateway and make basic read-only API calls to /api/meters/aggregates (power metrics), /api/system_status/soe (battery level) and many [others](https://github.com/jasonacox/pypowerwall/blob/main/proxy/API.md). This is useful for metrics gathering tools like telegraf to pull metrics without needing to authenticate. Because pyPowerwall is designed to cache the auth and high frequency API calls, this will also reduce the load on the Gateway and prevent crash/restart issues that can happen if too many sessions are created on the Gateway.

* [Powerwall Simulator](pwsimulator) - A Powerwall simulator to mimic the responses from the Tesla Powerwall Gateway. This is useful for testing purposes.

* [Powerwall Dashboard](https://github.com/jasonacox/Powerwall-Dashboard#powerwall-dashboard) - Monitoring Dashboard for the Tesla Powerwall using Grafana, InfluxDB, Telegraf and pyPowerwall.

## pyPowerwall Command Line Interface (CLI)

pyPowerwall includes a CLI for scanning your network, setting up cloud/gateway access, and querying or controlling your Powerwall.

```
Usage: PyPowerwall [-h] [-debug] [-authpath AUTHPATH]
                   {setup,login,authtoken,fleetapi,tedapi,register,scan,set,get,version,cloudcheck}
                   ...

PyPowerwall Module v0.15.13

Global options (apply to all commands):
  -debug              Enable debug output
  -authpath PATH      Override auth file directory (default: PW_AUTH_PATH env var)

Commands (run <command> -h for full usage):
  setup               Setup Tesla Cloud, Fleet API, or v1r LAN TEDAPI access
  login               [Deprecated] Use: setup
  authtoken           Get a Tesla Cloud refresh token (prints to stdout)
  fleetapi            [Deprecated] Use: setup -fleetapi
  tedapi              Test TEDAPI connection to Powerwall Gateway
  register            Register RSA key with Powerwall (for v1r LAN mode)
  scan                Scan local network for Powerwall gateway
  set                 Set Powerwall operating mode and reserve level
  get                 Get Powerwall settings and power levels
  version             Print version information
  cloudcheck          Diagnose cloud auth environment (-email EMAIL, -noconnect)
```

### Setup

```bash
# Install pyPowerwall if you haven't already
python -m pip install pypowerwall

# Option 1 — Scan network for Powerwall gateways (local mode)
python -m pypowerwall scan

# Option 2 — Setup Tesla Fleet API (official)
python -m pypowerwall setup -fleetapi

# Option 3 — Setup Tesla Cloud (Owners API)
python -m pypowerwall setup

# Option 4 — Test TEDAPI Wi-Fi connection
python -m pypowerwall tedapi -gw_pwd ABCDEXXXXX

# Option 5 — Register RSA key for v1r LAN TEDAPI (Powerwall 3 wired LAN)
python -m pypowerwall setup -v1r
```

### `get` — Read Powerwall Status

Returns settings and live power levels. Choose a connection mode or omit for auto-select.

**Connection mode flags** (mutually exclusive, all optional):

| Flag | Mode | Required credentials |
|------|------|----------------------|
| _(none)_ | Auto-select from available config | — |
| `-local` | Local Gateway API (PW2/+) | `-host`, `-password` (last 5 chars of the gateway password) |
| `-cloud` | Tesla Cloud (Owners API) | prior `setup` |
| `-fleetapi` | Tesla Fleet API | prior `setup -fleetapi` |
| `-tedapi` | TEDAPI Wi-Fi | `-gw_pwd` (host defaults to `192.168.91.1`) |
| `-v1r` | v1r LAN TEDAPI (PW3) | `-host`, `-gw_pwd`, RSA key |

```bash
# Auto-select (uses available config/credentials)
python -m pypowerwall get
python -m pypowerwall get -format json
python -m pypowerwall get -format csv

# Local gateway  (customer login: -password is the LAST 5 characters of the
# gateway/QR-sticker password -- NOT the full gateway password or Tesla app password)
python -m pypowerwall get -local -host 10.0.1.123 -password XXXXX

# Tesla Cloud
python -m pypowerwall get -cloud

# Tesla Fleet API
python -m pypowerwall get -fleetapi

# TEDAPI (Wi-Fi — needs access to 192.168.91.1)
python -m pypowerwall get -tedapi -gw_pwd ABCDEXXXXX

# v1r LAN TEDAPI (Powerwall 3 wired LAN)
python -m pypowerwall get -v1r -host 10.42.1.40 -gw_pwd ABCDEXXXXX \
    -rsa_key_path ./tedapi_rsa_private.pem

# TEDAPI query set and authentication (-tedapi; v1r takes -tedapi_api_version)
python -m pypowerwall get -tedapi -gw_pwd ABCDEXXXXX -tedapi_api_version V2026_06
python -m pypowerwall get -tedapi -host 10.0.1.50 -gw_pwd ABCDEXXXXX \
    -tedapi_api_version V2026_06 -tedapi_auth_mode bearer
```

`-tedapi_api_version` (`V2024_06` default, or `V2026_06`) and `-tedapi_auth_mode`
(`basic` default, or `bearer`) match the proxy's `PW_TEDAPI_API_VERSION` and
`PW_TEDAPI_AUTH_MODE`; see the proxy's TEDAPI notes for when each applies
(bearer works on solar-only gateways, not Powerwall 2 or 3). `set` accepts them
too.

**Which query set?** Keep the default `V2024_06` unless you need bearer mode. Both
sets are pre-signed query payloads, but only `V2024_06`'s signal queries take their
signal names as unsigned variables, so it is the only set pypowerwall can extend.
The signals it adds are `null` under `V2026_06`: Powerwall 3 temperatures, fans and
battery health (`BMS_*`), and the gateway start time and uptime in `/api/status`.
`V2026_06` is needed for bearer mode on solar-only gateways. Its signal names are
part of the signed text, so it returns only the signals its payloads already
request, including the PW3 inverter, rapid-shutdown and battery-aggregate signals.

Example output (`-format text`, the default):

```
pyPowerwall [0.15.13] - Get Powerwall settings using Local (v1r+wifi+control) mode.

  Site               Cox Power Plant
  Site ID            N/A
  DIN                1707000-11-M--TG1234567890TB
  Firmware           25.10.0
  Mode               self_consumption
  Reserve            20.0
  Battery Level      64.2
  Grid Status        UP
  Grid               12
  Home               5588.5
  Battery            1613
  Solar              3965
  Grid Charging      True
  Grid Export Mode   pv_only
  Time Remaining     N/A
  Temperatures
    TEPOD--1707000-11-M--TG1234567890TB   34.9
  Fans
    TEPINV--1707000-11-M--TG1234567890TB  PCH_FanSpeed_A=993, PCH_FanSpeed_B=1003, PCH_FanDuty_A=6.6, PCH_FanDuty_B=6.5
```

When the connection mode reports them (TEDAPI and v1r; local mode on firmware
with the vitals API), per-device temperatures and fan speeds are included after
the other metrics, keyed by device as in the proxy's `/temps` and `/fans`: nested
`temps`/`fans` objects in `-format json`, `temps.<device>` and
`fans.<device>.<signal>` columns in `-format csv`. Modes that don't report them
(cloud, Fleet API) print the same output as before.

### `set` — Control Powerwall

Accepts the same connection mode flags as `get`, plus control options:

```bash
# Set operating mode
python -m pypowerwall set -mode self_consumption
python -m pypowerwall set -mode backup
python -m pypowerwall set -mode autonomous

# Set battery reserve
python -m pypowerwall set -reserve 20

# Set reserve to current charge level
python -m pypowerwall set -current

# ⚠️ Cloud and FleetAPI modes limit backup reserve to 80% max.
# To set reserve above 80%, use v1r LAN mode:
python -m pypowerwall set -v1r -host 10.42.1.40 -gw_pwd ABCDEXXXXX \
    -rsa_key_path ./tedapi_rsa_private.pem -reserve 100

# Grid charging and export
python -m pypowerwall set -gridcharging on
python -m pypowerwall set -gridcharging off
python -m pypowerwall set -gridexport battery_ok
python -m pypowerwall set -gridexport pv_only
python -m pypowerwall set -gridexport never

# Combine multiple settings in one call
python -m pypowerwall set -mode self_consumption -reserve 20 -gridcharging off

# Use a specific connection mode with set
python -m pypowerwall set -v1r -host 10.42.1.40 -gw_pwd ABCDEXXXXX \
    -rsa_key_path ./tedapi_rsa_private.pem -mode backup -reserve 100
```

### `scan` — Find Powerwall Gateways

```bash
# Scan Network for Powerwalls
python -m pypowerwall scan
```

Example Output
```
pyPowerwall Network Scanner [0.15.13]
Scan local network for Tesla Powerwall Gateways

    Your network appears to be: 10.0.1.0/24

    Enter Network or press enter to use 10.0.1.0/24:

    Running Scan...
      Host: 10.0.1.16 ... OPEN - Not a Powerwall
      Host: 10.0.1.26 ... OPEN - Not a Powerwall
      Host: 10.0.1.36 ... OPEN - Found Powerwall 1232100-00-E--TG123456789ABG
      Done

Discovered 1 Powerwall Gateway
     10.0.1.36 [1232100-00-E--TG123456789ABG]
```

## Example API Calls

The following APIs are a result of help from other projects as well as my own investigation. 

* pw.poll('/api/system_status/soe') - Battery percentage (JSON with float 0-100)

   ```json
   {"percentage":40.96227949234631}
   ```

* pw.poll('/api/meters/aggregates') - Site, Load, Solar and Battery (JSON)

   ```json
   {
      "site": {
         "last_communication_time": "2021-11-22T22:15:06.590577619-07:00",
         "instant_power": -23,
         "instant_reactive_power": -116,
         "instant_apparent_power": 118.25819210524064,
         "frequency": 0,
         "energy_exported": 3826.313294918422,
         "energy_imported": 1302981.2128324094,
         "instant_average_voltage": 209.59546822390985,
         "instant_average_current": 5.4655000000000005,
         "i_a_current": 0,
         "i_b_current": 0,
         "i_c_current": 0,
         "last_phase_voltage_communication_time": "0001-01-01T00:00:00Z",
         "last_phase_power_communication_time": "0001-01-01T00:00:00Z",
         "timeout": 1500000000,
         "num_meters_aggregated": 1,
         "instant_total_current": 5.4655000000000005
      },
      "battery": {
         "last_communication_time": "2021-11-22T22:15:06.590178016-07:00",
         "instant_power": 1200,
         "instant_reactive_power": 0,
         "instant_apparent_power": 1200,
         "frequency": 59.997,
         "energy_exported": 635740,
         "energy_imported": 730610,
         "instant_average_voltage": 242.15000000000003,
         "instant_average_current": -28.6,
         "i_a_current": 0,
         "i_b_current": 0,
         "i_c_current": 0,
         "last_phase_voltage_communication_time": "0001-01-01T00:00:00Z",
         "last_phase_power_communication_time": "0001-01-01T00:00:00Z",
         "timeout": 1500000000,
         "num_meters_aggregated": 2,
         "instant_total_current": -28.6
      },
      "load": {
         "last_communication_time": "2021-11-22T22:15:06.590178016-07:00",
         "instant_power": 1182.5,
         "instant_reactive_power": -130.5,
         "instant_apparent_power": 1189.6791584288599,
         "frequency": 0,
         "energy_exported": 0,
         "energy_imported": 2445454.899537491,
         "instant_average_voltage": 209.59546822390985,
         "instant_average_current": 5.641820455472543,
         "i_a_current": 0,
         "i_b_current": 0,
         "i_c_current": 0,
         "last_phase_voltage_communication_time": "0001-01-01T00:00:00Z",
         "last_phase_power_communication_time": "0001-01-01T00:00:00Z",
         "timeout": 1500000000,
         "instant_total_current": 5.641820455472543
      },
      "solar": {
         "last_communication_time": "2021-11-22T22:15:06.594908129-07:00",
         "instant_power": 10,
         "instant_reactive_power": 0,
         "instant_apparent_power": 10,
         "frequency": 59.988,
         "energy_exported": 1241170,
         "energy_imported": 0,
         "instant_average_voltage": 241.60000000000002,
         "instant_average_current": 0.04132231404958678,
         "i_a_current": 0,
         "i_b_current": 0,
         "i_c_current": 0,
         "last_phase_voltage_communication_time": "0001-01-01T00:00:00Z",
         "last_phase_power_communication_time": "0001-01-01T00:00:00Z",
         "timeout": 1000000000,
         "num_meters_aggregated": 1,
         "instant_total_current": 0.04132231404958678
      }
   }
   ```

* pw.strings(jsonformat=True)

   ```json 
   {
      "A": {
         "Connected": true,
         "Current": 1.81,
         "Power": 422.0,
         "State": "PV_Active",
         "Voltage": 230.0
      },
      "B": {
         "Connected": false,
         "Current": 0.0,
         "Power": 0.0,
         "State": "PV_Active",
         "Voltage": -2.5
      },
      "C": {
         "Connected": true,
         "Current": 4.47,
         "Power": 892.0,
         "State": "PV_Active",
         "Voltage": 202.4
      },
      "D": {
         "Connected": true,
         "Current": 4.44,
         "Power": 889.0,
         "State": "PV_Active_Parallel",
         "Voltage": 202.10000000000002
      }
   }
   ```

* pw.temps(jsonformat=True)

   Powerwall 2 (thermal controller ambient):

   ```json
   {
      "TETHC--2012170-25-E--TGxxxxxxxxxxxx": 17.5,
      "TETHC--3012170-05-B--TGxxxxxxxxxxxx": 17.700000000000003
   }
   ```

   Powerwall 3 (hottest battery-pack reading per Powerwall 3 and expansion pack; full breakdown in `pw.vitals()`):

   ```json
   {
      "TEPOD--1707000-11-M--TGxxxxxxxxxxxx": 39.4,
      "TEPOD--1707000-11-M--TGyyyyyyyyyyyy": 39.2
   }
   ```

* pw.status(jsonformat=True)

   ```json
   {
      "din": "1232100-00-E--TGxxxxxxxxxxxx",
      "start_time": "2022-01-05 09:20:47 +0800",
      "up_time_seconds": "62h48m24.076725628s",
      "is_new": false,
      "version": "21.44.1 c58c2df3",
      "git_hash": "c58c2df39ec207708c4cde0c747db7cf31750f29",
      "commission_count": 8,
      "device_type": "teg",
      "sync_type": "v2.1",
      "leader": "",
      "followers": null,
      "cellular_disabled": false
   }
   ```
* pw.vitals(jsonformat=True)

   * Example Output: [here](https://github.com/jasonacox/pypowerwall/blob/main/docs/vitals-example.json)
   * Produces device vitals and alerts. For more information see [here](https://github.com/jasonacox/pypowerwall/tree/main/docs#devices-and-alerts).

* pw.grid_status(type="json")

   ```json
   {
    "grid_services_active": false,
    "grid_status": "SystemGridConnected"
   }
   ```
* pw.system_status(jsonformat=True)

   ```json
   {
    "all_enable_lines_high": true,
    "auxiliary_load": 0,
    "available_blocks": 2,
    "battery_blocks": [
        {
            "OpSeqState": "Active",
            "PackagePartNumber": "3012170-10-B",
            "PackageSerialNumber": "TG122xxx", 
            "Type": "",
            "backup_ready": true,
            "charge_power_clamped": false,
            "disabled_reasons": [],
            "energy_charged": 21410,
            "energy_discharged": 950,
            "f_out": 60.016999999999996,
            "i_out": 6.800000000000001,
            "nominal_energy_remaining": 13755,
            "nominal_full_pack_energy": 13803,
            "off_grid": false,
            "p_out": -370,
            "pinv_grid_state": "Grid_Compliant",
            "pinv_state": "PINV_GridFollowing",
            "q_out": -10,
            "v_out": 243.60000000000002,
            "version": "b0ec24329c08e4",
            "vf_mode": false,
            "wobble_detected": false
        },
        {
            "OpSeqState": "Active",
            "PackagePartNumber": "3012170-10-B",
            "PackageSerialNumber": "TG122yyy", 
            "Type": "",
            "backup_ready": true,
            "charge_power_clamped": false,
            "disabled_reasons": [],
            "energy_charged": 20460,
            "energy_discharged": 1640,
            "f_out": 60.016000000000005,
            "i_out": 3.6,
            "nominal_energy_remaining": 13789,
            "nominal_full_pack_energy": 13816,
            "off_grid": false,
            "p_out": -210,
            "pinv_grid_state": "Grid_Compliant",
            "pinv_state": "PINV_GridFollowing",
            "q_out": 20,
            "v_out": 243.20000000000002,
            "version": "b0ec24329c08e4",
            "vf_mode": false,
            "wobble_detected": false
        }
    ],
    "battery_target_power": -706,
    "battery_target_reactive_power": 0,
    "blocks_controlled": 2,
    "can_reboot": "Yes",
    "command_source": "Configuration",
    "expected_energy_remaining": 0,
    "ffr_power_availability_high": 11658,
    "ffr_power_availability_low": 194,
    "grid_faults": [
        {
            "alert_is_fault": false,
            "alert_name": "PINV_a006_vfCheckUnderFrequency",
            "alert_raw": 432374469357469696,
            "decoded_alert": "[{\"name\":\"PINV_alertID\",\"value\":\"PINV_a006_vfCheckUnderFrequency\"},{\"name\":\"PINV_alertType\",\"value\":\"Warning\"},{\"name\":\"PINV_a006_frequency\",\"value\":58.97,\"units\":\"Hz\"}]",
            "ecu_package_part_number": "1081100-22-U",
            "ecu_package_serial_number": "CN321365D2U06J",
            "ecu_type": "TEPINV",
            "git_hash": "b0ec24329c08e4",
            "site_uid": "1232100-00-E--TG120325001C3D",
            "timestamp": 1645733844019
        }
    ],
    "grid_services_power": 0,
    "instantaneous_max_apparent_power": 30690,
    "instantaneous_max_charge_power": 14000,
    "instantaneous_max_discharge_power": 20000,
    "inverter_nominal_usable_power": 11700,
    "last_toggle_timestamp": "2022-02-22T08:18:22.51778899-07:00",
    "load_charge_constraint": 0,
    "max_apparent_power": 10000,
    "max_charge_power": 10000,
    "max_discharge_power": 10000,
    "max_power_energy_remaining": 0,
    "max_power_energy_to_be_charged": 0,
    "max_sustained_ramp_rate": 2512500,
    "nominal_energy_remaining": 27624,
    "nominal_full_pack_energy": 27668,
    "primary": true,
    "score": 10000,
    "smart_inv_delta_p": 0,
    "smart_inv_delta_q": 0,
    "solar_real_power_limit": -1,
    "system_island_state": "SystemGridConnected"
   }
   ```

* pw.battery_blocks(jsonformat=True)

   ```json
   {  
      "TG122xxx": {
         "OpSeqState": "Active",
         "PackagePartNumber": "3012170-10-B",
         "THC_State": "THC_STATE_AUTONOMOUSCONTROL",
         "Type": "",
         "backup_ready": true,
         "charge_power_clamped": false,
         "disabled_reasons": [],
         "energy_charged": 21020,
         "energy_discharged": 880,
         "f_out": 60.016000000000005,
         "i_out": 2.7,
         "nominal_energy_remaining": 13812,
         "nominal_full_pack_energy": 13834,
         "off_grid": false,
         "p_out": -160,
         "pinv_grid_state": "Grid_Compliant",
         "pinv_state": "PINV_GridFollowing",
         "q_out": 20,
         "temperature": 21.799999999999997,
         "v_out": 243.9,
         "version": "b0ec24329c08e4",
         "vf_mode": false,
         "wobble_detected": false
      },
      "TG122yyy": {
         "OpSeqState": "Active",
         "PackagePartNumber": "3012170-10-B",
         "THC_State": "THC_STATE_AUTONOMOUSCONTROL",
         "Type": "",
         "backup_ready": true,
         "charge_power_clamped": false,
         "disabled_reasons": [],
         "energy_charged": 21020,
         "energy_discharged": 880,
         "f_out": 60.016000000000005,
         "i_out": 2.7,
         "nominal_energy_remaining": 13812,
         "nominal_full_pack_energy": 13834,
         "off_grid": false,
         "p_out": -160,
         "pinv_grid_state": "Grid_Compliant",
         "pinv_state": "PINV_GridFollowing",
         "q_out": 20,
         "temperature": 18.5,
         "v_out": 243.9,
         "version": "b0ec24329c08e4",
         "vf_mode": false,
         "wobble_detected": false
      }
   }
   ```


## Documentation

For detailed documentation, see the [Documentation Hub](docs/README.md).

### Quick Reference

* [Firmware Version History](docs/reference/firmware-history.md) - Complete history of Powerwall firmware versions and release notes
* [Device Information](docs/reference/devices.md) - Detailed information about Powerwall devices and alerts  
* [Alert Codes](docs/reference/alerts.md) - Comprehensive list of alert codes
* [Python API Reference](API.md) - Full API documentation

## Glossary

This is an unofficial list of terms that are seen in Powerwall responses and messages. 

* Site = Utility Grid
* Load = Home (think of it as the "load" that the battery or grid powers)
* instant_power = Current power (instant) - also called "true power" in wattage (W)
* instant_reactive_power = The dissipated power resulting from inductive and capacitive loads measured in volt-amperes reactive (VAR)
* instant_apparent_power = The combination of reactive and true power measure in volt-amperes (VA)
* energy_imported = kWh pulled from grid over a duration of time (since Powerwall commissioning it seems)
* energy_exported = kWh pushed to grid

### Support

There are several ways you can support this project.

* Submit ideas, issues, discussions and code! Thanks to our active community, the project continues to grow and improve. Your engagement and help is needed and appreciated.
* Tell others. If you find this useful, please share with others to help build our community.
* Help test the code. We need help testing the project on different platforms and systems. Report your finding and any suggestions to make it easier to better.
* Some of you have asked how you can contribute to help fund the project. This is work of love and a hobby. I'm not looking for financial help. However, if you are considering purchasing a Tesla Solar and/or Powerwall system, please take advantage of this code for a discount and I'll get a referral credit as well: https://www.tesla.com/referral/jason50054

## References

* Tesla Powerwall 2 – Local Gateway API documentation – https://github.com/vloschiavo/powerwall2
* TESLA PowerWall 2 Security Shenanigans – https://github.com/hackerschoice/thc-tesla-powerwall2-hack
* Powerwall Monitoring – https://github.com/mihailescu2m/powerwall_monitor
* Protocol Buffers (protobuf) Basics - https://developers.google.com/protocol-buffers/docs/pythontutorial
* Powerwall Dashboard - The project that started pypowerwall - https://github.com/jasonacox/Powerwall-Dashboard

# Acknowledgements

* [Tesla Energy](https://www.tesla.com/energy/design?referral=jason50054&redirect=no) - Tesla is not affiliated with this project but we want to thank the brilliant minds at Tesla for creating such a great system for solar home energy generation. Tesla and Powerwall are trademarks of Tesla, Inc.
* Tesla ([tesla.proto](tesla.proto)) Research and Credit to @brianhealey
* Status Functions - Thanks to @wcwong for contribution: system_status(), battery_blocks(), grid_status()
* Special thanks to the entire pypowerwall community for the great engagement, contributions and encouragement! See [RELEASE notes](https://github.com/jasonacox/pypowerwall/releases) for the ever growing list of improvements and contributors making this project possible.

## Other Tools and Similar Projects

* NetZero app - iOS and Android App for monitoring your System - https://www.netzeroapp.io/
* Python Tesla Powerwall API – https://github.com/jrester/tesla_powerwall
* GoTesla - go based Tesla API - https://github.com/bmah888/gotesla

## Contributors

<a href="https://github.com/jasonacox/pypowerwall/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=jasonacox/pypowerwall" />
</a>

## Citation

If you wish to cite this project, please use:

```bibtex
@software{pyPowerwall,
  author = {Cox, Jason A.},
  title = {pyPowerwall: Python API for Tesla Powerwall and Solar Energy Data.},
  year = {2023},
  publisher = {GitHub},
  journal = {GitHub repository},
  howpublished = {\url{https://github.com/jasonacox/pypowerwall}},
}
```
