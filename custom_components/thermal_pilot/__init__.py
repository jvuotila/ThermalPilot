"""ThermalPilot: simulation-first heating planner with opt-in scheduled thermostat control."""
from pathlib import Path
try:
    import probatio as vol
except ImportError:
    import voluptuous as vol
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import callback
from homeassistant.util import dt as dt_util
from homeassistant.helpers import entity_registry as er
from .const import DOMAIN, VERSION, PLATFORMS, DEFAULTS, ROOM_DEFAULTS, ZONE_DEFAULTS, FIREPLACE_DEFAULTS
from .config import validate, stored_settings, confirm_control_settings, SOURCE_FIELDS, ROOM_FIELDS, ZONE_FIELDS, FIREPLACE_FIELDS
from .coordinator import PilotCoordinator
from .history import HISTORY_HOUR_SECONDS
from .backup_http import BackupView
from .sources import price_provider_options, check_sources

# Invalidate browser assets when translations change between integration releases.
FRONTEND_VERSION = f"{VERSION}-1"


async def async_setup_entry(hass, entry):
    domain = hass.data.setdefault(DOMAIN, {})
    if not domain.get('_registered'):
        await hass.http.async_register_static_paths([StaticPathConfig(
            '/thermal_pilot/localization.js', str(Path(__file__).parent/'frontend'/'localization.js'), False),
            StaticPathConfig(
                '/thermal_pilot/languages',
                str(Path(__file__).parent/'frontend'/'languages'),
                False
            ),
            StaticPathConfig(
                '/thermal_pilot/panel.js',
                str(Path(__file__).parent/'frontend'/'panel.js'),
                False
            ),
            StaticPathConfig('/thermal_pilot/card-header.js',
                str(Path(__file__).parent/'frontend'/'card-header.js'), False),
            StaticPathConfig('/thermal_pilot/plan-chart-card.js',
                str(Path(__file__).parent/'frontend'/'plan-chart-card.js'), False),
            StaticPathConfig('/thermal_pilot/history-chart-card.js',
                str(Path(__file__).parent/'frontend'/'history-chart-card.js'), False),
            StaticPathConfig('/thermal_pilot/heat-retention-card.js',
                str(Path(__file__).parent/'frontend'/'heat-retention-card.js'), False),
            StaticPathConfig('/thermal_pilot/manual-heating-card.js',
                str(Path(__file__).parent/'frontend'/'manual-heating-card.js'), False),
            StaticPathConfig('/thermal_pilot/away-calendar-card.js',
                str(Path(__file__).parent/'frontend'/'away-calendar-card.js'), False),
            StaticPathConfig('/thermal_pilot/status-card.js',
                str(Path(__file__).parent/'frontend'/'status-card.js'), False),
            StaticPathConfig('/thermal_pilot/icon.png',
                str(Path(__file__).parent/'brand'/'icon.png'), False),
            StaticPathConfig('/thermal_pilot/rooms-floor-plan.png',
                str(Path(__file__).parent/'frontend'/'rooms-floor-plan.png'), False)])
        for handler in (ws_get, ws_subscribe_notifications, ws_retention, ws_plan_chart, ws_save,
                        ws_history, ws_reset, ws_manual, ws_manual_heating_card, ws_away, ws_away_calendar_card,
                        ws_status_card, ws_test_sources):
            websocket_api.async_register_command(hass, handler)
        frontend.add_extra_js_url(hass, f'/thermal_pilot/heat-retention-card.js?v={FRONTEND_VERSION}')
        frontend.add_extra_js_url(hass, f'/thermal_pilot/plan-chart-card.js?v={FRONTEND_VERSION}')
        frontend.add_extra_js_url(hass, f'/thermal_pilot/manual-heating-card.js?v={FRONTEND_VERSION}')
        frontend.add_extra_js_url(hass, f'/thermal_pilot/away-calendar-card.js?v={FRONTEND_VERSION}')
        frontend.add_extra_js_url(hass, f'/thermal_pilot/status-card.js?v={FRONTEND_VERSION}')
        frontend.add_extra_js_url(hass, f'/thermal_pilot/history-chart-card.js?v={FRONTEND_VERSION}')
        hass.http.register_view(BackupView(hass))
        domain['_registered'] = True
    coordinator = PilotCoordinator(hass, entry)
    entry.async_on_unload(coordinator.stop)
    await coordinator.load()
    coordinator.listen_sources()
    domain[entry.entry_id] = coordinator
    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await panel_custom.async_register_panel(hass, frontend_url_path=DOMAIN,
        webcomponent_name='thermal-pilot-panel', sidebar_title='ThermalPilot',
        sidebar_icon='mdi:radiator', module_url=f'/thermal_pilot/panel.js?v={FRONTEND_VERSION}',
        require_admin=True, config={'entry_id':entry.entry_id})
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


