"""Grid status on firmware 27.2.0, which sends ``esCan.bus: null``: without the
SystemConnectedToGrid alert, ISLAND_GridConnected is read from the controller's msa
components instead. Layout from a live 2x PW3 + Backup Gateway 2 read (2026-12-13):
the sync board's component and two serial-less ones carry the signal."""
from unittest.mock import patch

import pytest

from pypowerwall.tedapi.pypowerwall_tedapi import PyPowerwallTEDAPI

CONNECTED, ISLAND = "ISLAND_GridConnected_Connected", "ISLAND_GridConnected_Island"
UP, DOWN = "SystemGridConnected", "SystemIslandedActive"


def _controller(*states):
    return {"components": {"msa": [None] + [
        {"partNumber": "", "serialNumber": "", "signals": [
            {"name": "MSA_pcbaId", "value": None, "boolValue": None, "textValue": None},
            {"name": "ISLAND_GridConnected", "value": None,
         **({"boolValue": state, "textValue": None} if isinstance(state, bool)
            else ({"boolValue": None, "value": state} if isinstance(state, (int, float))
                  else {"boolValue": None, "textValue": state}))}]}
        for state in states]}}


def _status(bus=None, alerts=()):
    return {"control": {"alerts": {"active": list(alerts)}}, "esCan": {"bus": bus}}


def _backend(status, controller):
    with patch("pypowerwall.tedapi.pypowerwall_tedapi.TEDAPI"):
        backend = PyPowerwallTEDAPI(gw_pwd="password")
    backend.tedapi.get_status.return_value = status
    backend.tedapi.get_device_controller.return_value = controller
    return backend


@pytest.mark.parametrize("controller, expected", [
    (_controller(CONNECTED, CONNECTED, CONNECTED), UP),
    (_controller(ISLAND, None, ISLAND), DOWN),
    (_controller(CONNECTED, ISLAND), None),       # disagreement: never guess
    (_controller(True, True, True), UP),          # 27.2.0 boolean: True = connected (#495)
    (_controller(False, None, False), DOWN),      # boolean False = islanded (inferred)
    (_controller(True, False), None),             # boolean disagreement: never guess
    (_controller(1, 1), None),                    # numeric 1 is not a boolean: unknown
    (_controller(0.0, 0), None),                  # numeric 0/0.0 is not a boolean: unknown
    (_controller(1, True), None),                 # numeric 1 mixed with True: unknown
    (_controller(True, CONNECTED), UP),           # boolean mixed with matching enum agrees
    (_controller(False, ISLAND), DOWN),           # boolean mixed with matching enum agrees
    (_controller("ISLAND_GridConnected_Other"), None),
    (_controller(None), None),
    (_controller(), None),
    ({"components": None}, None),
    (None, None),
])
def test_grid_status_without_the_bus(controller, expected):
    result = _backend(_status(), controller).get_api_system_status_grid_status()
    assert (result or {}).get("grid_status") == expected


@pytest.mark.parametrize("controller", [_controller(ISLAND), None])
@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("api", ["get_api_system_status_grid_status", "get_api_system_status"])
def test_one_controller_query_with_force(api, force, controller):
    backend = _backend(_status(), controller)
    backend.tedapi.get_config.return_value = {}
    backend.tedapi.get_blocks.return_value = {}
    result = getattr(backend, api)(force=force) or {}
    assert (result.get("grid_status") or result.get("system_island_state")) == (DOWN if controller else None)
    backend.tedapi.get_device_controller.assert_called_once_with(force=force)


def test_alert_decides_first():
    backend = _backend(_status(alerts=["SystemConnectedToGrid"]), _controller(ISLAND))
    assert backend.get_api_system_status_grid_status()["grid_status"] == UP
    backend.tedapi.get_device_controller.assert_not_called()


@pytest.mark.parametrize("status, expected", [
    (_status(bus={"ISLANDER": {"ISLAND_GridConnection": {"ISLAND_GridConnected": ISLAND}}}), DOWN),
    (_status(bus={}), None),
    ({"control": None, "esCan": None}, None),     # site manager down, not firmware 27.2.0
])
def test_no_extra_query_otherwise(status, expected):
    backend = _backend(status, _controller(CONNECTED))
    result = backend.get_api_system_status_grid_status()
    assert (result or {}).get("grid_status") == expected
    backend.tedapi.get_device_controller.assert_not_called()
