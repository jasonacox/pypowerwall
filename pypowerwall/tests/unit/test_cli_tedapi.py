import json
from unittest.mock import MagicMock, patch

import pytest


def test_main_forwards_tedapi_v1r_args():
    from pypowerwall.__main__ import main

    argv = [
        'pypowerwall', 'tedapi',
        '-host', '10.42.1.40',
        '-v1r',
        '-gw_pwd', 'ABCDEXXXXX',
        '-rsa_key_path', '/tmp/test.pem',
    ]

    with patch('sys.argv', argv), \
         patch('pypowerwall.tedapi.__main__.run_tedapi_test') as mock_run:
        main()

    mock_run.assert_called_once_with(
        argv=['-gw_pwd', 'ABCDEXXXXX', '-host', '10.42.1.40', '-v1r', '-rsa_key_path', '/tmp/test.pem'],
        debug=False,
    )


def test_run_tedapi_test_v1r_derives_password_from_gw_pwd(tmp_path, monkeypatch):
    from pypowerwall.tedapi.__main__ import run_tedapi_test

    mock_ted = MagicMock()
    mock_ted.din = 'DIN123'
    mock_ted.get_config.return_value = {}
    mock_ted.get_status.return_value = {}
    monkeypatch.chdir(tmp_path)

    with patch('requests.get') as mock_get, \
         patch('pypowerwall.tedapi.TEDAPI', return_value=mock_ted) as mock_tedapi:
        mock_get.return_value.status_code = 200
        run_tedapi_test([
            '-host', '10.42.1.40',
            '-v1r',
            '-gw_pwd', 'ABCDEXXXXX',
            '-rsa_key_path', '/tmp/test.pem',
        ])

    mock_tedapi.assert_called_once_with(
        gw_pwd='ABCDEXXXXX',
        host='10.42.1.40',
        v1r=True,
        password='XXXXX',
        rsa_key_path='/tmp/test.pem',
        wifi_host=None,
        tedapi_api_version='V2024_06',
    )


def test_run_tedapi_test_v1r_password_only_no_gw_pwd(tmp_path, monkeypatch):
    """v1r with -password but no -gw_pwd must not hang on interactive input."""
    from pypowerwall.tedapi.__main__ import run_tedapi_test

    mock_ted = MagicMock()
    mock_ted.din = 'DIN123'
    mock_ted.get_config.return_value = {}
    mock_ted.get_status.return_value = {}
    monkeypatch.chdir(tmp_path)

    with patch('requests.get') as mock_get, \
         patch('pypowerwall.tedapi.TEDAPI', return_value=mock_ted) as mock_tedapi, \
         patch('builtins.input') as mock_input:
        mock_get.return_value.status_code = 200
        run_tedapi_test([
            '-host', '10.42.1.40',
            '-v1r',
            '-password', 'mypass',
            '-rsa_key_path', '/tmp/test.pem',
        ])

    mock_input.assert_not_called()
    mock_tedapi.assert_called_once_with(
        gw_pwd='',
        host='10.42.1.40',
        v1r=True,
        password='mypass',
        rsa_key_path='/tmp/test.pem',
        wifi_host=None,
        tedapi_api_version='V2024_06',
    )

def test_render_firmware_plain_details_and_none():
    from pypowerwall.tedapi.__main__ import _render_firmware

    # plain: just the version string
    assert _render_firmware("26.11.1 abcd1234") == "26.11.1 abcd1234"
    # missing: friendly message, never raises
    assert "no response" in _render_firmware(None)
    # details: dict with a bytes githash (both protos type it as bytes) must be
    # JSON-safe -- hex-encoded, not a TypeError
    payload = {"system": {"version": {"text": "26.11.1", "githash": b"\xde\xad\xbe\xef"}}}
    out = _render_firmware(payload, details=True)
    assert "deadbeef" in out and "26.11.1" in out


def test_run_tedapi_test_firmware_mode_exits_early(tmp_path, monkeypatch, capsys):
    """`-firmware` fetches the version, prints it, and skips config/status."""
    from pypowerwall.tedapi.__main__ import run_tedapi_test

    mock_ted = MagicMock()
    mock_ted.din = 'DIN123'
    mock_ted.get_firmware_version.return_value = "26.11.1 abcd1234"
    monkeypatch.chdir(tmp_path)

    with patch('requests.get') as mock_get, \
         patch('pypowerwall.tedapi.TEDAPI', return_value=mock_ted):
        mock_get.return_value.status_code = 200
        run_tedapi_test(['-host', '10.42.1.40', '-gw_pwd', 'ABCDEXXXXX', '-firmware'])

    mock_ted.get_firmware_version.assert_called_once_with(force=True, details=False)
    mock_ted.get_config.assert_not_called()
    mock_ted.get_status.assert_not_called()
    assert "26.11.1 abcd1234" in capsys.readouterr().out