async def _options_updated(hass, entry):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async with coordinator.backup_lock:
        settings = stored_settings(entry.data, entry.options)
        changed = {key for key, value in settings.items() if value != coordinator.settings.get(key)}
        coordinator.update_settings(settings)
    if 'away_automatic' in changed:
        coordinator.async_update_listeners()
    await coordinator.async_request_refresh()
    if changed <= {'away_automatic'}:
        # The switch already exists and reads the saved option directly.
        return
    # Re-create entities when rooms change; entities derive stable IDs from room UUIDs.
    await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass, entry):
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        coordinator = hass.data[DOMAIN].pop(entry.entry_id)
        async with coordinator.backup_lock:
            coordinator.stop()
            await coordinator.release_managed_rooms(dt_util.utcnow(),force=True)
            await coordinator.store.async_save(coordinator.storage_data())
        frontend.async_remove_panel(hass, DOMAIN)
        return True
    return False


def get_coordinator(hass, connection, msg):
    coordinator = hass.data.get(DOMAIN, {}).get(msg['entry_id'])
    if not isinstance(coordinator, PilotCoordinator):
        connection.send_error(msg['id'], 'not_loaded', 'Integration is not loaded.')
        return None
    return coordinator


def companion_notification_targets(hass):
    """List Companion actions/entities without selecting a recipient implicitly."""
    targets = {f'notify.{name}' for name in hass.services.async_services().get('notify', {})
               if name.startswith('mobile_app_')}
    registry = er.async_get(hass)
    targets.update(entity.entity_id for entity in registry.entities.values()
                   if entity.platform == 'mobile_app' and entity.entity_id.startswith('notify.')
                   and not entity.disabled_by)
    return sorted(targets)


def chart_history_entities(hass, coordinator):
    """Only entity references needed for the native history action."""
    registry = er.async_get(hass)
    settings = coordinator.settings
    rooms = {room['id']: room.get('temperature_entity', '') for room in settings['rooms']}
    zones = {}
    for zone in settings.get('heating_zones',[]):
        if zone.get('source_type', 'air_to_air') != 'air_to_air':
            continue
        if zone.get('temperature_policy', 'main') == 'main':
            main = next(
                (room for room in settings['rooms'] if room['id'] == zone.get('main_room_id') and room.get('heating_zone_id') == zone['id'] and (not room.get('is_garage'))),
                None
            )
            entity = main.get('temperature_entity') if main else None
        else:
            entity = registry.async_get_entity_id(
                'sensor',
                DOMAIN,
                f"{coordinator.entry.entry_id}_zone_{zone['id']}_current_temperature"
            )
        if entity:
            zones[zone['id']] = entity
    for fireplace in coordinator.settings.get('fireplaces', []):
        if entity := fireplace.get('surface_temperature_entity'):
            zones[fireplace['id']] = entity
    return {'rooms': rooms, 'zones': zones}


def retention_history_entities(hass, coordinator):
    """Resolve registered entity IDs so renamed sensors still open correctly."""
    registry = er.async_get(hass)
    return {room['id']:{metric:entity for metric in ('drop_6h','hours_per_degree')
                       if (entity:=registry.async_get_entity_id(
                           'sensor',
                           DOMAIN,
                           f'{coordinator.entry.entry_id}_{room["id"]}_retention_{metric}'
                       ))}
            for room in coordinator.settings['rooms']}


