"""Run the scripts in tools/fleetapi against a fake Tesla, without network access."""
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[3] / "tools" / "fleetapi"
SECRETS = ["client-SECRET", "partner-SECRET", "access-SECRET", "refresh-SECRET"]

# Stands in for the requests package. REFRESH picks how Tesla answers a refresh.
FAKE_REQUESTS = '''
import os

class Response:
    def __init__(self, code, body):
        self.status_code, self.body, self.text = code, body, str(body)
    def json(self):
        if self.body is None:
            raise ValueError("not JSON")
        return self.body

TOKENS = {"access_token": "access-SECRET-new", "refresh_token": "refresh-SECRET-new"}

def post(url, headers=None, data=None):
    if "token" not in url:
        return Response(200, {})
    assert data["refresh_token"] == "refresh-SECRET-old"
    return {
        "works": Response(200, TOKENS),
        "refused": Response(400, {"error": "invalid_grant"}),
        "incomplete": Response(200, {"access_token": "access-SECRET-new"}),
        "outage": Response(503, None),
        "webpage": Response(200, None),
    }[os.environ["REFRESH"]]

def get(url, headers=None):
    if "Authorization" in (headers or {}) and "new" not in headers["Authorization"]:
        return Response(401, {})
    site = {"energy_site_id": 1, "site_name": "Home", "percentage_charged": 50}
    return Response(200, {"response": [site] if "products" in url else site})
'''


@pytest.fixture(name="run")
def fixture_run(tmp_path):
    (tmp_path / "fake").mkdir()
    (tmp_path / "fake" / "requests.py").write_text(FAKE_REQUESTS)
    old = {"access_token": "access-SECRET-old", "refresh_token": "refresh-SECRET-old"}
    settings = {
        "CLIENT_ID": "id",
        "CLIENT_SECRET": "client-SECRET",
        "DOMAIN": "example.com",
        "REDIRECT_URI": "https://example.com/access",
    }
    (tmp_path / ".env").write_text("".join(f"{k}='{v}'\n" for k, v in settings.items()))
    (tmp_path / ".fleetapi.user_tokens.json").write_text(json.dumps(old))
    (tmp_path / ".fleetapi.partner_token.txt").write_text("partner-SECRET")
    (tmp_path / ".fleetapi.config").write_text(json.dumps({
        **settings, **old, "AUDIENCE": "https://tesla.test", "partner_token": "partner-SECRET",
        "partner_account": {"id": 1}, "site_id": "1"}))

    def run(refresh, script, *args, answers="\n" * 12):
        result = subprocess.run(
            [sys.executable, str(TOOLS / script), *args], cwd=tmp_path, input=answers,
            env={**os.environ, "PYTHONPATH": str(tmp_path / "fake"), "REFRESH": refresh},
            capture_output=True, text=True, timeout=30, check=False)
        output = result.stdout + result.stderr
        assert not [s for s in SECRETS if s in output]
        return result.returncode, output

    return run


SCRIPTS = [
    ("setup.py", (), ".fleetapi.user_tokens.json"),
    ("live.py", (), ".fleetapi.user_tokens.json"),
    ("fleetapi.py", ("--debug", "info"), ".fleetapi.config"),
    ("fleetapi.py", ("--debug", "status"), ".fleetapi.config"),
]


@pytest.mark.parametrize("script, args, saved", SCRIPTS)
def test_expired_token_is_refreshed_and_saved_privately(run, tmp_path, script, args, saved):
    code, output = run("works", script, *args)
    assert code == 0, output
    tokens = json.loads((tmp_path / saved).read_text())
    assert tokens["refresh_token"] == "refresh-SECRET-new"
    if os.name == "posix":
        assert (tmp_path / saved).stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("refresh", ["refused", "incomplete", "outage", "webpage"])
@pytest.mark.parametrize("script, args, saved", SCRIPTS)
def test_failed_refresh_keeps_the_saved_tokens(run, tmp_path, script, args, saved, refresh):
    before = (tmp_path / saved).read_text()
    _, output = run(refresh, script, *args)
    assert "did not refresh the token" in output
    assert "Traceback" not in output
    assert (tmp_path / saved).read_text() == before


def test_setup_saves_every_file_privately(run, tmp_path):
    code, output = run("works", "setup.py")
    assert code == 0, output
    assert (tmp_path / ".fleetapi.site_id.txt").read_text() == "1"
    assert not list(tmp_path.glob(".*.tmp"))
    if os.name == "posix":
        for name in ("partner_account.json", "site_id.txt", "user_tokens.json"):
            assert (tmp_path / f".fleetapi.{name}").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("script", ["setup.py", "live.py", "fleetapi.py", "create_pem_key.py"])
def test_interrupted_write_keeps_the_old_file(tmp_path, script):
    source = (TOOLS / script).read_text()
    start = source.index("@contextmanager\ndef private_file")
    scope = {"os": os, "contextmanager": contextmanager}
    exec(source[start:source.index("os.replace(temp, path)", start) + 22], scope)
    saved = tmp_path / "tokens"
    saved.write_text("old")
    with pytest.raises(KeyboardInterrupt):
        with scope["private_file"](str(saved)) as f:
            f.write("ne")
            raise KeyboardInterrupt
    assert saved.read_text() == "old"


def test_reserve_is_not_set_without_a_battery_level(run):
    code, output = run("refused", "fleetapi.py", "setreserve", "current")
    assert code == 1
    assert "No battery level" in output
    assert "Traceback" not in output


def test_setup_command_hides_the_saved_settings(run):
    _, output = run("works", "fleetapi.py", "--debug", "setup")
    assert "Current Configuration" in output


def test_private_key_is_not_printed(run, tmp_path):
    pytest.importorskip("cryptography")
    code, output = run("works", "create_pem_key.py")
    assert code == 0, output
    assert "PRIVATE KEY" not in output
    key = tmp_path / "com.tesla.3p.private-key.pem"
    assert "PRIVATE KEY" in key.read_text()
    if os.name == "posix":
        assert key.stat().st_mode & 0o777 == 0o600