def test_main_forwards_tedapi_firmware_flags():
    from pypowerwall.__main__ import main

    argv = ['pypowerwall', 'tedapi', '-host', '10.42.1.40',
            '-gw_pwd', 'ABCDEXXXXX', '-firmware', '-details']
    with patch('sys.argv', argv), \
         patch('pypowerwall.tedapi.__main__.run_tedapi_test') as mock_run:
        main()

    forwarded = mock_run.call_args.kwargs['argv']
    assert '-firmware' in forwarded and '-details' in forwarded


def test_get_local_without_host_exits_with_error(capsys):
    """CLI 'get -local' without -host used to silently flip to cloud mode."""
    from pypowerwall.__main__ import main

    argv = ['pypowerwall', 'get', '-local']
    with patch('sys.argv', argv), \
         patch('pypowerwall.Powerwall') as mock_pw:
        with pytest.raises(SystemExit) as excinfo:
            main()

    assert excinfo.value.code == 1
    assert '-local requires -host' in capsys.readouterr().out
    mock_pw.assert_not_called()


def _run_cli(status_payload, tmp_path, monkeypatch, config_payload=None):
    """Drive run_tedapi_test() with a mocked TEDAPI returning status_payload."""
    from pypowerwall.tedapi.__main__ import run_tedapi_test

    mock_ted = MagicMock()
    mock_ted.din = 'DIN123'
    mock_ted.get_config.return_value = config_payload if config_payload is not None else {"site": "test"}
    mock_ted.get_status.return_value = status_payload
    mock_ted.get_firmware_version.return_value = "26.26.11 test"
    monkeypatch.chdir(tmp_path)

    with patch('requests.get') as mock_get, \
         patch('pypowerwall.tedapi.TEDAPI', return_value=mock_ted):
        mock_get.return_value.status_code = 200
        run_tedapi_test([
            '-host', '10.42.1.40',
            '-v1r',
            '-gw_pwd', 'ABCDEXXXXX',
            '-rsa_key_path', '/tmp/test.pem',
        ])
    return mock_ted


def test_run_tedapi_test_null_control_payload(tmp_path, monkeypatch, capsys):
    """Regression: explicit null 'control' must not crash (#404)."""
    status = {"control": None, "gateway": {"something": 1}}
    _run_cli(status, tmp_path, monkeypatch)

    out = capsys.readouterr().out
    assert "WARNING" in out and "'control'" in out
    assert "Battery Full Charge Unknown" in out
    saved = json.loads((tmp_path / "status.json").read_text())
    assert saved == status
    assert json.loads((tmp_path / "config.json").read_text()) == {"site": "test"}


def test_run_tedapi_test_null_system_status(tmp_path, monkeypatch, capsys):
    """Regression: null 'control.systemStatus' must not crash."""
    status = {"control": {"systemStatus": None, "meterAggregates": []}}
    _run_cli(status, tmp_path, monkeypatch)

    out = capsys.readouterr().out
    assert "Battery Full Charge Unknown" in out
    assert json.loads((tmp_path / "status.json").read_text()) == status


def test_run_tedapi_test_null_meter_aggregates(tmp_path, monkeypatch, capsys):
    """Regression: null 'control.meterAggregates' must not crash."""
    status = {
        "control": {
            "systemStatus": {
                "nominalEnergyRemainingWh": 7500,
                "nominalFullPackEnergyWh": 10000,
            },
            "meterAggregates": None,
        }
    }
    _run_cli(status, tmp_path, monkeypatch)

    out = capsys.readouterr().out
    assert "Battery Charge: 75.0%" in out
    assert json.loads((tmp_path / "status.json").read_text()) == status


def test_run_tedapi_test_normal_power_payload(tmp_path, monkeypatch, capsys):
    """Normal payload still renders battery charge and meters."""
    status = {
        "control": {
            "systemStatus": {
                "nominalEnergyRemainingWh": 5000,
                "nominalFullPackEnergyWh": 10000,
            },
            "meterAggregates": [
                {"location": "load", "realPowerW": 1234},
                {"location": "solar", "realPowerW": 250},
            ],
        }
    }
    _run_cli(status, tmp_path, monkeypatch)

    out = capsys.readouterr().out
    assert "Battery Charge: 50.0%" in out
    assert "Load: 1234W" in out and "Solar: 250W" in out
    assert "WARNING" not in out
    assert json.loads((tmp_path / "status.json").read_text()) == status


