"""Read HA states, learn observed response, persist data, publish plans and reconcile opt-in thermostat control."""
from typing import Any, NamedTuple
from datetime import datetime, timedelta
from copy import deepcopy
from functools import partial
import logging
import asyncio
import sqlite3
from statistics import median
from zoneinfo import ZoneInfo
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.helpers.storage import Store
from homeassistant.helpers.event import async_track_point_in_utc_time, async_track_state_change_event
from homeassistant.util import dt as dt_util
from .const import DOMAIN, DEFAULTS, RESERVE_HOURS, ARCHIVE_KEEP_DAYS, WATER_REFERENCE, HISTORY_DAYS, MIN_LEARNING_INTERVAL_SECONDS
from .history import HistoryDatabase, OBSERVATION_BUCKET_SECONDS
from .cop import cop_priced_slots, cop_report_time, filter_cop_readings, forecast_cop, read_cop
from .control import ThermostatControl
from .air_control import AirHeatPumpControl, zone_temperature, binary
from .heating_assistance import update_room as update_assistance_room, forecast as assistance_forecast
from .solar_heating import SOLAR_THRESHOLD_SECONDS, production_kw, update_sessions
from .notifications import notify_away_reminder, notify_manual_door_pause, notify_garage_door_open
from .away import calendar_periods, change_calendar, person_count, room_exempt
from .away import overlay_plan as away_plan
from .away import update as update_away
from .fireplaces import active_fireplaces, fireplace_activity
from .fireplace_surface import WARM_SURFACE_EXCESS, sample_surface, surface_gain_rates, surface_heat_forecast
from .config import stored_settings, water_distribution, electric_heating, air_room, room_settings, resolved_rooms, zone_rooms, room_electric, price_required, learning_fingerprint, preferred_zone, garage_thermostat, room_heat_source, room_water_distribution, pump_uses_setpoints, pump_temperature_settings, heat_distribution_matches_source, pump_reports_standby_limits
from .config import room_floor_heating
from .shared_air import room_groups, coordinate_plans
from .sources import PriceSourceReader, PRICE_SOURCE_CHOICES, temperature_celsius, temperature_state_celsius, forecast_temperature, read_weather
from .model import Slot, garage_cycle_plan, number, stamp, initial_model, learn, learning_progress, response_lag, response_step, price_slots, plan, collection_state, thermostat_state, fallback_season, price_forecast_reserve, heat_retention, solar_signal, solar_facing, solar_enabled, floor_response_from_history
from .model import water_heating_factor
from .floor_response import FloorResponse, estimate_floor_response
from .manual_schedule import PLANNING_SECONDS, QUARTER_SECONDS, heating_window

_LOGGER = logging.getLogger(__name__)
PLAN_REFRESH_INTERVAL = timedelta(minutes=5)
FORECAST_ACCURACY_INTERVAL = timedelta(minutes=15)
MANUAL_RELEASE_RETRY = timedelta(minutes=1)
WATER_TEMPERATURE_BUCKETS = 24  # Two hours at one sample per five minutes.


HEAT_DISTRIBUTION_NOTICE = (
    'The saved heat source and heat distribution do not match. '
    'Open Climate setup → House heating settings, choose the heat source and distribution you use, and save.'
)


class PlanHistoryRead(NamedTuple):
    hours: int
    read_from: float
    revision: object
    task: asyncio.Future


class PilotCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry):
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=PLAN_REFRESH_INTERVAL)
        self.backup_lock = asyncio.Lock()
        self.entry = entry
        self.settings = stored_settings(entry.data, entry.options)
        self.store = Store(hass, 1, f'{DOMAIN}.{entry.entry_id}')
        self.models = {}
        self.history_db = HistoryDatabase(hass.config.path('.storage', f'{DOMAIN}.{entry.entry_id}.sqlite3'))
        self._plan_history_read: PlanHistoryRead | None = None
        self._forecast_accuracy: dict[str, Any] = {}
        self._forecast_accuracy_attempt: datetime | None = None
        self._forecast_accuracy_sampled_at: datetime | None = None
        self._forecast_accuracy_task: asyncio.Task[None] | None = None
        self._forecast_accuracy_generation = 0
        self.previous = {}
        self.forecast = []
        self.forecast_unit = None
        self.price_reader = PriceSourceReader(hass)
        self.forecast_updated = None
        self.forecast_entity = None
        self.forecast_type = None
        self.forecast_error = None
        self.config_fingerprint = {}
        self.suggested_runs = {}
        self.session_plans = {}
        self.garage_door_warnings = {}
        self.garage_door_warning_deadlines = []
        self.manual_sessions = {}
        self.manual_schedules = {}
        self._manual_schedule_retry_at = None
        # Each retiring device resets its manual heating cycle on the first pass.
        self._manual_release_pending: dict[str, bool] = {}
        self.solar_heating = {}
        self.heating_assistance = {}
        self.fireplace_surfaces = {}
        self.away = {}
        self.away_status = {}
        self.season = {}
        self.applied_season_targets = {}
        self.sensor_health = {'rooms': {}, 'last_notification_day': None}
        self._command_timer = None
        self._command_timer_generation = 0
        # Restored HA attributes may not reflect the device after an outage.
        self.control = ThermostatControl(hass, require_initial_write=True)
        self.air_control = AirHeatPumpControl(hass)
        self._air_was_live = False
        self.managed_rooms = {}
        self.fallback_state = {}
        self._plan_settings = None
        self._source_timer = None
        self._source_refresh_at = None
        self._source_unsubscribe = None
        self._last_refresh_started = None
        self._responsive_sources = set()
        self.wind_samples = []
        self.wind_source = None
        self.planning_water_samples: dict[int, float] = {}
        self.planning_water_source: str | None = None
        self.planning_air_samples: dict[tuple[str, str], dict[int, float]] = {}
        self.floor_profiles: dict[str, tuple[float, list, FloorResponse | None]] = {}

    def stop(self):
        self.history_db.invalidate_chart()
        self._invalidate_forecast_accuracy()
        self.cancel_command_timer()
        self.cancel_source_timer()
        if self._source_unsubscribe:
            self._source_unsubscribe()
            self._source_unsubscribe = None

    def update_settings(self, settings: dict[str, Any]) -> None:
        """Apply new settings under the backup lock before scheduling a refresh."""
        if settings != self.settings:
            self._invalidate_forecast_accuracy()
            self.floor_profiles.clear()
        self.settings = settings
        self.listen_sources()
        if self.manual_sessions or self.manual_schedules or self._manual_release_pending:
            now = dt_util.utcnow()
            self.retire_manual_sessions(now, self.configured_controllers())
            self.schedule_command_timer(now)

    def _invalidate_forecast_accuracy(self) -> None:
        # Let an in-flight executor read close its snapshot before starting another.
        self._forecast_accuracy_generation += 1
        self._forecast_accuracy = {}
        self._forecast_accuracy_attempt = None
        self._forecast_accuracy_sampled_at = None

    def _schedule_forecast_accuracy(self, now: datetime) -> None:
        if self._forecast_accuracy_task is not None:
            return
        previous = self._forecast_accuracy_attempt
        if previous is not None and timedelta(0) <= now - previous < FORECAST_ACCURACY_INTERVAL:
            return
        self._forecast_accuracy_attempt = now
        self._forecast_accuracy_task = asyncio.create_task(
            self._refresh_forecast_accuracy(now, self._forecast_accuracy_generation)
        )

    async def _refresh_forecast_accuracy(self, now: datetime, generation: int) -> None:
        try:
            if generation != self._forecast_accuracy_generation:
                return
            accuracy = await self.hass.async_add_executor_job(
                self.history_db.forecast_accuracy, (now - timedelta(days=7)).timestamp()
            )
            if generation == self._forecast_accuracy_generation:
                self._forecast_accuracy = accuracy
                self._forecast_accuracy_sampled_at = now
        except Exception:
            # The display keeps the last good statistics if a database read fails.
            if generation == self._forecast_accuracy_generation:
                _LOGGER.warning('Could not update room forecast accuracy.', exc_info=True)
        finally:
            self._forecast_accuracy_task = None

    def panel_data(self) -> dict[str, Any]:
        """Add display statistics without publishing a new heating plan."""
        data = self.data or {}
        rooms = data.get('rooms')
        if rooms is None:
            return data
        return {
            **data,
            'rooms': {room_id: {**room, 'forecast_accuracy': self._forecast_accuracy.get(room_id, {})}
                      for room_id, room in rooms.items()},
            'forecast_accuracy_sampled_at': (
                self._forecast_accuracy_sampled_at.isoformat() if self._forecast_accuracy_sampled_at else None
            ),
        }

    def status_card_data(self, now: datetime) -> dict[str, Any]:
        """Project current operating status without loading history or issuing commands."""
        data = self.data or {}
        settings = self.settings
        timestamp = now.timestamp()
        enabled = settings['heating_enabled']
        live = self.live_enabled()
        if not electric_heating(settings):
            mode = 'Comfort planning'
        elif live:
            mode = 'Live control' if enabled else 'Live control paused'
        elif not settings['simulation_enabled']:
            mode = 'Confirmation required'
        else:
            mode = 'Season setpoint control' if settings['apply_season_setpoints'] else 'Simulation'

        rooms = {room['id']: room for room in settings['rooms']}
        room_names = {room_id: room['name'] for room_id, room in rooms.items()}
        pumps = {room['name'] for room in rooms.values() if air_room(room, settings)}
        for zone in settings['heating_zones']:
            if zone['source_type'] == 'air_to_air':
                room_names['zone:' + zone['id']] = zone['name']
                pumps.add(zone['name'])

        source_status = data.get('source_status') or {}
        missing = []
        if enabled and source_status:
            if not source_status.get('outdoor'):
                missing.append('Outdoor temperature')
            if source_status.get('prices_required', True) and not source_status.get('prices'):
                missing.append('Electricity prices from now')
            if source_status.get('water_required') and not source_status.get('water'):
                missing.append('Heating water temperature')

        control = data.get('control') or {}
        fallback_rooms = list(dict.fromkeys(control.get('fallback_rooms', []))) if live else []
        if not live and not enabled and settings['apply_season_setpoints']:
            fallback_rooms = [
                room_names[room_id] for room_id, target in self.applied_season_targets.items()
                if room_id in rooms and list(target) == [False, self.fallback_target(rooms[room_id]), rooms[room_id]['thermostat']]
            ]
        fallback = None
        if fallback_rooms:
            fallback = {'season': self.fallback_summary()['season'], 'rooms': fallback_rooms}

        errors: dict[str, list[str]] = {'thermostat': [], 'pump': []}
        prefix = 'Thermostat control: '
        configured_names = set(room_names.values())
        for warning in data.get('warnings', []):
            detail = warning.removeprefix(prefix)
            name, separator, reason = detail.rpartition(': ')
            if (not separator or name not in configured_names
                    or (not warning.startswith(prefix)
                        and not reason.startswith(('season setpoint ', 'applying the season setpoint ')))):
                continue
            group = 'pump' if name in pumps else 'thermostat'
            if warning not in errors[group]:
                errors[group].append(warning)

        away = self.away_status
        presence = away.get('person_count')
        active_away = None
        if enabled and live and away.get('active') and (presence is None or presence == 0):
            source = away.get('source')
            active_periods = [period['end'] for period in away.get('occurrences', [])
                              if period.get('active') and period['end'] > timestamp]
            if source == 'automatic' or (source == 'calendar' and active_periods):
                active_away = {'source': source, 'ends': max(active_periods, default=None)}

        garage_paused, garage_open, door_protected = [], [], set()
        for room_id, room in rooms.items():
            if not room.get('is_garage') or not room_electric(room, settings):
                continue
            open_doors = []
            for entity in room.get('garage_door_entities', []):
                if binary(self.hass, entity) is True:
                    door = self.hass.states.get(entity)
                    opened = getattr(door, 'last_changed', None)
                    open_doors.append((door.attributes.get('friendly_name') or entity, opened))
            if not open_doors or not enabled:
                continue
            name = room['name']
            suggestion = data.get('rooms', {}).get(room_id, {}).get('pump_suggestion') or {}
            if live and suggestion.get('reason') == 'Garage door open: heating paused':
                door_protected.add(room_id)
                garage_paused.append({'name': name, 'doors': [door for door, _ in open_doors]})
            if not air_room(room, settings):
                stored = self.garage_door_warnings.get(room_id, {})
                since = stored.get('since', timestamp)
                overdue = [
                    door for door, opened in open_doors
                    if timestamp - (opened.timestamp() if opened is not None else since)
                    >= room['garage_door_warning_minutes'] * 60
                ]
                if overdue:
                    garage_open.append({'name': name, 'doors': overdue})

        manual = []
        solar = []
        if live and enabled:
            for room_id, session in self.manual_sessions.items():
                if room_id in room_names and session['ends'] > timestamp and room_id not in door_protected:
                    manual.append({'name': room_names[room_id], 'mode': session['mode'], 'ends': session['ends'],
                                   'target': session.get('target'), 'scheduled': bool(session.get('scheduled'))})
            solar = [room_names[key] for key in (data.get('solar_heating') or {}).get('sessions', {})
                     if key in room_names and key not in door_protected]
        return {
            'language': settings['language'], 'time_zone': self.hass.config.time_zone,
            'mode': mode, 'active': enabled, 'away': active_away, 'fallback': fallback,
            'missing': missing, 'errors': errors, 'manual': manual, 'solar': solar,
            'garage_open': garage_open, 'garage_paused': garage_paused,
        }

    async def read_plan_history(self, hours: int, now: datetime) -> list[dict[str, Any]]:
        """Share only an in-flight Plan read from the same history revision."""
        cutoff = now.timestamp() - hours * 3600
        while (pending := self._plan_history_read) is not None and not pending.task.done():
            task = pending.task
            if (pending.hours == hours and pending.read_from <= cutoff
                    and pending.revision is self.history_db.chart_revision):
                break
            # Serialize reads for other windows or revisions to bound executor work.
            try:
                await asyncio.shield(task)
            except Exception:
                # An unrelated query's error belongs to its own callers.
                pass
        else:
            # Read the full first bucket, then apply each caller's exact cutoff.
            bucket_seconds = OBSERVATION_BUCKET_SECONDS
            read_from = cutoff // bucket_seconds * bucket_seconds
            revision = self.history_db.chart_revision
            task = asyncio.ensure_future(self.hass.async_add_executor_job(self.history_db.read_chart, read_from))
            self._plan_history_read = PlanHistoryRead(hours, read_from, revision, task)
            task.add_done_callback(self._finish_plan_history_read)
        rows = await asyncio.shield(task)
        return self.history_db.trim_plan_chart(rows, cutoff)

    def _finish_plan_history_read(self, task: asyncio.Future) -> None:
        if self._plan_history_read is not None and self._plan_history_read.task is task:
            self._plan_history_read = None
        if not task.cancelled():
            # A read may fail after all the clients waiting for it disconnect.
            task.exception()

    def listen_sources(self) -> None:
        """Subscribe to configured inputs, including secondary-zone and garage sensors."""
        if self._source_unsubscribe:
            self._source_unsubscribe()
        source_keys = (
            'price_entity', 'price_forecast_entity', 'outdoor_entity',
            'away_zone', 'solar_power_entity', 'water_entity', 'weather_entity', 'wind_entity',
        )
        entities = {self.settings[key] for key in source_keys if self.settings[key] and self.settings[key] not in PRICE_SOURCE_CHOICES
                    and not (self.settings['price_entity'] == 'static' and key == 'price_forecast_entity')}
        entities.update(fireplace['surface_temperature_entity']
                        for fireplace in self.settings.get('fireplaces', [])
                        if fireplace.get('surface_temperature_entity'))
        if self.settings['price_entity'] == 'tibber' and self.settings['tibber_price_entity']:
            entities.add(self.settings['tibber_price_entity'])
        responsive = {
            self.settings['solar_power_entity'],
            *(fireplace.get('fireplace_entity') for fireplace in self.settings.get('fireplaces', [])),
        }
        primary_rooms = resolved_rooms(self.settings)
        rooms = primary_rooms + zone_rooms(self.settings)
        for room in rooms:
            for key in ('temperature_entity', 'thermostat', 'activity_entity'):
                if room.get(key):
                    entities.add(room[key])
            # Retain short relay and pump activity in history. Garage readings
            # also drive temperature limits and door protection.
            responsive.update((room.get('thermostat'), room.get('activity_entity')))
            if room.get('is_garage'):
                responsive.add(room.get('temperature_entity'))
        for room in primary_rooms:
            for key in ('garage_door_entities', 'garage_presence_entities'):
                responsive.update(room.get(key, []))
        responsive.discard(None)
        responsive.discard('')
        entities.update(responsive)
        self._responsive_sources = responsive
        self._source_unsubscribe = async_track_state_change_event(
            self.hass, entities, self.source_changed
        )

    @callback
    def source_changed(self, event: Any) -> None:
        """Coalesce ordinary measurements while keeping control events responsive."""
        entity = event.data.get('entity_id')
        old_state = event.data.get('old_state')
        new_state = event.data.get('new_state')
        if entity == self.settings['weather_entity']:
            self.forecast_updated = None
        thermostats = {
            room['thermostat']
            for room in resolved_rooms(self.settings) + zone_rooms(self.settings)
        }
        if (entity in thermostats and old_state and new_state
                and old_state.state == new_state.state
                and old_state.attributes.get('hvac_action') == new_state.attributes.get('hvac_action')):
            return
        urgent = (
            not old_state or not new_state
            or old_state.state in ('unknown', 'unavailable')
            or new_state.state in ('unknown', 'unavailable')
            or entity in (self.settings['price_entity'], self.settings['price_forecast_entity'], self.settings['away_zone'])
            or (self.settings['price_entity'] == 'tibber' and entity == self.settings['tibber_price_entity'])
        )
        now = dt_util.utcnow()
        refresh_at = now + timedelta(seconds=5 if urgent else 30)
        if not urgent and entity not in self._responsive_sources and self._last_refresh_started is not None:
            refresh_at = max(refresh_at, self._last_refresh_started + PLAN_REFRESH_INTERVAL)
        if self._source_refresh_at is not None and self._source_refresh_at <= refresh_at:
            return
        self.cancel_source_timer()

        async def refresh(_now):
            self._source_timer = None
            self._source_refresh_at = None
            await self.async_request_refresh()

        self._source_refresh_at = refresh_at
        self._source_timer = async_track_point_in_utc_time(
            self.hass, refresh, refresh_at
        )

    def cancel_source_timer(self) -> None:
        if self._source_timer is not None:
            self._source_timer()
            self._source_timer = None
        self._source_refresh_at = None

    def cancel_command_timer(self):
        self._command_timer_generation += 1
        if self._command_timer is not None:
            self._command_timer()
            self._command_timer = None

    def arm_command_timer(self, data: dict[str, Any], now: datetime) -> None:
        """Wake at the next target transition, horizon end, or pump acknowledgement."""
        future = []
        rooms = [*data.get('rooms', {}).values(), *data.get('zones', {}).values()]
        for room in rooms:
            planned = room.get('plan') or {}
            for command in planned.get('commands', []):
                command_time = stamp(command['time'])
                if command_time > now:
                    future.append(command_time)
        for room in rooms:
            rows = (room.get('plan') or {}).get('slots', [])
            if rows and stamp(rows[-1]['end']) > now:
                future.append(stamp(rows[-1]['end']))
        for session in self.manual_sessions.values():
            future.append(datetime.fromtimestamp(session['ends'], now.tzinfo))
        for schedule in self.manual_schedules.values():
            deadlines = [schedule['deadline'], schedule['deadline'] - PLANNING_SECONDS]
            if schedule.get('window'):
                deadlines.extend(schedule['window'])
            future.extend(datetime.fromtimestamp(deadline, now.tzinfo)
                          for deadline in deadlines if deadline > now.timestamp())
        if self._manual_schedule_retry_at is not None:
            future.append(self._manual_schedule_retry_at)
        if self._manual_release_pending:
            future.append(now + MANUAL_RELEASE_RETRY)
        solar_candidate = self.solar_heating.get('candidate')
        if solar_candidate:
            deadline = solar_candidate['since'] + SOLAR_THRESHOLD_SECONDS
            if deadline > now.timestamp():
                future.append(datetime.fromtimestamp(deadline, now.tzinfo))
        for session in self.solar_heating.get('sessions', {}).values():
            if session['minimum_until'] > now.timestamp():
                future.append(datetime.fromtimestamp(session['minimum_until'], now.tzinfo))
        for assistance in self.heating_assistance.values():
            for deadline in (assistance.get('minimum_until', 0), (assistance.get('pump_since') or 0) + 1800):
                if deadline > now.timestamp():
                    future.append(datetime.fromtimestamp(deadline, now.tzinfo))
        away_deadlines = [period[key] for period in calendar_periods(self.away_status) for key in ('start', 'end')]
        away_deadlines.append(self.away_status.get('automatic_start'))
        away_deadlines.extend(reminder['deadline'] for reminder in self.away_status.get('reminders', []))
        for deadline in away_deadlines:
            if deadline is not None and deadline > now.timestamp():
                future.append(datetime.fromtimestamp(deadline, now.tzinfo))
        for deadline in self.garage_door_warning_deadlines:
            if deadline > now.timestamp():
                future.append(datetime.fromtimestamp(deadline, now.tzinfo))
        for deadline in self.air_control.deadlines:
            if deadline > now.timestamp():
                future.append(datetime.fromtimestamp(deadline, now.tzinfo))
        if future:
            self.schedule_command_timer(max(now, min(future)))
        else:
            self.cancel_command_timer()

    def schedule_command_timer(self, when: datetime) -> None:
        self.cancel_command_timer()
        generation = self._command_timer_generation

        async def reconcile(scheduled: datetime) -> None:
            await self.update_command_state(scheduled, generation=generation)

        self._command_timer = async_track_point_in_utc_time(self.hass, reconcile, when)

    async def update_command_state(self, now: datetime, *, generation: int | None = None) -> None:
        async with self.backup_lock:
            if generation is not None:
                # A queued callback can outlive its timer while waiting for a refresh.
                if generation != self._command_timer_generation:
                    return
                self._command_timer = None
            now = max(now, dt_util.utcnow())
            try:
                await self._update_command_state(now)
            except (OSError, asyncio.TimeoutError):
                if generation is None:
                    raise
                _LOGGER.warning('Scheduled thermostat reconciliation failed; will retry.', exc_info=True)
                retry_at = max(now, dt_util.utcnow()) + timedelta(seconds=10)
                for session in self.manual_sessions.values():
                    deadline = datetime.fromtimestamp(session['ends'], now.tzinfo)
                    if now < deadline < retry_at:
                        retry_at = deadline
                self.schedule_command_timer(retry_at)

    async def _update_command_state(self, now: datetime) -> None:
        """Apply offset transitions between normal planning refreshes under the backup lock."""
        data = deepcopy(self.data or {})
        current_plan = self.settings['heating_enabled'] and (
            self._plan_settings == self.settings or not self.live_enabled()
        )
        if current_plan:
            rooms = [*data.get('rooms', {}).values(), *data.get('zones', {}).values()]
            for room in rooms:
                if room.get('plan'):
                    room['plan'].update(thermostat_state(room['plan'], now))
        data['updated'] = now.isoformat()
        data['control'] = await self.apply_live_targets(data, now)
        # Replace only the prior control errors; retain independent source warnings.
        warnings = [warning for warning in data.get('warnings', [])
                    if not warning.startswith('Thermostat control:')]
        warnings.extend(f'Thermostat control: {error}' for error in data['control']['errors'])
        data['warnings'] = warnings
        self.async_set_updated_data(data)
        self.arm_command_timer(data if current_plan else {}, now)

    async def load(self, *, restore_floor_heat: bool = True):
        self.planning_water_samples.clear()
        self.planning_water_source = None
        self.planning_air_samples.clear()
        saved = await self.store.async_load() or {}
        self.garage_door_warnings = saved.get('garage_door_warnings', {})
        self.models = saved.get('models', {})
        self.floor_profiles.clear()
        self.manual_sessions = saved.get('manual_sessions', {})
        self.manual_schedules = saved.get('manual_schedules', {})
        self._manual_schedule_retry_at = None
        self._manual_release_pending.clear()
        self.away = saved.get('away', {})
        self.heating_assistance = saved.get('heating_assistance', {})
        self.fireplace_surfaces = saved.get('fireplace_surfaces', {})
        for assistance in self.heating_assistance.values():
            assistance['samples'] = []
            assistance['pump_since'] = None
            # Commands may have continued during downtime. Do not attribute a
            # warm floor's cooling tail to the pump after restart.
            assistance['floor_settles_until'] = max(assistance.get('floor_settles_until', 0),
                dt_util.utcnow().timestamp() + 3 * self.settings['lag_hours'] * 3600)
        self.solar_heating = saved.get('solar_heating', {})
        if self.solar_heating:
            self.solar_heating['candidate'] = None
        self.season = saved.get('season', {})
        self.config_fingerprint = saved.get('fingerprints', {})
        rooms = resolved_rooms(self.settings)
        now = dt_util.utcnow()
        await self.hass.async_add_executor_job(self.history_db.initialize)
        await self.restore_floor_response(rooms, now, restore_floor_heat)
        for model in self.models.values():
            bank = model.get('air_lag_learning', {})
            bank.pop('last_time',None)
            for profile in bank.get('profiles',{}).values():
                profile['response'] = 0.0
        self.air_control.zone_seasons = saved.get('zone_seasons', {})
        self.air_control.thermal_modes = saved.get('pump_thermal_modes', {})
        self.air_control.reversals = saved.get('pump_reversals', {})
        self.applied_season_targets = saved.get('applied_season_targets', {})
        self.fallback_state = saved.get('fallback_state', {})
        self.managed_rooms = {room['thermostat']: room for room in saved.get('managed_rooms', {}).values()}
        self.sensor_health = saved.get('sensor_health', {'rooms': {}, 'last_notification_day': None})
        # Session checkpoints are local control continuity, not learned parameters.
        self.session_plans = {}
        self.suggested_runs = {}
        for room in rooms + zone_rooms(self.settings):
            checkpoint = saved.get('heating_sessions', {}).get(room['id'])
            if not checkpoint or checkpoint.get('fingerprint') != self.session_fingerprint(room):
                continue
            cutoff = now - timedelta(minutes=15)
            windows = checkpoint.get('thermostat_windows', [])
            sessions = checkpoint.get('sessions', [])
            if any(stamp(item['end']) > cutoff for item in windows + sessions):
                self.session_plans[room['id']] = checkpoint
                self.suggested_runs[room['id']] = deepcopy(checkpoint.get('run', {}))

    async def restore_floor_response(self, rooms, now, restore_floor_heat: bool):
        """Recover stored slab heat from relay history or a recent checkpoint."""
        floor_rooms = {}
        if restore_floor_heat and self.settings['heating_enabled']:
            for room in rooms:
                if room['id'] not in self.models or not room_floor_heating(room, self.settings):
                    continue
                fingerprint = learning_fingerprint(room, self.settings)
                if self.config_fingerprint.get(room['id']) == fingerprint:
                    floor_rooms[room['id']] = fingerprint
        now_timestamp = now.timestamp()
        lag_hours = self.settings['lag_hours']
        history = {}
        if floor_rooms:
            # Leave enough room for the brief outage and the first sample boundary.
            start = now_timestamp - (3 * lag_hours + .75) * 3600
            history = await self.hass.async_add_executor_job(
                self.history_db.recent_room_observations, list(floor_rooms), start, now_timestamp,
            )
        for room_id, model in self.models.items():
            response = number(model.get('response'), 0)
            # Older checkpoints only recorded the refresh time for the house.
            response_time = number(model.pop('response_time', self.season.get('time')))
            model['response'] = 0.0
            if room_id not in floor_rooms:
                continue
            recovered = floor_response_from_history(
                history[room_id], floor_rooms[room_id], now_timestamp, lag_hours,
            )
            if recovered is not None:
                model['response'] = recovered
                model['response_time'] = now_timestamp
                continue
            if (not self.season.get('collecting') or response_time is None
                    or not 0 < response <= 1):
                continue
            elapsed_hours = (now_timestamp - response_time) / 3600
            if not 0 <= elapsed_hours <= 0.5:
                continue
            if elapsed_hours:
                # Allow already stored heat to decay. Do not assume the valves
                # kept supplying heat while Home Assistant was offline.
                response, _ = response_step(response, 0, elapsed_hours, lag_hours)
            model['response'] = response
            model['response_time'] = now_timestamp

    async def planning_floor_response(self, room, model, current, fingerprint) -> FloorResponse | None:
        """Calibrate once a day off the event loop, then track the actual relay."""
        room_id = room['id']
        if (self.settings['house_heated_floor'] != 'concrete_slab'
                or room.get('shared_air_signature') or current['excluded']
                or min(model['heated_hours'], model['idle_hours']) < 12):
            return None
        now = current['time']
        cached = self.floor_profiles.get(room_id)
        if not cached or cached[1] != fingerprint or not 0 <= now - cached[0] < 86400:
            since = max(now - HISTORY_DAYS * 86400, number(model.get('learning_rate_since'), 0))

            def calibrate(snapshot):
                history = self.history_db.recent_room_observations([room_id], since, now)
                return estimate_floor_response(history[room_id], fingerprint, room, snapshot)

            try:
                profile = await self.hass.async_add_executor_job(calibrate, deepcopy(model))
            except (sqlite3.Error, ValueError):
                _LOGGER.warning("Floor history unavailable for %s, using configured lag", room_id,
                                exc_info=True)
                profile = None
            self.floor_profiles[room_id] = (now, fingerprint, profile)
        else:
            profile = cached[2]
        if profile and profile.advance(current):
            return profile
        return None

    def chart_temperatures(self) -> dict[str, Any]:
        """Read current values even in passive mode; zone policy matches live control."""
        rooms = {
            room['id']: self.value(room['temperature_entity'])
            for room in self.settings['rooms']
        }
        zones = {zone['id']: None for zone in self.settings.get('heating_zones', [])}
        for room in zone_rooms(self.settings):
            if room['id'] == 'zone:' + room['heating_zone_id']:
                zones[room['heating_zone_id']] = zone_temperature(self.hass, room, self.settings)[0]
        now = dt_util.utcnow()
        for fireplace in self.settings.get('fireplaces', []):
            if entity := fireplace.get('surface_temperature_entity'):
                zones[fireplace['id']] = self.fireplace_surface_temperature(entity, now)

        def target(entity):
            state = self.hass.states.get(entity) if entity else None
            if state and state.state not in ('unknown', 'unavailable'):
                return number(state.attributes.get('temperature'))
            return None

        targets = {
            'rooms': {room['id']: target(room.get('thermostat')) for room in self.settings['rooms']},
            'zones': {zone['id']: target(zone.get('thermostat'))
                      for zone in self.settings.get('heating_zones', [])},
        }
        return {'rooms': rooms, 'zones': zones, 'targets': targets}

    def collection_evidence(self):
        """Report observation times and the rooms with the lowest totals."""
        rooms = []
        for room in resolved_rooms(self.settings):
            model = self.models.get(room['id'], {})
            rooms.append({
                'name': room.get('name', ''),
                'heating_hours': model.get('heated_hours', 0),
                'idle_hours': model.get('idle_hours', 0),
            })
        evidence = {
            'rooms': len(rooms),
            'room_hours': [
                {'heating_hours': room['heating_hours'], 'idle_hours': room['idle_hours']}
                for room in rooms
            ],
        }
        for category in ('heating', 'idle'):
            field = f'{category}_hours'
            lowest = min(rooms, key=lambda room: room[field], default={})
            evidence[field] = lowest.get(field, 0)
            evidence[f'{category}_room'] = lowest.get('name', '')
        return evidence

    def value(self, entity):
        return temperature_state_celsius(self.hass.states.get(entity) if entity else None)

    def planning_air_temperature(
        self, source: tuple[str, str], temperature: float | None, now: datetime,
        intervals: int,
    ) -> float | None:
        """Reject isolated spikes without losing the live source availability check."""
        if temperature is None:
            self.planning_air_samples.pop(source, None)
            return None

        # Event-driven refreshes share one sample per five-minute interval so a
        # noisy sensor cannot outvote earlier readings by triggering more refreshes.
        interval = int(now.timestamp()) // 300
        oldest_interval = interval - intervals + 1
        samples = self.planning_air_samples.setdefault(source, {})
        for old_interval in list(samples):
            if not oldest_interval <= old_interval <= interval:
                del samples[old_interval]
        samples[interval] = temperature
        # With only two samples there is no evidence of which one is the spike.
        if len(samples) < 3:
            return temperature
        return median(samples.values())

    async def planning_water_temperature(
        self, water: float | None, water_rooms: list[dict[str, Any]], now: datetime,
    ) -> float | None:
        """Use two hours of supply readings to smooth short dips and cycling."""
        source = self.settings['water_entity']
        if source != self.planning_water_source:
            self.planning_water_samples.clear()
            self.planning_water_source = None
        if water is None:
            return None

        # Rapid source events or multiple rooms reporting the same supply
        # reading must not give it extra weight.
        sample_seconds = int(PLAN_REFRESH_INTERVAL.total_seconds())
        bucket = int(now.timestamp()) // sample_seconds * sample_seconds
        cutoff = bucket - (WATER_TEMPERATURE_BUCKETS - 1) * sample_seconds
        if self.planning_water_source is None:
            fingerprints = {
                room['id']: learning_fingerprint(room, self.settings) for room in water_rooms
            }
            stored = await self.hass.async_add_executor_job(
                self.history_db.recent_room_observations, list(fingerprints), cutoff, now.timestamp(),
            )
            for room_id, rows in stored.items():
                fingerprint = fingerprints[room_id]
                for row in rows:
                    if (row.get('forecast_context') or [])[:len(fingerprint)] != fingerprint:
                        continue
                    observed_water = number(row.get('water'))
                    if observed_water is not None:
                        observed_bucket = int(row['time']) // sample_seconds * sample_seconds
                        self.planning_water_samples[observed_bucket] = observed_water
            self.planning_water_source = source

        self.planning_water_samples[bucket] = water
        self.planning_water_samples = {
            key: value for key, value in self.planning_water_samples.items() if cutoff <= key <= bucket
        }
        return median(self.planning_water_samples.values())

    def wind_reading(self, now):
        """Optional, bounded, smoothed input; frozen readings expire after two hours."""
        entity = self.settings['wind_entity']
        if entity != self.wind_source:
            self.wind_samples = []
            self.wind_source = entity
        status = {'enabled': bool(entity), 'available': False, 'speed': None}
        if not entity:
            return status
        state = self.hass.states.get(entity)
        value = number(state.state) if state else None
        factors = {'m/s': 1, 'km/h': 1 / 3.6, 'mph': 0.44704, 'kn': 0.514444, 'knots': 0.514444}
        unit = str(state.attributes.get('unit_of_measurement', '')).strip().lower() if state else ''
        times = [getattr(state, key, None) for key in ('last_updated', 'last_reported')] if state else []
        fresh = [t for t in times if hasattr(t, 'timestamp')]
        valid = state and state.state not in ('unknown', 'unavailable') and (value is not None) and (unit in factors) and fresh
        if valid:
            value *= factors[unit]
            valid = 0 <= value <= 60 and all((0 <= now.timestamp() - t.timestamp() <= 7200 for t in fresh))
        if not valid:
            self.wind_samples = []
            status['reason'] = 'Missing, stale or invalid wind reading; normal temperature-based planning continues.'
            return status
        bucket = int(now.timestamp()) // 300 * 300
        self.wind_samples = [
            (t, v) for t,
            v in self.wind_samples if t >= now.timestamp() - 1800 and t != bucket
        ]
        self.wind_samples.append((bucket,value))
        status.update(
            available=True,
            speed=sum(v for _,v in self.wind_samples)/len(self.wind_samples)
        )
        return status

    def activity(self, room):
        entity = room['activity_entity'] or room['thermostat']
        state = self.hass.states.get(entity)
        if state is None or state.state in ('unknown', 'unavailable'):
            return None
        if not room['activity_entity']:
            value = state.attributes.get('hvac_action')
            if value == 'heating':
                return 1.0
            if value in ('idle', 'off', 'fan') or ((air_room(room, self.settings) or room.get('heat_control') == 'zone_member') and state.state in ('fan_only', 'off')):
                return 0.0
            if value is None and (air_room(room, self.settings) or room.get('heat_control') == 'zone_member') and (state.state == 'heat'):
                if pump_uses_setpoints(room, self.settings) or (
                    room.get('heat_control') == 'zone_member' and not self.settings.get('air_use_fan_only', True)
                ):
                    return None  # Heat can be selected while the compressor is idle.
                return 1.0  # Observed operating mode proxy, not measured heat output.
            return None
        value = state.state
        if value is None or str(value) in ('unknown', 'unavailable'):
            return None
        return 1.0 if value == 'on' else 0.0 if value == 'off' else None

    def storage_data(self):
        return {'garage_door_warnings':self.garage_door_warnings,'away':self.away,'heating_assistance':self.heating_assistance,'solar_heating':self.solar_heating,'manual_sessions':self.manual_sessions,'models':self.models,'season':self.season,'zone_seasons':self.air_control.zone_seasons,'pump_thermal_modes':self.air_control.thermal_modes,'pump_reversals':self.air_control.reversals,
                'applied_season_targets':self.applied_season_targets,
                'fingerprints':self.config_fingerprint,'sensor_health':self.sensor_health,'managed_rooms':self.managed_rooms,'fallback_state':self.fallback_state,
                'heating_sessions':self.session_plans,'fireplace_surfaces':self.fireplace_surfaces,
                'manual_schedules':self.manual_schedules}

    def fireplace_surface_temperature(self, entity, now):
        """Use the same range and freshness rules for planning and the chart."""
        state = self.hass.states.get(entity)
        reported = getattr(state, 'last_reported', None) or getattr(state, 'last_updated', None)
        if reported is not None and not 0 <= (now - reported).total_seconds() <= 3 * 3600:
            return None
        surface = self.value(entity)
        return surface if surface is not None and -40 <= surface <= 600 else None

    def read_fireplace_surfaces(self, now):
        """Read each surface once and estimate its cooling trend from recent samples."""
        readings = {}
        records = {}
        rooms = {room['id']: room for room in self.settings['rooms']}
        for fireplace in self.settings.get('fireplaces', []):
            entity = fireplace.get('surface_temperature_entity')
            if not entity:
                continue
            fireplace_id = fireplace['id']
            record = self.fireplace_surfaces.get(fireplace_id, {})
            if record.get('entity') != entity:
                record = {'entity': entity}
            activity_entity = fireplace.get('fireplace_entity', '')
            if record.get('activity_entity') != activity_entity:
                record['activity_entity'] = activity_entity
                record.pop('active', None)
                record.pop('warming', None)
            records[fireplace_id] = record
            surface = self.fireplace_surface_temperature(entity, now)
            if surface is None:
                continue
            temperatures = [self.value(rooms[room_id]['temperature_entity'])
                            for room_id in fireplace['room_ids'] if room_id in rooms]
            room_values = [temperature for temperature in temperatures if temperature is not None]
            readings[fireplace_id] = {'temperature': surface}
            if room_values:
                warm = sample_surface(
                    record, now.timestamp(), surface, median(room_values),
                    fireplace_activity(self.hass, fireplace),
                    infer_firing=not activity_entity,
                )
                if warm:
                    readings[fireplace_id].update(warm, entity=entity)
        self.fireplace_surfaces = records
        return readings

    def zone_observations(self, now, fireplace_surfaces=None):
        rows = []
        for zone in self.settings.get('heating_zones',[]):
            fireplace = zone.get('source_type') == 'fireplace'
            entity = zone.get('fireplace_entity', '') if fireplace else zone.get('thermostat', '')
            state = self.hass.states.get(entity) if entity else None
            mode = None
            basis = 'activity'
            if state and state.state not in ('unknown', 'unavailable'):
                if fireplace:
                    mode = 'heat' if state.state == zone.get('fireplace_active_state', 'on') else None
                    basis = 'fireplace'
                else:
                    action = state.attributes.get('hvac_action')
                    if action in ('heating', 'cooling'):
                        mode = 'heat' if action == 'heating' else 'cool'
                    elif action is None:
                        mode = state.state if state.state in ('heat', 'cool') else None
                        basis = 'operating_mode'
            rows.append({'zone_id':zone['id'],'room_id':'zone:'+zone['id'],'time':now.timestamp(),
                         'zone_mode':mode,'zone_basis':basis,'zone_entity':entity})
        active = {fireplace['id'] for fireplace in active_fireplaces(self.hass, self.settings)}
        for fireplace in self.settings.get('fireplaces', []):
            fireplace_id = fireplace['id']
            surface = (fireplace_surfaces or {}).get(fireplace_id)
            rows.append({'zone_id': fireplace_id, 'room_id': 'zone:' + fireplace_id, 'time': now.timestamp(),
                         'zone_mode': 'heat' if fireplace_id in active else None,
                         'zone_basis': 'fireplace', 'zone_entity': fireplace.get('fireplace_entity', ''),
                         **({'surface_temperature': surface['temperature'],
                             'surface_temperature_entity': fireplace['surface_temperature_entity']} if surface else {})})
        return rows

    def learning_changes(self, settings):
        # Kept for compatibility with callers from earlier versions. Settings
        # saves never request or perform a learned-data reset.
        return []

    def reset_learning(self, room_id):
        """Explicit user reset; a zone includes its member response profiles."""
        self._invalidate_forecast_accuracy()
        ids = {room_id}
        if room_id.startswith('zone:'):
            ids.update(key for key in self.models if key.startswith(room_id+':'))
        for key in ids:
            self.models.pop(key,None)
            self.previous.pop(key,None)
            self.floor_profiles.pop(key, None)

    async def check_temperature_sensors(self, now, active):
        """Warn once per local day after the configured interval of continuous suspect readings."""
        tracking = self.sensor_health.setdefault('rooms', {})
        if not active:
            tracking.clear()
            return
        timestamp = now.timestamp()
        warning_hours = self.settings['sensor_warning_hours']
        configured = {room['id'] for room in resolved_rooms(self.settings)}
        for rid in list(tracking):
            if rid not in configured:
                tracking.pop(rid)
        suspect = []
        for room in resolved_rooms(self.settings):
            rid, entity = (room['id'], room['temperature_entity'])
            value = self.value(entity)
            previous = tracking.get(rid, {})
            # Do not count time across a long outage or a changed sensor mapping.
            if (previous.get('entity') != entity or previous.get('value') != value or
                    timestamp-previous.get('last_seen',timestamp) > 1800 or
                    timestamp < previous.get('last_seen',timestamp)):
                previous = {'entity': entity, 'value': value, 'since': timestamp}
            previous['last_seen'] = timestamp
            previous.setdefault('since',timestamp)
            tracking[rid] = previous
            if timestamp - previous['since'] >= warning_hours * 3600:
                reason = 'unavailable' if value is None else f'unchanged at {value:g} °C'
                suspect.append(f"- {room['name']}: {reason} for at least {warning_hours:g} hours ({entity}).")
        day = now.astimezone(ZoneInfo(self.hass.config.time_zone)).date().isoformat()
        if not suspect or self.sensor_health.get('last_notification_day') == day:
            return
        message = ('These room temperature sensors may need checking:\n\n'+
                   '\n'.join(suspect)+
                   '\n\nAn unchanged reading can also mean the room temperature is stable. Check batteries, connectivity and sensor readings. ThermalPilot issues at most one sensor notification per day.')
        try:
            await self.hass.services.async_call('persistent_notification','create',{
                'title':'ThermalPilot: check room temperature sensors',
                'message':message,
                'notification_id':f'{DOMAIN}_{self.entry.entry_id}_temperature_sensors',
            },blocking=True)
        except Exception:
            _LOGGER.warning('Room sensor notification could not be created',exc_info=True)
            return
        self.sensor_health['last_notification_day'] = day
        # Persist the daily limit immediately so a restart does not repeat the alert.
        await self.store.async_save(self.storage_data())

    async def get_forecast(self, now):
        entity = self.settings['weather_entity']
        if not entity:
            self.forecast = []
            self.forecast_type = None
            self.forecast_error = 'No weather forecast source is selected.'
            return []
        if entity == self.forecast_entity and self.forecast_updated is not None and ((now - self.forecast_updated).total_seconds() < (3600 if self.forecast else 300)):
            return self.forecast
        previous_error = self.forecast_error
        response = await read_weather(self.hass, entity, now)
        self.forecast, self.forecast_type = response['rows'], response['kind']
        self.forecast_unit = '°C'
        self.forecast_error = response['error']
        if self.forecast_error and self.forecast_error != previous_error:
            _LOGGER.warning('Weather forecast unavailable: %s', self.forecast_error)
        self.forecast_updated = now
        self.forecast_entity = entity
        return self.forecast

    def weather_chart_forecast(self, now):
        """Expose real hourly forecast rows for display, independently of planning."""
        if self.forecast_type != 'hourly':
            return []
        state = self.hass.states.get(self.settings.get('weather_entity'))
        unit = str(self.forecast_unit or (state.attributes.get('temperature_unit', '°C') if state else '°C')).lower()
        if unit not in ('°c', 'c', 'celsius', '°f', 'f', 'fahrenheit', 'k', 'kelvin'):
            return []
        conditions = {'clear-night','cloudy','exceptional','fog','hail','lightning',
                      'lightning-rainy','partlycloudy','pouring','rainy','snowy',
                      'snowy-rainy','sunny','windy','windy-variant'}
        rows = {}
        for row in self.forecast:
            date = stamp(row.get('datetime'))
            temperature = number(row.get('temperature'))
            if date is None or temperature is None or (not now - timedelta(hours=1) < date <= now + timedelta(days=7)):
                continue
            if unit in ('°f', 'f', 'fahrenheit'):
                temperature = (temperature - 32) * 5 / 9
            elif unit in ('k', 'kelvin'):
                temperature -= 273.15
            condition = row.get('condition')
            rows[date] = {'datetime':date.isoformat(),'temperature':round(temperature,2),
                          'condition':condition if isinstance(condition,str) and condition in conditions else ''}
        return [rows[date] for date in sorted(rows)][:168]

    async def heat_pump_cop_chart(self, now: float, outdoor: float | None, weather: list[dict]) -> dict | None:
        """Publish COP observations and a weather-based estimate for the Plan tab."""
        entity = self.settings['heat_pump_cop_entity']
        if self.settings['house_heat_source'] != 'air_to_water' or not entity:
            return None
        state = self.hass.states.get(entity) if self.settings['heating_enabled'] else None
        cop = read_cop(state, now)
        readings = await self.hass.async_add_executor_job(
            self.history_db.record_heat_pump_cop,
            (entity, self.settings['outdoor_entity']), now, cop, outdoor,
            cop_report_time(state) if cop is not None else None,
        )
        filtered = filter_cop_readings(readings)
        return {
            'observed': [{key: row[key] for key in ('time', 'cop', 'outdoor')}
                         for row in filtered if row['time'] >= now - 2 * 86400],
            'forecast': forecast_cop(filtered, weather, now, outdoor),
        }

    def session_fingerprint(self, room: dict[str, Any]) -> list:
        """Invalidate a checkpoint when device mapping or heating policy changes."""
        effective = room_settings(room, self.settings)
        price_source = self.settings['price_entity']
        if price_source == 'static':
            price_policy = [price_source, self.settings['static_price']]
        else:
            price_policy = [price_source, self.settings['price_forecast_entity']]
            if price_source == 'nordpool':
                price_policy.extend(self.settings[key] for key in (
                    'nordpool_entry', 'nordpool_area', 'nordpool_vat', 'nordpool_margin',
                ))
            elif price_source == 'tibber':
                price_policy.append(self.settings['tibber_price_entity'])
            else:
                price_policy.append(self.settings['price_unit'])
            price_policy.append([
                effective.get('price_flex_threshold'), effective.get('price_flex_reduction'),
            ])
        if self.settings['transfer_tariff'] != 'included':
            price_policy += [self.settings[key] for key in (
                'transfer_tariff', 'transfer_fixed_price', 'transfer_day_start',
                'transfer_day_price', 'transfer_night_start', 'transfer_night_price'
            )]
        # Shared-air links change a forecast, not an already opened valve's
        # minimum run. Keep observation-fit continuity separate from this lock.
        session_room = dict(room)
        session_room.pop('shared_air_signature', None)
        garage_policy = ([room['garage_minimum_run_minutes']]
                         if room.get('is_garage') and air_room(room, self.settings) else [])
        return learning_fingerprint(session_room, self.settings) + [
            effective.get('heat_control'), effective.get('minimum'), effective.get('maximum'),
            effective.get('boost'), effective.get('setback'), room.get('garage_strategy'), room.get('garage_heat_source', 'air_to_air'),
            room.get('zone_control_enabled'), room.get('zone_climate_mode'),
            room.get('zone_heating_strategy'), room.get('zone_policy'),
            sorted(item['id'] for item in self.settings['rooms']
                   if room.get('secondary_zone') and item.get('heating_zone_id') == room.get('heating_zone_id')),
            self.settings['house_heat_source'],
            self.settings['house_distribution'], self.settings['pricing_mode'],
            self.settings['minimum_run_minutes'], self.settings['start_offset_minutes'],
            self.settings['stop_offset_minutes'], self.settings['heating_enabled'],
            self.settings['simulation_enabled'],
        ] + garage_policy + price_policy + ([room.get('heating_priority', 'independent'),
                            room.get('assist_below_target', .5), room.get('secondary_pump_entity', '')]
                           if room.get('heating_priority') == 'heat_pump_preferred' else [])

    def previous_session_plan(self, room_id: str) -> dict[str, Any]:
        """Use the persisted last plan when HA has not published data since startup."""
        checkpoint = self.session_plans.get(room_id)
        if checkpoint is not None:
            configured = next((room for room in resolved_rooms(self.settings) + zone_rooms(self.settings)
                               if room['id'] == room_id), None)
            if configured and checkpoint.get('fingerprint') == self.session_fingerprint(configured):
                return checkpoint
            self.suggested_runs.pop(room_id, None)
            return {}
        data = getattr(self, 'data', None) or {}
        if room_id.startswith('zone:'):
            previous_room = data.get('zones', {}).get(room_id[5:], {})
        else:
            previous_room = data.get('rooms', {}).get(room_id, {})
        return previous_room.get('plan') or {}

    async def save_heating_sessions(self, data: dict[str, Any], now: datetime) -> None:
        """Persist published timing before any associated device command is sent.

        Save future windows too: HA may be offline at their opening time. Keep a
        recently ended window for fifteen minutes so a restart cannot erase its
        minimum pause. Missing inputs may suspend control without losing a still
        valid commitment; the normal fallback checks continue to govern writes.
        """
        checkpoints = {}
        cutoff = now - timedelta(minutes=15)
        for room in resolved_rooms(self.settings) + zone_rooms(self.settings):
            room_id = room['id']
            if room.get('heat_control') == 'zone_member':
                continue
            if room.get('secondary_zone'):
                published = data.get('zones', {}).get(room['heating_zone_id'], {})
            else:
                published = data.get('rooms', {}).get(room_id, {})
            planned = published.get('plan')
            fingerprint = self.session_fingerprint(room)
            if not planned:
                previous = self.session_plans.get(room_id, {})
                if previous.get('fingerprint') != fingerprint:
                    continue
                planned = previous
            windows = [window for window in planned.get('thermostat_windows', [])
                       if stamp(window['end']) > cutoff]
            sessions = [session for session in planned.get('sessions', [])
                        if stamp(session['end']) > cutoff]
            # A newly normal plan no longer contains the window that just ended.
            # Retain that boundary until the restart-safe pause has elapsed.
            previous = self.session_plans.get(room_id, {})
            if previous.get('fingerprint') == fingerprint:
                for window in previous.get('thermostat_windows', []):
                    if cutoff < stamp(window['end']) <= now and window not in windows:
                        windows.append(deepcopy(window))
                    elif (planned.get('heat') is False
                          and stamp(window['start']) <= now < stamp(window['end'])):
                        # A replan can end a boost after its minimum run, before
                        # the old forecast's closing time. Save the actual new
                        # boundary so restarting cannot erase the ensuing pause.
                        closed_window = {**window, 'end': now.isoformat()}
                        if closed_window not in windows:
                            windows.append(closed_window)
            if not windows and not sessions:
                continue
            checkpoints[room_id] = {
                'fingerprint': fingerprint,
                'sessions': deepcopy(sessions),
                'thermostat_windows': deepcopy(windows),
                'run': deepcopy(self.suggested_runs.get(room_id, {})),
            }
        if checkpoints != self.session_plans:
            # The usual delayed model save is not enough here: an immediate
            # reload after a target change must still find the matching timing.
            saved = self.storage_data()
            saved['heating_sessions'] = checkpoints
            await self.store.async_save(saved)
            # Commit memory only after disk succeeds, so failures retry before writes.
            self.session_plans = checkpoints

    def committed_session(self, rid, now):
        """Return active session timing; the planner protects its minimum duration."""
        previous_plan = self.previous_session_plan(rid)
        for session in previous_plan.get('sessions',[]):
            start, end = (stamp(session['start']), stamp(session['end']))
            configured = next(
                (r for r in resolved_rooms(self.settings) + zone_rooms(self.settings) if r['id'] == rid),
                {}
            )
            opening = start - timedelta(minutes=self.settings['start_offset_minutes'] if room_water_distribution(configured, self.settings) else 0)
            water = room_water_distribution(configured, self.settings)
            closing = end - timedelta(minutes=self.settings['stop_offset_minutes'] if water else 0)
            if opening <= now < closing:
                return deepcopy(session)
        return None

    def boost_resume_after(self, rid, now):
        """Keep a known boost-closing boundary across successive replans."""
        previous_plan = self.previous_session_plan(rid)
        run = self.suggested_runs.setdefault(rid, {})
        ended = [stamp(window['end']).timestamp() for window in previous_plan.get('thermostat_windows', []) if stamp(window['end']) <= now]
        if ended:
            run['last_boost_end'] = max(run.get('last_boost_end', 0), max(ended))
        end = run.get('last_boost_end')
        return datetime.fromtimestamp(end + 15 * 60, now.tzinfo).isoformat() if end is not None and end <= now.timestamp() < end + 15 * 60 else None

    async def _async_update_data(self):
        async with self.backup_lock:
            return await self._update_data()

    async def _update_data(self):
        # This refresh reads the latest states, including any queued changes.
        self.cancel_source_timer()
        now = dt_util.utcnow()
        self._last_refresh_started = now
        plan_settings = deepcopy(self.settings)
        history_rooms = {room['id']: room['name'] for room in plan_settings['rooms']}
        await self.update_away_status({}, now)
        outdoor = self.value(self.settings['outdoor_entity'])
        heating_active = self.settings['heating_enabled']
        fireplace_surfaces = self.read_fireplace_surfaces(now)
        await self.hass.async_add_executor_job(
            self.history_db.append_zones,
            self.zone_observations(now, fireplace_surfaces),
            now.timestamp()-HISTORY_DAYS*86400
        )
        forecasts = await self.get_forecast(now)
        chart_forecast = self.weather_chart_forecast(now)
        forecast_issued = self.forecast_updated.timestamp() if self.forecast_updated else now.timestamp()
        saved_weather = await self.hass.async_add_executor_job(
            self.history_db.save_weather_forecasts, chart_forecast, forecast_issued, now.timestamp()
        )
        cop_chart = await self.heat_pump_cop_chart(now.timestamp(), outdoor, chart_forecast)
        self.fallback_state = fallback_season(
            self.fallback_state,
            forecasts,
            self.forecast_type,
            outdoor,
            now,
            ZoneInfo(self.hass.config.time_zone),
            self.settings['summer_minimum_temperature'],
            getattr(self.hass.config, 'latitude', None)
        )
        await self.check_temperature_sensors(now,heating_active)
        warnings = list(await self.apply_season_targets(heating_active))
        if not heat_distribution_matches_source(self.settings):
            warnings.append(HEAT_DISTRIBUTION_NOTICE)
        previous_season = dict(self.season)
        self.season = collection_state(self.season, outdoor, now.timestamp(), self.settings)
        self.season['collecting'] = self.season['collecting'] and heating_active
        self.season['heating_active'] = heating_active
        local_now = now.astimezone(ZoneInfo(self.hass.config.time_zone))
        year = local_now.year if local_now.month >= 7 else local_now.year - 1
        season_id = self.season.get('season_id')
        if self.season['collecting'] and (not previous_season.get('collecting')):
            season_id = f'{year}-{year + 1}'
        self.season['season_id'] = season_id or f'{year}-{year + 1}'
        if previous_season.get('heating_active') and (not heating_active):
            keep_since = now.timestamp() - ARCHIVE_KEEP_DAYS * 86400
            await self.hass.async_add_executor_job(self.history_db.compact_season,
                previous_season.get('season_id',self.season['season_id']), deepcopy(self.models),deepcopy(self.config_fingerprint),keep_since)
            self.season['last_compaction'] = now.isoformat()
        if not heating_active:
            self.previous.clear()
            self.floor_profiles.clear()
            self.suggested_runs.clear()
            self.session_plans.clear()
            self.planning_air_samples.clear()
            for model in self.models.values():
                model['response'] = 0.0
            cutoff = now.timestamp() - HISTORY_DAYS * 86400
            await self.hass.async_add_executor_job(self.history_db.append, [], cutoff, self.season['season_id'])
            await self.store.async_save(self.storage_data())
            data = {'updated':now.isoformat(),'simulation_only':not self.live_enabled() and not self.settings['apply_season_setpoints'],'heating_active':False,
                'collection':self.season,'zones':{},'collection_evidence':self.collection_evidence(),'warnings':['ThermalPilot is passive. Planning, collection and learning are stopped.']+warnings,
                'rooms':{},'outdoor':outdoor,'water':None,'weather_forecast':chart_forecast,'weather_forecast_history':saved_weather,
                'heat_pump_cop':cop_chart,
                'season_summaries':await self.hass.async_add_executor_job(self.history_db.summaries),
                'history_info':await self.hass.async_add_executor_job(
                    self.history_db.collection_summary, history_rooms, now.timestamp())}
            data['fallback_season'] = self.fallback_summary()
            control_now = max(now, dt_util.utcnow())
            data['control'] = await self.apply_live_targets(data, control_now, plan_settings=plan_settings)
            data['warnings'].extend(f'Thermostat control: {w}' for w in data['control']['errors'])
            self._plan_settings = plan_settings
            if self._manual_release_pending:
                self.arm_command_timer(data, control_now)
            else:
                self.cancel_command_timer()
            return data
        scheduling = price_required(self.settings)
        if not electric_heating(self.settings):
            warnings.append('Observation only: this heat source does not use electricity-price scheduling or thermostat control.')
        if scheduling and (not self.settings['simulation_enabled']) and (not self.settings.get('live_control_confirmed')):
            warnings.append('Live control awaits confirmation. Enable simulation, save, then disable it and confirm to activate thermostat control.')
        if not self.season['collecting']:
            warnings.append('History collection and learning paused because outdoor temperature is unavailable. Existing model parameters are retained.')
        slots = []
        chart_prices = []
        if not scheduling:
            pass
        elif not self.settings['price_entity']:
            warnings.append('Choose a price sensor or Static price to enable heating plans.')
        elif self.settings['price_entity'] == 'static':
            slots = price_slots({}, self.settings, now, ZoneInfo(self.hass.config.time_zone))
            midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
            chart_prices = [{'start':slot.start.isoformat(), 'end':slot.end.isoformat(), 'price':slot.price}
                            for slot in price_slots({}, self.settings, midnight, ZoneInfo(self.hass.config.time_zone))]
        else:
            try:
                attributes, price_settings, _ = await self.price_reader.read(self.settings, now)
                slots = price_slots(attributes, price_settings, now, ZoneInfo(self.hass.config.time_zone))
                midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
                chart_prices = [{'start': row.start.isoformat(), 'end': row.end.isoformat(), 'price': row.price}
                                for row in (price_slots(attributes, price_settings, midnight, ZoneInfo(self.hass.config.time_zone)) or slots)]
            except ValueError as error:
                warnings.append(str(error))
        if scheduling and self.settings['price_entity'] and (not slots):
            warnings.append('No continuous prices from now: no heating plan is available.')
        pump_slots = cop_priced_slots(slots, cop_chart['forecast'], now) if cop_chart else slots
        if self.settings['weather_entity'] and not forecasts:
            warnings.append('No weather forecast: current outdoor temperature is held constant. '+(self.forecast_error or 'No usable forecast was returned.'))
        price_outlook = {
            'enabled': scheduling and self.settings['price_entity'] != 'static' and bool(self.settings['price_forecast_entity']),
            'reserve_hours': RESERVE_HOURS,
            'available': False
        }
        if price_outlook['enabled'] and slots:
            predicted_source = self.hass.states.get(self.settings['price_forecast_entity'])
            attributes = predicted_source.attributes if predicted_source and predicted_source.state not in ('unknown', 'unavailable') else {}
            price_outlook.update(price_forecast_reserve(attributes,slots[-1].end,RESERVE_HOURS))
        wind_status = self.wind_reading(now)
        if wind_status['enabled'] and (not wind_status['available']):
            warnings.append('Optional wind sensor unavailable or stale; heating and temperature-based planning continue.')
        latitude = getattr(self.hass.config, 'latitude', None)
        longitude = getattr(self.hass.config, 'longitude', None)
        weather_state = self.hass.states.get(self.settings['weather_entity']) if self.settings['weather_entity'] else None
        weather_values = None
        if weather_state and weather_state.state not in ('unknown', 'unavailable'):
            updated = getattr(weather_state, 'last_updated', None)
            if isinstance(updated, datetime) and 0 <= (now - updated).total_seconds() <= 7200:
                weather_values = {**weather_state.attributes, 'condition': weather_state.state}
        current_solar = solar_signal(now, latitude, longitude, weather_values)
        solar_forecast = []
        for slot in slots:
            midpoint = slot.start + (slot.end - slot.start) / 2
            matches = []
            for row in forecasts:
                date = stamp(row.get('datetime'))
                if not date:
                    continue
                if self.forecast_type == 'daily':
                    valid = date.astimezone(ZoneInfo(self.hass.config.time_zone)).date() == midpoint.astimezone(ZoneInfo(self.hass.config.time_zone)).date()
                else:
                    valid = 0 <= (midpoint - date).total_seconds() <= (7200 if self.forecast_type == 'hourly' else 43200)
                if valid:
                    matches.append((date,row))
            values = max(matches, key=lambda item: item[0])[1] if matches else None
            solar_forecast.append(solar_signal(midpoint,latitude,longitude,values))
        primary_rooms = resolved_rooms(self.settings)
        outdoor_source = ('outdoor', self.settings['outdoor_entity'])
        room_sources = {('room', room['temperature_entity']) for room in primary_rooms
                        if not room.get('is_garage')}
        active_air_sources = room_sources | {outdoor_source}
        self.planning_air_samples = {
            source: samples for source, samples in self.planning_air_samples.items()
            if source in active_air_sources
        }
        planning_outdoor = self.planning_air_temperature(outdoor_source, outdoor, now, 5)
        outdoors = [forecast_temperature(forecasts, self.forecast_type, slot.start,
                                         ZoneInfo(self.hass.config.time_zone), planning_outdoor) for slot in slots]
        water_rooms = [room for room in primary_rooms if room_water_distribution(room, self.settings)]
        water_entity = self.settings['water_entity'] if water_rooms else ''
        water_state = self.hass.states.get(water_entity) if water_entity else None
        water = None
        if water_state and water_state.state not in ('unknown', 'unavailable'):
            if water_entity.startswith('climate.'):
                try:
                    water = temperature_celsius(water_state.attributes.get('current_temperature'), water_state.attributes.get('temperature_unit', '°C'))
                except ValueError:
                    water = None
            else:
                water = self.value(water_entity)
        if water_entity and water is None:
            warnings.append('Heating water temperature is not available; planning and learning use observed thermostat demand without water-temperature adjustment.')
        planning_water = await self.planning_water_temperature(water, water_rooms, now)
        active_fireplace_ids = {fireplace['id'] for fireplace in active_fireplaces(self.hass, self.settings)}
        warm_fireplace_ids = {key for key, surface in fireplace_surfaces.items() if 'surface' in surface}
        heating_fireplace_ids = active_fireplace_ids | warm_fireplace_ids
        fireplaces_by_room = {}
        for fireplace in self.settings.get('fireplaces', []):
            for room_id in fireplace['room_ids']:
                fireplaces_by_room.setdefault(room_id, []).append(fireplace['id'])
        readings, room_data = ([], {})
        shared_groups = room_groups([room for room in primary_rooms if not air_room(room, self.settings)])
        by_id = {room['id']: room for room in primary_rooms}
        shared_temperatures = {room['id']: self.value(room['temperature_entity']) for room in primary_rooms}
        planning_temperatures = {
            room['id']: self.planning_air_temperature(
                ('room', room['temperature_entity']), shared_temperatures[room['id']], now, 3,
            )
            for room in primary_rooms if not room.get('is_garage')
        }
        blocked_groups = set()
        unsafe_fireplace_fit_groups = set()
        shared_fireplaces = {}
        manual_groups = set()
        planning_contexts = {}
        previous_runs = deepcopy(self.suggested_runs)
        for group in shared_groups:
            group_fireplaces = {
                fireplace_id for room_id in group for fireplace_id in fireplaces_by_room.get(room_id, [])
                if fireplace_id in heating_fireplace_ids
            }
            for room_id in group:
                member = by_id[room_id]
                state = self.hass.states.get(member['thermostat'])
                secondary = self.hass.states.get(member.get('secondary_pump_entity', ''))
                member_fire = heating_fireplace_ids.intersection(fireplaces_by_room.get(room_id, []))
                shared_fireplaces[room_id] = group_fireplaces
                secondary_active = bool(secondary and (
                    secondary.state == 'cool' or secondary.attributes.get('hvac_action') in ('heating', 'cooling')
                    or (secondary.attributes.get('hvac_action') is None and secondary.state in ('heat', 'cool'))
                ))
                cooling = bool(state and (state.state == 'cool' or state.attributes.get('hvac_action') == 'cooling'))
                unreliable_peer = (shared_temperatures[room_id] is None or self.activity(member) is None
                                   or secondary_active or cooling)
                if unreliable_peer:
                    unsafe_fireplace_fit_groups.update(group)
                if unreliable_peer or member_fire:
                    # A neighbor's unexplained heater must not become apparent
                    # primary heating capacity in the coupled fit or schedule.
                    blocked_groups.update(group)
                manual = self.manual_sessions.get(room_id)
                if manual and manual['ends'] > now.timestamp():
                    manual_groups.update(group)
        for configured_room in primary_rooms+[candidate_room for candidate_room in zone_rooms(self.settings) if candidate_room['heat_control']!='zone_member']:
            room = {**room_settings(configured_room, self.settings), 'water_reference': WATER_REFERENCE}
            room_water = room_water_distribution(room, self.settings)
            floor_heating = room_floor_heating(room, self.settings)
            room_id = room['id']
            linked_fireplaces = fireplaces_by_room.get(room.get('source_room_id', room_id), [])
            room_active_fireplaces = active_fireplace_ids.intersection(linked_fireplaces)
            temperature = zone_temperature(self.hass, room, self.settings)[0] if room.get('secondary_zone') else self.value(room['temperature_entity'])
            if room.get('shared_air_signature'):
                temperature = shared_temperatures[room_id]
            baseline = room['baseline']
            if baseline is not None:
                room['baseline'] = baseline
            model = self.models.setdefault(room_id, initial_model(room))
            shared_state = model.get('shared_air')
            if shared_state and shared_state.get('signature') != room.get('shared_air_signature'):
                # Membership/source changes discard only the transfer fit. Keep
                # accepted hours and existing own-room parameters and history.
                model.pop('shared_air')
                model.pop('wind_statistics', None)
                for key in ('xx', 'xy', 'yy', 'xz', 'yz'):
                    model[key] = 0.0
            # Fingerprints track observation continuity, never permission to
            # discard learning. Only the explicit reset action removes a model.
            fingerprint = learning_fingerprint(configured_room, self.settings)
            old_fingerprint = self.config_fingerprint.get(room_id)
            # Upgrade only the unchanged default garage prior; never replace a fit
            # or retained room loss, and keep its accepted observations intact.
            if room.get('is_garage') and (not model.get('parameter_updates', 0)) and (not model.get('retention_learned')) and (model.get('loss') == 0.007):
                model['loss'] = initial_model(room)['loss']
                model['parameter_updates'] = 0
            # Keep learned parameters but never fit an interval across a source
            # change (including saved fingerprints from earlier versions).
            if old_fingerprint is not None and old_fingerprint != fingerprint:
                self.previous.pop(room_id,None)
            self.config_fingerprint[room_id] = fingerprint
            if model.get('wind_source', '') != self.settings['wind_entity']:
                model['wind_source'] = self.settings['wind_entity']
                self.previous.pop(room_id,None)
            solar_context = [
                room.get('solar_direction', 'disabled'),
                room.get('solar_exposure', 'clear'),
                self.settings['weather_entity'],
                latitude,
                longitude
            ]
            old_solar_context = model.get('solar_context', solar_context)
            if old_solar_context != solar_context:
                self.previous.pop(room_id,None)
            model['solar_context'] = solar_context
            floor_response_time = None
            if floor_heating and old_fingerprint == fingerprint:
                floor_response_time = model.get('response_time')
            if floor_response_time is not None:
                response_age = (now.timestamp() - floor_response_time) / 3600
                if not 0 <= response_age <= .5:
                    model['response'] = 0.0
                    model.pop('response_time', None)
                    floor_response_time = None
            if not self.season['collecting'] and floor_response_time is None:
                model['response'] = 0.0
                model.pop('response_time', None)
            activity = self.activity(room)
            thermostat_state = self.hass.states.get(room['thermostat'])
            use_setpoints = pump_uses_setpoints(room, self.settings)
            garage_strategy = room['garage_strategy'] if room.get('is_garage') else None
            price_aware_garage = garage_strategy == 'price_aware_limits'
            garage_cycle = garage_strategy in ('temperature', 'price_aware_limits')
            garage_pump = room.get('is_garage') and room.get('air_control')
            run_deadline = self.air_control.garage_run_until(room) if garage_pump else None
            garage_run_until = datetime.fromtimestamp(run_deadline, now.tzinfo) if run_deadline is not None else None
            if garage_cycle:
                cycle = self.air_control.cycles.get(room_id, {})
                heating = bool(thermostat_state and thermostat_state.state == 'heat')
                if use_setpoints and price_aware_garage:
                    heating = heating and number(thermostat_state.attributes.get('temperature')) == room['maximum']
                    room['garage_heat_target'] = room['maximum']
                heating = cycle.get('heating', heating) or cycle.get('garage_cycle_paused', False)
            if use_setpoints and room.get('is_garage') and room['garage_strategy'] == 'temperature':
                target = room['garage_minimum']
                if (thermostat_state and thermostat_state.state == 'heat'
                        and now.timestamp() >= self.air_control.ready.get(room['thermostat'], 0)
                        and not pump_reports_standby_limits(thermostat_state.attributes)):
                    low = number(thermostat_state.attributes.get('min_temp'), 5)
                    high = number(thermostat_state.attributes.get('max_temp'), 35)
                    target = max(low, min(high, target))
                room['garage_maintenance_target'] = target
            pump_mode = None
            pump_basis = 'activity'
            if room.get('air_control') and thermostat_state and (thermostat_state.state not in ('unknown', 'unavailable')):
                action = thermostat_state.attributes.get('hvac_action')
                if action in ('heating', 'cooling'):
                    pump_mode = 'heat' if action == 'heating' else 'cool'
                elif action is None:
                    if thermostat_state.state == 'cool' or (thermostat_state.state == 'heat' and not use_setpoints):
                        pump_mode = thermostat_state.state
                    pump_basis = 'operating_mode'
            actual_request = number(thermostat_state.attributes.get('temperature')) if thermostat_state else None
            result = {'name':room['name'], 'temperature':temperature, 'actual_activity':activity,
                      'actual_setpoint':actual_request, 'baseline':baseline, 'model':deepcopy(model), 'plan':None, 'forecast_context':fingerprint+[self.settings['wind_entity']]+solar_context}
            if temperature is None or outdoor is None or baseline is None :
                result['error'] = 'Room temperature, outdoor temperature or target temperature is unavailable.'
                self.previous.pop(room_id, None)
            elif not room['minimum'] <= baseline <= room['maximum']:
                result['error'] = 'Target temperature is outside the allowed temperature range.'
                self.previous.pop(room_id, None)
            else:
                observed_water = water if room_water else None
                observed_water_factor = water_heating_factor(observed_water, temperature)
                # Separate modeled sun input from exclusion rules: a secondary
                # heater, cooling or an open garage door must not teach primary heat loss.
                room_solar = None
                if solar_enabled(room) and current_solar is not None:
                    room_solar = current_solar * solar_facing(
                        now, latitude, longitude, room.get('solar_direction', 'south')
                    )
                cooling = bool(thermostat_state and (
                    thermostat_state.state == 'cool'
                    or thermostat_state.attributes.get('hvac_action') == 'cooling'
                ))
                excluded = cooling
                if not excluded and room.get('is_garage'):
                    excluded = any(binary(self.hass, entity) is not False
                                   for entity in room.get('garage_door_entities', []))
                current = {
                    'time': now.timestamp(), 'temperature': temperature, 'outdoor': outdoor,
                    'activity': activity, 'water': observed_water,
                    'water_factor': observed_water_factor, 'wind': wind_status['speed'],
                    'solar': room_solar, 'excluded': excluded,
                }
                if room.get('secondary_zone'):
                    members = [candidate_room for candidate_room in resolved_rooms(self.settings)
                               if candidate_room.get('heating_zone_id') == room['heating_zone_id']
                               and candidate_room.get('heat_control') != 'zone_member']
                    current['excluded'] = current['excluded'] or any((self.activity(member) == 1 for member in members))
                    if any(preferred_zone(member, self.settings) for member in members):
                        current['excluded'] = current['excluded'] or any(
                            self.activity(member) is None or self.models.get(member['id'], {}).get('response', 0) > .05
                            or self.heating_assistance.get(member['id'], {}).get('floor_settles_until', 0) > now.timestamp()
                            for member in members)

                else:
                    secondary = self.hass.states.get(room.get('secondary_pump_entity', ''))
                    current['excluded'] = current['excluded'] or bool(secondary and (secondary.state == 'cool' or secondary.attributes.get('hvac_action') in ('heating', 'cooling') or (secondary.attributes.get('hvac_action') is None and secondary.state in ('heat', 'cool'))))
                if preferred_zone(configured_room, self.settings):
                    secondary_heating = bool(secondary and (secondary.attributes.get('hvac_action') == 'heating'
                        or (secondary.attributes.get('hvac_action') is None and secondary.state == 'heat')))
                    if secondary_heating:
                        # Three modeled time constants leave about 5% residual
                        # output. Keep that tail out of the floor's source fit.
                        pump_model = self.models.get('zone:' + room['heating_zone_id'], {})
                        pump_lag = response_lag({'air_control': True}, pump_model)
                        model['secondary_heat_until'] = now.timestamp() + 3 * pump_lag * 3600
                    current['excluded'] = current['excluded'] or model.get('secondary_heat_until', 0) > now.timestamp()
                if room.get('shared_air_signature'):
                    current['shared_air_temperatures'] = {
                        peer: shared_temperatures[peer] for peer in room['shared_air_rooms']
                        if shared_temperatures.get(peer) is not None
                    }
                room_surfaces = {}
                room_warm_fireplaces = warm_fireplace_ids.intersection(linked_fireplaces)
                for fireplace_id in sorted(room_warm_fireplaces):
                    surface = fireplace_surfaces[fireplace_id]
                    excess = surface['surface'] - temperature
                    if excess >= WARM_SURFACE_EXCESS:
                        room_surfaces[fireplace_id] = {**surface, 'excess': excess}
                if room_surfaces:
                    current['fireplace_surfaces'] = room_surfaces
                    # Learn from the cooling masonry, with no other known heat
                    # source and little or no direct solar input.
                    current['fireplace_fit_allowed'] = (
                        not current['excluded'] and not room_active_fireplaces
                        and all(surface['fit_allowed'] for surface in room_surfaces.values())
                        and room_id not in unsafe_fireplace_fit_groups
                        and shared_fireplaces.get(room_id, set()) <= room_surfaces.keys()
                        and (current_solar is None or current_solar < 0.05)
                    )
                current['excluded'] = (current['excluded'] or bool(room_active_fireplaces or room_warm_fireplaces)
                                       or room_id in blocked_groups)
                prediction = None
                if self.season['collecting']:
                    previous = self.previous.get(room_id)
                    if previous is None and floor_response_time is not None and response_age > 0:
                        # Sensors often reconnect after the integration starts.
                        # Keep recent floor warmth, but assume no heat input while
                        # we could not form an observed learning interval.
                        model['response'], _ = response_step(
                            model['response'], 0, response_age, room['lag_hours']
                        )
                        model['response_time'] = current['time']
                    if previous is not None:
                        if room.get('shared_air_signature'):
                            # Fit off the event loop on a private copy; a delayed
                            # storage save must never see a half-updated matrix.
                            learned_model = deepcopy(model)
                            prediction = await self.hass.async_add_executor_job(learn, learned_model, room, previous, current)
                            model.update(learned_model)
                        else:
                            prediction = learn(model, room, previous, current)
                        if prediction is not None:
                            model['response_time'] = current['time']
                        elapsed = current['time'] - previous['time']
                        availability_changed = any(
                            (previous.get(key) is None) != (current.get(key) is None)
                            for key in ('solar', 'water', 'wind')
                        )
                        state_changed = (previous['activity'] != current['activity']
                                         or previous['excluded'] != current['excluded']
                                         or availability_changed)
                        # Frequent sensor refreshes must not keep replacing the
                        # anchor before the learner's three-minute window forms.
                        # Restart immediately on activity/exclusion changes so a
                        # window never attributes idle/open-door time to heating.
                        if elapsed >= MIN_LEARNING_INTERVAL_SECONDS or elapsed < 0 or state_changed:
                            self.previous[room_id] = current
                    else:
                        self.previous[room_id] = current
                else:
                    self.previous.pop(room_id,None)
                can_plan = room_electric(room, self.settings) and room.get('heat_control') != 'zone_member'
                if can_plan and room.get('secondary_zone'):
                    # Temperature-only zones and cooling-season zones use their
                    # own controller rather than the electricity-tariff planner.
                    independent_zone = (
                        room.get('zone_heating_strategy') == 'temperature'
                        or room.get('zone_climate_mode') == 'cool'
                        or self.air_control.zone_season(
                            room['heating_zone_id'], self.fallback_state.get('summer', False), now.timestamp()
                        )
                    )
                    can_plan = not independent_zone
                if preferred_zone(configured_room, self.settings):
                    can_plan = False
                if can_plan and slots and all((value is not None for value in outdoors)):
                    resume_after = self.boost_resume_after(room_id, now)
                    previous_run = self.suggested_runs.get(room_id, {})
                    room_solar_forecast = []
                    for solar_value, slot in zip(solar_forecast, slots):
                        if solar_value is None:
                            room_solar_forecast.append(None)
                        else:
                            midpoint = slot.start + (slot.end - slot.start) / 2
                            room_solar_forecast.append(solar_value * solar_facing(
                                midpoint, latitude, longitude, room.get('solar_direction', 'south')
                            ))
                    pricing_mode = self.settings['pricing_mode']
                    if garage_pump:
                        minimum_run_minutes = room['garage_minimum_run_minutes']
                    elif pricing_mode == 'flexible':
                        minimum_run_minutes = self.settings['minimum_run_minutes']
                    elif pricing_mode == 'hourly':
                        minimum_run_minutes = 60
                    else:
                        minimum_run_minutes = 15
                    previous_pause_hours = 1
                    if previous_run and (not previous_run.get('heat')):
                        previous_pause_hours = max(
                            0, (now.timestamp() - previous_run.get('since', now.timestamp())) / 3600
                        )
                    settings = {
                        **room, 'terminal_reserve_hours': price_outlook['reserve_hours'],
                        'wind_speed': wind_status['speed'], 'solar_forecast': room_solar_forecast,
                        'start_offset_minutes': self.settings['start_offset_minutes'] if room_water else 0,
                        'stop_offset_minutes': self.settings['stop_offset_minutes'] if room_water else 0,
                        'boost': room['boost'], 'setback': room['setback'],
                        'minimum_run_minutes': minimum_run_minutes,
                        'flexible_floor_heating': (
                            pricing_mode == 'flexible' and floor_heating
                            and not room.get('is_garage')
                        ),
                        'minimum_pause_minutes': 15, 'boost_resume_after': resume_after,
                        'previous_pause_hours': previous_pause_hours,
                        'committed_session': self.committed_session(room_id, now),
                        'previous_suggested_heat': previous_run.get('heat', False),
                        'previous_control_mode': previous_run.get('mode', 'boost' if previous_run.get('heat') else 'normal'),
                        'reduction_available': previous_run.get('reduction_available', previous_run.get('heat', False)),
                        'previous_run_hours': max(0, (now.timestamp() - previous_run.get('since', now.timestamp())) / 3600),
                    }
                    if garage_strategy == 'tariff' and garage_run_until is not None and garage_run_until > now:
                        remaining = (garage_run_until - now).total_seconds() / 3600
                        settings.update(previous_suggested_heat=True, previous_control_mode='boost',
                                        previous_run_hours=max(0, minimum_run_minutes / 60 - remaining))
                    if price_aware_garage:
                        room_slots = pump_slots if room_water and room_heat_source(room, self.settings) == 'air_to_water' else slots
                        water_factor = water_heating_factor(planning_water if room_water else None, temperature)
                        result['plan'] = await self.hass.async_add_executor_job(
                            partial(garage_cycle_plan, price_aware=True, water_factor=water_factor,
                                    run_until=garage_run_until, cycle_paused=cycle.get('garage_cycle_paused', False)),
                            settings, deepcopy(model), temperature, outdoors, room_slots, now, heating,
                        )
                    elif garage_cycle:
                        result['plan'] = garage_cycle_plan(
                            settings,
                            model,
                            temperature,
                            outdoors,
                            slots,
                            now,
                            heating,
                        )
                    else:
                        room_slots = slots
                        if room_water and room_heat_source(room, self.settings) == 'air_to_water':
                            room_slots = pump_slots
                        planning_temperature = temperature
                        # A temperature at a configured limit matters immediately.
                        if room['minimum'] < temperature < room['maximum']:
                            planning_temperature = planning_temperatures.get(room_id, temperature)
                        planning_water_factor = water_heating_factor(
                            planning_water if room_water else None, planning_temperature
                        )
                        fireplace_rates = surface_gain_rates(model, room_surfaces)
                        # Retain the manual compensation for an active fireplace
                        # without a learned estimate. Do not apply both to the room.
                        fireplace_fallback = bool(room_active_fireplaces - fireplace_rates.keys())
                        if fireplace_rates and not fireplace_fallback:
                            settings['fireplace_heat_forecast'] = surface_heat_forecast(
                                fireplace_rates, room_surfaces, room_slots, now,
                            )
                        if settings['flexible_floor_heating'] and self.season['collecting']:
                            profile = await self.planning_floor_response(room, model, current, fingerprint)
                            if profile:
                                settings['floor_profile'] = profile
                        result['plan'] = await self.hass.async_add_executor_job(plan, settings, deepcopy(model),
                            planning_temperature, outdoors, room_slots, now, baseline, planning_water_factor, fireplace_fallback)
                        if (room.get('shared_air_signature') and room_id not in blocked_groups
                                and room_id not in manual_groups):
                            planning_contexts[room_id] = {
                                'room': settings, 'model': deepcopy(model), 'temperature': planning_temperature,
                                'baseline': baseline, 'outdoor': outdoors, 'slots': room_slots,
                                'water_factor': planning_water_factor, 'plan': result['plan'],
                            }
                if garage_cycle and room_electric(room, self.settings) and not slots:
                    cycle_slots = [Slot(now + timedelta(minutes=15 * i), now + timedelta(minutes=15 * (i + 1)), 0) for i in range(96)]
                    result['plan'] = garage_cycle_plan(
                        room,
                        model,
                        temperature,
                        [planning_outdoor] * 96,
                        cycle_slots,
                        now,
                        heating,
                    )
                    result['plan']['prices_used'] = False
                if result['plan'] and room.get('air_control'):
                    result['plan']['air_control'] = not use_setpoints
                    result['plan']['device_target'] = room['garage_heat_target'] if room.get('is_garage') else self.settings['air_heat_target']
                result['model'] = deepcopy(model)
                result['one_step_prediction'] = prediction
                if self.season['collecting'] and (not room.get('secondary_zone')):
                    # Only the learning anchor needs synchronized peer readings;
                    # each peer already has its own persisted observation row.
                    observation = dict(current)
                    observation.pop('shared_air_temperatures', None)
                    observation.pop('fireplace_surfaces', None)
                    observation.pop('fireplace_fit_allowed', None)
                    readings.append({'room_id':room_id, **observation, **({'pump_mode':pump_mode,'pump_basis':pump_basis,'pump_entity':room['thermostat']} if room.get('air_control') else {}), 'forecast_context':fingerprint+[self.settings['wind_entity']]+solar_context, 'actual_setpoint':actual_request,
                                 'prediction':prediction, 'suggested_heat':result['plan']['heat'] if result['plan'] else None,
                                 'suggested_setpoint':result['plan']['setpoint'] if result['plan'] else None,
                                 'price':slots[0].price if slots else None})
            if not self.season['collecting']:
                result['learning_note'] = 'Learning paused while collection is inactive.'
            elif activity is None:
                result['learning_note'] = 'No observed heating activity: learning is waiting.'
            elif model['heated_hours'] < 12 or model['idle_hours'] < 12:
                result['learning_note'] = 'Initial model: needs at least 12 heating hours and 12 idle hours.'
            else:
                result['learning_note'] = 'Model adapting to observations; assess reliability from prediction error.'
            result['air_control'] = bool(room.get('air_control'))
            result['pump_uses_setpoints'] = use_setpoints
            result['garage_heat_source'] = room.get('garage_heat_source', 'air_to_air')
            result['activity_basis'] = 'heat_mode' if room.get('air_control') and not use_setpoints and (not room['activity_entity']) and thermostat_state and (thermostat_state.attributes.get('hvac_action') is None) else 'demand'
            result['is_garage'] = room.get('is_garage', False)
            result['heating_zone_id'] = room.get('heating_zone_id', '')
            if room.get('heat_control') == 'zone_member':
                result['zone_monitor'] = True
            result['learning_progress'] = learning_progress(model, now)
            result['heat_retention'] = heat_retention(model, room)
            room_data[room_id] = result
        for group in shared_groups:
            if not all(room_id in planning_contexts for room_id in group):
                continue
            contexts = {room_id: planning_contexts[room_id] for room_id in group}
            coordinated = await self.hass.async_add_executor_job(coordinate_plans, contexts, now)
            for room_id, coordinated_plan in coordinated.items():
                room_data[room_id]['plan'] = coordinated_plan
        assistance_data = {'rooms': {key: value for key, value in room_data.items() if not key.startswith('zone:')},
                           'zones': {key[5:]: value for key, value in room_data.items() if key.startswith('zone:')},
                           'warnings': [], 'wind': wind_status}
        await self.update_heating_assistance(assistance_data, now, build_forecasts=True, price_slots=slots)
        await self.update_away_plans(assistance_data, now, slots, planning_outdoor, wind_status['speed'])
        # Publish and persist only the final group-aware suggestion. Its run clock
        # must not briefly observe an intermediate independent plan on a replan.
        for room_id, result in room_data.items():
            if not result['plan']:
                continue
            suggestion = result['plan']
            heat = suggestion['scheduled_heat']
            old = previous_runs.get(room_id, {})
            self.suggested_runs[room_id] = {
                **old, 'heat': heat,
                'mode': suggestion.get('scheduled_mode', 'boost' if heat else 'normal'),
                'reduction_available': suggestion.get('reduction_available', heat),
                'since': old.get('since', now.timestamp()) if old.get('heat') == heat else now.timestamp(),
            }
        for reading in readings:
            suggestion = room_data[reading['room_id']]['plan']
            reading['suggested_heat'] = suggestion['heat'] if suggestion else None
            reading['suggested_setpoint'] = suggestion['setpoint'] if suggestion else None
        zone_data = {room_id[5:]: room_data.pop(room_id) for room_id in list(room_data) if room_id.startswith('zone:')}
        cutoff = now.timestamp() - HISTORY_DAYS * 86400
        await self.hass.async_add_executor_job(self.history_db.append, readings, cutoff, self.season['season_id'])
        await self.hass.async_add_executor_job(self.history_db.record_forecasts,room_data,now.timestamp(),cutoff)
        # Model parameters are small; sample history lives in SQLite.
        self.store.async_delay_save(self.storage_data,20)
        archives = await self.hass.async_add_executor_job(self.history_db.summaries)
        history_info = await self.hass.async_add_executor_job(
            self.history_db.collection_summary, history_rooms, now.timestamp())
        data = {'season_summaries':archives,'history_info':history_info, 'updated':now.isoformat(), 'simulation_only':not self.live_enabled() and not self.settings['apply_season_setpoints'], 'warnings':warnings,
                'heating_active':True, 'collection':self.season, 'outdoor':outdoor, 'water':water, 
                'rooms':room_data,'price_chart':chart_prices,'weather_forecast':chart_forecast,'weather_forecast_history':saved_weather,'price_outlook':price_outlook,'wind':wind_status,
                'heat_pump_cop':cop_chart,
                'zones':zone_data,'collection_evidence':self.collection_evidence(),
                'source_status':{
                    'prices':bool(slots),
                    'prices_required':scheduling,
                    'outdoor':outdoor is not None,
                    'water':water is not None or not water_entity,
                    'water_required':False
                },
                'fallback_season':self.fallback_summary()}
        await self.save_heating_sessions(data, now)
        control_now = max(now, dt_util.utcnow())
        data['control'] = await self.apply_live_targets(data, control_now, plan_settings=plan_settings)
        data['warnings'].extend(f'Thermostat control: {w}' for w in data['control']['errors'])
        self._plan_settings = plan_settings
        self.arm_command_timer(data, control_now)
        if room_data:
            self._schedule_forecast_accuracy(control_now)
        return data

    def fallback_summary(self):
        return {'season':'summer' if self.fallback_state.get('summer') else 'winter',
                'daily_minimum':self.fallback_state.get('daily_minimum'),
                'forecast_complete':self.fallback_state.get('complete',False),'threshold':self.settings['summer_minimum_temperature'],
                'basis':self.fallback_state.get('basis','insufficient_evidence')}

    def fallback_target(self, room):
        return self.settings['summer_setpoint'] if self.fallback_state.get('summer') else room['baseline']

    def manual_control_block_reason(self, room, state):
        """Explain why this controller cannot accept a new manual session."""
        if state is None or state.state in ('unknown', 'unavailable'):
            return 'The thermostat is unavailable. Try again when it is back online.'
        if self.settings['simulation_enabled']:
            return 'Simulation is active. ThermalPilot does not control heating.'
        if not self.settings['heating_enabled']:
            return 'ThermalPilot is passive. Planning, collection and learning are stopped.'
        if not self.settings.get('live_control_confirmed', False):
            return 'Live control awaits confirmation. Enable simulation, save, then disable it and confirm to activate thermostat control.'
        if not self.live_enabled() or not room.get('zone_control_enabled', True):
            return 'Unable to change the manual session. Check the connection and current control settings.'
        if self._plan_settings != self.settings:
            return 'The heating plan is updating. Try again once the new plan is ready.'
        return None

    def manual_controls(self):
        """Describe controllable devices without exposing commands to read-only cards."""
        controls = {}
        for room in resolved_rooms(self.settings) + zone_rooms(self.settings):
            if room.get('heat_control') == 'zone_member' or not room_electric(room, self.settings):
                continue
            state = self.hass.states.get(room['thermostat'])
            if state is None:
                continue
            air = air_room(room, self.settings)
            use_setpoints = pump_uses_setpoints(room, self.settings)
            modes = [mode for mode in ('heat', 'cool')
                     if mode in state.attributes.get('hvac_modes', ['heat']) and (air or mode == 'heat')]
            if not modes:
                continue
            limits = {}
            for mode in modes:
                minimum, maximum, step = 5, 35, .5
                # Fan-only/off can report 0–1, and Heat bounds need not be Cool
                # bounds. Only use device limits for the selected, settled mode.
                # The pump controller validates again after mode acknowledgement,
                # before issuing any temperature command.
                settled_mode = (state.state == mode and dt_util.utcnow().timestamp()
                                >= self.air_control.ready.get(room['thermostat'], 0))
                if not air or (settled_mode and not pump_reports_standby_limits(state.attributes)):
                    minimum = number(state.attributes.get('min_temp'), 5)
                    maximum = number(state.attributes.get('max_temp'), 35)
                    step = number(state.attributes.get('target_temp_step'), .5)
                    if step <= 0:
                        step = .5
                # Maintenance bounds are deliberately overridden for garages;
                # ordinary rooms still respect their configured temperature range.
                if not room.get('is_garage'):
                    bounds = pump_temperature_settings(self.settings) if use_setpoints and mode == 'heat' else self.settings
                    minimum = max(minimum, bounds['minimum'])
                    maximum = min(maximum, bounds['maximum'])
                if minimum > maximum:
                    continue
                limits[mode] = {'minimum': minimum, 'maximum': maximum, 'step': step}
            modes = list(limits)
            if not modes:
                continue
            if room.get('is_garage'):
                target = room['garage_maximum'] if garage_thermostat(room) or use_setpoints else room['garage_heat_target']
            elif use_setpoints:
                effective = room_settings(room, self.settings)
                target = effective['baseline'] + effective['boost']
            elif air:
                target = self.settings['air_heat_target']
            else:
                target = room['baseline'] + self.settings['boost']
            heat_limits = limits.get('heat', limits[modes[0]])
            cool_limits = limits.get('cool', heat_limits)
            target_required = air or not room_water_distribution(room, self.settings)
            session = self.manual_sessions.get(room['id'])
            if session and not target_required and not session.get('scheduled'):
                session = {**session, 'target': room['garage_maximum'] if garage_thermostat(room) else min(self.settings['maximum'], room['baseline'] + self.settings['boost'])}
            # Flat bounds remain a compatibility envelope for an older frontend;
            # current clients choose the requested mode's individual bounds.
            blocked_reason = self.manual_control_block_reason(room, state)
            controls[room['id']] = {
                'name': room['name'], 'entity': room['thermostat'], 'modes': modes,
                'target_required': target_required,
                'minimum': min(bound['minimum'] for bound in limits.values()),
                'maximum': max(bound['maximum'] for bound in limits.values()),
                'step': min(bound['step'] for bound in limits.values()), 'limits': limits,
                'heat_target': min(heat_limits['maximum'], max(heat_limits['minimum'], target)),
                'cool_target': min(cool_limits['maximum'], max(cool_limits['minimum'], room.get('zone_cooling_target', 24))),
                'session': session,
                'schedule': deepcopy(self.manual_schedules.get(room['id'])),
                'can_optimize_schedule': self.manual_schedule_prices_available(),
                'minimum_run_minutes': self.settings['minimum_run_minutes'],
                'enabled': blocked_reason is None,
                'blocked_reason': blocked_reason,
            }
        return controls

    def manual_schedule_prices_available(self):
        return bool(self.settings['price_entity'] and self.settings['price_entity'] != 'static')

    async def set_manual_session(self, room_id, mode, minutes, target, now, *, deadline=None, optimize=False):
        """Persist an explicit timed override before reconciling device commands.

        The websocket handler holds backup_lock, as do refresh and timer paths.
        A session owns one controller, including all members of a shared zone.
        """
        control = self.manual_controls().get(room_id)
        if control is None and not (mode in ('stop', 'cancel_schedule') and room_id in self.manual_schedules):
            room = self.configured_controllers().get(room_id)
            if room is not None:
                state = self.hass.states.get(room['thermostat'])
                reason = self.manual_control_block_reason(room, state)
                if reason:
                    raise ValueError(reason)
            raise ValueError('Unable to change the manual session. Check the connection and current control settings.')
        sessions = deepcopy(self.manual_sessions)
        schedules = deepcopy(self.manual_schedules)
        if mode in ('stop', 'cancel_schedule'):
            schedules.pop(room_id, None)
            if room_id in sessions and (mode == 'stop' or sessions[room_id].get('scheduled')):
                # Leave expiry visible to reconciliation so garage hysteresis
                # resets to standby rather than latching the manual Heat mode.
                sessions[room_id]['ends'] = now.timestamp()
        else:
            if not control['enabled']:
                raise ValueError(control['blocked_reason'])
            if mode == 'schedule_heat':
                room = self.configured_controllers()[room_id]
                target_time = stamp(deadline)
                temperature = number(target)
                limits = control['limits'].get('heat')
                if not limits:
                    raise ValueError('This device does not support the requested mode.')
                if (target_time is None or target_time <= now or target_time.minute % 15
                        or target_time.second or target_time.microsecond):
                    raise ValueError('Choose a future target time on a quarter hour.')
                if temperature is None or not limits['minimum'] <= temperature <= limits['maximum']:
                    raise ValueError('Choose a temperature within the displayed limits.')
                steps = (temperature - limits['minimum']) / limits['step']
                if abs(steps - round(steps)) > 1e-6:
                    raise ValueError('Choose a temperature supported by the thermostat step.')
                if optimize and not self.manual_schedule_prices_available():
                    raise ValueError('Select a variable electricity price source for optimization.')
                if optimize and (target_time - now).total_seconds() < self.settings['minimum_run_minutes'] * 60:
                    raise ValueError('The target time leaves less than one minimum heating run.')
                schedules[room_id] = {'target': temperature, 'deadline': target_time.timestamp(),
                                      'optimize': optimize, 'entity': control['entity'],
                                      'sensor': room['temperature_entity'], 'window': None}
                if room_id in sessions:
                    sessions[room_id]['ends'] = now.timestamp()
            else:
                self.set_immediate_session(sessions, room_id, control, mode, minutes, target, now)
                schedules.pop(room_id, None)
        await self.store.async_save({**self.storage_data(), 'manual_sessions': sessions,
                                     'manual_schedules': schedules})
        self.manual_sessions = sessions
        self.manual_schedules = schedules
        if mode in ('heat', 'cool'):
            self._manual_release_pending.pop(control['entity'], None)
        control_now = max(now, dt_util.utcnow())
        self.arm_command_timer(self.data or {}, control_now)
        await self._update_command_state(control_now)
        return self.manual_controls()

    def set_immediate_session(self, sessions, room_id, control, mode, minutes, target, now):
        if mode not in control['modes']:
            raise ValueError('This device does not support the requested mode.')
        duration = number(minutes)
        temperature = (number(target) if control['target_required'] else control['heat_target'])
        if duration is None or not 1 <= duration <= 1440:
            raise ValueError('Choose a duration between 1 minute and 24 hours.')
        limits = control['limits'][mode]
        if temperature is None or not limits['minimum'] <= temperature <= limits['maximum']:
            raise ValueError('Choose a temperature within the displayed limits.')
        sessions[room_id] = {
            'mode': mode, 'target': temperature, 'started': now.timestamp(),
            'ends': now.timestamp() + duration * 60, 'entity': control['entity'],
        }

    def live_enabled(self):
        return electric_heating(self.settings) and (not self.settings['simulation_enabled']) and self.settings.get('live_control_confirmed', False)

    async def release_managed_rooms(self, now, force=False, *, save=True):
        """Restore normal comfort targets on relinquishing thermostat ownership."""
        snapshot = deepcopy(self.settings)
        configured = {r['thermostat']: r for r in resolved_rooms(snapshot) + [r for r in zone_rooms(snapshot) if r['heat_control'] != 'zone_member'] if r.get('zone_control_enabled', True)}
        live = self.live_enabled()
        released = []
        removed = False
        for entity, old in list(self.managed_rooms.items()):
            room = configured.get(entity)
            if not force and live and room is not None and room_electric(room, snapshot):
                continue
            if room is None:
                state = self.hass.states.get(entity)
                if state is None:
                    # Retired, unregistered entities can disappear before we can
                    # restore their targets. During startup even valid states may be absent.
                    if self.hass.is_running and er.async_get(self.hass).async_get(entity) is None:
                        del self.managed_rooms[entity]
                        removed = True
                    continue
                if state.state in ('unknown', 'unavailable'):
                    # Restore a retired device if it returns. Its availability
                    # does not describe the room's current controller.
                    continue
            released.append({**old, 'id': entity})
        air_released = [room for room in released if air_room(room, snapshot) or garage_thermostat(room)]
        released = [room for room in released if room not in air_released]
        targets = {old['id']: self.fallback_target(configured.get(old['thermostat'], old)) for old in released}
        errors = await self.control.apply(released, targets, now.timestamp(), lambda: self.settings == snapshot)
        intents = {r['id']: self.air_control.intent(r, snapshot, now.timestamp(), release=True) for r in air_released}
        errors += await self.air_control.apply(air_released, intents, now.timestamp(), lambda: self.settings == snapshot)
        for room in released+air_released:
            if (self.air_control.results.get(room['id'], {}).get('confirmed', False) if room in air_released else room['id'] in self.control.results):
                self.managed_rooms.pop(room['thermostat'],None)
        if save and (removed or released or air_released):
            await self.store.async_save(self.storage_data())
        return errors

    async def update_away_status(self, data: dict[str, Any], now: datetime) -> dict[str, Any]:
        """Persist presence continuity and calendar cancellation before control."""
        zone = self.hass.states.get(self.settings['away_zone'])
        state, status = update_away(self.away, self.settings, person_count(zone), now.timestamp(),
                                    self.hass.config.time_zone)
        due = [reminder for reminder in status['reminders'] if reminder['deadline'] <= now.timestamp()]
        if due:
            bookings = {booking['id']: booking for booking in state['schedules']}
            for reminder in due:
                booking_id, start = reminder['id'], reminder['start']
                notification_id = f'{DOMAIN}_{self.entry.entry_id}_away_{booking_id}_{int(start)}'
                try:
                    await notify_away_reminder(self.hass, self.settings['language'],
                                               self.hass.config.time_zone, reminder, notification_id)
                except Exception:
                    # A Home Assistant service failure must not interrupt climate control.
                    _LOGGER.warning('Away reminder could not be created', exc_info=True)
                else:
                    bookings[booking_id].setdefault('reminded_starts', []).append(start)
        if state != self.away:
            await self.store.async_save({**self.storage_data(), 'away': state})
            self.away = state
        status['time_zone'] = self.hass.config.time_zone
        self.away_status = status
        data['away'] = deepcopy(status)
        for room in resolved_rooms(self.settings) + zone_rooms(self.settings):
            bucket = data.get('zones', {}) if room.get('secondary_zone') else data.get('rooms', {})
            key = room['heating_zone_id'] if room.get('secondary_zone') else room['id']
            published = bucket.get(key)
            if published is None:
                continue
            published.pop('away', None)
            manual = self.manual_sessions.get(room['id'])
            if self.away_target(room) is not None and not (manual and manual['ends'] > now.timestamp()):
                published['away'] = {'heating_target': self.away_target(room),
                                     'cooling_target': self.settings['away_cooling_temperature']}
        warning = 'Home zone person count is unavailable; automatic away temperatures are paused.'
        data['warnings'] = [value for value in data.get('warnings', []) if value != warning]
        if status['warning']:
            data['warnings'].append(status['warning'])
        return status

    async def set_away_schedule(self, action: str, start: str | None, end: str | None,
                                now: datetime, booking_id: str | None = None,
                                repeat: str = 'once', occurrence: float | None = None,
                                reminder_hours: int = 0, repeat_count: int = 0) -> dict[str, Any]:
        """Called under backup_lock; calendar dates use HA's zone, not the browser's."""
        state = deepcopy(self.away)
        change_calendar(state, action, start, end, now, self.hass.config.time_zone,
                        booking_id, repeat, occurrence, reminder_hours, repeat_count)
        state.pop('last_cancel_reason', None)
        await self.store.async_save({**self.storage_data(), 'away': state})
        self.away = state
        # Replan immediately: an old comfort boost must not survive a new booking,
        # and cancellation must restore comfort without waiting five minutes.
        data = await self._update_data()
        self.async_set_updated_data(data)
        return {'away': deepcopy(self.away_status), 'data': deepcopy(data)}

    def away_target(self, room: dict[str, Any]) -> float | None:
        if (not self.away_status.get('active') or room_exempt(room, self.settings)
                or not self.settings['heating_enabled']):
            return None
        return min(room['baseline'], self.settings['away_temperature'])

    async def update_away_plans(self, data: dict[str, Any], now: datetime, slots: list,
                               outdoor: float | None, wind: float | None) -> None:
        if outdoor is None or not self.settings['heating_enabled']:
            return
        status = self.away_status
        if not status.get('schedule') and status.get('automatic_start') is None:
            return
        for configured in resolved_rooms(self.settings) + zone_rooms(self.settings):
            if room_exempt(configured, self.settings) or configured.get('heat_control') == 'zone_member':
                continue
            if not room_electric(configured, self.settings):
                continue
            manual = self.manual_sessions.get(configured['id'])
            if manual and manual['ends'] > now.timestamp():
                continue
            bucket = data.get('zones', {}) if configured.get('secondary_zone') else data.get('rooms', {})
            key = configured['heating_zone_id'] if configured.get('secondary_zone') else configured['id']
            published = bucket.get(key)
            if published is None or published.get('temperature') is None:
                continue
            if configured.get('secondary_zone') and (
                    configured.get('zone_climate_mode') == 'cool' or self.air_control.zone_season(
                        configured['heating_zone_id'], self.fallback_state.get('summer', False), now.timestamp())):
                # There is no learned active-cooling response model. Never publish
                # a heating forecast as if it described raised cooling targets.
                published['plan'] = None
                continue
            room = room_settings(configured, self.settings)
            horizon = [(slot.start, slot.end, slot.price) for slot in slots]
            if not horizon:
                horizon = [(now + timedelta(minutes=15 * index), now + timedelta(minutes=15 * (index + 1)), None)
                           for index in range(96)]
            future = [{'start': start, 'end': end, 'price': price,
                'outdoor': forecast_temperature(self.forecast, self.forecast_type, start,
                    ZoneInfo(self.hass.config.time_zone), outdoor)} for start, end, price in horizon]
            model = self.models.get(configured['id'])
            if model is None:
                continue
            published['plan'] = await self.hass.async_add_executor_job(away_plan,
                published.get('plan'), room, deepcopy(model), future, status,
                published['temperature'], now, published.get('water_factor', 1), wind)

    async def update_heating_assistance(self, data: dict[str, Any], now: datetime,
                                        build_forecasts: bool = False,
                                        price_slots: list | None = None) -> dict[str, Any]:
        """Coordinate each preferred floor with its existing shared pump controller."""
        settings = self.settings
        updated = {}
        reports = {}
        outdoor = self.value(settings['outdoor_entity'])
        winter = not self.fallback_state.get('summer', False)
        configured = resolved_rooms(settings)
        wind = data.get('wind', {}).get('speed')
        for room in configured:
            published = data.get('rooms', {}).get(room['id'])
            if published is not None:
                published.pop('heating_assistance', None)
            zone = preferred_zone(room, settings)
            if zone is None or not settings['heating_enabled'] or not winter or self.away_target(room) is not None:
                continue
            temperature = self.value(room['temperature_entity'])
            if (temperature is None or outdoor is None
                    or not settings['minimum'] <= room['baseline'] <= settings['maximum']):
                continue
            model = self.models.setdefault(room['id'], initial_model(room_settings(room, settings)))
            pump = self.hass.states.get(zone['thermostat'])
            members = [member for member in configured if member.get('heating_zone_id') == zone['id']]
            readings = [self.value(member['temperature_entity']) for member in members]
            use_setpoints = not settings.get('air_use_fan_only', True)
            pump_maximum = pump_temperature_settings(settings)['maximum'] if use_setpoints else settings['maximum']
            pump_available = bool(pump and pump.state not in ('unknown', 'unavailable', 'cool')
                                  and 'heat' in pump.attributes.get('hvac_modes', ['heat'])
                                  and pump.attributes.get('hvac_action') != 'cooling'
                                  and all(value is not None and value < pump_maximum for value in readings))
            pump_heating = bool(pump_available and (pump.attributes.get('hvac_action') == 'heating'
                                or (not use_setpoints and pump.attributes.get('hvac_action') is None and pump.state == 'heat')))
            signature = [room['thermostat'], room['temperature_entity'], zone['id'], zone['thermostat'],
                         room['baseline'], room['assist_below_target'], settings['lag_hours'],
                         settings['minimum_run_minutes'], settings['boost'], settings['minimum'], settings['maximum'],
                         settings['simulation_enabled'], settings['live_control_confirmed']]
            previous = self.heating_assistance.get(room['id'], {})
            forecast_steps = max(1, round(settings['lag_hours'] * 4))
            future_outdoor = [forecast_temperature(self.forecast, self.forecast_type,
                now + timedelta(hours=settings['lag_hours'] * (index + 1) / forecast_steps),
                ZoneInfo(self.hass.config.time_zone), outdoor) for index in range(forecast_steps)]
            state, report = update_assistance_room(previous, signature, room, settings, model,
                temperature, outdoor, future_outdoor, now.timestamp(), pump_available, pump_heating, wind)
            # Source-isolated learning uses this cooling-tail deadline in addition
            # to observed relay activity and the floor's current residual response.
            state.setdefault('floor_settles_until', now.timestamp() + 3 * settings['lag_hours'] * 3600)
            if self.activity(room) == 1:
                state['floor_settles_until'] = now.timestamp() + 3 * settings['lag_hours'] * 3600
            manual = self.manual_sessions.get(room['id'])
            zone_manual = self.manual_sessions.get('zone:' + zone['id'])
            solar = self.solar_heating.get('sessions', {}).get(room['id'])
            manual_active = bool(manual and manual['ends'] > now.timestamp())
            zone_manual_active = bool(zone_manual and zone_manual['ends'] > now.timestamp())
            pump_cooling = bool(pump and (pump.state == 'cool'
                                or pump.attributes.get('hvac_action') == 'cooling'))
            zone_cooling = zone.get('climate_mode') == 'both' and self.air_control.zone_season(
                zone['id'], self.fallback_state.get('summer', False), now.timestamp())
            if manual_active or solar:
                state['assisting'] = False
                state['pump_requested'] = False
                report.update(floor_target=None, pump_requested=False, assisting=False,
                              reason='Manual heating' if manual_active else 'Solar heating session', minimum_until=None)
            elif zone_manual_active or pump_cooling or zone_cooling:
                state['assisting'] = False
                state['pump_requested'] = False
                report.update(floor_target=settings['minimum'], pump_requested=False,
                              assisting=False, reason='Cooling or manual zone priority', minimum_until=None)
            report['zone_id'] = zone['id']
            report['floor_target'] = (min(settings['maximum'], report['floor_target'])
                                      if report['floor_target'] is not None else None)
            updated[room['id']] = state
            reports[room['id']] = report
            published = data.get('rooms', {}).get(room['id'])
            if published is not None:
                published['heating_assistance'] = deepcopy(report)
                if build_forecasts:
                    future = []
                    if price_slots:
                        horizon = [(slot.start, slot.end, slot.price) for slot in price_slots]
                    else:
                        # A temperature-only forecast must not invent free prices.
                        horizon = [(now + timedelta(minutes=15 * index),
                                    now + timedelta(minutes=15 * (index + 1)), None)
                                   for index in range(96)]
                    for start, end, price in horizon:
                        future.append({'start': start, 'end': end, 'price': price,
                            'outdoor': forecast_temperature(self.forecast, self.forecast_type, start,
                                ZoneInfo(self.hass.config.time_zone), outdoor)})
                    if report['floor_target'] is not None and not zone_manual_active:
                        published['plan'] = await self.hass.async_add_executor_job(assistance_forecast,
                            room, settings, deepcopy(model), state, report, temperature, outdoor, future, now, wind)
                    else:
                        published['plan'] = None
        if updated != self.heating_assistance:
            saved = self.storage_data()
            saved['heating_assistance'] = updated
            await self.store.async_save(saved)
            self.heating_assistance = updated
        data['heating_assistance'] = deepcopy(reports)
        return reports

    async def update_solar_heating(self, data: dict[str, Any], now: datetime) -> dict[str, Any]:
        """Build eligible requests, persist their clocks before any device writes."""
        settings = self.settings
        sensor = self.hass.states.get(settings['solar_power_entity']) if settings['solar_power_entity'] else None
        power = production_kw(sensor, now)
        rooms = {}
        configured = resolved_rooms(settings) + zone_rooms(settings)
        outdoor_valid = self.value(settings['outdoor_entity']) is not None
        enabled = (settings['heating_enabled'] and electric_heating(settings)
                   and not self.fallback_state.get('summer', False) and outdoor_valid)
        for room in configured:
            room_id = room['id']
            if not room_electric(room, settings) or room.get('heat_control') == 'zone_member':
                continue
            if self.away_target(room) is not None:
                continue
            manual = self.manual_sessions.get(room_id)
            if manual and manual['ends'] > now.timestamp():
                continue
            if not room.get('zone_control_enabled', True) or room.get('zone_climate_mode') == 'cool':
                continue
            # A manually controlled secondary pump owns this space too. Never
            # add solar floor heat while that zone is being cooled or overridden.
            zone_manual = self.manual_sessions.get('zone:' + room.get('heating_zone_id', ''))
            if zone_manual and zone_manual['ends'] > now.timestamp():
                continue
            secondary = self.hass.states.get(room.get('secondary_pump_entity', ''))
            if secondary and (secondary.state == 'cool' or secondary.attributes.get('hvac_action') == 'cooling'):
                continue
            if room.get('secondary_zone') and self.air_control.zone_season(
                    room['heating_zone_id'], self.fallback_state.get('summer', False), now.timestamp()):
                continue
            device = self.hass.states.get(room['thermostat'])
            if device is None or device.state in ('unknown', 'unavailable', 'cool'):
                continue
            if device.attributes.get('hvac_action') == 'cooling':
                continue
            air = air_room(room, settings)
            if air:
                temperature, too_warm = zone_temperature(self.hass, room, settings)
            else:
                temperature, too_warm = self.value(room['temperature_entity']), False
            if room.get('is_garage'):
                limit = room['garage_maximum']
                target = room['garage_maximum'] if garage_thermostat(room) else room['garage_heat_target']
                doors = room.get('garage_door_entities', []) if air else []
                if any(binary(self.hass, entity) is not False for entity in doors):
                    continue
            else:
                use_setpoints = pump_uses_setpoints(room, settings)
                effective = room_settings(room, settings) if use_setpoints else room
                bounds = pump_temperature_settings(settings) if use_setpoints else settings
                limit = min(bounds['maximum'], effective['baseline'] + bounds['boost'])
                target = settings['air_heat_target'] if air and not use_setpoints else limit
            if temperature is None or too_warm or temperature >= limit:
                continue
            rooms[room_id] = {
                'entity': room['thermostat'], 'target': target,
                'signature': [room['thermostat'], room['temperature_entity'], limit, target, air,
                              settings['house_heat_source'], settings['house_distribution']],
                'can_start': temperature < limit - .2,
            }
        updated = update_sessions(self.solar_heating, settings, power, rooms, now.timestamp(), enabled)
        if updated != self.solar_heating:
            saved = self.storage_data()
            saved['solar_heating'] = updated
            await self.store.async_save(saved)
            # Commit memory only after persistence, so a failed save cannot let
            # an immediate retry issue commands without a restart-safe clock.
            self.solar_heating = updated
        sessions = self.solar_heating.get('sessions', {})
        data['solar_heating'] = {'power_kw': power, 'active': bool(self.solar_heating.get('active')),
                                 'sessions': deepcopy(sessions)}
        for room in configured:
            bucket = data.get('zones', {}) if room.get('secondary_zone') else data.get('rooms', {})
            key = room['heating_zone_id'] if room.get('secondary_zone') else room['id']
            if key in bucket:
                bucket[key]['solar_heating'] = deepcopy(sessions.get(room['id']))
        warning = 'Solar production sensor is unavailable, stale or has an unsupported unit; solar heating is paused.'
        data['warnings'] = [value for value in data.get('warnings', []) if value != warning]
        if enabled and settings['solar_power_entity'] and power is None:
            data['warnings'].append(warning)
        return sessions

    async def update_garage_door_warnings(self, now):
        """Warn once per continuous open-door interval; never interrupt heating.

        Persist the start and delivery attempt so a restart cannot repeat the
        same push. A confirmed closed interval arms the next warning. Missing
        door states cannot establish that an opening continued uninterrupted.
        """
        target = self.settings['manual_notification_target']
        warnings = {}
        self.garage_door_warning_deadlines = []
        due = []
        if self.settings['heating_enabled'] and target:
            for room in resolved_rooms(self.settings):
                if not garage_thermostat(room):
                    continue
                doors = room.get('garage_door_entities', [])
                opened = [entity for entity in doors if binary(self.hass, entity) is True]
                if not opened:
                    continue
                signature = sorted(doors)
                prior = self.garage_door_warnings.get(room['id'], {})
                if prior.get('doors') == signature:
                    warning = deepcopy(prior)
                else:
                    warning = {'doors': signature, 'since': now.timestamp(), 'attempted': False}
                deadline = warning['since'] + room['garage_door_warning_minutes'] * 60
                if not warning['attempted']:
                    if now.timestamp() >= deadline:
                        # Persist before delivery. Failed notification services
                        # must not create a retry storm on every sensor update.
                        warning['attempted'] = True
                        due.append((room, opened))
                    else:
                        self.garage_door_warning_deadlines.append(deadline)
                warnings[room['id']] = warning
        if warnings != self.garage_door_warnings:
            await self.store.async_save({**self.storage_data(), 'garage_door_warnings': warnings})
            self.garage_door_warnings = warnings
        errors = []
        for room, opened in due:
            names = [self.hass.states.get(entity).attributes.get('friendly_name') or entity for entity in opened]
            try:
                await notify_garage_door_open(
                    self.hass, target, self.settings['language'], room['name'], names,
                    room['garage_door_warning_minutes'],
                    f'{DOMAIN}_{self.entry.entry_id}_{room["id"]}_door_warning',
                )
            except Exception:
                _LOGGER.warning('Garage door warning could not be sent', exc_info=True)
                errors.append('Push notification could not be sent. Check the selected notification device.')
        return errors

    def configured_controllers(self) -> dict[str, dict[str, Any]]:
        return {room['id']: room for room in resolved_rooms(self.settings) + zone_rooms(self.settings)
                if room.get('heat_control') != 'zone_member'}

    async def reconcile_manual_schedules(self, now, data, configured, plan_is_current):
        """Persist pending windows and active overrides before publishing device commands."""
        if not self.manual_schedules:
            return
        schedules = deepcopy(self.manual_schedules)
        sessions = deepcopy(self.manual_sessions)
        current = now.timestamp()
        enabled = self.live_enabled() and self.settings['heating_enabled']
        controls = self.manual_controls() if enabled else {}
        outdoor = self.value(self.settings['outdoor_entity'])
        prices = data.get('price_chart', [])
        for room_id, schedule in list(schedules.items()):
            room = configured.get(room_id)
            session = sessions.get(room_id)
            deadline = schedule['deadline']
            invalid = (not enabled or not room or not room_electric(room, self.settings)
                       or not room.get('zone_control_enabled', True)
                       or room['thermostat'] != schedule['entity']
                       or room['temperature_entity'] != schedule['sensor'])
            limits = controls.get(room_id, {}).get('limits', {}).get('heat')
            if limits and not limits['minimum'] <= schedule['target'] <= limits['maximum']:
                invalid = True
            if invalid or deadline <= current:
                schedules.pop(room_id)
                if session and session.get('scheduled'):
                    session['ends'] = min(session['ends'], current)
                continue
            if session and session['ends'] > current:
                continue
            if not plan_is_current or deadline - current > PLANNING_SECONDS:
                continue

            state = self.hass.states.get(room['thermostat'])
            air = air_room(room, self.settings) or garage_thermostat(room)
            temperature = (zone_temperature(self.hass, room, self.settings)[0] if air
                           else self.value(room['temperature_entity']))
            if temperature is None or outdoor is None or not limits or state.state in ('unavailable', 'unknown'):
                schedule['window'] = None
                continue
            minimum = (self.settings['minimum_run_minutes'] * 60 if schedule['optimize'] else 0)
            window = schedule['window']
            if window and 0 <= current - window[0] < 2 and window[1] < current + minimum <= deadline:
                # Timer delivery is rarely exact to the millisecond. Extend
                # the end instead of issuing a command shorter than the minimum.
                window[1] = current + minimum
            if not window or current < window[0] or window[1] - current < minimum or window[1] <= current:
                effective = room_settings(room, self.settings)
                model = self.models.get(room_id) or initial_model(effective)
                gain_factor = (water_heating_factor(data.get('water'), temperature)
                               if room_water_distribution(room, self.settings) else 1.)
                estimate = heating_window(current, deadline, temperature, schedule['target'], outdoor,
                                          model, response_lag(effective, model), gain_factor, minimum,
                                          prices, schedule['optimize'] and self.manual_schedule_prices_available())
                window = list(estimate) if estimate else None
                schedule['window'] = window
            if window and window[0] <= current < window[1]:
                sessions[room_id] = {'mode': 'heat', 'target': schedule['target'],
                                     'started': current, 'ends': window[1],
                                     'entity': schedule['entity'], 'scheduled': True}

        if schedules != self.manual_schedules or sessions != self.manual_sessions:
            await self.store.async_save({**self.storage_data(), 'manual_schedules': schedules,
                                         'manual_sessions': sessions})
            self.manual_schedules = schedules
            self.manual_sessions = sessions

    def retire_manual_sessions(self, now: datetime, configured: dict[str, dict[str, Any]]) -> None:
        """Retire invalid overrides immediately, even if replanning fails."""
        enabled = self.live_enabled() and self.settings['heating_enabled']
        for room_id, session in list(self.manual_sessions.items()):
            room = configured.get(room_id)
            schedule = self.manual_schedules.get(room_id)
            schedule_changed = session.get('scheduled') and (
                not schedule or not room or schedule['sensor'] != room['temperature_entity']
            )
            if (session['ends'] <= now.timestamp() or not enabled or room is None
                    or room['thermostat'] != session['entity']
                    or not room.get('zone_control_enabled', True)
                    or not room_electric(room, self.settings)
                    or schedule_changed
                    or (garage_thermostat(room) and session['mode'] != 'heat')):
                self.manual_sessions.pop(room_id)
                self._manual_release_pending[session['entity']] = True

    async def save_control_state(self, errors: list[str], manual_reconciliation: bool) -> None:
        try:
            await self.store.async_save(self.storage_data())
        except OSError:
            if not manual_reconciliation:
                raise
            # The override is already retired in memory. Persist that state
            # again without delaying or reissuing its device commands.
            _LOGGER.warning('Could not save the end of a manual session; will retry.', exc_info=True)
            self.store.async_delay_save(self.storage_data, 20)
            errors.append('Could not save the end of a manual session; will retry.')

    async def apply_live_targets(self, data, now, *, plan_settings=None):
        """Reconcile current windows and restore comfort targets when inputs fail."""
        self.air_control.deadlines = []
        live = self.live_enabled()
        if live and (not self._air_was_live):
            self.air_control.cycles.clear()
        self._air_was_live = live
        plan_is_current = (self._plan_settings if plan_settings is None else plan_settings) == self.settings
        configured = self.configured_controllers()
        schedule_errors = []
        try:
            await self.reconcile_manual_schedules(now, data, configured, plan_is_current)
            self._manual_schedule_retry_at = None
        except OSError:
            # An update that cannot be persisted must not start heat or prevent
            # independent timed overrides from expiring.
            _LOGGER.warning('Could not save scheduled heating state.', exc_info=True)
            self._manual_schedule_retry_at = now + timedelta(seconds=10)
            schedule_errors.append('Unable to change the manual session. Check the connection and current control settings.')
        self.retire_manual_sessions(now, configured)
        pending = self._manual_release_pending
        manual_reconciliation = bool(pending)
        release_errors = schedule_errors + await self.release_managed_rooms(now, save=not manual_reconciliation)
        if pending:
            # Removed or released controllers no longer own a device to reconcile.
            owned = set(self.managed_rooms)
            if live:
                owned.update(room['thermostat'] for room in configured.values()
                             if room.get('zone_control_enabled', True) and room_electric(room, self.settings))
            for entity in pending.keys() - owned:
                del pending[entity]
        solar_sessions, ended_solar, assistance = {}, set(), {}
        try:
            await self.update_away_status(data, now)
            release_errors.extend(await self.update_garage_door_warnings(now))
            if plan_is_current:
                previous_solar = set(self.solar_heating.get('sessions', {}))
                solar_sessions = await self.update_solar_heating(data, now)
                ended_solar = previous_solar - set(solar_sessions)
                assistance = await self.update_heating_assistance(data, now)
        except OSError:
            if not manual_reconciliation:
                raise
            _LOGGER.warning('Could not update auxiliary heating state during manual session expiry.', exc_info=True)
            release_errors.append('Could not update auxiliary heating state during manual session expiry.')

        air_rooms = [
            room for room in configured.values()
            if room_electric(room, self.settings)
            and (air_room(room, self.settings) or garage_thermostat(room))
        ]
        intents = {}
        active_fires = active_fireplaces(self.hass, self.settings)
        for room in air_rooms:
            entity = room['thermostat']
            room = {**room, 'manual_session': deepcopy(self.manual_sessions.get(room['id'])),
                    'manual_session_ended': pending.get(entity, False),
                    'away_target': self.away_target(room),
                    'away_cooling_target': self.settings['away_cooling_temperature'] if self.away_target(room) is not None else None,
                    'solar_session': solar_sessions.get(room['id']),
                    'solar_session_ended': room['id'] in ended_solar,
                    'preferred_heat_request': bool(room.get('secondary_zone')) and any(report.get('pump_requested') and report['zone_id'] == room.get('heating_zone_id')
                        for report in assistance.values())}

            if room.get('secondary_zone') and room.get('fireplace_circulation'):
                linked_ids = room.get('fireplace_ids', [])
                room['active_fireplaces'] = [fireplace['name'] for fireplace in active_fires
                                             if fireplace['id'] in linked_ids]

            if garage_thermostat(room) and room_water_distribution(room, self.settings) and room['manual_session']:
                room['manual_session']['target'] = room['garage_maximum']

            bucket = data.get('zones', {}) if room.get('secondary_zone') else data.get('rooms', {})
            key = room['heating_zone_id'] if room.get('secondary_zone') else room['id']
            planned = bucket.get(key, {}).get('plan') if plan_is_current else None
            current = thermostat_state(planned, now) if planned and planned.get('slots') and (stamp(planned['slots'][0]['start']) <= now < stamp(planned['slots'][-1]['end'])) else None
            if current and current.get('mode') == 'away' and room.get('away_target') is None:
                current = None
            if current and room.get('is_garage') and room['garage_strategy'] == 'price_aware_limits':
                current['garage_price_pause'] = any(
                    row.get('garage_price_pause') and stamp(row['start']) <= now < stamp(row['end'])
                    for row in planned['slots']
                )
            intent = self.air_control.intent(
                room,
                self.settings,
                now.timestamp(),
                current,
                enabled=self.settings['heating_enabled'] and room.get('zone_control_enabled', True),
                summer=self.fallback_state.get('summer', False)
            )
            intents[room['id']] = intent
            if room['manual_session_ended']:
                pending[entity] = False
            if key in bucket:
                bucket[key]['pump_suggestion'] = intent
            session = self.manual_sessions.get(room['id'])
            notification_target = self.settings['manual_notification_target']
            if (session and notification_target and not session.get('door_notification_attempted')
                    and intent['reason'] == 'Garage door open: heating paused'):
                # One attempt per explicit session, persisted with that session.
                # Timer/acknowledgement refreshes must not spam the same phone.
                session['door_notification_attempted'] = True
                doors = []
                for entity in room.get('garage_door_entities', []):
                    if binary(self.hass, entity) is True:
                        door = self.hass.states.get(entity)
                        doors.append(door.attributes.get('friendly_name') or entity)
                try:
                    await notify_manual_door_pause(
                        self.hass, notification_target, self.settings['language'],
                        room['name'], doors, session['mode'],
                        f'{DOMAIN}_{self.entry.entry_id}_{room["id"]}_manual_door',
                    )
                except Exception:
                    # A failed notification must never interrupt door protection
                    # or leave other rooms' physical control unreconciled.
                    _LOGGER.warning('Manual-session push notification failed', exc_info=True)
                    release_errors.append('Push notification could not be sent. Check the selected notification device.')
        if not live:
            if manual_reconciliation:
                await self.save_control_state(release_errors, manual_reconciliation)
            for room in air_rooms:
                status = self.air_control.results.get(room['id'])
                bucket = data.get('zones', {}) if room.get('secondary_zone') else data.get('rooms', {})
                key = room['heating_zone_id'] if room.get('secondary_zone') else room['id']
                if status and key in bucket:
                    bucket[key]['pump_control'] = status
            return {
                'mode': 'simulation' if electric_heating(self.settings) else 'observation',
                'errors': release_errors,
                'fallback_rooms': []
            }
        snapshot = deepcopy(self.settings)
        if not plan_is_current and not manual_reconciliation:
            return {'mode': 'waiting', 'errors': release_errors, 'fallback_rooms': []}
        targets, fallback = ({}, [])
        uses_water = water_distribution(snapshot)
        sources_ok = False
        if plan_is_current and snapshot['heating_enabled']:
            try:
                if snapshot['price_entity'] == 'static':
                    prices = price_slots({}, snapshot, now, ZoneInfo(self.hass.config.time_zone))
                else:
                    # Native action sources have no sensor state at a checkpoint.
                    attributes, price_settings, _ = await self.price_reader.read(snapshot, now)
                    prices = price_slots(attributes, price_settings, now, ZoneInfo(self.hass.config.time_zone))
            except ValueError:
                prices = []
            sources_ok = self.value(snapshot['outdoor_entity']) is not None and bool(prices)
        for room in resolved_rooms(snapshot):
            if not room_electric(room, snapshot) or air_room(room, snapshot) or garage_thermostat(room) or room.get('heat_control') == 'zone_member':
                continue
            if not plan_is_current and room['thermostat'] not in pending:
                continue
            planned = data.get('rooms', {}).get(room['id'], {}).get('plan') if plan_is_current else None
            rows = (planned or {}).get('slots', [])
            current_plan = rows and stamp(rows[0]['start']) <= now < stamp(rows[-1]['end'])
            if snapshot['heating_enabled'] and sources_ok and (self.value(room['temperature_entity']) is not None) and current_plan:
                target = thermostat_state(planned, now)['setpoint']
            else:
                target = self.fallback_target(room)
                fallback.append(room['name'])
            assistance_report = assistance.get(room['id'])
            if assistance_report and assistance_report.get('floor_target') is not None:
                target = assistance_report['floor_target']
                if room['name'] in fallback:
                    fallback.remove(room['name'])
            away = self.away_target(room)
            valid_temperature = self.value(room['temperature_entity']) is not None
            if away is not None and valid_temperature and self.value(snapshot['outdoor_entity']) is not None:
                target = min(target, away)
                if room['name'] in fallback:
                    fallback.remove(room['name'])
            elif planned and planned.get('away_plan') and thermostat_state(planned, now)['mode'] == 'away':
                target = self.fallback_target(room)
            solar = solar_sessions.get(room['id'])
            if solar:
                target = max(target, solar['target'])
                if room['name'] in fallback:
                    fallback.remove(room['name'])
            manual = self.manual_sessions.get(room['id'])
            if manual and self.value(room['temperature_entity']) is not None:
                if uses_water and not manual.get('scheduled'):
                    # A manual hydronic session is the usual configured boost,
                    # held for the requested duration, not a separate setpoint.
                    target = min(snapshot['maximum'], room['baseline'] + snapshot['boost'])
                else:
                    target = manual['target']
                if room['name'] in fallback:
                    fallback.remove(room['name'])
            targets[room['id']] = target
        manual_deadline = min((session['ends'] for session in self.manual_sessions.values()), default=None)
        permitted = lambda: (self.settings == snapshot and self.live_enabled()
                             and (manual_deadline is None or dt_util.utcnow().timestamp() < manual_deadline))
        control_rooms=[{**room,'control_minimum':snapshot['minimum'] if targets[room['id']]>=snapshot['minimum'] else None,
                        'control_maximum':snapshot['maximum']} for room in resolved_rooms(snapshot) if room['id'] in targets]
        errors = release_errors + await self.control.apply(control_rooms, targets, now.timestamp(), permitted)
        pump_rooms = [room for room in air_rooms if room.get('zone_control_enabled', True)
                      and (plan_is_current or room['thermostat'] in pending)]
        errors += await self.air_control.apply(pump_rooms, intents, now.timestamp(), permitted)
        if pending:
            for room in control_rooms:
                if room['id'] in self.control.results:
                    pending.pop(room['thermostat'], None)
            for room in pump_rooms:
                if self.air_control.results.get(room['id'], {}).get('confirmed'):
                    pending.pop(room['thermostat'], None)
        for rid,status in self.air_control.results.items():
            if rid.startswith('zone:') and rid[5:] in data.get('zones', {}):
                data['zones'][rid[5:]]['pump_control'] = status
            elif rid in data.get('rooms', {}):
                data['rooms'][rid]['pump_control'] = status
        errors.extend(error for intent in intents.values() for error in intent['errors'])
        for room in resolved_rooms(snapshot)+[r for r in zone_rooms(snapshot) if r['heat_control']!='zone_member']:
            if room['id'] in self.control.results or room['id'] in self.air_control.results:
                self.managed_rooms[room['thermostat']] = deepcopy(room)
        if fallback and snapshot['heating_enabled']:
            errors.append(f"{self.fallback_summary()['season'].capitalize()} fallback targets are being used because required data or a current heating plan is unavailable: "+', '.join(fallback)+'.')
        await self.save_control_state(errors, manual_reconciliation)
        return {
            'mode': ('live' if plan_is_current else 'waiting') if snapshot['heating_enabled'] else 'paused',
            'errors': errors,
            'fallback_rooms': fallback,
            'targets': dict(self.control.results),
            'heat_pumps': dict(self.air_control.results)
        }

    async def apply_season_targets(self, heating_active):
        errors = []
        if not electric_heating(self.settings) or not self.settings['apply_season_setpoints'] or self.live_enabled():
            self.applied_season_targets.clear()
            return errors
        for room in resolved_rooms(self.settings):
            if not room_electric(room, self.settings) or air_room(room, self.settings) or garage_thermostat(room) or room.get('heat_control') == 'zone_member':
                continue
            target = room['baseline'] if heating_active else self.fallback_target(room)
            state = self.hass.states.get(room['thermostat'])
            if target is None or state is None or state.state in ('unknown', 'unavailable'):
                errors.append(f"{room['name']}: season setpoint could not be applied; source or thermostat unavailable.")
                continue
            if not state.attributes.get('min_temp', 5) <= target <= state.attributes.get('max_temp', 35):
                errors.append(f"{room['name']}: season setpoint is outside thermostat limits.")
                continue
            signature = [heating_active, target, room['thermostat']]
            if self.applied_season_targets.get(room['id']) == signature:
                continue
            try:
                await self.hass.services.async_call('climate','set_temperature',
                    {'entity_id':room['thermostat'],'temperature':target},blocking=True)
                self.applied_season_targets[room['id']] = signature
            except Exception:
                errors.append(f"{room['name']}: applying the season setpoint failed; will retry.")
                _LOGGER.warning('Season setpoint failed for %s',room['thermostat'],exc_info=True)
        return errors
