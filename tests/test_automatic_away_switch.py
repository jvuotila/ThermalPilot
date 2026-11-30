"""Exercise the shared away option through Home Assistant adapter entry points."""

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

ROOT = Path(__file__).resolve().parents[1] / 'custom_components' / 'thermal_pilot'


class CoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator
        self.hass = coordinator.hass


class HomeAssistantError(Exception):
    def __init__(self, *, translation_domain, translation_key):
        self.translation_domain = translation_domain
        super().__init__(translation_key)


def load_adapter(filename, names, namespace):
    """Use the real integration methods with lightweight HA doubles."""
    path = ROOT / filename
    nodes = [node for node in ast.parse(path.read_text()).body if getattr(node, 'name', None) in names]
    for node in nodes:
        node.decorator_list = []
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), namespace)


class AutomaticAwaySwitchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.entry = SimpleNamespace(entry_id='home', data={'away_automatic': False}, options={
            'away_zone': 'zone.home', 'away_delay_hours': 3, 'heating_enabled': True,
        })

        def update_entry(entry, *, options):
            entry.options = options

        self.hass = SimpleNamespace(states={'zone.home': object()}, config_entries=SimpleNamespace(
            async_update_entry=Mock(side_effect=update_entry),
            async_unload_platforms=AsyncMock(),
            async_forward_entry_setups=AsyncMock(),
        ))
        self.coordinator = SimpleNamespace(
            entry=self.entry, hass=self.hass, backup_lock=asyncio.Lock(),
            settings={**self.entry.data, **self.entry.options},
            async_update_listeners=Mock(), async_request_refresh=AsyncMock(),
        )
        self.coordinator.update_settings = lambda settings: setattr(self.coordinator, 'settings', settings)
        self.hass.data = {'thermal_pilot': {'home': self.coordinator}}
        namespace = {
            'DOMAIN': 'thermal_pilot', 'PLATFORMS': ['switch'], 'CoordinatorEntity': CoordinatorEntity,
            'SwitchEntity': type('SwitchEntity', (), {}), 'HomeAssistantError': HomeAssistantError,
            'get_coordinator': lambda *_: self.coordinator,
            'stored_settings': lambda data, options: {**data, **options},
            'validate': lambda draft, *_args, **_kwargs: draft,
            'confirm_control_settings': lambda validated, *_: validated,
        }
        load_adapter('switch.py', {'async_setup_entry', 'PilotActive', 'PilotAutomaticAway'}, namespace)
        load_adapter('__init__.py', {'_options_updated', 'ws_save'}, namespace)
        entities = []
        await namespace['async_setup_entry'](self.hass, self.entry, entities.extend)
        self.assertEqual([type(entity).__name__ for entity in entities], ['PilotActive', 'PilotAutomaticAway'])
        self.switch = entities[1]
        self.switch.async_write_ha_state = Mock()
        self.options_updated = namespace['_options_updated']
        self.save = namespace['ws_save']

    async def test_automation_and_panel_share_saved_state_without_reloading_entities(self):
        self.assertFalse(self.switch.is_on)
        await self.switch.async_turn_on()
        self.assertTrue(self.switch.is_on)
        self.switch.async_write_ha_state.assert_called_once()
        self.assertEqual(self.entry.options['away_delay_hours'], 3)

        await self.options_updated(self.hass, self.entry)
        self.assertTrue(self.coordinator.settings['away_automatic'])
        self.coordinator.async_update_listeners.assert_called_once()

        connection = SimpleNamespace(send_result=Mock(), send_error=Mock())
        draft = {**self.coordinator.settings, 'away_automatic': False}
        await self.save(self.hass, connection, {'id': 1, 'settings': draft})
        self.assertFalse(self.switch.is_on)
        connection.send_result.assert_called_once_with(1, {'saved': True, 'away_automatic': False})
        await self.options_updated(self.hass, self.entry)
        self.assertFalse(self.coordinator.settings['away_automatic'])
        self.hass.config_entries.async_unload_platforms.assert_not_awaited()

        await self.switch.async_turn_on()
        await self.switch.async_turn_off()
        self.assertFalse(self.switch.is_on)

    async def test_automation_requires_a_saved_presence_zone_to_enable(self):
        del self.hass.states['zone.home']
        with self.assertRaisesRegex(HomeAssistantError, 'automatic_away_requires_zone'):
            await self.switch.async_turn_on()
        self.assertFalse(self.switch.is_on)
        self.hass.config_entries.async_update_entry.assert_not_called()

    async def test_saving_other_fields_preserves_a_newer_automation_change(self):
        await self.switch.async_turn_on()
        connection = SimpleNamespace(send_result=Mock(), send_error=Mock())
        draft = {**self.coordinator.settings, 'away_delay_hours': 4}
        del draft['away_automatic']
        await self.save(self.hass, connection, {'id': 1, 'settings': draft})
        self.assertTrue(self.switch.is_on)
        self.assertEqual(self.entry.options['away_delay_hours'], 4)
        connection.send_result.assert_called_once_with(1, {'saved': True, 'away_automatic': True})