def test_run_tedapi_test_sitemanager_not_running(tmp_path, monkeypatch, capsys):
    """Trimmed shape of the reporter's capture: site manager down -> control null."""
    status = {
        "control": None,
        "system": {"sitemanagerStatus": {"isRunning": False}},
    }
    _run_cli(status, tmp_path, monkeypatch, {"site_info": {"site_name": "Test"}})

    out = capsys.readouterr().out
    assert "manager is not running" in out
    assert "Tesla app" in out
    assert "not a pypowerwall problem" in out
    assert "isRunning: False" in out
    assert "schema" not in out.split("WARNING")[1].split("Battery")[0]
    assert json.loads((tmp_path / "status.json").read_text()) == status


def test_run_tedapi_test_sitemanager_running_null_control(tmp_path, monkeypatch, capsys):
    """Site manager running but control null -> ask for the payload."""
    status = {
        "control": None,
        "system": {"sitemanagerStatus": {"isRunning": True}},
    }
    _run_cli(status, tmp_path, monkeypatch, {})

    out = capsys.readouterr().out
    assert "isRunning: True" in out
    assert "share it in a GitHub issue" in out
    assert "site manager is not running" not in out


def test_run_tedapi_test_sitemanager_state_unknown(tmp_path, monkeypatch, capsys):
    """No control and no site manager state (e.g. empty status): neutral ask,
    no claim that the site manager is running or stopped."""
    for status in ({"control": None}, None):
        _run_cli(status, tmp_path, monkeypatch, {})
        out = capsys.readouterr().out
        assert "isRunning: None" in out
        assert "share it in a GitHub issue" in out
        assert "reports running" not in out
        assert "not running" not in out


def test_run_tedapi_test_null_meter_entry_fields(tmp_path, monkeypatch, capsys):
    """Null realPowerW / location values and null meter entries must not crash."""
    status = {
        "control": {
            "systemStatus": {
                "nominalEnergyRemainingWh": 5000,
                "nominalFullPackEnergyWh": 10000,
            },
            "meterAggregates": [
                {"location": None, "realPowerW": None},
                None,
                {"location": "load", "realPowerW": 1234},
            ],
        }
    }
    _run_cli(status, tmp_path, monkeypatch, {})

    out = capsys.readouterr().out
    assert "Battery Charge: 50.0%" in out
    assert "Unknown: 0W" in out
    assert "Load: 1234W" in out


def test_run_tedapi_test_control_as_list(tmp_path, monkeypatch, capsys):
    """control as a non-empty list must not crash .get() lookups."""
    status = {"control": [{"bogus": 1}]}
    _run_cli(status, tmp_path, monkeypatch, {})

    out = capsys.readouterr().out
    assert "WARNING" in out
    assert "Battery Full Charge Unknown" in out


def test_run_tedapi_test_null_config_fields(tmp_path, monkeypatch, capsys):
    """Null site_info / battery_blocks in config must not crash."""
    status = {"control": None}
    config = {"site_info": None, "vin": None, "battery_blocks": None}
    _run_cli(status, tmp_path, monkeypatch, config)

    out = capsys.readouterr().out
    assert "Site Name: Unknown" in out
    assert "Number of Powerwalls: 0" in out
    assert json.loads((tmp_path / "config.json").read_text()) == config


def test_main_forwards_tedapi_network_flags():
    from pypowerwall.__main__ import main

    argv = ['pypowerwall', 'tedapi', '-gw_pwd', 'ABCDEXXXXX', '-network', '-details']

    with patch('sys.argv', argv), \
         patch('pypowerwall.tedapi.__main__.run_tedapi_test') as mock_run:
        main()

    mock_run.assert_called_once_with(
        argv=['-gw_pwd', 'ABCDEXXXXX', '-network', '-details'],
        debug=False,
    )


def test_render_network_status_and_none():
    from pypowerwall.tedapi.__main__ import _render_network

    # missing: friendly message, never raises
    assert "no network status" in _render_network(None)
    status = {"wifi": {"enabled": True, "signal_strength_percent": 58}, "eth": None}
    assert json.loads(_render_network(status)) == status


