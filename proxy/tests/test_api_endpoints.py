import json
import unittest
from http import HTTPStatus
from io import BytesIO
from unittest.mock import Mock, patch

from proxy.server import Handler
from proxy.tests.test_csv_endpoints import BaseDoGetTest, common_patches


class TestFreqEndpoint(BaseDoGetTest):
    """Test cases for /freq endpoint"""

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.safe_pw_call')
    def test_freq_basic_output(self, proxystats_lock, mock_safe_pw_call, mock_pw):
        """Test /freq endpoint basic output with battery_blocks and vitals"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/freq"
            
            # Mock system_status call with battery_blocks
            def safe_pw_call_side_effect(*args, **kwargs):
                if args[0] == mock_pw.system_status:
                    return {
                        'battery_blocks': [
                            {
                                'PackagePartNumber': 'PW123',
                                'PackageSerialNumber': 'SN001',
                                'f_out': 60.0,
                                'p_out': 1000,
                                'q_out': 50,
                                'v_out': 240.0,
                                'i_out': 4.2
                            }
                        ]
                    }
                elif args[0] == mock_pw.vitals:
                    return {
                        'TEPINV1': {
                            'PINV_Fout': 59.98,
                            'PINV_VSplit1': 120.5,
                            'PINV_VSplit2': 119.8
                        }
                    }
                elif args[0] == mock_pw.grid_status:
                    return 1  # UP
                return None
            
            mock_safe_pw_call.side_effect = safe_pw_call_side_effect
            
            self.handler.do_GET()
            
            self.handler.send_response.assert_called_with(HTTPStatus.OK)
            result = self.get_written_text()
            data = json.loads(result)
            
            # Verify battery_blocks data
            self.assertEqual(data['PW1_PackagePartNumber'], 'PW123')
            self.assertEqual(data['PW1_f_out'], 60.0)
            self.assertEqual(data['PW1_v_out'], 240.0)
            
            # Verify vitals data
            self.assertEqual(data['PW1_name'], 'TEPINV1')
            self.assertEqual(data['PW1_PINV_Fout'], 59.98)
            self.assertEqual(data['PW1_PINV_VSplit1'], 120.5)
            
            # Verify grid status
            self.assertEqual(data['grid_status'], 1)

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.safe_pw_call')
    def test_freq_with_meter_data(self, proxystats_lock, mock_safe_pw_call, mock_pw):
        """Test /freq endpoint with TESYNC/TEMSA meter data"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/freq"
            
            def safe_pw_call_side_effect(*args, **kwargs):
                if args[0] == mock_pw.system_status:
                    return {'battery_blocks': []}
                elif args[0] == mock_pw.vitals:
                    return {
                        'TESYNC1': {
                            'ISLAND_FreqL1_Load': 60.01,
                            'METER_X_CTA_InstRealPower': 5000
                        }
                    }
                elif args[0] == mock_pw.grid_status:
                    return 1
                return None
            
            mock_safe_pw_call.side_effect = safe_pw_call_side_effect
            
            self.handler.do_GET()
            
            result = self.get_written_text()
            data = json.loads(result)
            
            # Verify meter/island metrics are included
            self.assertEqual(data['ISLAND_FreqL1_Load'], 60.01)
            self.assertEqual(data['METER_X_CTA_InstRealPower'], 5000)

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.safe_pw_call')
    def test_freq_cache_behavior(self, proxystats_lock, mock_safe_pw_call, mock_pw):
        """Test /freq endpoint caching"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/freq"
            
            call_count = 0
            def safe_pw_call_side_effect(*args, **kwargs):
                nonlocal call_count
                call_count += 1
                if args[0] == mock_pw.system_status:
                    return {'battery_blocks': []}
                elif args[0] == mock_pw.vitals:
                    return {}
                elif args[0] == mock_pw.grid_status:
                    return 1
                return None
            
            mock_safe_pw_call.side_effect = safe_pw_call_side_effect
            
            # First call - should hit the API
            self.handler.do_GET()
            first_call_count = call_count
            
            # Second call - should use cache
            self.handler.wfile = BytesIO()
            self.handler.do_GET()
            second_call_count = call_count
            
            # Verify cache was used (no new API calls)
            self.assertEqual(first_call_count, second_call_count)


class TestPodEndpoint(BaseDoGetTest):
    """Test cases for /pod endpoint"""

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.safe_pw_call')
    def test_pod_basic_output(self, proxystats_lock, mock_safe_pw_call, mock_pw):
        """Test /pod endpoint basic output"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/pod"
            
            def safe_pw_call_side_effect(*args, **kwargs):
                if args[0] == mock_pw.system_status:
                    return {
                        'battery_blocks': [
                            {
                                'PackagePartNumber': 'PW2-123',
                                'PackageSerialNumber': 'TG123456',
                                'nominal_energy_remaining': 13500,
                                'nominal_full_pack_energy': 14000,
                                'pinv_state': 'PV_Active',
                                'p_out': 1500,
                                'v_out': 240.5,
                                'f_out': 60.0
                            }
                        ],
                        'nominal_full_pack_energy': 14000,
                        'nominal_energy_remaining': 13500
                    }
                elif args[0] == mock_pw.vitals:
                    return {
                        'TEPOD1': {
                            'POD_ActiveHeating': 0,
                            'POD_ChargeComplete': 0,
                            'POD_available_charge_power': 5000,
                            'POD_nom_energy_remaining': 13500,
                            'POD_nom_full_pack_energy': 14000
                        }
                    }
                elif args[0] == mock_pw.get_time_remaining:
                    return 18.5
                elif args[0] == mock_pw.get_reserve:
                    return 20.0
                return None
            
            mock_safe_pw_call.side_effect = safe_pw_call_side_effect
            
            self.handler.do_GET()
            
            self.handler.send_response.assert_called_with(HTTPStatus.OK)
            result = self.get_written_text()
            data = json.loads(result)
            
            # Verify battery block data
            self.assertEqual(data['PW1_PackagePartNumber'], 'PW2-123')
            self.assertEqual(data['PW1_POD_nom_energy_remaining'], 13500)
            self.assertEqual(data['PW1_pinv_state'], 'PV_Active')
            
            # Verify vitals overlay
            self.assertEqual(data['PW1_name'], 'TEPOD1')
            self.assertEqual(data['PW1_POD_available_charge_power'], 5000)
            
            # Verify aggregates
            self.assertEqual(data['nominal_full_pack_energy'], 14000)
            self.assertEqual(data['time_remaining_hours'], 18.5)
            self.assertEqual(data['backup_reserve_percent'], 20.0)

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.safe_pw_call')
    def test_pod_multiple_batteries(self, proxystats_lock, mock_safe_pw_call, mock_pw):
        """Test /pod endpoint with multiple Powerwalls"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/pod"
            
            def safe_pw_call_side_effect(*args, **kwargs):
                if args[0] == mock_pw.system_status:
                    return {
                        'battery_blocks': [
                            {'PackageSerialNumber': 'SN001', 'p_out': 1000},
                            {'PackageSerialNumber': 'SN002', 'p_out': 1200}
                        ],
                        'nominal_full_pack_energy': 28000,
                        'nominal_energy_remaining': 25000
                    }
                elif args[0] == mock_pw.vitals:
                    return {
                        'TEPOD1': {'POD_nom_energy_remaining': 12500},
                        'TEPOD2': {'POD_nom_energy_remaining': 12500}
                    }
                elif args[0] == mock_pw.get_time_remaining:
                    return 20.0
                elif args[0] == mock_pw.get_reserve:
                    return 15.0
                return None
            
            mock_safe_pw_call.side_effect = safe_pw_call_side_effect
            
            self.handler.do_GET()
            
            result = self.get_written_text()
            data = json.loads(result)
            
            # Verify both batteries are present
            self.assertEqual(data['PW1_PackageSerialNumber'], 'SN001')
            self.assertEqual(data['PW2_PackageSerialNumber'], 'SN002')
            self.assertEqual(data['PW1_name'], 'TEPOD1')
            self.assertEqual(data['PW2_name'], 'TEPOD2')

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.safe_pw_call')
    def test_pod_status_flags_null_when_unavailable(self, proxystats_lock, mock_safe_pw_call, mock_pw):
        """POD status flags stay null when vitals have no value, ints otherwise (#179)"""
        flags = (
            'POD_ActiveHeating', 'POD_ChargeComplete', 'POD_ChargeRequest',
            'POD_DischargeComplete', 'POD_PermanentlyFaulted',
            'POD_PersistentlyFaulted', 'POD_enable_line',
        )
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/pod"

            def safe_pw_call_side_effect(*args, **kwargs):
                if args[0] == mock_pw.system_status:
                    return {'battery_blocks': [{}, {}]}
                elif args[0] == mock_pw.vitals:
                    return {
                        # TEDAPI vitals: no source for the flags
                        'TEPOD--1': {f: None for f in flags},
                        # Local vitals: real booleans, one key missing
                        'TEPOD--2': {
                            'POD_ActiveHeating': False,
                            'POD_ChargeComplete': True,
                            'POD_ChargeRequest': 0,
                            'POD_DischargeComplete': 1,
                            'POD_PermanentlyFaulted': False,
                            'POD_PersistentlyFaulted': False,
                        },
                    }
                return None

            mock_safe_pw_call.side_effect = safe_pw_call_side_effect

            self.handler.do_GET()

            data = json.loads(self.get_written_text())
            for f in flags:
                self.assertIn('PW1_%s' % f, data)
                self.assertIsNone(data['PW1_%s' % f], f)
            self.assertEqual(data['PW2_POD_ActiveHeating'], 0)
            self.assertEqual(data['PW2_POD_ChargeComplete'], 1)
            self.assertEqual(data['PW2_POD_ChargeRequest'], 0)
            self.assertEqual(data['PW2_POD_DischargeComplete'], 1)
            self.assertEqual(data['PW2_POD_PermanentlyFaulted'], 0)
            self.assertEqual(data['PW2_POD_PersistentlyFaulted'], 0)
            self.assertIsNone(data['PW2_POD_enable_line'])

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.safe_pw_call')
    def test_pod_null_handling(self, proxystats_lock, mock_safe_pw_call, mock_pw):
        """Test /pod endpoint with null values"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/pod"
            
            # All calls return None
            mock_safe_pw_call.return_value = None
            
            self.handler.do_GET()
            
            result = self.get_written_text()
            data = json.loads(result)
            
            # Should return empty/null aggregates
            self.assertIsNone(data.get('nominal_full_pack_energy'))
            self.assertIsNone(data.get('time_remaining_hours'))


class TestTempsEndpoint(BaseDoGetTest):
    """Test cases for /temps/pw with Powerwall 3 temps (TEPOD pack temps)"""

    PW3_TEMPS = {
        "TEPOD--1707000-11-J--TG12000000001Z": 39.7,
        "TEPOD--2707000-11-J--TG12000000004Z": 38.0,
        "TEPOD--1707000-11-J--TG12000000002Z": 39.5,
    }

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.safe_pw_call')
    def test_temps_pw_maps_pw3_packs_in_order(self, proxystats_lock, mock_safe_pw_call, mock_pw):
        """PWn_temp follows temps() order, which matches /pod PWn numbering"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/temps/pw"
            mock_safe_pw_call.side_effect = lambda func, *a, **k: (
                dict(self.PW3_TEMPS) if func == mock_pw.temps else None)

            self.handler.do_GET()

            self.handler.send_response.assert_called_with(HTTPStatus.OK)
            data = json.loads(self.get_written_text())
            self.assertEqual(data, {"PW1_temp": 39.7, "PW2_temp": 38.0, "PW3_temp": 39.5})

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.safe_pw_call')
    def test_temps_pw_missing_reading_keeps_numbering(self, proxystats_lock, mock_safe_pw_call, mock_pw):
        """A battery without a reading stays in its PWn slot as null"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/temps/pw"
            temps = {"TEPOD--1707000-11-J--TG12000000001Z": None,
                     "TEPOD--1707000-11-J--TG12000000002Z": 39.5}
            mock_safe_pw_call.side_effect = lambda func, *a, **k: (
                dict(temps) if func == mock_pw.temps else None)

            self.handler.do_GET()

            self.handler.send_response.assert_called_with(HTTPStatus.OK)
            self.assertEqual(json.loads(self.get_written_text()), {"PW1_temp": None, "PW2_temp": 39.5})

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.safe_pw_call')
    def test_temps_pw_empty_when_no_temps(self, proxystats_lock, mock_safe_pw_call, mock_pw):
        """No temperature data still returns an empty JSON object"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/temps/pw"
            mock_safe_pw_call.return_value = {}

            self.handler.do_GET()

            self.handler.send_response.assert_called_with(HTTPStatus.OK)
            self.assertEqual(json.loads(self.get_written_text()), {})


class TestJsonEndpoint(BaseDoGetTest):
    """Test cases for /json endpoint"""

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.neg_solar', False)
    @patch('proxy.server.safe_endpoint_call')
    @patch('proxy.server.safe_pw_call')
    def test_json_basic_output(self, proxystats_lock, mock_safe_pw_call, mock_safe_endpoint_call, mock_pw):
        """Test /json endpoint basic output"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/json"
            
            # Mock aggregates call
            mock_safe_endpoint_call.return_value = {
                'site': {'instant_power': 100},
                'solar': {'instant_power': 5000},
                'battery': {'instant_power': -2000},
                'load': {'instant_power': 3100}
            }
            
            # Mock other calls
            def safe_pw_call_side_effect(*args, **kwargs):
                if args[0] == mock_pw.level:
                    return 75.5
                elif args[0] == mock_pw.grid_status:
                    return "UP"
                elif args[0] == mock_pw.get_reserve:
                    return 20.0
                elif args[0] == mock_pw.get_time_remaining:
                    return 15.5
                elif args[0] == mock_pw.system_status:
                    return {
                        'nominal_full_pack_energy': 14000,
                        'nominal_energy_remaining': 10570
                    }
                elif args[0] == mock_pw.strings:
                    return {'A': {'Connected': True, 'Current': 5.5}}
                return None
            
            mock_safe_pw_call.side_effect = safe_pw_call_side_effect
            
            self.handler.do_GET()
            
            self.handler.send_response.assert_called_with(HTTPStatus.OK)
            result = self.get_written_text()
            data = json.loads(result)
            
            # Verify all fields
            self.assertEqual(data['grid'], 100)
            self.assertEqual(data['home'], 3100)
            self.assertEqual(data['solar'], 5000)
            self.assertEqual(data['battery'], -2000)
            self.assertEqual(data['soe'], 75.5)
            self.assertEqual(data['grid_status'], 1)  # UP = 1
            self.assertEqual(data['reserve'], 20.0)
            self.assertEqual(data['time_remaining_hours'], 15.5)
            self.assertEqual(data['full_pack_energy'], 14000)
            self.assertEqual(data['energy_remaining'], 10570)
            self.assertIn('A', data['strings'])

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.neg_solar', False)
    @patch('proxy.server.safe_endpoint_call')
    @patch('proxy.server.safe_pw_call')
    def test_json_negative_solar_correction(self, proxystats_lock, mock_safe_pw_call, mock_safe_endpoint_call, mock_pw):
        """Test /json endpoint with negative solar correction"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/json"
            
            # Mock aggregates with negative solar
            mock_safe_endpoint_call.return_value = {
                'site': {'instant_power': 100},
                'solar': {'instant_power': -50},
                'battery': {'instant_power': 200},
                'load': {'instant_power': 250}
            }
            
            mock_safe_pw_call.side_effect = lambda *args, **kwargs: (
                50.0 if args[0] == mock_pw.level else
                "UP" if args[0] == mock_pw.grid_status else
                20.0 if args[0] == mock_pw.get_reserve else
                10.0 if args[0] == mock_pw.get_time_remaining else
                {} if args[0] == mock_pw.system_status else
                {} if args[0] == mock_pw.strings else None
            )
            
            self.handler.do_GET()
            
            result = self.get_written_text()
            data = json.loads(result)
            
            # Verify solar clamped to 0 and home adjusted
            self.assertEqual(data['solar'], 0)
            self.assertEqual(data['home'], 300)  # 250 - (-50)

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.neg_solar', False)
    @patch('proxy.server.safe_endpoint_call')
    @patch('proxy.server.safe_pw_call')
    def test_json_aggregates_optimization(self, proxystats_lock, mock_safe_pw_call, mock_safe_endpoint_call, mock_pw):
        """Test /json endpoint uses single aggregates call"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/json"
            
            mock_safe_endpoint_call.return_value = {
                'site': {'instant_power': 100},
                'solar': {'instant_power': 200},
                'battery': {'instant_power': -50},
                'load': {'instant_power': 250}
            }
            
            # Mock safe_pw_call with appropriate return values
            mock_safe_pw_call.side_effect = lambda *args, **kwargs: (
                50.0 if args[0] == mock_pw.level else
                "UP" if args[0] == mock_pw.grid_status else
                20.0 if args[0] == mock_pw.get_reserve else
                10.0 if args[0] == mock_pw.get_time_remaining else
                {} if args[0] == mock_pw.system_status else
                {} if args[0] == mock_pw.strings else None
            )
            
            self.handler.do_GET()
            
            # Verify aggregates was called once
            mock_safe_endpoint_call.assert_called_once_with(
                "/aggregates", mock_pw.poll, "/api/meters/aggregates", jsonformat=False
            )
            
            # Verify individual power methods were NOT called
            for call in mock_safe_pw_call.call_args_list:
                method = call[0][0]
                # None of these should be called since we use aggregates
                self.assertNotEqual(method, mock_pw.grid)
                self.assertNotEqual(method, mock_pw.solar)
                self.assertNotEqual(method, mock_pw.battery)
                self.assertNotEqual(method, mock_pw.home)

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.neg_solar', False)
    @patch('proxy.server.safe_endpoint_call')
    @patch('proxy.server.safe_pw_call')
    def test_json_null_aggregates(self, proxystats_lock, mock_safe_pw_call, mock_safe_endpoint_call, mock_pw):
        """Test /json endpoint with null aggregates"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/json"
            
            # Aggregates returns None (timeout/error)
            mock_safe_endpoint_call.return_value = None
            mock_safe_pw_call.return_value = 0
            
            self.handler.do_GET()
            
            result = self.get_written_text()
            data = json.loads(result)
            
            # All power values should be 0
            self.assertEqual(data['grid'], 0)
            self.assertEqual(data['home'], 0)
            self.assertEqual(data['solar'], 0)
            self.assertEqual(data['battery'], 0)


class TestBackendRoutesNoClient(BaseDoGetTest):
    """Regression tests: /cloud/* and /fleetapi/* must not raise AttributeError
    when the backend failed to initialize (pw.client is None) - PR #349 review"""

    @common_patches
    @patch('proxy.server.pw')
    def test_cloud_route_with_none_client(self, proxystats_lock, mock_pw):
        """Test /cloud/battery with cloudmode enabled but client None"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/cloud/battery"
            mock_pw.cloudmode = True
            mock_pw.fleetapi = False
            mock_pw.client = None

            self.handler.do_GET()

            self.handler.send_response.assert_called_with(HTTPStatus.OK)
            data = json.loads(self.get_written_text())
            self.assertIn('error', data)

    @common_patches
    @patch('proxy.server.pw')
    def test_fleetapi_route_with_none_client(self, proxystats_lock, mock_pw):
        """Test /fleetapi/info with fleetapi enabled but client None"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/fleetapi/info"
            mock_pw.fleetapi = True
            mock_pw.client = None

            self.handler.do_GET()

            self.handler.send_response.assert_called_with(HTTPStatus.OK)
            data = json.loads(self.get_written_text())
            self.assertIn('error', data)

    @common_patches
    @patch('proxy.server.pw')
    @patch('proxy.server.safe_pw_call')
    def test_pod_keeps_system_status_energy_when_vitals_null(
        self, proxystats_lock, mock_safe_pw_call, mock_pw
    ):
        """Null TEPOD vitals POD_nom_* must not wipe battery_blocks values (#226)"""
        with patch.dict('proxy.server._performance_cache', {}, clear=True):
            self.handler.path = "/pod"

            def safe_pw_call_side_effect(*args, **kwargs):
                if args[0] == mock_pw.system_status:
                    return {
                        'battery_blocks': [
                            {
                                'PackageSerialNumber': 'SN001',
                                'nominal_energy_remaining': 7143,
                                'nominal_full_pack_energy': 13758,
                            },
                            {
                                'PackageSerialNumber': 'SN002',
                                'nominal_energy_remaining': 1,
                                'nominal_full_pack_energy': 2,
                            },
                        ],
                        'nominal_full_pack_energy': 41112,
                        'nominal_energy_remaining': 21634,
                    }
                elif args[0] == mock_pw.vitals:
                    return {
                        # firmware 27.2.0 shape: null POD_nom_* values
                        'TEPOD1': {
                            'POD_nom_energy_remaining': None,
                            'POD_nom_energy_to_be_charged': None,
                            'POD_nom_full_pack_energy': None,
                        },
                        # non-null vitals values still win
                        'TEPOD2': {
                            'POD_nom_energy_remaining': 7155,
                            'POD_nom_energy_to_be_charged': 100,
                            'POD_nom_full_pack_energy': 13694,
                        },
                    }
                return None

            mock_safe_pw_call.side_effect = safe_pw_call_side_effect

            self.handler.do_GET()

            data = json.loads(self.get_written_text())
            # PW1: null vitals dropped - system_status values kept
            self.assertEqual(data['PW1_POD_nom_energy_remaining'], 7143)
            self.assertEqual(data['PW1_POD_nom_full_pack_energy'], 13758)
            self.assertIsNone(data['PW1_POD_nom_energy_to_be_charged'])
            # PW2: non-null vitals values still overwrite
            self.assertEqual(data['PW2_POD_nom_energy_remaining'], 7155)
            self.assertEqual(data['PW2_POD_nom_energy_to_be_charged'], 100)
            self.assertEqual(data['PW2_POD_nom_full_pack_energy'], 13694)
