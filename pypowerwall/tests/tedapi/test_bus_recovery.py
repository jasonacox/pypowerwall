"""Vitals without esCan.bus (gateway firmware 27.2.0 sends it as null): the same values
are requested as msa signals and put back where vitals() reads them.

The main check is a round trip on the recorded Powerwall 2 reply in fixtures/, which has
the bus: move its values to the msa components that carry them, drop the bus, and expect
the same vitals. A Powerwall+ inverter is added, as two sites on 27.2.0 have shown that
the gateway returns its PVAC_* and PVS_* signals on components with a serial.
"""
import copy
import json
import time
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from pypowerwall.tedapi import NO_BUS_RETRY, TEDAPI, _with_bus, tedapi_pb2
from pypowerwall.tedapi import queries as q
from pypowerwall.tedapi.queries import QueryRole
from pypowerwall.tests.unit.test_tedapi_cached_fetch import make_tedapi

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "pw2_device_controller_full.json")
                     .read_text(encoding="utf-8"))
CONFIG = {"vin": "1118431-00-L--GATEWAY_SERIAL"}
NAMES = q.BUS_MSA_SIGNAL_NAMES
SOLAR = "1538100-00-F--SOLAR_SERIAL"

PVAC = {"PVAC_Fout": 60.01, "PVAC_Pout": 3120, "PVAC_State": "PVAC_Active", "PVAC_Vout": 242.1,
        "PVAC_VL1Ground": 121.0, "PVAC_VL2Ground": 121.1,
        "PVAC_PVCurrent_A": 7.5, "PVAC_PVCurrent_B": 0.0, "PVAC_PVCurrent_C": 4.2, "PVAC_PVCurrent_D": 0.1,
        "PVAC_PVMeasuredVoltage_A": 301.5, "PVAC_PVMeasuredVoltage_B": 2.0,
        "PVAC_PVMeasuredVoltage_C": 250.0, "PVAC_PVMeasuredVoltage_D": 1.0}
PVS = {"PVS_SelfTestState": "PVS_SelfTestOff", "PVS_State": "PVS_GridSupporting", "PVS_vLL": 241.5,
       "PVS_StringA_Connected": True, "PVS_StringB_Connected": False,
       "PVS_StringC_Connected": True, "PVS_StringD_Connected": False}


def _signal(name, value):
    key = "boolValue" if isinstance(value, bool) else "textValue" if isinstance(value, str) else "value"
    return {"name": name, "value": None, "boolValue": None, "textValue": None, key: value}


def _leaves(node):
    for key, value in node.items():
        if isinstance(value, dict):
            yield from _leaves(value)
        else:
            yield key, value


def _with_solar():
    """The recording plus one Powerwall+ inverter, still with the bus."""
    data = copy.deepcopy(FIXTURE)
    part, serial = SOLAR.split("--")
    data["esCan"]["bus"]["PVAC"][0] = {"packagePartNumber": part, "packageSerialNumber": serial,
                                       "PVAC_Status": PVAC, "PVAC_Logging": PVAC}
    data["esCan"]["bus"]["PVS"][0] = {"PVS_Status": PVS}
    return data


def _without_bus(data):
    """``data`` as firmware 27.2.0 sends it, answering the NO_BUS query."""
    data = copy.deepcopy(data)
    bus, msa = data["esCan"]["bus"], data["components"]["msa"]
    data["esCan"]["bus"] = None

    def add(component, node):
        have = {s["name"] for s in component["signals"]}
        component["signals"] += [_signal(k, v) for k, v in _leaves(node) if k in NAMES and k not in have]

    gateway = next(c for c in msa if c["serialNumber"] == "GATEWAY_SERIAL" and c["signals"])
    add(gateway, {"a": bus["ISLANDER"], "b": bus["SYNC"]})
    gateway["signals"].append(_signal("ISLAND_GridConnected", True))
    for i in range(4):
        at = next(n for n, c in enumerate(msa) if c["serialNumber"] == f"MODULE_SERIAL_{i + 1}")
        add(msa[at], bus["PINV"][i])
        pod = {"partNumber": "", "serialNumber": f"MODULE_SERIAL_{i + 1}", "signals": []}
        add(pod, bus["POD"][i])
        msa.insert(at + 1, pod)
    part, serial = SOLAR.split("--")
    for family in ("PVAC", "PVS"):
        for node in bus[family]:
            live = node.get("packageSerialNumber") or node.get("PVS_Status") == PVS
            component = {"partNumber": part if live else "", "serialNumber": serial if live else "", "signals": []}
            add(component, node if live else {k: None for k in (PVAC if family == "PVAC" else PVS)})
            msa.append(component)
    return data