@pytest.mark.parametrize("extra, details", [([], False), (['-details'], True)])
def test_run_tedapi_test_network_mode_exits_early(tmp_path, monkeypatch, capsys, extra, details):
    """`-network` fetches the network status, prints it, and skips config/status."""
    from pypowerwall.tedapi.__main__ import run_tedapi_test

    mock_ted = MagicMock()
    mock_ted.din = 'DIN123'
    mock_ted.get_network_status.return_value = {"wifi": {"signal_strength_percent": 58}}
    monkeypatch.chdir(tmp_path)

    with patch('requests.get') as mock_get, \
         patch('pypowerwall.tedapi.TEDAPI', return_value=mock_ted):
        mock_get.return_value.status_code = 200
        run_tedapi_test(['-host', '10.42.1.40', '-gw_pwd', 'ABCDEXXXXX', '-network'] + extra)

    mock_ted.get_network_status.assert_called_once_with(force=True, details=details)
    mock_ted.get_config.assert_not_called()
    mock_ted.get_status.assert_not_called()
    mock_ted.get_firmware_version.assert_not_called()
    out = capsys.readouterr().out
    assert "Network Status" in out and '"signal_strength_percent": 58' in out
    assert not list(tmp_path.iterdir())  # no status.json / config.json written


# ── authorized clients (-clients / -remove_client) ──────────────────────────

FOUND = {'fingerprint': 'ab' * 32, 'type': 'CUSTOMER_MOBILE_APP', 'state': 'PENDING_VERIFICATION_TIMEOUT',
         'description': "Alice's old phone", 'added_time': '2026-10-29T07:17:00+00:00', 'current_key': False,
         'public_key': 'TElTVEVE'}


def _run_clients_cli(argv, mock_ted, tmp_path, monkeypatch, answer=None):
    from pypowerwall.tedapi.__main__ import run_tedapi_test
    monkeypatch.chdir(tmp_path)
    input_kwargs = {'side_effect': answer} if isinstance(answer, BaseException) else {'return_value': answer}
    with patch('requests.get') as mock_get, \
         patch('pypowerwall.tedapi.TEDAPI', return_value=mock_ted), \
         patch('builtins.input', **input_kwargs) as mock_input:
        mock_get.return_value.status_code = 200
        run_tedapi_test(['-host', '10.42.1.40', '-gw_pwd', 'ABCDEXXXXX'] + argv)
    return mock_input


def _clients_ted():
    mock_ted = MagicMock()
    mock_ted.din = 'DIN123'
    mock_ted.get_authorized_clients.return_value = {'clients': [{'state': 'VERIFIED'}],
                                                    'enable_line_switch_off': False}
    mock_ted.find_authorized_client.return_value = dict(FOUND)
    mock_ted.remove_authorized_client.return_value = True
    return mock_ted


def test_render_clients():
    from pypowerwall.tedapi.__main__ import _render_clients
    assert 'unavailable' in _render_clients(None)
    assert json.loads(_render_clients({'clients': []})) == {'clients': []}


def test_render_client_summary():
    from pypowerwall.tedapi.__main__ import _render_client_summary
    text = _render_client_summary(dict(FOUND, description=None))
    assert text.splitlines() == ['   - Fingerprint: ' + 'ab' * 32, '   - Type: CUSTOMER_MOBILE_APP',
                                 '   - State: PENDING_VERIFICATION_TIMEOUT', '   - Description: -',
                                 '   - Added: 2026-10-29T07:17:00+00:00']


def test_clients_mode_lists_and_exits(tmp_path, monkeypatch, capsys):
    mock_ted = _clients_ted()
    _run_clients_cli(['-clients', '-details'], mock_ted, tmp_path, monkeypatch)
    mock_ted.get_authorized_clients.assert_called_once_with(force=True, details=True)
    mock_ted.get_config.assert_not_called()
    assert 'Authorized Clients' in capsys.readouterr().out


V1R = ['-v1r', '-rsa_key_path', '/tmp/test.pem']


def test_add_client_is_gone(tmp_path, monkeypatch):
    import pytest
    with pytest.raises(SystemExit):
        _run_clients_cli(V1R + ['-add_client', 'k.pem'], _clients_ted(), tmp_path, monkeypatch)


def test_remove_client_shows_the_match_before_asking(tmp_path, monkeypatch, capsys):
    mock_ted = _clients_ted()
    mock_input = _run_clients_cli(V1R + ['-remove_client', 'abababab'], mock_ted, tmp_path, monkeypatch,
                                  answer='n')
    mock_ted.find_authorized_client.assert_called_once_with('abababab')
    mock_input.assert_called_once()
    mock_ted.remove_authorized_client.assert_not_called()
    out = capsys.readouterr().out
    assert out.index("Alice's old phone") < out.index('Cancelled')
    for value in ('ab' * 32, 'CUSTOMER_MOBILE_APP', 'PENDING_VERIFICATION_TIMEOUT', '2026-10-29T07:17:00+00:00'):
        assert value in out
    _run_clients_cli(V1R + ['-remove_client', 'abababab'], mock_ted, tmp_path, monkeypatch, answer='y')
    # The client exactly as listed, not the argument.
    mock_ted.remove_authorized_client.assert_called_once_with('TElTVEVE')