@websocket_api.websocket_command({vol.Required('type'):'thermal_pilot/get', vol.Required('entry_id'):str})
@websocket_api.require_admin
@callback
def ws_get(hass, connection, msg):
    if (c := get_coordinator(hass, connection, msg)) is not None:
        registry = er.async_get(hass)
        room_entities = {room['id']:{
            'suggested':registry.async_get_entity_id('binary_sensor',DOMAIN,f'{c.entry.entry_id}_{room["id"]}_heat'),
            'actual':room['activity_entity'] or registry.async_get_entity_id('binary_sensor',DOMAIN,f'{c.entry.entry_id}_{room["id"]}_activity'),
        } for room in c.settings['rooms']}
        connection.send_result(msg['id'], {'settings':c.settings, 'data':{
            **c.panel_data(),
            'chart_temperatures':c.chart_temperatures(),
            'temperature_history_entities':chart_history_entities(hass,c),
            'retention_history_entities':retention_history_entities(hass,c)
        }, 'manual_controls':c.manual_controls(), 'notification_targets':companion_notification_targets(hass),
            'room_entities':room_entities,
            'price_provider_options':price_provider_options(hass), 'source_fields':SOURCE_FIELDS, 'room_fields':ROOM_FIELDS, 'room_defaults':ROOM_DEFAULTS, 'zone_defaults':ZONE_DEFAULTS, 'zone_fields':ZONE_FIELDS, 'fireplace_defaults':FIREPLACE_DEFAULTS, 'fireplace_fields':FIREPLACE_FIELDS})


@websocket_api.websocket_command({
    vol.Required('type'): 'thermal_pilot/subscribe_notifications',
    vol.Required('entry_id'): str,
})
@websocket_api.require_admin
@callback
def ws_subscribe_notifications(hass, connection, msg):
    """Push active notices and the saved away toggle without reloading panel settings."""
    coordinator = get_coordinator(hass, connection, msg)
    if coordinator is None:
        return
    subscription_id = msg['id']
    previous = None

    @callback
    def send_notifications():
        nonlocal previous
        data = coordinator.data or {}
        outlook = data.get('price_outlook') or {}
        snapshot = {
            'away_automatic': coordinator.settings['away_automatic'],
            'warnings': list(data.get('warnings', [])),
            'price_outlook': {key: outlook[key] for key in ('enabled', 'available', 'reason') if key in outlook},
        }
        if snapshot != previous:
            previous = snapshot
            connection.send_event(subscription_id, snapshot)

    connection.subscriptions[subscription_id] = coordinator.async_add_listener(send_notifications)
    connection.send_result(subscription_id)
    send_notifications()


@websocket_api.websocket_command({vol.Required('type'):'thermal_pilot/retention', vol.Optional('entry_id'):str})
@callback
def ws_retention(hass, connection, msg):
    """Read-only dashboard data for authenticated users; no source/settings access."""
    coordinators = {
        key: value for key,
        value in hass.data.get(DOMAIN, {}).items() if isinstance(value, PilotCoordinator)
    }
    entries = [
        {'entry_id': key, 'title': getattr(value.entry, 'title', 'ThermalPilot')} for key,
        value in coordinators.items()
    ]
    entry_id = msg.get('entry_id')
    if not entry_id and len(entries) == 1:
        entry_id = entries[0]['entry_id']
    if not entry_id:
        connection.send_result(msg['id'],{'entries':entries,'rooms':[],'requires_selection':len(entries)>1})
        return
    coordinator = coordinators.get(entry_id)
    if coordinator is None:
        connection.send_error(msg['id'],'not_loaded','Integration is not loaded.')
        return
    settings = {room['id']: room for room in coordinator.settings['rooms']}
    history_entities = retention_history_entities(hass, coordinator)
    rooms=[{'id':room_id,'name':settings.get(room_id,{}).get('name',room.get('name','')),
            'is_garage':bool(settings.get(room_id,{}).get('is_garage',room.get('is_garage',False))),
            'heat_retention':room['heat_retention'],'history_entities':history_entities.get(room_id,{})}
           for room_id,room in (coordinator.data or {}).get('rooms',{}).items() if room.get('heat_retention')]
    connection.send_result(msg['id'],{'entry_id':entry_id,'entries':entries,'rooms':rooms,
                                    'language':coordinator.settings.get('language','en')})