def _inverter(serial, family, **values):
    """One PVAC or PVS msa component as 27.2.0 sends it."""
    values = {**(PVAC if family == "PVAC" else PVS), **values}
    return {"partNumber": "1538100-00-F", "serialNumber": serial,
            "signals": [_signal(k, v) for k, v in values.items()]}


def _vitals(status):
    api = make_tedapi()
    with patch.object(TEDAPI, "get_config", return_value=copy.deepcopy(CONFIG)), \
            patch.object(TEDAPI, "get_device_controller", return_value=status):
        vitals = api.vitals()
    vitals.pop("VITALS")
    return vitals


FAILURES = [None, {}, {"esCan": {"bus": None}, "components": None}, TimeoutError("slow")]


class TestRoundTrip:
    @pytest.mark.parametrize("make", [lambda: copy.deepcopy(FIXTURE), _with_solar])
    def test_vitals_match_the_bus(self, make):
        data = make()
        before, after = _vitals(data), _vitals(_without_bus(data))
        assert set(after) == set(before)
        for device, block in before.items():
            for key, value in block.items():
                if key == "alerts":     # still only on the bus
                    continue
                assert after[device][key] == value, (device, key)

    def test_the_values_the_dashboard_lost(self):
        vitals = _vitals(_without_bus(_with_solar()))
        pvac, pvs = vitals[f"PVAC--{SOLAR}"], vitals[f"PVS--{SOLAR}"]
        assert (pvac["PVAC_Pout"], pvac["PVAC_PVCurrent_A"], pvac["PVAC_PVMeasuredVoltage_A"]) == (3120, 7.5, 301.5)
        assert pvac["PVAC_PVMeasuredPower_A"] == pytest.approx(7.5 * 301.5)
        assert (pvac["PVAC_PvState_A"], pvac["PVAC_PvState_B"]) == ("PV_Active", "PV_Disabled")
        assert (pvs["PVS_StringC_Connected"], pvs["PVS_vLL"]) == (True, 241.5)
        pod = vitals["TEPOD--1092170-05-J--PACKAGE_SERIAL_1"]
        assert (pod["POD_nom_energy_remaining"], pod["POD_nom_full_pack_energy"]) == (6041, 13234)
        sync = next(v for k, v in vitals.items() if k.startswith("TESYNC--"))
        assert (sync["ISLAND_VL1N_Main"], sync["ISLAND_FreqL1_Main"]) == (121.5, 59.97)
        assert sync["ISLAND_GridConnected"] == "ISLAND_GridConnected_Connected"