def test_remove_client_end_of_input_is_no(tmp_path, monkeypatch, capsys):
    mock_ted = _clients_ted()
    _run_clients_cli(V1R + ['-remove_client', 'abababab'], mock_ted, tmp_path, monkeypatch, answer=EOFError())
    mock_ted.remove_authorized_client.assert_not_called()
    assert 'Cancelled' in capsys.readouterr().out


def test_remove_client_reads_a_key_file(tmp_path, monkeypatch):
    key_file = tmp_path / 'old.b64'
    key_file.write_bytes(b'TElTVEVE\n')
    mock_ted = _clients_ted()
    _run_clients_cli(V1R + ['-remove_client', str(key_file), '-yes'], mock_ted, tmp_path, monkeypatch)
    mock_ted.find_authorized_client.assert_called_once_with(b'TElTVEVE\n')


def test_remove_client_refuses_the_current_key_in_cli_terms(tmp_path, monkeypatch, capsys):
    import pytest
    mock_ted = _clients_ted()
    mock_ted.find_authorized_client.return_value = dict(FOUND, current_key=True)
    with pytest.raises(SystemExit):
        _run_clients_cli(V1R + ['-remove_client', 'abababab', '-yes'], mock_ted, tmp_path, monkeypatch)
    mock_ted.remove_authorized_client.assert_not_called()
    out = capsys.readouterr().out
    assert 'the key this connection signs with' in out and "the CLI won't" in out
    assert 'allow_current_key' not in out


def test_remove_client_yes_skips_the_question_and_reports_failure(tmp_path, monkeypatch, capsys):
    import pytest
    mock_ted = _clients_ted()
    mock_input = _run_clients_cli(V1R + ['-remove_client', 'abababab', '-yes'], mock_ted, tmp_path, monkeypatch)
    mock_input.assert_not_called()
    assert 'Authorized client removed' in capsys.readouterr().out
    mock_ted.remove_authorized_client.return_value = False
    with pytest.raises(SystemExit):
        _run_clients_cli(V1R + ['-remove_client', 'abababab', '-yes'], mock_ted, tmp_path, monkeypatch)
    with patch('pypowerwall.tedapi.__main__._read_key_argument', side_effect=OSError('denied')), \
            pytest.raises(SystemExit):
        _run_clients_cli(V1R + ['-remove_client', 'x.pem', '-yes'], mock_ted, tmp_path, monkeypatch)


def test_remove_client_without_a_single_match_exits(tmp_path, monkeypatch, capsys):
    import pytest
    mock_ted = _clients_ted()
    mock_ted.find_authorized_client.return_value = None
    with pytest.raises(SystemExit):
        _run_clients_cli(V1R + ['-remove_client', 'abababab', '-yes'], mock_ted, tmp_path, monkeypatch)
    mock_ted.remove_authorized_client.assert_not_called()
    assert 'abababab does not match exactly one authorized client' in capsys.readouterr().out


def test_bad_keys_exit_with_the_error(tmp_path, monkeypatch, capsys):
    import pytest
    mock_ted = _clients_ted()
    mock_ted.find_authorized_client.side_effect = ValueError('public key is empty')
    with pytest.raises(SystemExit):
        _run_clients_cli(V1R + ['-remove_client', 'k', '-yes'], mock_ted, tmp_path, monkeypatch)
    mock_ted.remove_authorized_client.assert_not_called()
    assert 'ERROR: public key is empty' in capsys.readouterr().out


def test_remove_client_needs_v1r(tmp_path, monkeypatch):
    import pytest
    mock_ted = _clients_ted()
    with pytest.raises(SystemExit):
        _run_clients_cli(['-remove_client', 'abababab'], mock_ted, tmp_path, monkeypatch)
    mock_ted.find_authorized_client.assert_not_called()
    mock_ted.remove_authorized_client.assert_not_called()


def test_main_forwards_tedapi_client_flags():
    from pypowerwall.__main__ import main
    argv = ['pypowerwall', 'tedapi', '-gw_pwd', 'ABCDEXXXXX', '-clients', '-remove_client', 'abcdef12',
            '-yes', '-details']
    with patch('sys.argv', argv), patch('pypowerwall.tedapi.__main__.run_tedapi_test') as mock_run:
        main()
    mock_run.assert_called_once_with(
        argv=['-gw_pwd', 'ABCDEXXXXX', '-clients', '-remove_client', 'abcdef12', '-yes', '-details'],
        debug=False,
    )
