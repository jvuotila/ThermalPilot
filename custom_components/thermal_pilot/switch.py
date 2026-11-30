"""Home Assistant switches for ThermalPilot settings."""
from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([PilotActive(coordinator), PilotAutomaticAway(coordinator)])


class PilotActive(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_name = 'ThermalPilot active'
    _attr_icon = 'mdi:radiator'
    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f'{coordinator.entry.entry_id}_active'
        self._attr_device_info = {'identifiers': {(DOMAIN, coordinator.entry.entry_id)}}

    @property
    def is_on(self):
        return self.coordinator.settings['heating_enabled']

    async def async_turn_on(self, **kwargs):
        self._set(True)

    async def async_turn_off(self, **kwargs):
        self._set(False)

    def _set(self, active):
        settings = {**self.coordinator.entry.options, 'heating_enabled': active}
        self.hass.config_entries.async_update_entry(self.coordinator.entry, options=settings)


class PilotAutomaticAway(CoordinatorEntity, SwitchEntity):
    """Use the saved automatic detection option as the switch state."""

    _attr_has_entity_name = True
    _attr_translation_key = 'automatic_away_detection'
    _attr_icon = 'mdi:home-export-outline'

    def __init__(self, coordinator):
        super().__init__(coordinator)
        entry_id = coordinator.entry.entry_id
        self._attr_unique_id = f'{entry_id}_automatic_away_detection'
        self._attr_device_info = {'identifiers': {(DOMAIN, entry_id)}}

    @property
    def is_on(self):
        entry = self.coordinator.entry
        return entry.options.get('away_automatic', entry.data.get('away_automatic', False))

    async def async_turn_on(self, **kwargs):
        await self._set_automatic_away(True)

    async def async_turn_off(self, **kwargs):
        await self._set_automatic_away(False)

    async def _set_automatic_away(self, enabled):
        coordinator = self.coordinator
        async with coordinator.backup_lock:
            if self.is_on == enabled:
                return
            entry = coordinator.entry
            if enabled:
                zone = entry.options.get('away_zone', entry.data.get('away_zone', ''))
                if not zone.startswith('zone.') or self.hass.states.get(zone) is None:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN, translation_key='automatic_away_requires_zone',
                    )
            self.hass.config_entries.async_update_entry(
                entry, options={**entry.options, 'away_automatic': enabled},
            )
        self.async_write_ha_state()