class TestIncompleteReplies:
    def test_unproven_pairing_leaves_battery_values_out(self):
        data = _without_bus(FIXTURE)
        msa = data["components"]["msa"]
        msa[:] = [c for c in msa if c["serialNumber"] != "MODULE_SERIAL_2"]
        vitals = _vitals(data)
        for n, part in ((1, "1092170-05-J"), (3, "1092170-05-J")):
            assert vitals[f"TEPOD--{part}--PACKAGE_SERIAL_{n}"]["POD_nom_energy_remaining"] is None
            assert vitals[f"TEPINV--{part}--PACKAGE_SERIAL_{n}"]["PINV_Pout"] is None

    def test_another_pvs_is_not_taken_for_the_inverters(self):
        data = _without_bus(_with_solar())
        data["components"]["msa"].insert(0, _inverter("OTHER", "PVS", PVS_vLL=111.0))
        vitals = _vitals(data)
        assert vitals[f"PVS--{SOLAR}"]["PVS_vLL"] == 241.5
        assert not any("OTHER" in device for device in vitals)

    def test_another_devices_meter_is_not_the_gateways(self):
        data = _without_bus(FIXTURE)
        before = _vitals(data)
        data["components"]["msa"].append({"partNumber": "x", "serialNumber": "REMOTE", "signals": [
            _signal("METER_X_CTA_I", 99.0), _signal("ISLAND_VL1N_Main", 99.0)]})
        assert _vitals(data) == before

    def test_inverter_without_values_is_left_out(self):
        data = _without_bus(FIXTURE)
        data["components"]["msa"].append({"partNumber": "x", "serialNumber": "SILENT",
                                          "signals": [_signal(name, None) for name in PVAC]})
        assert not any("SILENT" in device for device in _vitals(data))

    def test_missing_string_values_do_not_stop_vitals(self):
        data = _without_bus(_with_solar())
        for c in data["components"]["msa"]:
            c["signals"] = [s for s in c["signals"] if s["name"] not in ("PVAC_PVCurrent_A", "PVAC_PVCurrent_B")]
            for s in c["signals"]:
                if s["name"] == "PVAC_PVMeasuredVoltage_C":
                    s["value"] = None
        pvac = _vitals(data)[f"PVAC--{SOLAR}"]
        assert [pvac[f"PVAC_PVMeasuredPower_{x}"] for x in "ABC"] == [None, None, None]
        assert pvac["PVAC_Pout"] == 3120

    @pytest.mark.parametrize("controller", [None, {}, {"esCan": None}, {"esCan": {"bus": {}}}, FIXTURE])
    def test_left_alone_otherwise(self, controller):
        assert _with_bus(controller) is controller

    @pytest.mark.parametrize("components", [None, {}, {"msa": None}, {"msa": [None, {}]}])
    def test_no_components(self, components):
        assert _with_bus({"esCan": {"bus": None}, "components": components})["esCan"]["bus"]["PVAC"] == []


class TestSeveralInverters:
    """Two Powerwall+. The PVS of B has only string B connected."""
    A = [("A", "PVAC", {}), ("A", "PVS", {})]
    B_PVS = ("B", "PVS", {"PVS_StringA_Connected": False, "PVS_StringB_Connected": True, "PVS_vLL": 238.0})

    def _run(self, parts, solars=None):
        msa = [_inverter(serial, family, **values) for serial, family, values in parts]
        with patch.dict(CONFIG, {"solars": solars} if solars else {}):
            vitals = _vitals({"esCan": {"bus": None}, "components": {"msa": msa}})
        return {k.split("--")[0] + k[-1]: v for k, v in vitals.items()}

    @staticmethod
    def _strings(vitals, serial):
        return [vitals[f"PVAC{serial}"][f"PVAC_PvState_{x}"] for x in "ABCD"]

    def test_each_gets_its_own_strings_in_any_order(self):
        vitals = self._run([("A", "PVAC", {}), ("B", "PVAC", {}), self.B_PVS, ("A", "PVS", {})])
        assert (vitals["PVSA"]["PVS_vLL"], vitals["PVSB"]["PVS_vLL"]) == (241.5, 238.0)
        assert self._strings(vitals, "A") == ["PV_Active", "PV_Disabled", "PV_Active", "PV_Disabled"]
        assert self._strings(vitals, "B") == ["PV_Disabled", "PV_Active", "PV_Active", "PV_Disabled"]

    def test_a_missing_pvs_leaves_only_its_own_strings_unknown(self):
        vitals = self._run([("A", "PVAC", {}), ("B", "PVAC", {}), self.B_PVS])
        assert "PVSA" not in vitals and self._strings(vitals, "A") == [None] * 4
        assert vitals["PVSB"]["PVS_vLL"] == 238.0 and vitals["PVACA"]["PVAC_Pout"] == 3120

    def test_one_of_each_belong_together_whatever_the_serials(self):
        vitals = self._run([("A", "PVAC", {}), self.B_PVS])
        assert vitals["PVSA"]["PVS_vLL"] == 238.0

    def test_silent_components_do_not_mix_up_two_inverters(self):
        silent = [("A", "PVS", dict.fromkeys(PVS)), ("B", "PVAC", dict.fromkeys(PVAC))]
        vitals = self._run([("A", "PVAC", {}), self.B_PVS] + silent)
        assert "PVSA" not in vitals and self._strings(vitals, "A") == [None] * 4

    def test_a_repeated_component_does_not_blank_the_first(self):
        vitals = self._run(self.A + [("A", "PVAC", dict.fromkeys(PVAC, None) | {"PVAC_Vout": 240.0})])
        assert vitals["PVACA"]["PVAC_Pout"] == 3120

    def test_unknown_string_state_is_none(self):
        vitals = self._run([("A", "PVAC", {}), ("A", "PVS", {"PVS_StringA_Connected": None})])
        assert self._strings(vitals, "A") == [None, "PV_Disabled", "PV_Active", "PV_Disabled"]

    def test_nameplate_only_when_every_inverter_answers(self):
        solars = [{"power_rating_watts": 7600}, {"power_rating_watts": 3800}]

        def rating(vitals, serial):
            return vitals[f"TESLA{serial}"]["pvInverterAttributes"]["nameplateRealPowerW"]
        both = self._run(self.A + [("B", "PVAC", {}), self.B_PVS], solars)
        assert (rating(both, "A"), rating(both, "B")) == (7600, 3800)
        assert rating(self._run([("B", "PVAC", {}), self.B_PVS], solars), "B") is None


