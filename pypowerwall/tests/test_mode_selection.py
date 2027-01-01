"""Tests for mode selection and password auto-derivation logic."""

import pytest
from unittest.mock import patch, MagicMock


@pytest.fixture(autouse=True)
def mock_clients():
    """Mock all client classes to prevent network calls during mode selection tests."""
    with patch('pypowerwall.PyPowerwallTEDAPI') as mock_tedapi, \
         patch('pypowerwall.PyPowerwallLocal') as mock_local, \
         patch('pypowerwall.PyPowerwallFleetAPI') as mock_fleet, \
         patch('pypowerwall.PyPowerwallCloud') as mock_cloud:
        # Each mock client needs authenticate() and a tedapi attribute
        for mock_cls in (mock_tedapi, mock_local, mock_fleet, mock_cloud):
            instance = MagicMock()
            instance.authenticate.return_value = True
            instance.tedapi = MagicMock()
            mock_cls.return_value = instance
        yield {
            'tedapi': mock_tedapi,
            'local': mock_local,
            'fleet': mock_fleet,
            'cloud': mock_cloud,
        }


class TestV1rPasswordDerivation:
    """Test that v1r mode auto-derives password from gw_pwd."""

    def test_v1r_with_gw_pwd_only(self, mock_clients):
        """v1r mode should auto-derive last 5 chars from gw_pwd when password is empty."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="10.42.1.56",
            password="",
            gw_pwd="ABCDELNDYT",
            rsa_key_path="/tmp/fake_key.pem",
        )
        assert pw.tedapi_mode == "v1r"
        # Verify PyPowerwallTEDAPI was called with derived password (last 5 chars)
        mock_clients['tedapi'].assert_called_once()
        call_kwargs = mock_clients['tedapi'].call_args
        assert call_kwargs.kwargs.get('password') == "LNDYT"
        assert call_kwargs.kwargs.get('v1r') is True

    def test_v1r_with_explicit_password(self, mock_clients):
        """v1r mode should use explicit password when provided."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="10.42.1.56",
            password="MYPASS",
            rsa_key_path="/tmp/fake_key.pem",
        )
        assert pw.tedapi_mode == "v1r"
        call_kwargs = mock_clients['tedapi'].call_args
        assert call_kwargs.kwargs.get('password') == "MYPASS"

    def test_v1r_with_both_passwords(self, mock_clients):
        """v1r mode should prefer explicit password over gw_pwd derivation."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="10.42.1.56",
            password="EXPLICIT",
            gw_pwd="ABCDELNDYT",
            rsa_key_path="/tmp/fake_key.pem",
        )
        assert pw.tedapi_mode == "v1r"
        call_kwargs = mock_clients['tedapi'].call_args
        assert call_kwargs.kwargs.get('password') == "EXPLICIT"

    def test_v1r_no_password_no_gw_pwd_raises(self, mock_clients):
        """v1r mode with rsa_key_path but no passwords should raise ValueError."""
        import pypowerwall
        # The ValueError is caught by the connect() exception handler,
        # which falls through to fleetapi mode. The Powerwall object is created
        # but tedapi_mode should not be "v1r".
        pw = pypowerwall.Powerwall(
            host="10.42.1.56",
            password="",
            rsa_key_path="/tmp/fake_key.pem",
        )
        assert pw.tedapi_mode != "v1r"


class TestMode4FullTEDAPI:
    """Test mode 4 full TEDAPI selection (gw_pwd only, no customer password)."""

    def test_full_tedapi_with_gw_pwd_only(self, mock_clients):
        """Full TEDAPI mode when only gw_pwd is set (no password)."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="192.168.91.1",
            password="",
            gw_pwd="ABCDELNDYT",
        )
        assert pw.tedapi_mode == "full"
        mock_clients['tedapi'].assert_called_once()
        # First positional arg should be the full gw_pwd
        call_args = mock_clients['tedapi'].call_args
        assert call_args.args[0] == "ABCDELNDYT"

    def test_full_tedapi_does_not_use_local_client(self, mock_clients):
        """Full TEDAPI should use PyPowerwallTEDAPI, not PyPowerwallLocal."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="192.168.91.1",
            password="",
            gw_pwd="ABCDELNDYT",
        )
        mock_clients['local'].assert_not_called()
        mock_clients['tedapi'].assert_called_once()

    def test_full_tedapi_passes_gw_pwd_not_password(self, mock_clients):
        """Full TEDAPI should pass gw_pwd as first arg, not use password kwarg."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="192.168.91.1",
            password="",
            gw_pwd="FULLPWDHERE",
        )
        call_args = mock_clients['tedapi'].call_args
        # gw_pwd is first positional arg
        assert call_args.args[0] == "FULLPWDHERE"
        # v1r should NOT be set
        assert call_args.kwargs.get('v1r') is None or call_args.kwargs.get('v1r') is False

    def test_full_tedapi_with_port_443(self, mock_clients):
        """Full TEDAPI should work with explicit :443 on gateway IP."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="192.168.91.1:443",
            password="",
            gw_pwd="ABCDELNDYT",
        )
        # Should still select full TEDAPI (not hybrid)
        assert pw.tedapi_mode == "full"


class TestMode4HybridTEDAPI:
    """Test mode 4 hybrid selection (password + gw_pwd, no rsa_key_path)."""

    def test_hybrid_with_both_passwords(self, mock_clients):
        """Hybrid mode when both password and gw_pwd are set (no rsa_key_path)."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="192.168.91.1",
            password="LNDYT",
            gw_pwd="ABCDELNDYT",
        )
        assert pw.tedapi_mode in ("hybrid", "off")
        mock_clients['local'].assert_called_once()

    def test_hybrid_uses_local_client(self, mock_clients):
        """Hybrid mode should use PyPowerwallLocal (not PyPowerwallTEDAPI directly)."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="192.168.91.1",
            password="LNDYT",
            gw_pwd="ABCDELNDYT",
        )
        mock_clients['local'].assert_called_once()
        # PyPowerwallTEDAPI should NOT be called directly (Local handles TEDAPI internally)
        mock_clients['tedapi'].assert_not_called()

    def test_hybrid_passes_both_passwords_to_local(self, mock_clients):
        """Hybrid mode should pass password and gw_pwd to PyPowerwallLocal."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="192.168.91.1",
            password="LNDYT",
            gw_pwd="ABCDELNDYT",
        )
        call_args = mock_clients['local'].call_args
        # PyPowerwallLocal(host, password, email, timezone, timeout, ...)
        assert call_args.args[0] == "192.168.91.1"  # host
        assert call_args.args[1] == "LNDYT"          # password
        # gw_pwd is last positional arg
        assert call_args.args[-1] == "ABCDELNDYT"

    def test_hybrid_passes_wifi_host_to_local(self, mock_clients):
        """Hybrid mode should pass wifi_host to PyPowerwallLocal for bridge TEDAPI."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="192.168.180.2",
            password="LNDYT",
            gw_pwd="ABCDELNDYT",
            wifi_host="192.168.180.32",
        )
        call_args = mock_clients['local'].call_args
        assert call_args.args[0] == "192.168.180.2"
        assert call_args.args[1] == "LNDYT"
        assert call_args.args[-1] == "ABCDELNDYT"
        assert call_args.kwargs.get('wifi_host') == "192.168.180.32"

    def test_hybrid_without_wifi_host_keeps_old_local_call_shape(self, mock_clients):
        """Without wifi_host, PyPowerwallLocal gets the pre-existing call shape."""
        import pypowerwall
        pypowerwall.Powerwall(
            host="192.168.91.1",
            password="LNDYT",
            gw_pwd="ABCDELNDYT",
        )
        assert mock_clients['local'].call_args.kwargs == {}

    def test_hybrid_without_gw_pwd_is_local_only(self, mock_clients):
        """Password only (no gw_pwd) should still use Local client but no TEDAPI."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="192.168.91.1",
            password="LNDYT",
        )
        mock_clients['local'].assert_called_once()
        call_args = mock_clients['local'].call_args
        # gw_pwd should be None
        assert call_args.args[-1] is None

    def test_rsa_key_overrides_hybrid(self, mock_clients):
        """With rsa_key_path set, v1r takes priority over hybrid even with both passwords."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="192.168.91.1",
            password="LNDYT",
            gw_pwd="ABCDELNDYT",
            rsa_key_path="/tmp/fake_key.pem",
        )
        assert pw.tedapi_mode == "v1r"
        mock_clients['tedapi'].assert_called_once()
        mock_clients['local'].assert_not_called()


class TestMode1Selection:
    """Test that mode 1 (local API only) selection is unchanged."""

    def test_local_api_password_only(self, mock_clients):
        """Local API mode when only password is set."""
        import pypowerwall
        pw = pypowerwall.Powerwall(
            host="10.42.1.56",
            password="LNDYT",
        )
        assert pw.tedapi_mode in ("hybrid", "off")
        mock_clients['local'].assert_called_once()


class TestConnectFailureRestoresMode:
    """A total connect() failure must not leave the mode fallback mutation
    behind - the configured mode is retried first on the next connect()."""

    def _fail_all(self, mock_clients):
        for mock_cls in mock_clients.values():
            mock_cls.return_value.authenticate.side_effect = ConnectionError('down')

    def test_failed_connect_keeps_local_mode(self, mock_clients):
        import pypowerwall
        self._fail_all(mock_clients)
        pw = pypowerwall.Powerwall(host="10.42.1.56", password="LNDYT")
        # Fallback walked local -> fleetapi -> cloud, but the configured
        # mode must be restored after total failure
        assert pw.mode == "local"
        assert pw.cloudmode is False
        assert pw.fleetapi is False

    def test_failed_connect_keeps_cloud_mode(self, mock_clients):
        import pypowerwall
        self._fail_all(mock_clients)
        pw = pypowerwall.Powerwall(host="", password="", cloudmode=True)
        assert pw.mode == "cloud"
        assert pw.cloudmode is True
        assert pw.fleetapi is False

    def test_reconnect_after_failure_tries_configured_mode_first(self, mock_clients):
        import pypowerwall
        self._fail_all(mock_clients)
        pw = pypowerwall.Powerwall(host="10.42.1.56", password="LNDYT")
        assert pw.mode == "local"
        # Second attempt succeeds - it must start with the configured (local) mode
        for mock_cls in mock_clients.values():
            mock_cls.return_value.authenticate.side_effect = None
        assert pw.connect() is True
        assert pw.mode == "local"

    def test_failed_reconnect_preserves_tedapi_state(self, mock_clients):
        """A fully-failed reconnect must not leave pw.tedapi=False behind (#366).

        The local-mode exception handler zeroes tedapi/tedapi_mode while walking
        the fallback chain; on total failure both must be restored along with
        mode/cloudmode/fleetapi. A stale tedapi=False wedged the proxy's TEDAPI
        recovery thread forever - its loop gate never reached the reconnect call."""
        import pypowerwall
        # Connect successfully in full TEDAPI mode first
        pw = pypowerwall.Powerwall(host="192.168.91.1", password="", gw_pwd="ABCDELNDYT")
        assert pw.tedapi
        assert pw.tedapi_mode == "full"
        saved_tedapi = pw.tedapi
        # Now the gateway goes away and a reconnect fails across all modes
        self._fail_all(mock_clients)
        assert pw.connect(retry=False) is False
        assert pw.tedapi is saved_tedapi
        assert pw.tedapi_mode == "full"
        assert pw.mode == "local"

    def test_failed_reconnect_keeps_previous_client(self, mock_clients):
        """A fully-failed reconnect must not leave the last fallback attempt
        (an unauthenticated cloud client) as pw.client (#454): a local-only
        install then raised PyPowerwallCloudTeslaNotConnected on every call
        until the gateway came back."""
        import pypowerwall
        pw = pypowerwall.Powerwall(host="192.168.91.1", password="", gw_pwd="ABCDELNDYT")
        saved_client = pw.client
        assert saved_client is mock_clients['tedapi'].return_value
        self._fail_all(mock_clients)
        assert pw.connect(retry=False) is False
        assert pw.client is saved_client
        # The gateway is back: the next reconnect replaces it as usual
        mock_clients['tedapi'].return_value = new_client = MagicMock()
        assert pw.connect(retry=False) is True
        assert pw.client is new_client

    def test_failed_reconnect_after_cloud_failover_keeps_cloud(self, mock_clients):
        """After a failover to cloud, a fully-failed reconnect keeps the cloud
        client together with the cloud mode it runs in (#454), not with the
        configured local mode: pw.mode would say local while serving cloud."""
        import pypowerwall
        pw = pypowerwall.Powerwall(host="192.168.91.1", password="", gw_pwd="ABCDELNDYT")
        mock_clients['tedapi'].return_value.authenticate.side_effect = ConnectionError('down')
        mock_clients['fleet'].return_value.authenticate.side_effect = ConnectionError('down')
        assert pw.connect(retry=False) is True
        cloud_client = pw.client
        assert cloud_client is mock_clients['cloud'].return_value
        self._fail_all(mock_clients)
        assert pw.connect(retry=False) is False
        assert pw.client is cloud_client
        assert pw.mode == "cloud" and pw.cloudmode is True and pw.fleetapi is False
        assert not pw.tedapi and pw.tedapi_mode == "off"
        # Gateway back: the next reconnect still starts from local (#424)
        mock_clients['tedapi'].return_value.authenticate.side_effect = None
        assert pw.connect(retry=False) is True
        assert pw.mode == "local" and pw.tedapi and pw.tedapi_mode == "full"

    def test_reconnect_after_cloud_failover_tries_configured_mode_first(self, mock_clients):
        """After a *successful* failover to cloud, a later connect() must start
        from the configured local mode again, not resume in cloud (#424): the
        proxy's TEDAPI recovery reconnects this way, and resuming in cloud kept
        it on cloud until restart."""
        import pypowerwall
        pw = pypowerwall.Powerwall(host="192.168.91.1", password="", gw_pwd="ABCDELNDYT")
        assert pw.mode == "local" and pw.tedapi
        # Gateway down: local and FleetAPI fail, cloud succeeds
        mock_clients['tedapi'].return_value.authenticate.side_effect = ConnectionError('down')
        mock_clients['fleet'].return_value.authenticate.side_effect = ConnectionError('down')
        assert pw.connect(retry=False) is True
        assert pw.mode == "cloud" and pw.cloudmode is True
        assert not pw.tedapi
        # Gateway back: the reconnect must return to local TEDAPI
        mock_clients['tedapi'].return_value.authenticate.side_effect = None
        assert pw.connect(retry=False) is True
        assert pw.mode == "local"
        assert pw.cloudmode is False and pw.fleetapi is False
        assert pw.tedapi
        assert pw.tedapi_mode == "full"

    @pytest.mark.parametrize("fleetapi, remote", [(False, "cloud"), (True, "fleetapi")])
    def test_remote_reconnect_after_local_failover_clears_tedapi(self, mock_clients, fleetapi, remote):
        """A cloud/FleetAPI instance that failed over to local TEDAPI and then
        reconnects to its remote mode must not keep the local TEDAPI state:
        remote modes have no TEDAPI, and a stale tedapi_mode="v1r" would send
        v1r-only calls to the remote client."""
        import pypowerwall
        remote_mock = mock_clients['fleet' if fleetapi else 'cloud']
        for name in ('fleet', 'cloud'):
            mock_clients[name].return_value.authenticate.side_effect = ConnectionError('down')
        pw = pypowerwall.Powerwall(host="10.42.1.40", password="", gw_pwd="ABCDELNDYT",
                                   rsa_key_path="/keys/k.pem", email="x@example.com",
                                   cloudmode=True, fleetapi=fleetapi)
        # Remote failed at construction, so it failed over to local v1r
        assert pw.mode == "local" and pw.tedapi and pw.tedapi_mode == "v1r"
        # Remote is back: the reconnect returns to it with TEDAPI cleared
        remote_mock.return_value.authenticate.side_effect = None
        assert pw.connect(retry=False) is True
        assert pw.mode == remote and pw.cloudmode is True and pw.fleetapi is fleetapi
        assert pw.tedapi is False
        assert pw.tedapi_mode == "off"
        assert pw.schedule_max_backup(60) is None

    def test_failed_initial_connect_leaves_tedapi_off(self, mock_clients):
        """Total failure on the very first connect restores the initial
        (tedapi=False, tedapi_mode="off") state, not a partial mutation."""
        import pypowerwall
        self._fail_all(mock_clients)
        pw = pypowerwall.Powerwall(host="192.168.91.1", password="", gw_pwd="ABCDELNDYT")
        assert pw.tedapi is False
        assert pw.tedapi_mode == "off"
        assert pw.mode == "local"
