"""Exercise live status projection without chart or history queries."""
import ast
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock

from test_coordinator import Hass, State, now
from thermal_pilot.const import DEFAULTS, ROOM_DEFAULTS
from thermal_pilot.coordinator import PilotCoordinator


class StatusCardTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.hass = Hass(directory.name)
        self.kitchen = {**ROOM_DEFAULTS, 'id': 'kitchen', 'name': 'Kitchen', 'thermostat': 'climate.kitchen'}
        self.garage = {**ROOM_DEFAULTS, 'id': 'garage', 'name': 'Garage', 'thermostat': 'climate.garage',
                       'is_garage': True, 'garage_heat_source': 'air_to_air',
                       'garage_door_entities': ['binary_sensor.garage']}
        self.storage = {**ROOM_DEFAULTS, 'id': 'storage', 'name': 'Second garage', 'is_garage': True,
                        'garage_heat_source': 'electric_resistance',
                        'garage_door_entities': ['binary_sensor.storage'], 'garage_door_warning_minutes': 10}
        entry = SimpleNamespace(entry_id='main', options={}, data={
            **DEFAULTS, 'rooms': [self.kitchen, self.garage, self.storage],
            'simulation_enabled': False, 'live_control_confirmed': True, 'heating_enabled': True,
        })
        self.coordinator = PilotCoordinator(self.hass, entry)
        self.coordinator.data = None
        self.addCleanup(self.coordinator.stop)
        self.end = now.timestamp() + 3600

    def test_live_snapshot_reports_relevant_conditions(self):
        c = self.coordinator
        c.data = {
            'source_status': {'outdoor': False, 'prices': False, 'prices_required': True,
                              'water_required': False, 'water': False},
            'control': {'fallback_rooms': ['Kitchen']},
            'warnings': [
                'Thermostat control: Kitchen: thermostat unavailable; target will be retried.',
                'Thermostat control: Garage: heat pump unavailable.',
                'Thermostat control: Winter fallback targets are being used because required data or a current heating plan is unavailable: Kitchen.',
                'Thermostat control: Retired room: thermostat unavailable; target will be retried.',
            ],
            'rooms': {'garage': {'pump_suggestion': {'reason': 'Garage door open: heating paused'}}},
            'solar_heating': {'active': True, 'sessions': {'storage': {}, 'garage': {}}},
        }
        c.away_status = {'active': True, 'source': 'calendar', 'person_count': 0,
                         'occurrences': [{'active': True, 'end': self.end}]}
        c.manual_sessions = {'garage': {'ends': self.end, 'mode': 'heat'},
                             'kitchen': {'ends': self.end, 'mode': 'heat', 'target': 23, 'scheduled': True},
                             'storage': {'ends': now.timestamp() - 1, 'mode': 'heat'}}
        self.hass.states['binary_sensor.garage'] = State('on', {'friendly_name': 'Main door'})
        door = State('on', {'friendly_name': 'Side door'})
        door.last_changed = now - timedelta(minutes=11)
        self.hass.states['binary_sensor.storage'] = door
        data = c.status_card_data(now)
        self.assertEqual(data['mode'], 'Live control')
        self.assertEqual(data['missing'], ['Outdoor temperature', 'Electricity prices from now'])
        self.assertEqual(data['fallback'], {'season': 'winter', 'rooms': ['Kitchen']})
        self.assertEqual(data['away'], {'source': 'calendar', 'ends': self.end})
        self.assertEqual([len(messages) for messages in data['errors'].values()], [1, 1])
        self.assertEqual(data['manual'], [{'name': 'Kitchen', 'mode': 'heat', 'ends': self.end,
                                          'target': 23, 'scheduled': True}])
        self.assertEqual(data['solar'], ['Second garage'])
        self.assertEqual(data['garage_paused'], [{'name': 'Garage', 'doors': ['Main door']}])
        self.assertEqual(data['garage_open'], [{'name': 'Second garage', 'doors': ['Side door']}])

        c.away_status['person_count'] = 1
        door.state = 'off'
        self.assertIsNone(c.status_card_data(now)['away'])
        self.assertEqual(c.status_card_data(now)['garage_open'], [])
        self.assertIsNone(c.status_card_data(now + timedelta(hours=2))['away'])

    def test_mode_fallback_and_inactive_features(self):
        c = self.coordinator
        c.data = {'source_status': {'outdoor': True, 'prices_required': False, 'water_required': False}}
        c.away_status = {'active': True, 'source': 'automatic', 'person_count': 0}
        self.assertEqual(c.status_card_data(now)['away'], {'source': 'automatic', 'ends': None})
        self.assertFalse(c.status_card_data(now)['missing'])
        self.assertIsNone(c.status_card_data(now)['fallback'])
        c.settings['simulation_enabled'] = True
        self.assertEqual(c.status_card_data(now)['mode'], 'Simulation')
        self.assertIsNone(c.status_card_data(now)['away'])
        c.settings.update(heating_enabled=False, apply_season_setpoints=True)
        c.fallback_state = {'summer': True}
        c.applied_season_targets = {
            'kitchen': [False, c.settings['summer_setpoint'], self.kitchen['thermostat']],
        }
        self.assertEqual(c.status_card_data(now)['fallback'], {'season': 'summer', 'rooms': ['Kitchen']})
        self.assertEqual(c.status_card_data(now)['mode'], 'Season setpoint control')

    def test_endpoint_is_admin_only_and_returns_status_without_settings(self):
        source = Path(__file__).resolve().parents[1] / 'custom_components/thermal_pilot/__init__.py'
        handler = next(node for node in ast.parse(source.read_text()).body
                       if isinstance(node, ast.FunctionDef) and node.name == 'ws_status_card')
        self.assertIn('websocket_api.require_admin', [ast.unparse(item) for item in handler.decorator_list])
        handler.decorator_list = []
        namespace = {'DOMAIN': 'thermal_pilot', 'PilotCoordinator': PilotCoordinator,
                     'dt_util': SimpleNamespace(utcnow=lambda: now)}
        exec(compile(ast.Module(body=[handler], type_ignores=[]), str(source), 'exec'), namespace)
        hass = SimpleNamespace(data={'thermal_pilot': {'_registered': True, 'main': self.coordinator}})
        connection = Mock()
        namespace['ws_status_card'](hass, connection, {'id': 2})
        connection.send_result.assert_called_once_with(2, {'status': self.coordinator.status_card_data(now)})