class TestWhenItIsRequested:
    MSA = {"components": {"msa": [{"serialNumber": "S", "signals": []}]}}
    BUS, NO_BUS = {"esCan": {"bus": {}}, **MSA}, {"esCan": {"bus": None}, **MSA}

    def _reads(self, replies, api=None, count=None):
        api, roles = api or make_tedapi(), []
        replies = iter(replies)

        def fetch(role, **_):
            roles.append(role)
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply
        with patch.object(api, "_fetch_query", side_effect=fetch):
            results = [api.get_device_controller(force=True) for _ in range(count or 1)]
        return roles, results

    def test_never_with_a_bus(self):
        roles, _ = self._reads([self.BUS] * 3, count=3)
        assert roles == [QueryRole.DEVICE_CONTROLLER_FULL] * 3

    def test_one_extra_read_then_only_the_longer_query(self):
        full, longer = QueryRole.DEVICE_CONTROLLER_FULL, QueryRole.DEVICE_CONTROLLER_NO_BUS
        roles, _ = self._reads([self.NO_BUS] * 4, count=3)
        assert roles == [full, longer, longer, longer]

    def test_back_to_normal_when_the_bus_returns(self):
        full, longer = QueryRole.DEVICE_CONTROLLER_FULL, QueryRole.DEVICE_CONTROLLER_NO_BUS
        roles, _ = self._reads([self.NO_BUS, self.NO_BUS, self.BUS, self.BUS], count=3)
        assert roles == [full, longer, longer, full]

    @pytest.mark.parametrize("failure", FAILURES)
    def test_a_failed_longer_query_never_costs_the_normal_reply(self, failure):
        full, longer = QueryRole.DEVICE_CONTROLLER_FULL, QueryRole.DEVICE_CONTROLLER_NO_BUS
        roles, results = self._reads([self.NO_BUS, failure, self.NO_BUS, self.NO_BUS], count=3)
        assert results == [self.NO_BUS] * 3
        assert roles == [full, longer, full, full]  # not repeated on every poll

    def test_the_longer_query_is_tried_again_later(self):
        full, longer = QueryRole.DEVICE_CONTROLLER_FULL, QueryRole.DEVICE_CONTROLLER_NO_BUS
        api = make_tedapi()
        self._reads([self.NO_BUS, None], api=api)
        api._no_bus_retry -= NO_BUS_RETRY  # as if that time had passed
        roles, _ = self._reads([self.NO_BUS] * 3, api=api, count=2)
        assert roles == [full, longer, longer]

    @pytest.mark.parametrize("failure", FAILURES)
    def test_the_normal_query_answers_when_the_longer_one_stops(self, failure):
        full, longer = QueryRole.DEVICE_CONTROLLER_FULL, QueryRole.DEVICE_CONTROLLER_NO_BUS
        replies = [self.NO_BUS, self.NO_BUS, failure, self.NO_BUS, self.NO_BUS, self.NO_BUS]
        roles, results = self._reads(replies, count=3)
        assert roles == [full, longer, longer, full, full, longer]
        assert results == [self.NO_BUS] * 3

    def test_empty_reply_keeps_its_shape(self):
        _, results = self._reads([self.NO_BUS, self.NO_BUS, {}, {}], count=2)
        assert results == [self.NO_BUS, {}]

    def test_not_under_v2026_06(self):
        api = make_tedapi()
        api.tedapi_api_version = q.TEDAPIApiVersion.V2026_06
        roles, _ = self._reads([self.NO_BUS], api=api)
        assert roles == [QueryRole.DEVICE_CONTROLLER_FULL]

    def test_only_signal_names_are_added(self):
        full = q.get_query(QueryRole.DEVICE_CONTROLLER_FULL)
        longer = q.get_query(QueryRole.DEVICE_CONTROLLER_NO_BUS)
        assert (longer.text, longer.code) == (full.text, full.code)
        a, b = json.loads(full.b_value), json.loads(longer.b_value)
        assert b["msaComp"] == a["msaComp"]
        assert b["msaSignals"] == a["msaSignals"] + list(NAMES)
        assert len(set(b["msaSignals"])) == len(b["msaSignals"])

    def test_every_bus_value_vitals_reads_is_requested(self):
        text = q.get_query(QueryRole.DEVICE_CONTROLLER_FULL).text
        assert not [n for n in NAMES if n not in text]