@websocket_api.websocket_command({
    vol.Required('type'): 'thermal_pilot/plan_chart',
    vol.Optional('entry_id'): str,
    vol.Optional('metadata_only'): bool,
    vol.Optional('include_manual_controls'): bool,
    vol.Optional('history_hours'): vol.In((24, 48, 96, 144, 336, 720)),
})
@websocket_api.async_response
async def ws_plan_chart(hass, connection, msg):
    """Return dashboard chart data, or capabilities used by the card editors."""
    history_hours = msg.get('history_hours')
    if history_hours and not connection.user.is_admin:
        connection.send_error(msg['id'], 'unauthorized', 'Administrator access is required for history.')
        return
    coordinators = {
        key: value for key,
        value in hass.data.get(DOMAIN, {}).items() if isinstance(value, PilotCoordinator)
    }
    entries = [
        {
            'entry_id': key,
            'title': getattr(value.entry, 'title', 'ThermalPilot'),
            'language': value.settings.get('language', 'en'),
            'cop_available': value.settings.get('house_heat_source') == 'air_to_water'
                             and bool(value.settings.get('heat_pump_cop_entity')),
        }
        for key, value in coordinators.items()
    ]
    if msg.get('metadata_only'):
        connection.send_result(msg['id'], {'entries': entries})
        return
    entry_id = msg.get('entry_id') or (entries[0]['entry_id'] if len(entries) == 1 else None)
    if not entry_id:
        connection.send_result(msg['id'],{'entries':entries,'requires_selection':len(entries)>1})
        return
    coordinator = coordinators.get(entry_id)
    if coordinator is None:
        connection.send_error(msg['id'],'not_loaded','Integration is not loaded.')
        return
    selected_entry = next(entry for entry in entries if entry['entry_id'] == entry_id)
    include_manual_controls = not history_hours and msg.get('include_manual_controls', False) and connection.user.is_admin
    room_data_keys = ('air_control', 'is_garage')
    if include_manual_controls:
        room_data_keys += ('actual_activity',)
    now = dt_util.utcnow()
    hourly_history = None
    if not history_hours:
        rows = await coordinator.read_plan_history(48, now)
    else:
        cutoff = now.timestamp() - history_hours * 3600
        if history_hours >= 336:
            cutoff = cutoff // HISTORY_HOUR_SECONDS * HISTORY_HOUR_SECONDS
            summary = await hass.async_add_executor_job(
                coordinator.history_db.read_hourly_chart, cutoff, now.timestamp(), False,
            )
            hourly_history = {key: summary[key] for key in ('prices', 'outdoor')}
            rows = summary['rows']
        else:
            rows = await hass.async_add_executor_job(
                coordinator.history_db.read_chart, cutoff, None, True,
            )
    history_keys = ('room_id', 'time', 'activity', 'suggested_heat', 'pump_mode', 'pump_basis', 'pump_entity',
                    'zone_id', 'zone_mode', 'zone_basis', 'zone_entity')
    if history_hours:
        history_keys += ('outdoor', 'price', 'heat_seconds', 'cool_seconds', 'suggested_seconds')
    def subset(value,keys):return {key: value[key] for key in keys if key in value}
    settings = coordinator.settings
    data = coordinator.data or {}
    room_keys = ('id', 'name', 'is_garage', 'heat_control', 'garage_strategy', 'heating_zone_id', 'baseline')
    if include_manual_controls:
        room_keys += ('activity_entity',)
    zone_keys = ('id', 'name', 'source_type', 'heating_strategy', 'climate_mode', 'main_room_id')
    chart_rooms = {}
    for room_id,room in data.get('rooms',{}).items():
        chart_rooms[room_id] = subset(room, room_data_keys)
        if (assistance := room.get('heating_assistance')):
            chart_rooms[room_id]['heating_assistance'] = subset(assistance, ('floor_target',))
        if (plan := room.get('plan')):
            chart_rooms[room_id]['plan'] = {
                **subset(plan, ('mode', 'heat', 'setpoint')),
                'commands': [subset(command, ('time', 'action')) for command in plan.get('commands', [])],
                'slots': [{'end': plan['slots'][-1]['end']}] if plan.get('slots') else [],
            }
    chart_zones = {}
    for zone_id,zone in data.get('zones',{}).items():
        plan = zone.get('plan')
        chart_zones[zone_id]={'plan':{'commands':[subset(command,('time','action')) for command in plan.get('commands',[])],
            'slots':[{'end':plan['slots'][-1]['end']}] if plan.get('slots') else []} if plan else None}
    connection.send_result(msg['id'],{'entry_id':entry_id,'entries':entries,
        'cop_available': selected_entry['cop_available'] and not history_hours,
        **({'manual_controls': coordinator.manual_controls()} if include_manual_controls else {}),
        **({'hourly_history': hourly_history} if hourly_history is not None else {}),
        'settings':{'language':settings.get('language','en'),'house_heat_source':settings.get('house_heat_source'),
                    'rooms':[subset(room,room_keys) for room in settings.get('rooms',[])],
                    'heating_zones':[subset(zone,zone_keys) for zone in settings.get('heating_zones',[])],
                    'fireplaces':[subset(fireplace,('id', 'name')) for fireplace in settings.get('fireplaces',[])]},
        'data':{
            'rooms':chart_rooms,
            'zones':chart_zones,
            **({
                'heat_pump_cop': data.get('heat_pump_cop') if selected_entry['cop_available'] else None,
                'chart_temperatures': coordinator.chart_temperatures(),
                'temperature_history_entities': chart_history_entities(hass, coordinator),
            } if not history_hours else {}),
            'weather_forecast':[subset(row,('datetime','temperature','condition')) for row in data.get('weather_forecast',[])],
            **({'weather_forecast_history': [
                subset(row, ('datetime', 'temperature', 'condition', 'issued'))
                for row in data.get('weather_forecast_history', [])
            ]} if not history_hours else {}),
            'price_chart':[subset(slot,('start','end','price')) for slot in data.get('price_chart',[])]
        },
        'history': [subset(row, history_keys) for row in rows]})


@websocket_api.websocket_command({
    vol.Required('type'): 'thermal_pilot/test_sources',
    vol.Required('entry_id'): str,
    vol.Required('settings'): dict,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_test_sources(hass, connection, msg):
    if (c := get_coordinator(hass, connection, msg)) is None:
        return
    # Check only source/settings fields. An unfinished room draft must not stop
    # a read-only source check or accidentally become a saved configuration.
    fields = {field[0] for field in SOURCE_FIELDS}
    draft = {**c.settings, **{key: value for key, value in msg['settings'].items() if key in fields},
             'rooms': [], 'heating_zones': []}
    try:
        settings = validate(draft, require_outdoor=False)
        async with c.backup_lock:
            result = await check_sources(hass, c.price_reader, settings, dt_util.utcnow())
    except ValueError as error:
        connection.send_error(msg['id'], 'invalid_settings', str(error))
        return
    connection.send_result(msg['id'], result)


@websocket_api.websocket_command({
    vol.Required('type'):'thermal_pilot/save',
    vol.Required('entry_id'):str,
    vol.Required('settings'):dict,
    vol.Optional('enable_live_control',default=False):bool,
    vol.Optional('confirm_learning_reset',default=False):bool
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save(hass, connection, msg):
    if (c := get_coordinator(hass, connection, msg)) is None:
        return
    async with c.backup_lock:
        try:
            # A panel saving unrelated changes must preserve a newer automation toggle.
            saved_away = c.entry.options.get('away_automatic', c.settings['away_automatic'])
            draft = {'away_automatic': saved_away, **msg['settings']}
            settings = validate(draft, hass, previous_settings=c.settings)
            settings = confirm_control_settings(settings, c.settings, msg.get('enable_live_control', False))
        except ValueError as error:
            connection.send_error(msg['id'], 'invalid_settings', str(error))
            return
        hass.config_entries.async_update_entry(c.entry, options=settings)
        connection.send_result(msg['id'], {'saved': True, 'away_automatic': settings['away_automatic']})


@websocket_api.websocket_command({
    vol.Required('type'):'thermal_pilot/history',
    vol.Required('entry_id'):str,
    vol.Optional('hours',default=48):vol.All(vol.Coerce(int),vol.Range(min=1,max=2160)),
    vol.Optional('chart'):vol.In(('plan', 'history')),
    vol.Optional('resolution'):vol.In(('hourly',)),
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_history(hass, connection, msg):
    if (c := get_coordinator(hass, connection, msg)) is not None:
        now = dt_util.utcnow()
        cutoff = now.timestamp() - msg['hours'] * 3600
        if msg.get('chart') == 'plan':
            rows = await c.read_plan_history(msg['hours'], now)
        elif msg.get('chart') == 'history' and msg.get('resolution') == 'hourly':
            cutoff = cutoff // HISTORY_HOUR_SECONDS * HISTORY_HOUR_SECONDS
            rows = await hass.async_add_executor_job(
                c.history_db.read_hourly_chart, cutoff, now.timestamp(),
            )
        elif msg.get('chart') == 'history':
            rows = await hass.async_add_executor_job(c.history_db.read_chart, cutoff, now.timestamp() - 24 * 3600)
        else:
            rows = await hass.async_add_executor_job(c.history_db.read, cutoff)
        connection.send_result(msg['id'], rows)


@websocket_api.websocket_command({
    vol.Required('type'):'thermal_pilot/reset',
    vol.Required('entry_id'):str,
    vol.Required('room_id'):str
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_reset(hass, connection, msg):
    if (c := get_coordinator(hass, connection, msg)) is not None:
        async with c.backup_lock:
            c.reset_learning(msg['room_id'])
        await c.async_request_refresh()
        connection.send_result(msg['id'], {'reset':True})


@websocket_api.websocket_command({
    vol.Required('type'): 'thermal_pilot/manual_heating_card',
    vol.Optional('rooms'): [str],
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_manual_heating_card(hass, connection, msg):
    """Read room choices or the selected rooms' live manual control state."""
    selected = set(msg['rooms']) if 'rooms' in msg else None
    entries = []
    for entry_id, coordinator in hass.data.get(DOMAIN, {}).items():
        if not isinstance(coordinator, PilotCoordinator):
            continue
        settings = coordinator.settings
        rooms = settings.get('rooms', [])
        if selected is not None:
            rooms = [room for room in rooms if f"{entry_id}/{room['id']}" in selected]
            if not rooms:
                continue
        controls = coordinator.manual_controls()
        entry = {
            'entry_id': entry_id,
            'title': coordinator.entry.title,
            'language': settings.get('language', 'en'),
        }
        if selected is None:
            entry['rooms'] = [
                {'id': room['id'], 'name': room['name']}
                for room in rooms if 'heat' in controls.get(room['id'], {}).get('modes', [])
            ]
        else:
            room_keys = ('id', 'name', 'activity_entity', 'is_garage', 'heat_control', 'thermostat', 'garage_heat_source')
            room_data = (coordinator.data or {}).get('rooms', {})
            entry['settings'] = {
                'language': entry['language'],
                'heating_enabled': settings.get('heating_enabled'),
                'house_heat_source': settings.get('house_heat_source'),
                'minimum_run_minutes': settings.get('minimum_run_minutes'),
                'rooms': [{key: room[key] for key in room_keys if key in room} for room in rooms],
            }
            entry['manual_controls'] = {
                room['id']: controls[room['id']] for room in rooms if room['id'] in controls
            }
            entry['data'] = {'rooms': {}}
            for room in rooms:
                room_id = room['id']
                data = room_data.get(room_id, {})
                entry['data']['rooms'][room_id] = {
                    'air_control': data.get('air_control'),
                    'actual_activity': data.get('actual_activity'),
                    'pump_suggestion': {'reason': (data.get('pump_suggestion') or {}).get('reason')},
                }
        entries.append(entry)
    connection.send_result(msg['id'], {'entries': entries})


@websocket_api.websocket_command({
    vol.Required('type'): 'thermal_pilot/manual',
    vol.Required('entry_id'): str,
    vol.Required('room_id'): str,
    vol.Required('mode'): vol.In(('heat', 'cool', 'stop', 'schedule_heat', 'cancel_schedule')),
    vol.Optional('minutes', default=120): vol.Coerce(float),
    vol.Optional('target'): vol.Coerce(float),
    vol.Optional('deadline'): str,
    vol.Optional('optimize', default=False): bool,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_manual(hass, connection, msg):
    """Only administrators may request physical timed heating/cooling."""
    if (coordinator := get_coordinator(hass, connection, msg)) is None:
        return
    try:
        async with coordinator.backup_lock:
            controls = await coordinator.set_manual_session(
                msg['room_id'], msg['mode'], msg['minutes'], msg.get('target'), dt_util.utcnow(),
                deadline=msg.get('deadline'), optimize=msg['optimize'],
            )
    except ValueError as error:
        connection.send_error(msg['id'], 'invalid_manual_session', str(error))
        return
    connection.send_result(msg['id'], {'manual_controls': controls})


@websocket_api.websocket_command({vol.Required('type'): 'thermal_pilot/status_card'})
@websocket_api.require_admin
@callback
def ws_status_card(hass, connection, msg):
    """Read current status, including private presence and room details."""
    coordinator = next((entry for entry in hass.data.get(DOMAIN, {}).values()
                        if isinstance(entry, PilotCoordinator)), None)
    status = coordinator.status_card_data(dt_util.utcnow()) if coordinator else None
    connection.send_result(msg['id'], {'status': status})


def away_card_data(away):
    """Return the published calendar fields used by the card and its dialog."""
    keys = ('active', 'source', 'schedule', 'schedules', 'occurrences', 'occurrence_count',
            'has_ongoing_series', 'time_zone', 'temperature', 'cooling_temperature')
    return {'away': {key: away[key] for key in keys if key in away}}


@websocket_api.websocket_command({
    vol.Required('type'): 'thermal_pilot/away_calendar_card',
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_away_calendar_card(hass, connection, msg):
    """Read the single ThermalPilot calendar without loading chart history."""
    coordinator = next((candidate for candidate in hass.data.get(DOMAIN, {}).values()
                        if isinstance(candidate, PilotCoordinator)), None)
    if coordinator is None:
        connection.send_result(msg['id'], {})
        return
    settings = coordinator.settings
    connection.send_result(msg['id'], {
        'entry_id': coordinator.entry.entry_id,
        'settings': {key: settings[key] for key in ('language', 'away_temperature', 'away_cooling_temperature')},
        'data': away_card_data(coordinator.away_status),
    })


@websocket_api.websocket_command({
    vol.Required('type'): 'thermal_pilot/away',
    vol.Required('entry_id'): str,
    vol.Required('action'): vol.In(('set', 'cancel', 'skip')),
    vol.Optional('start'): str,
    vol.Optional('end'): str,
    vol.Optional('booking_id'): str,
    vol.Optional('repeat', default='once'): vol.In(('once', 'daily', 'weekly')),
    vol.Optional('occurrence'): vol.Coerce(float),
    vol.Optional('reminder_hours', default=0): int,
    vol.Optional('repeat_count', default=0): int,
    vol.Optional('summary_only', default=False): bool,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_away(hass, connection, msg):
    """Administrators can book/cancel an absence in HA's local time zone."""
    if (coordinator := get_coordinator(hass, connection, msg)) is None:
        return
    try:
        async with coordinator.backup_lock:
            result = await coordinator.set_away_schedule(
                msg['action'], msg.get('start'), msg.get('end'), dt_util.utcnow(),
                msg.get('booking_id'), msg.get('repeat', 'once'), msg.get('occurrence'),
                msg.get('reminder_hours', 0), msg.get('repeat_count', 0))
    except ValueError as error:
        connection.send_error(msg['id'], 'invalid_away_schedule', str(error))
        return
    if msg['summary_only']:
        result = {'data': away_card_data(result['away'])}
    connection.send_result(msg['id'], result)