class TestAFailureStaysPrivate:
    """Through the real transports: the optional request must not pause the others."""
    NORMAL = {"control": {}, **TestWhenItIsRequested.NO_BUS}

    def _post(self, refuse):
        def post(url, data=None, **_):
            longer = data.count(b"PVS_vLL") > 1     # in every query's text; here also in its variables
            if longer and isinstance(refuse, Exception):
                raise refuse
            message = tedapi_pb2.Message()
            message.message.payload.recv.text = json.dumps(self.NORMAL)
            return Mock(status_code=refuse if longer else 200, content=message.SerializeToString())
        return Mock(side_effect=post)

    @pytest.mark.parametrize("refuse", [429, 503, 500, TimeoutError("slow")])
    @pytest.mark.parametrize("known", [False, True])
    def test_wifi_mode(self, refuse, known):
        api = make_tedapi()
        api.session, api._no_bus = Mock(post=self._post(refuse)), known
        for _ in range(3):
            assert api.get_device_controller() == self.NORMAL
            assert api.get_status() == self.NORMAL
            api.pwcachetime.clear()
        # The longer request once, or once more if it had worked before, then it waits
        assert api.session.post.call_count == 7 + known
        assert api.pwcooldown == 0

    @pytest.mark.parametrize("refuse", [429, 500, TimeoutError("slow")])
    def test_v1r_on_its_wifi_failover(self, refuse):
        api = make_tedapi()
        api.v1r = api.lan_failed = api.wifi_available = True
        api.lan_recover_after = time.time() + 999
        api.wifi_host, api.wifi_session = "wifi", Mock(post=self._post(refuse))
        assert api.get_device_controller() == self.NORMAL
        assert api.get_status() == self.NORMAL
        assert (api.wifi_available, api.wifi_cooldown, api.wifi_fail_count) == (True, 0, 0)

    def test_a_gateway_that_is_busy_still_gets_its_pause(self):
        api = make_tedapi()
        api.session = Mock(post=Mock(return_value=Mock(status_code=429)))
        api._no_bus = True
        assert api.get_device_controller() is None
        assert api.pwcooldown > time.perf_counter()
