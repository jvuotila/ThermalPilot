"""HA adapter tests using minimal doubles, not a real Home Assistant runtime."""
import sys,types,tempfile,unittest
import asyncio
from pathlib import Path
from datetime import datetime,timedelta,timezone
from copy import deepcopy
from unittest.mock import AsyncMock, patch

ROOT=Path(__file__).resolve().parents[1]/'custom_components/thermal_pilot'
pkg=types.ModuleType('thermal_pilot');pkg.__path__=[str(ROOT)];sys.modules.setdefault('thermal_pilot',pkg)
for name in ['homeassistant','homeassistant.helpers','homeassistant.util']:
    sys.modules.setdefault(name,types.ModuleType(name))
coord=types.ModuleType('homeassistant.helpers.update_coordinator')
class DataUpdateCoordinator:
    def __init__(self,hass,*args,**kwargs):self.hass=hass
    def async_set_updated_data(self,data):self.data=data
coord.DataUpdateCoordinator=DataUpdateCoordinator;sys.modules[coord.__name__]=coord
core=types.ModuleType('homeassistant.core');core.callback=lambda fn:fn
sys.modules[core.__name__]=core
storage=types.ModuleType('homeassistant.helpers.storage')
class Store:
    def __init__(self,*args):self.saved={}
    async def async_load(self):return self.saved
    async def async_save(self,data):self.saved=deepcopy(data)
    def async_delay_save(self,callback,delay):self.saved=deepcopy(callback())
storage.Store=Store;sys.modules[storage.__name__]=storage
registry=types.ModuleType('homeassistant.helpers.entity_registry')
registry.async_get=lambda hass: types.SimpleNamespace(async_get=hass.registered_entities.get)
sys.modules[registry.__name__]=registry
event=types.ModuleType('homeassistant.helpers.event')
event.async_track_point_in_utc_time=lambda hass,action,point:lambda:None
event.async_track_state_change_event=lambda hass,entities,action:lambda:None
sys.modules[event.__name__]=event
now=datetime(2026,1,2,0,tzinfo=timezone.utc)
dt=types.ModuleType('homeassistant.util.dt');dt.utcnow=lambda:now
sys.modules[dt.__name__]=dt;sys.modules['homeassistant.util'].dt=dt
from thermal_pilot.coordinator import HEAT_DISTRIBUTION_NOTICE, PilotCoordinator
from thermal_pilot.const import DEFAULTS,ROOM_DEFAULTS

class State:
    def __init__(self,state='20',attributes=None):self.state=state;self.attributes=attributes or {}
class Hass:
    def __init__(self,path):
        self.is_running = True
        self.registered_entities = {}
        self.states={'sensor.out':State('-10'),'sensor.price':State('10',{'today':[10]*96}),
            'sensor.water':State('32'),'sensor.room':State('20'),'climate.room':State('heat',{'temperature':20,'hvac_action':'idle','min_temp':5,'max_temp':35}),
            'input_boolean.heating':State('on')}
        self.config=types.SimpleNamespace(time_zone='UTC',path=lambda *args:str(Path(path).joinpath(*args)))
        self.services=types.SimpleNamespace(async_call=AsyncMock())
    async def async_add_executor_job(self,fn,*args):return fn(*args)

class CoordinatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_retired_thermostats_do_not_report_the_current_room_unavailable(self):
        self.c.settings.update(simulation_enabled=False, live_control_confirmed=True)
        room = self.c.settings['rooms'][0]
        retired = ('climate.legacy', 'climate.older_legacy')
        self.c.managed_rooms.update({entity: {**room, 'thermostat': entity} for entity in retired})

        data = await self.c._async_update_data()
        self.assertFalse(any('thermostat unavailable' in warning for warning in data['warnings']))
        self.assertIn(room['id'], data['control']['targets'])
        self.assertEqual(set(self.c.store.saved['managed_rooms']), {room['thermostat']})
        commanded = {call.args[2]['entity_id'] for call in self.hass.services.async_call.await_args_list}
        self.assertEqual(commanded, {room['thermostat']})

        self.hass.states[room['thermostat']].state = 'unavailable'
        data = await self.c._async_update_data()
        self.assertIn(f"Thermostat control: {room['name']}: thermostat unavailable; target will be retried.",
                      data['warnings'])

    async def test_registered_retired_thermostat_is_released_when_it_returns(self):
        room = self.c.settings['rooms'][0]
        retired = 'climate.retired'
        self.c.managed_rooms[retired] = {**room, 'thermostat': retired}
        self.hass.registered_entities[retired] = object()

        self.assertEqual(await self.c.release_managed_rooms(now), [])
        self.hass.states[retired] = State('unavailable')
        self.assertEqual(await self.c.release_managed_rooms(now), [])
        self.assertIn(retired, self.c.managed_rooms)
        self.hass.services.async_call.assert_not_awaited()

        self.hass.states[retired] = State('heat', {'temperature': room['baseline'] + 1})
        self.assertEqual(await self.c.release_managed_rooms(now), [])
        self.hass.services.async_call.assert_awaited_once_with(
            'climate', 'set_temperature', {'entity_id': retired, 'temperature': room['baseline']}, blocking=True,
        )
        self.assertNotIn(retired, self.c.store.saved['managed_rooms'])

    async def test_unregistered_retired_thermostat_is_kept_during_startup(self):
        room = self.c.settings['rooms'][0]
        retired = 'climate.retired_template'
        self.c.managed_rooms[retired] = {**room, 'thermostat': retired}
        self.hass.is_running = False
        self.assertEqual(await self.c.release_managed_rooms(now), [])
        self.assertIn(retired, self.c.managed_rooms)

        self.hass.is_running = True
        self.assertEqual(await self.c.release_managed_rooms(now), [])
        self.assertNotIn(retired, self.c.store.saved['managed_rooms'])

    async def test_concurrent_plan_reads_keep_exact_cutoffs_and_survive_client_cancellation(self):
        started, release = asyncio.Event(), asyncio.Event()
        cutoff = now - timedelta(hours=48)
        rows = [{'room_id': 'room', 'time': cutoff.timestamp() + seconds, 'activity': 0}
                for seconds in (10, 299.5, 301)]

        async def executor(fn, read_from):
            started.set()
            self.assertEqual(read_from, cutoff.timestamp())
            await release.wait()
            return rows

        with patch.object(self.hass, 'async_add_executor_job', side_effect=executor) as read:
            first = asyncio.create_task(self.c.read_plan_history(48, now + timedelta(seconds=299)))
            await asyncio.wait_for(started.wait(), 5)
            later = asyncio.create_task(self.c.read_plan_history(48, now + timedelta(seconds=300)))
            closing_client = asyncio.create_task(self.c.read_plan_history(48, now + timedelta(seconds=300)))
            await asyncio.sleep(0)
            closing_client.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await closing_client
            self.assertFalse(first.done())
            self.assertFalse(later.done())
            release.set()
            self.assertEqual(await first, rows[1:])
            self.assertEqual(await later, rows[2:])
            self.assertEqual(read.await_count, 1)

    async def test_plan_read_after_same_bucket_write_uses_new_revision(self):
        started, release = asyncio.Event(), asyncio.Event()
        row = {'room_id': 'room', 'time': now.timestamp() - 50, 'temperature': 20, 'outdoor': -5, 'activity': 0}
        database = self.c.history_db
        database.append([row], 0)
        old_revision = database.chart_revision
        calls = []

        async def executor(fn, *args):
            calls.append(args)
            result = fn(*args)
            if len(calls) == 1:
                started.set()
                await release.wait()
            return result

        with patch.object(self.hass, 'async_add_executor_job', side_effect=executor):
            old = asyncio.create_task(self.c.read_plan_history(48, now))
            await asyncio.wait_for(started.wait(), 5)
            database.append([{**row, 'activity': 1}], 0)
            self.assertIsNot(old_revision, database.chart_revision)
            updated = asyncio.create_task(self.c.read_plan_history(48, now))
            await asyncio.sleep(0)
            self.assertEqual(len(calls), 1)
            release.set()
            self.assertEqual((await old)[0]['activity'], 0)
            self.assertEqual((await updated)[0]['activity'], 1)
            self.assertEqual(len(calls), 2)

    async def test_plan_read_errors_reach_shared_callers_but_not_other_periods(self):
        started, release = asyncio.Event(), asyncio.Event()
        database = self.c.history_db
        calls = []

        async def executor(fn, *args):
            calls.append(args)
            if len(calls) == 1:
                started.set()
                await release.wait()
                raise OSError('history unavailable')
            return fn(*args)

        with patch.object(self.hass, 'async_add_executor_job', side_effect=executor):
            first = asyncio.create_task(self.c.read_plan_history(48, now))
            await asyncio.wait_for(started.wait(), 5)
            shared = asyncio.create_task(self.c.read_plan_history(48, now + timedelta(seconds=1)))
            other = asyncio.create_task(self.c.read_plan_history(24, now))
            await asyncio.sleep(0)
            release.set()
            for request in (first, shared):
                with self.assertRaisesRegex(OSError, 'history unavailable'):
                    await request
            self.assertEqual(await other, [])
            self.assertEqual(len(calls), 2)
            database.append([{'room_id': 'room', 'time': now.timestamp(),
                              'temperature': 20, 'outdoor': -5, 'activity': 1}], 0)
            self.assertEqual(len(await self.c.read_plan_history(48, now)), 1)
            self.assertEqual(len(calls), 3)

    async def test_forecast_accuracy_does_not_hold_up_control_or_its_timer(self):
        self.c.settings.update(simulation_enabled=False, live_control_confirmed=True)
        room = self.c.settings['rooms'][0]
        self.hass.states['climate.room'].attributes['temperature'] = 18
        started, release = asyncio.Event(), asyncio.Event()
        expected = {room['id']: {'3': {'count': 20, 'mae': 0.2}}}

        async def executor(fn, *args):
            if fn == self.c.history_db.forecast_accuracy:
                started.set()
                await release.wait()
                return expected
            return fn(*args)

        with patch.object(self.hass, 'async_add_executor_job', side_effect=executor):
            try:
                self.c.data = await asyncio.wait_for(self.c._async_update_data(), 5)
                await asyncio.wait_for(started.wait(), 5)
                running = self.c._forecast_accuracy_task
                self.assertFalse(running.done())
                self.assertFalse(self.c.backup_lock.locked())
                self.assertIsNotNone(self.c._command_timer)
                self.hass.services.async_call.assert_awaited()
                self.assertEqual(self.c.panel_data()['rooms'][room['id']]['forecast_accuracy'], {})
                await asyncio.wait_for(self.c.update_command_state(now + timedelta(minutes=1)), 5)
                self.c._schedule_forecast_accuracy(now + timedelta(minutes=15))
                self.assertIs(self.c._forecast_accuracy_task, running)
            finally:
                release.set()
                if self.c._forecast_accuracy_task:
                    await self.c._forecast_accuracy_task
        self.assertEqual(self.c.panel_data()['rooms'][room['id']]['forecast_accuracy'], expected[room['id']])
        self.assertNotIn('forecast_accuracy', self.c.data['rooms'][room['id']])
        self.assertEqual(self.c.panel_data()['forecast_accuracy_sampled_at'], now.isoformat())

    async def test_forecast_accuracy_throttles_calculation_and_retains_last_good_result(self):
        room_id = self.c.settings['rooms'][0]['id']
        self.c.data = {'rooms': {room_id: {}}}
        expected = {room_id: {'3': {'count': 5, 'mae': 0.3}}}
        with patch.object(self.c.history_db, 'forecast_accuracy',
                          side_effect=[expected, OSError('history unavailable')]) as compute:
            self.c._schedule_forecast_accuracy(now)
            await self.c._forecast_accuracy_task
            self.c._schedule_forecast_accuracy(now + timedelta(minutes=14))
            self.assertIsNone(self.c._forecast_accuracy_task)
            self.c._schedule_forecast_accuracy(now + timedelta(minutes=15))
            with self.assertLogs('thermal_pilot.coordinator', level='WARNING'):
                await self.c._forecast_accuracy_task
            self.assertEqual(compute.call_count, 2)
            self.assertEqual(compute.call_args.args, ((now + timedelta(minutes=15) - timedelta(days=7)).timestamp(),))
        self.assertEqual(self.c.panel_data()['rooms'][room_id]['forecast_accuracy'], expected[room_id])
        self.assertEqual(self.c.panel_data()['forecast_accuracy_sampled_at'], now.isoformat())

    async def test_forecast_accuracy_discards_results_after_invalidation(self):
        room_id = self.c.settings['rooms'][0]['id']
        self.c.data = {'rooms': {room_id: {}}}
        actions = (
            lambda: self.c.update_settings({**self.c.settings, 'language': 'fi'}),
            lambda: self.c.reset_learning(room_id),
            self.c.stop,
        )
        for invalidate in actions:
            with self.subTest(invalidate=invalidate):
                started, release = asyncio.Event(), asyncio.Event()

                async def executor(fn, *args):
                    started.set()
                    await release.wait()
                    return {room_id: {'3': {'count': 20}}}

                with patch.object(self.hass, 'async_add_executor_job', side_effect=executor):
                    self.c._schedule_forecast_accuracy(now)
                    running = self.c._forecast_accuracy_task
                    try:
                        await asyncio.wait_for(started.wait(), 5)
                        invalidate()
                        self.assertIs(self.c._forecast_accuracy_task, running)
                    finally:
                        release.set()
                        await running
                self.assertEqual(self.c.panel_data()['rooms'][room_id]['forecast_accuracy'], {})
                self.assertIsNone(self.c.panel_data()['forecast_accuracy_sampled_at'])

    async def test_saved_heat_distribution_mismatch_is_reported_until_corrected(self):
        entry = self.c.entry
        entry.options = {'house_heat_source': 'air_to_water', 'house_distribution': 'electric_floor'}
        restarted = PilotCoordinator(self.hass, entry)
        await restarted.load()

        data = await restarted._async_update_data()
        self.assertEqual(restarted.settings['house_distribution'], 'electric_floor')
        self.assertEqual(data['warnings'].count(HEAT_DISTRIBUTION_NOTICE), 1)

        restarted.settings['heating_enabled'] = False
        data = await restarted._async_update_data()
        self.assertEqual(data['warnings'].count(HEAT_DISTRIBUTION_NOTICE), 1)

        restarted.settings['house_distribution'] = 'water_floor'
        data = await restarted._async_update_data()
        self.assertNotIn(HEAT_DISTRIBUTION_NOTICE, data['warnings'])

    async def test_transfer_prices_are_used_for_charts_history_and_schedule_checkpoints(self):
        self.c.settings.update(price_entity='static',static_price=8,transfer_tariff='day_night',
                               transfer_day_price=7.45,transfer_night_price=5.68)
        data=await self.c._async_update_data()
        self.assertAlmostEqual(data['price_chart'][0]['price'],13.68)
        daytime=next(row for row in data['price_chart'] if row['start'].startswith('2026-01-02T07:00'))
        self.assertAlmostEqual(daytime['price'],15.45)
        history=self.c.history_db.read(0)
        self.assertTrue(history)
        self.assertAlmostEqual(history[0]['price'],13.68)
        room=self.c.settings['rooms'][0]
        before=self.c.session_fingerprint(room)
        self.c.settings['transfer_day_start']='08:00'
        self.assertNotEqual(before,self.c.session_fingerprint(room))

    async def test_unconfigured_price_keeps_observation_but_has_no_tariff_plan(self):
        self.c.settings['price_entity']=''
        data=await self.c._async_update_data()
        room_id=self.c.settings['rooms'][0]['id']
        self.assertFalse(data['rooms'][room_id]['plan'])
        self.assertFalse(data['price_chart'])
        self.assertIn('Choose a price sensor or Static price to enable heating plans.',data['warnings'])
        self.assertNotIn('Price sensor is missing or unavailable.',data['warnings'])
        self.assertNotIn('No continuous prices from now: no heating plan is available.',data['warnings'])
        with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=now+timedelta(minutes=5)):
            await self.c._async_update_data()
        self.assertGreater(self.c.models[room_id]['samples'],0)
        self.c.settings.update(simulation_enabled=False,live_control_confirmed=True)
        data=await self.c._async_update_data()
        self.assertIn('Study',data['control']['fallback_rooms'])
        self.assertFalse(data['rooms'][room_id]['plan'])
        # Choosing a real tariff later enables planning without recreating rooms.
        self.c.settings.update(price_entity='static',static_price=10)
        data=await self.c._async_update_data()
        self.assertTrue(data['rooms'][room_id]['plan'])
        self.assertNotIn('Study',data['control']['fallback_rooms'])

    async def test_out_of_range_price_feed_warns_and_uses_comfort_fallback_until_recovery(self):
        self.c.settings.update(simulation_enabled=False, live_control_confirmed=True)
        room = self.c.settings['rooms'][0]
        sensor = self.hass.states['sensor.price']
        data = await self.c._async_update_data()
        self.assertTrue(data['rooms'][room['id']]['plan'])

        far_future = now + timedelta(days=14)
        sensor.attributes['raw_tomorrow'] = [
            {'start': far_future.isoformat(), 'end': (far_future + timedelta(minutes=15)).isoformat(), 'value': 40}
        ]
        self.hass.states['climate.room'].attributes['temperature'] = room['baseline'] + 1.5
        self.hass.services.async_call.reset_mock()
        data = await self.c._async_update_data()
        warning = 'Electricity prices extend more than 72 hours from local midnight.'
        self.assertIn(warning, data['warnings'])
        self.assertEqual(await self.c.price_reader.check(self.c.settings, now), {'ok': False, 'error': warning})
        self.assertEqual(data['price_chart'], [])
        self.assertIsNone(data['rooms'][room['id']]['plan'])
        self.assertEqual(data['control']['fallback_rooms'], [room['name']])
        self.hass.services.async_call.assert_any_await(
            'climate', 'set_temperature', {'entity_id': 'climate.room', 'temperature': room['baseline']}, blocking=True,
        )

        del sensor.attributes['raw_tomorrow']
        data = await self.c._async_update_data()
        self.assertNotIn(warning, data['warnings'])
        self.assertTrue(data['rooms'][room['id']]['plan'])

    async def test_wood_heating_has_no_price_setup_warning(self):
        self.c.settings.update(house_heat_source='wood_boiler',price_entity='')
        data=await self.c._async_update_data()
        self.assertFalse(any('price sensor' in warning.lower() for warning in data['warnings']))
        self.assertFalse(data['rooms'][self.c.settings['rooms'][0]['id']]['plan'])

    async def test_static_price_plans_and_records_without_price_sensor(self):
        self.c.settings.update(price_entity='static',static_price=8.75,price_forecast_entity='sensor.absent')
        del self.hass.states['sensor.price']
        data=await self.c._async_update_data()
        self.assertTrue(data['price_chart'])
        self.assertEqual({slot['price'] for slot in data['price_chart']},{8.75})
        self.assertFalse(data['price_outlook']['enabled'])
        self.assertTrue(data['rooms'][self.c.settings['rooms'][0]['id']]['plan'])
        self.assertFalse(any('Price sensor is missing' in w or 'No continuous prices' in w for w in data['warnings']))
        room=self.c.settings['rooms'][0]
        old=self.c.session_fingerprint(room)
        self.c.settings['static_price']=9
        self.assertNotEqual(old,self.c.session_fingerprint(room))

    async def test_static_price_live_control_still_checks_other_essential_inputs(self):
        self.c.settings.update(price_entity='static',static_price=11,simulation_enabled=False,live_control_confirmed=True)
        del self.hass.states['sensor.price']
        self.hass.states['sensor.room'].state='18'
        data=await self.c._async_update_data()
        self.assertNotIn('Study',data['control']['fallback_rooms'])
        self.hass.states['sensor.out'].state='unavailable'
        data=await self.c._async_update_data()
        self.assertIn('Study',data['control']['fallback_rooms'])

    async def test_hourly_weather_display_filters_normalizes_and_orders_real_rows(self):
        self.c.settings['weather_entity']='weather.home'
        self.hass.states['weather.home']=State('cloudy',{'temperature_unit':'°F'})
        self.c.forecast_type='hourly'
        later=now+timedelta(hours=1)
        self.c.forecast=[{'datetime':later.isoformat(),'temperature':68,'condition':'<unsafe>'},
                         {'datetime':now.isoformat(),'temperature':50,'condition':'cloudy'},
                         {'datetime':now.isoformat(),'temperature':51.8,'condition':'rainy'},
                         {'datetime':(now-timedelta(hours=2)).isoformat(),'temperature':50},
                         {'datetime':(now+timedelta(days=8)).isoformat(),'temperature':50},
                         {'datetime':'invalid','temperature':50},
                         {'datetime':later.isoformat(),'temperature':'nan'}]
        rows=self.c.weather_chart_forecast(now)
        self.assertEqual(rows,[{'datetime':now.isoformat(),'temperature':11,'condition':'rainy'},
                               {'datetime':later.isoformat(),'temperature':20,'condition':''}])
        self.c.forecast_type='daily';self.assertEqual(self.c.weather_chart_forecast(now),[])
        self.c.forecast_type='twice_daily';self.assertEqual(self.c.weather_chart_forecast(now),[])
        self.c.forecast_type='hourly';self.hass.states['weather.home'].attributes['temperature_unit']='unsupported'
        self.assertEqual(self.c.weather_chart_forecast(now),[])

    async def test_weather_display_is_in_active_and_passive_snapshots_without_extra_requests(self):
        self.c.settings['weather_entity']='weather.home'
        self.hass.states['weather.home']=State('cloudy',{'temperature_unit':'°C'})
        self.c.forecast_type='hourly';self.c.forecast_entity='weather.home';self.c.forecast_updated=now
        self.c.forecast=[{'datetime':now.isoformat(),'temperature':12.1,'condition':'cloudy'}]
        for active in [True,False]:
            self.c.settings['heating_enabled']=active
            data=await self.c._async_update_data()
            self.assertEqual(data['weather_forecast'],self.c.forecast)
        self.assertFalse(any(call.args[:2]==('weather','get_forecasts') for call in self.hass.services.async_call.await_args_list))

    async def test_weather_history_is_saved_once_and_exposed_after_target_hour(self):
        self.c.settings['weather_entity'] = 'weather.home'
        self.hass.states['weather.home'] = State('cloudy', {'temperature_unit': '°C'})
        self.c.forecast_type = 'hourly'
        self.c.forecast_entity = 'weather.home'
        self.c.forecast_updated = now
        self.c.forecast = [{'datetime': (now + timedelta(hours=1)).isoformat(),
                            'temperature': -3, 'condition': 'snowy'}]
        data = await self.c._async_update_data()
        self.assertEqual(data['weather_forecast_history'], [])
        later = now + timedelta(hours=1, minutes=5)
        with patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=later):
            data = await self.c._async_update_data()
        self.assertEqual(len(data['weather_forecast_history']), 1)
        self.assertEqual(data['weather_forecast_history'][0]['temperature'], -3)
        self.assertEqual(data['weather_forecast_history'][0]['condition'], 'snowy')

    async def test_optional_sources_left_unset_do_not_create_notifications(self):
        self.c.settings.update(weather_entity='', wind_entity='', water_entity='',
                               price_forecast_entity='', solar_power_entity='')
        data = await self.c._async_update_data()
        self.assertEqual(data['warnings'], [])
        self.assertTrue(data['collection']['collecting'])
        self.assertTrue(data['rooms'][self.c.settings['rooms'][0]['id']]['plan'])

        self.c.settings['weather_entity'] = 'weather.missing'
        data = await self.c._async_update_data()
        self.assertTrue(any(warning.startswith('No weather forecast:') for warning in data['warnings']))

    async def test_unavailable_solar_sensor_reports_only_when_solar_heating_can_run(self):
        self.c.settings['solar_power_entity'] = 'sensor.missing_solar_power'
        solar_warning = 'Solar production sensor is unavailable, stale or has an unsupported unit; solar heating is paused.'
        data = await self.c._async_update_data()
        self.assertIn(solar_warning, data['warnings'])

        self.c.settings['heating_enabled'] = False
        data = await self.c._async_update_data()
        self.assertNotIn(solar_warning, data['warnings'])

    async def test_non_electric_sources_observe_without_prices_plans_or_control(self):
        self.c.settings.update(price_entity='',price_forecast_entity='',simulation_enabled=False,live_control_confirmed=True,apply_season_setpoints=True)
        self.hass.states.pop('sensor.price')
        for source in ['gas_boiler','oil_boiler','wood_boiler','pellet_boiler','district_heating','other']:
            self.c.settings['house_heat_source']=source
            data=await self.c._async_update_data()
            self.assertTrue(data['collection']['collecting'])
            self.assertTrue(all(room['plan'] is None for room in data['rooms'].values()))
            self.assertFalse(data['source_status']['prices_required'])
            self.assertEqual(data['control']['mode'],'observation')
            self.assertFalse(any('Price sensor' in w or 'No continuous prices' in w for w in data['warnings']))
            self.hass.services.async_call.assert_not_awaited()

    async def test_nonwater_distributions_plan_learn_and_control_without_water(self):
        rid=self.c.settings['rooms'][0]['id']
        self.hass.states.pop('sensor.water')
        self.c.settings.update(water_entity='sensor.water', start_offset_minutes=5, stop_offset_minutes=10,
                               simulation_enabled=False, live_control_confirmed=True)
        for distribution in ['electric_floor','electric_ceiling','electric_panels','warm_air','mixed_dry']:
            self.c.settings['house_distribution']=distribution
            data=await self.c._async_update_data()
            self.assertFalse(data['source_status']['water_required'])
            self.assertFalse(any(warning.startswith('Heating water temperature is not available')
                                 for warning in data['warnings']))
            self.assertTrue(data['rooms'][rid]['plan'])
            self.assertEqual(data['control']['fallback_rooms'],[])
            self.assertEqual(self.c.previous[rid]['water_factor'],1)
            for session,window in zip(data['rooms'][rid]['plan']['sessions'],data['rooms'][rid]['plan']['thermostat_windows']):
                self.assertEqual(session,window)
        self.c.settings['house_distribution']='water_floor'
        data=await self.c._async_update_data()
        self.assertTrue(data['rooms'][rid]['plan'])
        self.assertEqual(data['control']['fallback_rooms'],[])
        self.assertTrue(any(warning.startswith('Heating water temperature is not available')
                            for warning in data['warnings']))

    async def test_optional_water_sensor_can_be_left_unset_on_hydronic_systems(self):
        self.c.settings.update(water_entity='', simulation_enabled=False, live_control_confirmed=True)
        room_id = self.c.settings['rooms'][0]['id']
        for distribution in ('water_floor', 'mixed'):
            with self.subTest(distribution=distribution):
                self.c.settings['house_distribution'] = distribution
                data = await self.c._async_update_data()
                self.assertFalse(data['source_status']['water_required'])
                self.assertTrue(data['source_status']['water'])
                self.assertFalse(any(warning.startswith('Heating water temperature is not available')
                                     for warning in data['warnings']))
                self.assertTrue(data['rooms'][room_id]['plan'])
                self.assertEqual(data['control']['fallback_rooms'], [])
                self.assertTrue(data['collection']['collecting'])
                self.assertEqual(self.c.previous[room_id]['water_factor'], 1)

    async def test_mixed_dry_home_keeps_quarter_hour_commands_when_a_thermostat_disconnects(self):
        # The second home used direct electric heating and still had legacy
        # 5/10-minute valve offsets saved. Only the disconnected room should fail.
        self.c.settings.update(
            house_heat_source='electric_resistance', house_distribution='mixed_dry',
            water_entity='', start_offset_minutes=5, stop_offset_minutes=10,
            pricing_mode='quarterly', minimum_run_minutes=15,
            minimum=5, maximum=23, boost=3,
            simulation_enabled=False, live_control_confirmed=True,
        )
        room = self.c.settings['rooms'][0]
        offline_room = {
            **room, 'id': '22222222-2222-4222-8222-222222222222',
            'name': 'Bedroom', 'thermostat': 'climate.bedroom',
            'temperature_entity': 'sensor.bedroom',
        }
        self.c.settings['rooms'].append(offline_room)
        available_thermostat = self.hass.states['climate.room']
        available_thermostat.attributes['temperature'] = 17
        self.hass.states['climate.bedroom'] = State('unavailable')
        self.hass.states['sensor.bedroom'] = State('17.2')
        self.hass.states['sensor.room'].state = '19'
        self.hass.states['sensor.out'].state = '-6'
        self.hass.states['sensor.price'].attributes['today'] = [20] * 24 + [42] * 52 + [30] * 20

        data = await self.c._async_update_data()
        room_plan = data['rooms'][room['id']]['plan']
        self.assertTrue(room_plan['sessions'])
        self.assertEqual(room_plan['thermostat_windows'], room_plan['sessions'])
        self.assertTrue(room_plan['commands'])
        for command in room_plan['commands']:
            command_time = datetime.fromisoformat(command['time'])
            self.assertEqual(command_time.minute % 15, 0)
            self.assertEqual(command_time.second, 0)
        self.assertFalse(data['source_status']['water_required'])
        self.assertFalse(any('Heating water temperature' in notice for notice in data['warnings']))
        self.assertTrue(any('Bedroom: thermostat unavailable' in error for error in data['control']['errors']))
        self.assertFalse(any('Study: thermostat unavailable' in error for error in data['control']['errors']))
        self.assertTrue(any(call.args[2].get('entity_id') == 'climate.room'
                            for call in self.hass.services.async_call.await_args_list))

        self.hass.states['climate.bedroom'] = State('heat', {**available_thermostat.attributes, 'temperature': 17})
        self.hass.services.async_call.reset_mock()
        with patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=now + timedelta(minutes=5)):
            data = await self.c._async_update_data()
        self.assertFalse(any('Bedroom: thermostat unavailable' in error for error in data['control']['errors']))
        self.assertTrue(any(call.args[2].get('entity_id') == 'climate.bedroom'
                            for call in self.hass.services.async_call.await_args_list))

    async def test_house_metadata_preserves_existing_water_model_and_history(self):
        data=await self.c._async_update_data();rid=self.c.settings['rooms'][0]['id']
        model=self.c.models[rid];model['loss']=.012;model['heated_hours']=40;model['idle_hours']=60
        fingerprint=deepcopy(self.c.config_fingerprint[rid])
        count=self.c.history_db.size()['rows']
        self.assertEqual(data['history_info']['rooms_observed'], 1)
        self.c.settings.update(house_heat_source='air_to_water',house_distribution='water_floor',house_heated_floor='concrete_slab',house_foundation='slab_on_ground')
        data=await self.c._async_update_data()
        self.assertIs(self.c.models[rid],model)
        self.assertEqual(self.c.models[rid]['loss'],.012)
        self.assertEqual(self.c.config_fingerprint[rid],fingerprint)
        self.assertGreaterEqual(self.c.history_db.size()['rows'],count)
        self.assertEqual(data['history_info']['rooms_total'], 1)

    async def test_optional_solar_uses_location_and_missing_weather_keeps_control(self):
        moment=datetime(2026,6,21,10,tzinfo=timezone.utc)
        self.hass.config.latitude=60;self.hass.config.longitude=25
        self.c.settings['rooms'][0].update(solar_direction='south')
        self.c.settings.update(weather_entity='weather.home',simulation_enabled=False,live_control_confirmed=True)
        weather=State('sunny',{'cloud_coverage':0});weather.last_updated=moment
        self.hass.states['weather.home']=weather
        forecast=[{'datetime':(moment+timedelta(hours=i)).isoformat(),'temperature':10,'condition':'sunny'} for i in range(24)]
        self.hass.services.async_call=AsyncMock(return_value={'weather.home':{'forecast':forecast}})
        with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=moment):
            data=await self.c._async_update_data()
            rid=self.c.settings['rooms'][0]['id']
            self.assertGreater(self.c.previous[rid]['solar'],0)
            self.assertTrue(data['rooms'][rid]['plan'])
            self.hass.states['weather.home']=State('unavailable')
            data=await self.c._async_update_data()
            self.assertIsNone(self.c.previous[rid]['solar'])
            self.assertTrue(data['collection']['collecting'])
            self.assertEqual(data['control']['fallback_rooms'],[])
            self.assertTrue(data['rooms'][rid]['plan'])

    async def test_status_badges_use_usable_sources_and_least_observed_room(self):
        data = await self.c._async_update_data()
        self.assertEqual(data['source_status'], {'prices':True,'prices_required':True,'outdoor':True,'water':True,'water_required':False})
        current_room = self.c.settings['rooms'][0]
        self.c.models[current_room['id']].update(heated_hours=150, idle_hours=8)
        self.c.settings['rooms'].append({**current_room, 'id': 'new-room', 'name': 'Pesuhuone'})
        self.assertEqual(self.c.collection_evidence()['heating_hours'], 0)
        self.assertEqual(self.c.collection_evidence()['heating_room'], 'Pesuhuone')
        self.c.models['new-room'] = deepcopy(self.c.models[current_room['id']])
        self.c.models['new-room'].update(heated_hours=4, idle_hours=160)
        self.assertEqual(self.c.collection_evidence(), {
            'rooms': 2,
            'room_hours': [
                {'heating_hours': 150, 'idle_hours': 8},
                {'heating_hours': 4, 'idle_hours': 160},
            ],
            'heating_hours': 4,
            'heating_room': 'Pesuhuone',
            'idle_hours': 8,
            'idle_room': current_room['name'],
        })
        self.hass.states.pop('sensor.water')
        data = await self.c._async_update_data()
        self.assertFalse(data['source_status']['water'])

    async def test_optional_price_forecast_guides_reserve_but_never_replaces_confirmed_prices(self):
        self.c.settings['price_forecast_entity']='sensor.forecast'
        self.hass.states['sensor.forecast']=State('10',{'forecast':[
            {'timestamp':(now+timedelta(hours=24+i)).timestamp()*1000,'value':40 if i<6 else 5} for i in range(24)]})
        from thermal_pilot.model import plan as real_plan
        with patch('thermal_pilot.coordinator.plan',side_effect=real_plan) as planner:
            data=await self.c._async_update_data()
        self.assertEqual(planner.call_args.args[0]['terminal_reserve_hours'],12)
        self.assertTrue(data['price_outlook']['available'])
        self.assertTrue(all(row['price']==10 for row in data['price_chart']))
        self.assertEqual(len(data['price_chart']),96)
        self.c.settings.update(simulation_enabled=False,live_control_confirmed=True)
        self.hass.states['sensor.price'].state='unavailable'
        data=await self.c._async_update_data()
        self.assertEqual(data['control']['fallback_rooms'],['Study'])
        self.assertEqual(data['control']['targets'][self.c.settings['rooms'][0]['id']],20)

    async def test_optional_wind_missing_stale_and_invalid_never_block_live_control(self):
        self.c.settings.update(wind_entity='sensor.netatmo_tuuli_ms',simulation_enabled=False,live_control_confirmed=True)
        for state in [None,State('unavailable'),State('nan',{'unit_of_measurement':'m/s'}),State('10',{'unit_of_measurement':'m/s'})]:
            if state is None:self.hass.states.pop('sensor.netatmo_tuuli_ms',None)
            else:
                state.last_updated=now-timedelta(hours=3);state.last_reported=now
                self.hass.states['sensor.netatmo_tuuli_ms']=state
            data=await self.c._async_update_data()
            self.assertFalse(data['wind']['available'])
            self.assertTrue(data['collection']['collecting'])
            self.assertFalse(data['control']['fallback_rooms'])
            self.assertIsNotNone(next(iter(data['rooms'].values()))['plan'])

    async def test_wind_units_smoothing_recovery_and_sensor_change(self):
        self.c.settings['wind_entity']='sensor.netatmo_tuuli_ms'
        state=State('10',{'unit_of_measurement':'m/s'});state.last_updated=now;state.last_reported=now
        self.hass.states['sensor.netatmo_tuuli_ms']=state
        self.assertEqual(self.c.wind_reading(now)['speed'],10)
        state.state='18';state.attributes['unit_of_measurement']='km/h';state.last_updated=now+timedelta(minutes=5);state.last_reported=state.last_updated
        self.assertEqual(self.c.wind_reading(state.last_updated)['speed'],7.5)
        state.state='unavailable';self.assertFalse(self.c.wind_reading(state.last_updated)['available'])
        state.state='18';self.assertEqual(self.c.wind_reading(state.last_updated)['speed'],5)
        data=await self.c._async_update_data()
        rid=self.c.settings['rooms'][0]['id'];self.c.models[rid].update(wind_loss=.001,wind_updates=5,wind_statistics={'old':True})
        self.c.settings['wind_entity']=''
        await self.c._async_update_data()
        self.assertEqual(self.c.models[rid]['wind_statistics'],{'old':True});self.assertEqual(self.c.models[rid]['wind_loss'],.001);self.assertEqual(self.c.models[rid]['wind_updates'],5)
        self.assertGreaterEqual(self.c.models[rid]['samples'],data['rooms'][rid]['model']['samples'])

    async def test_chart_prices_are_exposed_and_recorded(self):
        data=await self.c._async_update_data()
        self.assertEqual(data['price_chart'][0]['price'],10)
        self.assertEqual(len(data['price_chart']),96)
        self.assertEqual(self.c.history_db.read(0)[0]['price'],10)

    async def test_sensor_warning_after_eight_hours_aggregates_and_limits_daily(self):
        second={**self.c.settings['rooms'][0],'id':'second','name':'Bedroom','temperature_entity':'sensor.second'}
        self.c.settings['rooms'].append(second)
        self.hass.states['sensor.second']=State('unknown')
        for step in range(16):
            await self.c.check_temperature_sensors(now+timedelta(minutes=30*step),True)
        self.hass.services.async_call.assert_not_awaited()
        await self.c.check_temperature_sensors(now+timedelta(hours=8),True)
        self.hass.services.async_call.assert_awaited_once()
        notification=self.hass.services.async_call.await_args.args[2]
        self.assertIn('Study',notification['message']);self.assertIn('Bedroom',notification['message'])
        self.assertIn('unavailable',notification['message'])
        self.assertEqual(self.c.store.saved['sensor_health']['last_notification_day'],'2026-01-02')
        # Loading saved state does not permit a repeated notification on the same day.
        self.c.sensor_health=deepcopy(self.c.store.saved['sensor_health'])
        for step in range(17,48):
            await self.c.check_temperature_sensors(now+timedelta(minutes=30*step),True)
        self.assertEqual(self.hass.services.async_call.await_count,1)
        await self.c.check_temperature_sensors(now+timedelta(days=1),True)
        self.assertEqual(self.hass.services.async_call.await_count,2)
        self.assertEqual(self.hass.services.async_call.await_args.args[2]['notification_id'],notification['notification_id'])

    async def test_configured_sensor_warning_interval_and_daily_limit(self):
        self.c.settings['sensor_warning_hours']=2
        for minute in range(0,120,30):
            await self.c.check_temperature_sensors(now+timedelta(minutes=minute),True)
        self.hass.services.async_call.assert_not_awaited()
        await self.c.check_temperature_sensors(now+timedelta(hours=2),True)
        self.hass.services.async_call.assert_awaited_once()
        self.assertIn('at least 2 hours',self.hass.services.async_call.call_args.args[2]['message'])
        await self.c.check_temperature_sensors(now+timedelta(hours=2,minutes=30),True)
        self.assertEqual(self.hass.services.async_call.await_count,1)

    async def test_sensor_warning_interval_validation_and_legacy_default(self):
        from thermal_pilot.config import validate
        legacy=deepcopy(self.c.settings);legacy.pop('sensor_warning_hours')
        self.assertEqual(validate(legacy)['sensor_warning_hours'],8)
        self.assertEqual(validate({**legacy,'sensor_warning_hours':6})['sensor_warning_hours'],6)
        self.assertEqual(validate({**legacy,'sensor_warning_hours':12})['sensor_warning_hours'],12)
        for value in [0,73,1.5,'invalid']:
            with self.subTest(value=value),self.assertRaises(ValueError):
                validate({**legacy,'sensor_warning_hours':value})

    async def test_sensor_changes_passive_and_monitoring_gaps_reset_timer(self):
        for step in range(12):
            await self.c.check_temperature_sensors(now+timedelta(minutes=30*step),True)
        self.hass.states['sensor.room'].state='20.1'
        await self.c.check_temperature_sensors(now+timedelta(hours=6),True)
        self.hass.services.async_call.assert_not_awaited()
        await self.c.check_temperature_sensors(now+timedelta(hours=12),True)
        self.hass.services.async_call.assert_not_awaited()
        await self.c.check_temperature_sensors(now+timedelta(hours=12,minutes=5),False)
        self.assertFalse(self.c.sensor_health['rooms'])

    async def test_sensor_daily_limit_uses_home_assistant_timezone(self):
        self.hass.config.time_zone='Europe/Helsinki'
        self.c.sensor_health['rooms'][self.c.settings['rooms'][0]['id']]={
            'entity':'sensor.room','value':20,'since':now.timestamp(),
            'last_seen':(now+timedelta(hours=21,minutes=30)).timestamp()}
        await self.c.check_temperature_sensors(now+timedelta(hours=22),True)
        self.assertEqual(self.c.sensor_health['last_notification_day'],'2026-01-03')

    async def test_failed_forecast_reports_reason_and_retries_after_five_minutes(self):
        self.c.settings['weather_entity']='weather.forecast_koti'
        self.hass.services.async_call.side_effect=RuntimeError('Forecast service unavailable')
        self.assertEqual(await self.c.get_forecast(now),[])
        self.assertIn('weather.forecast_koti',self.c.forecast_error)
        self.assertIn('RuntimeError: Forecast service unavailable',self.c.forecast_error)
        self.assertEqual(self.hass.services.async_call.await_count,3)
        await self.c.get_forecast(now+timedelta(minutes=4))
        self.assertEqual(self.hass.services.async_call.await_count,3)
        self.hass.services.async_call.side_effect=None
        self.hass.services.async_call.return_value={'weather.forecast_koti':{'forecast':[{'datetime':now.isoformat(),'temperature':3.7}]}}
        rows=await self.c.get_forecast(now+timedelta(minutes=5))
        self.assertEqual(len(rows),1);self.assertIsNone(self.c.forecast_error)

    async def test_forecast_prefers_hourly_and_caches_by_source(self):
        self.c.settings['weather_entity']='weather.home'
        row={'datetime':now.isoformat(),'temperature':-10}
        self.hass.services.async_call.return_value={'weather.home':{'forecast':[row]}}
        self.assertEqual(await self.c.get_forecast(now),[row])
        self.assertEqual(self.c.forecast_type,'hourly')
        await self.c.get_forecast(now)
        self.assertEqual(self.hass.services.async_call.await_count,1)
        self.c.settings['weather_entity']='weather.other'
        self.hass.services.async_call.return_value={'weather.other':{'forecast':[row]}}
        await self.c.get_forecast(now)
        self.assertEqual(self.hass.services.async_call.await_count,2)

    async def test_forecast_falls_back_to_daily_after_unusable_hourly(self):
        self.c.settings['weather_entity']='weather.home'
        row={'datetime':now.isoformat(),'temperature':2,'templow':-5}
        self.hass.services.async_call.side_effect=[
            {'weather.home':{'forecast':[{'datetime':'invalid','temperature':0}]}},
            RuntimeError('Twice daily not supported'),
            {'weather.home':{'forecast':[row]}},
        ]
        self.assertEqual(await self.c.get_forecast(now),[row])
        self.assertEqual(self.c.forecast_type,'daily')
        self.assertEqual([call.args[2]['type'] for call in self.hass.services.async_call.await_args_list],['hourly','twice_daily','daily'])

    async def checkpointed_restart(self, live=False):
        """Restart ten minutes into a published one-hour target window."""
        from thermal_pilot.model import thermostat_timing
        self.c.settings.update(simulation_enabled=not live, live_control_confirmed=live)
        room_id = self.c.settings['rooms'][0]['id']
        start = now + timedelta(minutes=15)
        end = start + timedelta(hours=1)
        current = start + timedelta(minutes=10)
        planned = thermostat_timing(
            [{'start': start.isoformat(), 'end': end.isoformat(), 'heat': True, 'mode': 'boost'}],
            self.c.settings, 20, current,
        )
        self.c.suggested_runs[room_id] = {
            'heat': True, 'mode': 'boost', 'since': start.timestamp(),
        }
        await self.c.save_heating_sessions({'rooms': {room_id: {'plan': planned}}}, current)
        self.assertIn(room_id, self.c.store.saved['heating_sessions'])
        entry = types.SimpleNamespace(entry_id='test', data=deepcopy(self.c.settings), options={})
        restarted = PilotCoordinator(self.hass, entry)
        restarted.store.saved = deepcopy(self.c.store.saved)
        await restarted.load()
        return restarted, room_id, start, end, current

    async def test_restart_keeps_started_session_in_simulation_and_live_control(self):
        for live in (False, True):
            restarted, room_id, start, end, current = await self.checkpointed_restart(live)
            self.hass.states['sensor.room'].state = '22'
            self.hass.states['sensor.price'].attributes['today'] = [100] * 96
            self.hass.services.async_call.reset_mock()
            self.assertEqual(restarted.committed_session(room_id, current)['start'], start.isoformat())
            with patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=current):
                data = await restarted._async_update_data()
            planned = data['rooms'][room_id]['plan']
            self.assertTrue(planned['heat'])
            self.assertEqual(planned['sessions'][0]['start'], start.isoformat())
            self.assertGreaterEqual(datetime.fromisoformat(planned['sessions'][0]['end']), end)
            if live:
                self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'], planned['setpoint'])
            else:
                self.hass.services.async_call.assert_not_awaited()

    async def test_floor_profile_is_cached_only_for_matching_slab_heating(self):
        from thermal_pilot.floor_response import FloorResponse
        from thermal_pilot.model import initial_model

        room = self.c.settings['rooms'][0]
        room_id = room['id']
        self.c.settings.update(pricing_mode='flexible', house_distribution='water_floor',
                               house_heated_floor='concrete_slab', house_foundation='slab_on_ground')
        self.c.models[room_id] = {**initial_model(room), 'heated_hours': 40, 'idle_hours': 80}
        profile = FloorResponse(12, .2, now.timestamp() - 300, 0)
        with (patch('thermal_pilot.coordinator.estimate_floor_response', return_value=profile) as fit,
              patch('thermal_pilot.coordinator.plan', return_value=None) as planner,
              patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=now)):
            await self.c._async_update_data()
            await self.c._async_update_data()
            fit.assert_called_once()
            self.assertEqual(planner.call_args.args[0]['floor_profile'].lag, 12)
            self.assertNotIn('floor_profile', self.c.models[room_id])
            self.c.settings['house_heated_floor'] = 'lightweight'
            await self.c._async_update_data()
            self.assertNotIn('floor_profile', planner.call_args.args[0])
            self.assertTrue(planner.call_args.args[0]['flexible_floor_heating'])
            self.c.reset_learning(room_id)
            self.assertNotIn(room_id, self.c.floor_profiles)

    async def test_electric_floor_preheats_without_water_or_valve_offsets(self):
        from thermal_pilot.model import Slot, initial_model

        room = self.c.settings['rooms'][0]
        room['baseline'] = 19.5
        self.c.settings.update(house_heat_source='electric_resistance', house_distribution='electric_floor',
                               house_heated_floor='lightweight', minimum=18, maximum=24,
                               start_offset_minutes=5, stop_offset_minutes=10)
        self.c.models[room['id']] = {**initial_model(room), 'loss': .012, 'gain': .7, 'base_gain': .08}
        self.hass.states['sensor.room'].state = '20.5'
        self.hass.states['sensor.out'].state = '-7'
        self.hass.states.pop('sensor.water')
        rates = [18]*26 + [30]*12 + [40]*20 + [54]*16 + [38]*10 + [27]*12
        slots = [Slot(now + timedelta(minutes=15*i), now + timedelta(minutes=15*(i+1)), rate)
                 for i, rate in enumerate(rates)]
        with patch('thermal_pilot.coordinator.price_slots', return_value=slots):
            data = await self.c._async_update_data()
        plan = data['rooms'][room['id']]['plan']
        self.assertFalse(data['source_status']['water_required'])
        self.assertEqual(self.c.previous[room['id']]['water_factor'], 1)
        self.assertEqual(plan['thermostat_windows'], plan['sessions'])
        self.assertFalse(plan['comfort_risk'])
        demand = [row['price'] for row in plan['slots'] if row['predicted_demand']]
        self.assertIn(18, demand)
        self.assertLess(max(demand), 40)

    async def test_electric_slab_profile_does_not_require_a_ground_foundation(self):
        from thermal_pilot.floor_response import FloorResponse
        from thermal_pilot.model import initial_model

        room = self.c.settings['rooms'][0]
        self.c.settings.update(house_heat_source='electric_resistance', house_distribution='electric_floor',
                               house_heated_floor='concrete_slab', house_foundation='basement')
        self.c.models[room['id']] = {**initial_model(room), 'heated_hours': 40, 'idle_hours': 80}
        profile = FloorResponse(9, .2, now.timestamp() - 300, 0)
        with (patch('thermal_pilot.coordinator.estimate_floor_response', return_value=profile) as fit,
              patch('thermal_pilot.coordinator.plan', return_value=None) as planner):
            await self.c._async_update_data()
            self.assertEqual(fit.call_args.args[2]['house_foundation'], 'basement')
            self.assertEqual(planner.call_args.args[0]['floor_profile'].lag, 9)
            for distribution, mode in [('electric_floor', 'hourly'), ('electric_panels', 'flexible')]:
                self.c.settings.update(house_distribution=distribution, pricing_mode=mode)
                await self.c._async_update_data()
                self.assertFalse(planner.call_args.args[0]['flexible_floor_heating'])
                self.assertNotIn('floor_profile', planner.call_args.args[0])

    async def test_first_electric_floor_plan_learns_from_pre_upgrade_history(self):
        from thermal_pilot.config import learning_fingerprint
        from thermal_pilot.model import initial_model, response_step

        self.c.settings.update(house_heat_source='electric_resistance', house_distribution='electric_floor',
                               house_heated_floor='concrete_slab', house_foundation='unknown')
        room = self.c.settings['rooms'][0]
        room_id = room['id']
        fingerprint = learning_fingerprint(room, self.c.settings)
        # Existing electric floor observations have the distribution suffix
        # and no foundation or slab type in their learning fingerprint.
        self.assertEqual(fingerprint[-1], 'electric_floor')
        self.assertNotIn('concrete_slab', fingerprint)
        self.assertNotIn('unknown', fingerprint)
        model = {**initial_model(room), 'loss': .01, 'gain': .65, 'base_gain': .08,
                 'heated_hours': 210, 'idle_hours': 510, 'learning_rate_since': None}
        start = (now - timedelta(days=30)).timestamp()
        temperature, response = 20, 0
        rows = []
        for i in range(30 * 96):
            activity = int(i % 96 < 28)
            rows.append({
                'room_id': room_id, 'time': start + 900*i, 'temperature': temperature,
                'outdoor': -5, 'activity': activity, 'water': None, 'water_factor': 1,
                'forecast_context': fingerprint + ['wind', 'solar'],
            })
            response, average = response_step(response, activity, .25, 12)
            temperature += .25 * (.01 * (-5 - temperature) + .65 * average + .08)
        self.c.history_db.append(rows, start)
        entry = types.SimpleNamespace(entry_id='test', data=self.c.settings, options={})
        restarted = PilotCoordinator(self.hass, entry)
        restarted.store.saved = {'models': {room_id: model}, 'fingerprints': {room_id: fingerprint}}
        await restarted.load()
        with patch('thermal_pilot.coordinator.plan', return_value=None) as planner:
            await restarted._async_update_data()
        self.assertEqual(planner.call_args.args[0]['floor_profile'].lag, 12)
        self.assertEqual(restarted.settings['lag_hours'], 3)
        self.assertEqual(restarted.models[room_id]['heated_hours'], 210)

    async def test_unavailable_floor_history_falls_back_to_configured_lag(self):
        import sqlite3
        from thermal_pilot.model import initial_model

        room = self.c.settings['rooms'][0]
        self.c.settings.update(pricing_mode='flexible', house_distribution='water_floor',
                               house_heated_floor='concrete_slab', house_foundation='slab_on_ground')
        self.c.models[room['id']] = {**initial_model(room), 'heated_hours': 50, 'idle_hours': 80}
        with (patch('thermal_pilot.coordinator.estimate_floor_response', side_effect=sqlite3.Error),
              self.assertLogs('thermal_pilot.coordinator', level='WARNING')):
            data = await self.c._async_update_data()
        self.assertIsNotNone(data['rooms'][room['id']]['plan'])

    async def test_brief_restart_keeps_floor_heat_available_to_the_tariff_plan(self):
        from thermal_pilot.config import learning_fingerprint
        from thermal_pilot.model import Slot, initial_model

        current = now + timedelta(hours=8)
        room = self.c.settings['rooms'][0]
        room_id = room['id']
        self.hass.states['sensor.room'].state = '20.1'
        slots = []
        for index in range(32):
            start = current + timedelta(minutes=15 * index)
            price = 28 if index < 8 else 8
            slots.append(Slot(start, start + timedelta(minutes=15), price))
        entry = types.SimpleNamespace(entry_id='test', data=self.c.settings, options={})
        scenarios = ((5, False, False), (5, True, False), (60, True, True))
        for minutes_since_observation, has_response_time, should_boost in scenarios:
            with self.subTest(minutes_since_observation=minutes_since_observation,
                              has_response_time=has_response_time):
                observed_at = current - timedelta(minutes=minutes_since_observation)
                restarted = PilotCoordinator(self.hass, entry)
                model = {**initial_model(room), 'response': .8}
                if has_response_time:
                    model['response_time'] = observed_at.timestamp()
                refresh_time = current if has_response_time else observed_at
                restarted.store.saved = {
                    'season': {'collecting': True, 'time': refresh_time.timestamp()},
                    'fingerprints': {room_id: learning_fingerprint(room, restarted.settings)},
                    'models': {room_id: model},
                }
                with (patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=current),
                      patch('thermal_pilot.coordinator.price_slots', return_value=slots)):
                    await restarted.load()
                    self.assertFalse(restarted.previous)
                    result = await restarted._async_update_data()
                plan = result['rooms'][room_id]['plan']
                self.assertEqual(plan['scheduled_heat'], should_boost)
                if not should_boost:
                    self.assertFalse(any(row['predicted_demand'] for row in plan['slots'][:8]))
                    self.assertFalse(plan['comfort_risk'])

    async def test_restart_recovers_floor_heat_from_observed_relays(self):
        await self.check_restart_recovers_floor_heat()

    async def test_restart_recovers_electric_floor_heat_from_observed_relays(self):
        self.c.settings.update(house_heat_source='electric_resistance', house_distribution='electric_floor')
        await self.check_restart_recovers_floor_heat()

    async def check_restart_recovers_floor_heat(self):
        from math import exp
        from thermal_pilot.config import learning_fingerprint
        from thermal_pilot.model import Slot, initial_model

        current = now + timedelta(hours=12)
        room = self.c.settings['rooms'][0]
        room_id = room['id']
        fingerprint = learning_fingerprint(room, self.c.settings)
        # The last four hours warmed the floor before the restart. Leave a
        # low checkpoint to represent the estimate from an interrupted run.
        rows = [
            {
                'room_id': room_id, 'time': (current - timedelta(minutes=545 - 15 * index)).timestamp(),
                'temperature': 20.2, 'outdoor': -10, 'activity': float(index >= 20),
                'forecast_context': fingerprint + ['wind', 'solar'],
            }
            for index in range(37)
        ]
        self.c.history_db.append(rows, now.timestamp())
        entry = types.SimpleNamespace(entry_id='test', data=self.c.settings, options={})
        restarted = PilotCoordinator(self.hass, entry)
        restarted.store.saved = {
            'season': {'collecting': True, 'time': rows[-1]['time']},
            'fingerprints': {room_id: fingerprint},
            'models': {room_id: {**initial_model(room), 'response': .05}},
        }
        slots = [
            Slot(current + timedelta(minutes=15 * index),
                 current + timedelta(minutes=15 * (index + 1)), 28 if index < 8 else 8)
            for index in range(32)
        ]
        self.hass.states['sensor.room'].state = '20.2'
        with patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=current):
            await restarted.load()
            self.hass.states['sensor.out'].state = 'unavailable'
            await restarted._async_update_data()
        response = (1 - exp(-4 / 3)) * exp(-5 / (60 * 3))
        self.assertAlmostEqual(restarted.models[room_id]['response'], response)
        self.assertFalse(restarted.previous)

        self.hass.states['sensor.out'].state = '-10'
        recovered_at = current + timedelta(minutes=5)
        with (patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=recovered_at),
              patch('thermal_pilot.coordinator.price_slots', return_value=slots)):
            result = await restarted._async_update_data()
        self.assertAlmostEqual(restarted.models[room_id]['response'], response * exp(-5 / (60 * 3)))
        self.assertFalse(result['rooms'][room_id]['plan']['scheduled_heat'])

    async def test_restart_after_session_closing_preserves_pause_then_expires(self):
        restarted, room_id, start, end, current = await self.checkpointed_restart()
        closing = end - timedelta(minutes=restarted.settings['stop_offset_minutes'])
        paused_at = closing + timedelta(minutes=2)
        self.assertIsNone(restarted.committed_session(room_id, paused_at))
        self.assertEqual(restarted.boost_resume_after(room_id, paused_at),
                         (closing + timedelta(minutes=15)).isoformat())
        # A new off plan must not erase the just-ended window from disk.
        await restarted.save_heating_sessions({'rooms': {room_id: {'plan': {
            'sessions': [], 'thermostat_windows': []}}}}, paused_at)
        reloaded = PilotCoordinator(self.hass, restarted.entry)
        reloaded.store.saved = deepcopy(restarted.store.saved)
        await reloaded.load()
        self.assertEqual(reloaded.boost_resume_after(room_id, paused_at),
                         (closing + timedelta(minutes=15)).isoformat())
        self.assertIsNone(reloaded.boost_resume_after(room_id, closing + timedelta(minutes=15)))
        self.assertIsNone(reloaded.committed_session(room_id, end + timedelta(hours=1)))

    async def test_shortened_session_keeps_pause_across_restart(self):
        restarted, room_id, start, end, current = await self.checkpointed_restart()
        # The published session runs for many hours, but a new observation makes
        # boost unnecessary after the protected first hour has already elapsed.
        checkpoint = restarted.session_plans[room_id]
        checkpoint['sessions'][0]['end'] = (start + timedelta(hours=14)).isoformat()
        checkpoint['thermostat_windows'][0]['end'] = (start + timedelta(hours=14)).isoformat()
        stopped_at = start + timedelta(hours=2)
        restarted.suggested_runs[room_id] = {
            'heat': False, 'mode': 'normal', 'since': stopped_at.timestamp(),
        }
        await restarted.save_heating_sessions({'rooms': {room_id: {'plan': {
            'heat': False, 'sessions': [], 'thermostat_windows': [],
        }}}}, stopped_at)
        reloaded = PilotCoordinator(self.hass, restarted.entry)
        reloaded.store.saved = deepcopy(restarted.store.saved)
        with patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=stopped_at):
            await reloaded.load()
        self.assertIsNone(reloaded.committed_session(room_id, stopped_at))
        self.assertEqual(reloaded.boost_resume_after(room_id, stopped_at),
                         (stopped_at + timedelta(minutes=15)).isoformat())
        self.assertIsNone(reloaded.boost_resume_after(room_id, stopped_at + timedelta(minutes=15)))

    async def test_failed_checkpoint_save_does_not_publish_unpersisted_session(self):
        from thermal_pilot.model import thermostat_timing
        room_id = self.c.settings['rooms'][0]['id']
        planned = thermostat_timing(
            [{'start': now.isoformat(), 'end': (now + timedelta(hours=1)).isoformat(),
              'heat': True, 'mode': 'boost'}], self.c.settings, 20, now,
        )
        data = {'rooms': {room_id: {'plan': planned}}}
        self.c.store.async_save = AsyncMock(side_effect=OSError('disk unavailable'))
        with self.assertRaises(OSError):
            await self.c.save_heating_sessions(data, now)
        self.assertEqual(self.c.session_plans, {})
        self.c.store.async_save.side_effect = None
        await self.c.save_heating_sessions(data, now)
        self.assertEqual(self.c.store.async_save.await_count, 2)
        self.assertIn(room_id, self.c.session_plans)

    async def test_secondary_zone_session_uses_stable_zone_identity_after_restart(self):
        from thermal_pilot.const import ZONE_DEFAULTS
        from thermal_pilot.model import thermostat_timing
        zone_id = '22222222-2222-4222-8222-222222222222'
        primary_room = self.c.settings['rooms'][0]
        primary_room['heating_zone_id'] = zone_id
        self.c.settings['heating_zones'] = [{
            **ZONE_DEFAULTS, 'id': zone_id, 'name': 'Zone', 'source_type': 'air_to_air',
            'thermostat': 'climate.zone', 'main_room_id': primary_room['id'],
        }]
        start = now + timedelta(minutes=15)
        end = start + timedelta(hours=1)
        current = start + timedelta(minutes=10)
        planned = thermostat_timing(
            [{'start': start.isoformat(), 'end': end.isoformat(), 'heat': True, 'mode': 'boost'}],
            {**self.c.settings, 'start_offset_minutes': 0, 'stop_offset_minutes': 0}, 20, current,
        )
        await self.c.save_heating_sessions({'zones': {zone_id: {'plan': planned}}}, current)
        entry = types.SimpleNamespace(entry_id='test', data=deepcopy(self.c.settings), options={})
        restarted = PilotCoordinator(self.hass, entry)
        restarted.store.saved = deepcopy(self.c.store.saved)
        await restarted.load()
        self.assertEqual(restarted.committed_session('zone:' + zone_id, current)['end'], end.isoformat())

    async def test_long_outage_discards_expired_session_checkpoint(self):
        restarted, room_id, start, end, current = await self.checkpointed_restart()
        entry = types.SimpleNamespace(entry_id='test', data=deepcopy(restarted.settings), options={})
        expired = PilotCoordinator(self.hass, entry)
        expired.store.saved = deepcopy(restarted.store.saved)
        with patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=end + timedelta(hours=1)):
            await expired.load()
        self.assertEqual(expired.session_plans, {})
        self.assertNotIn(room_id, expired.suggested_runs)

    async def test_changed_heating_policy_does_not_reuse_restart_commitment(self):
        for change in ('thermostat', 'baseline', 'minimum_run_minutes'):
            restarted, room_id, start, end, current = await self.checkpointed_restart()
            saved = deepcopy(restarted.store.saved)
            settings = deepcopy(restarted.settings)
            if change == 'thermostat':
                settings['rooms'][0]['thermostat'] = 'climate.replacement'
            elif change == 'baseline':
                settings['rooms'][0]['baseline'] = 21
            else:
                settings['minimum_run_minutes'] = 90
            entry = types.SimpleNamespace(entry_id='test', data=settings, options={})
            changed = PilotCoordinator(self.hass, entry)
            changed.store.saved = saved
            await changed.load()
            self.assertIsNone(changed.committed_session(room_id, current))
            self.assertNotIn(room_id, changed.suggested_runs)

    async def test_changed_price_policy_discards_session_and_pause_on_save_and_restart(self):
        self.c.settings['rooms'][0]['allow_price_flex'] = True
        changes = {
            'price_entity': 'sensor.replacement_price',
            'price_unit': '€/MWh',
            'price_forecast_entity': 'sensor.price_forecast',
            'price_flex_threshold': 40,
            'price_flex_reduction': -2.5,
            'allow_price_flex': False,
        }
        for key, value in changes.items():
            with self.subTest(setting=key):
                running, room_id, _, end, current = await self.checkpointed_restart()
                paused_at = end - timedelta(minutes=running.settings['stop_offset_minutes'] - 2)
                self.assertIsNotNone(running.committed_session(room_id, current))
                self.assertIsNotNone(running.boost_resume_after(room_id, paused_at))

                settings = deepcopy(running.settings)
                if key == 'allow_price_flex':
                    settings['rooms'][0][key] = value
                else:
                    settings[key] = value
                running.update_settings(settings)

                entry = types.SimpleNamespace(entry_id='test', data=running.entry.data, options=settings)
                restarted = PilotCoordinator(self.hass, entry)
                restarted.store.saved = deepcopy(running.store.saved)
                with patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=current):
                    await restarted.load()
                for coordinator in (running, restarted):
                    self.assertIsNone(coordinator.committed_session(room_id, current))
                    self.assertIsNone(coordinator.boost_resume_after(room_id, paused_at))
                    self.assertFalse(coordinator.suggested_runs.get(room_id))

    async def test_flex_limits_keep_session_when_room_has_not_enabled_flex(self):
        running, room_id, _, _, current = await self.checkpointed_restart()
        settings = {**running.settings, 'price_flex_threshold': 40, 'price_flex_reduction': -2.5}
        running.update_settings(settings)
        self.assertIsNotNone(running.committed_session(room_id, current))

    async def test_disabling_heating_clears_persisted_session(self):
        restarted, room_id, start, end, current = await self.checkpointed_restart()
        restarted.settings['heating_enabled'] = False
        with patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=current):
            data = await restarted._async_update_data()
        self.assertFalse(data['heating_active'])
        self.assertEqual(restarted.store.saved['heating_sessions'], {})

    async def test_missing_inputs_still_use_fallback_during_restored_session(self):
        restarted, room_id, start, end, current = await self.checkpointed_restart(live=True)
        self.hass.states['sensor.out'].state = 'unavailable'
        self.hass.services.async_call.reset_mock()
        with patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=current):
            data = await restarted._async_update_data()
        self.assertIn('Study', data['control']['fallback_rooms'])
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'], 20)

    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.hass=Hass(self.temp.name)
        room={**ROOM_DEFAULTS,'id':'11111111-1111-4111-8111-111111111111','name':'Study','thermostat':'climate.room','temperature_entity':'sensor.room'}
        entry=types.SimpleNamespace(entry_id='test',data={**DEFAULTS,'price_entity':'sensor.price','outdoor_entity':'sensor.out','water_entity':'sensor.water','rooms':[room]},options={})
        self.c=PilotCoordinator(self.hass,entry);await self.c.load()
    async def asyncTearDown(self):self.temp.cleanup()
    async def test_shared_setpoint_adjustments_override_legacy_room_values(self):
        first=self.c.settings['rooms'][0]
        first.update(boost=4,setback=3)
        second={**first,'id':'22222222-2222-4222-8222-222222222222','name':'Second','thermostat':'climate.second','temperature_entity':'sensor.second','boost':.2,'setback':.1}
        self.c.settings['rooms'].append(second)
        self.hass.states['climate.second']=State('heat',{'temperature':20,'hvac_action':'idle'})
        self.hass.states['sensor.second']=State('20')
        self.c.settings.update(boost=1.8,setback=-.7)
        with patch('thermal_pilot.coordinator.plan',return_value=None) as planner:
            await self.c._async_update_data()
        self.assertEqual(planner.call_count,2)
        for call in planner.call_args_list:
            self.assertEqual(call.args[0]['boost'],1.8)
            self.assertEqual(call.args[0]['setback'],-.7)
        self.hass.services.async_call.assert_not_awaited()

    async def test_legacy_simulation_off_requires_confirmation_but_still_plans(self):
        self.c.settings['simulation_enabled']=False
        result=await self.c._async_update_data()
        self.assertIsNotNone(result['rooms']['11111111-1111-4111-8111-111111111111']['plan'])
        self.assertEqual(result['control']['mode'],'simulation')
        self.hass.services.async_call.assert_not_awaited()

    async def test_session_commits_at_opening_and_expires_at_closing_command(self):
        start=now+timedelta(minutes=15);end=start+timedelta(hours=1)
        session={'start':start.isoformat(),'end':end.isoformat()}
        self.c.data={'rooms':{'test':{'plan':{'sessions':[session]}}}}
        self.assertIsNone(self.c.committed_session('test',now+timedelta(minutes=9)))
        self.assertEqual(self.c.committed_session('test',now+timedelta(minutes=10)),session)
        # A completed early-closing command must not be reopened by a replan.
        closing=end-timedelta(minutes=self.c.settings['stop_offset_minutes'])
        self.assertEqual(self.c.committed_session('test',closing-timedelta(seconds=1)),session)
        self.assertIsNone(self.c.committed_session('test',closing))
        self.assertIsNone(self.c.committed_session('test',end-timedelta(minutes=5)))
        self.assertIsNone(self.c.committed_session('test',end))

    async def test_pause_deadline_remembers_actual_window_end_across_replans(self):
        end=now-timedelta(minutes=4)
        self.c.data={'rooms':{'test':{'plan':{'thermostat_windows':[{'start':(end-timedelta(hours=1)).isoformat(),'end':end.isoformat()}]}}}}
        expected=(end+timedelta(minutes=15)).isoformat()
        self.assertEqual(self.c.boost_resume_after('test',now),expected)
        self.c.data={'rooms':{'test':{'plan':{'thermostat_windows':[]}}}}
        self.assertEqual(self.c.boost_resume_after('test',now+timedelta(minutes=5)),expected)
        self.assertIsNone(self.c.boost_resume_after('test',end+timedelta(minutes=15)))
        self.c.data={'zones':{'pump':{'plan':{'thermostat_windows':[{'start':(end-timedelta(hours=1)).isoformat(),'end':end.isoformat()}]}}}}
        self.assertEqual(self.c.boost_resume_after('zone:pump',now),expected)

    async def test_all_tariff_heating_types_receive_same_pause_floor(self):
        from thermal_pilot.model import plan as actual_plan
        for heat_source,distribution in [('air_to_water','water_floor'),('ground_source','water_radiators'),('electric_resistance','electric_floor'),('electric_resistance','electric_panels'),('air_to_air','warm_air')]:
            with self.subTest(source=heat_source,distribution=distribution):
                self.c.settings.update(house_heat_source=heat_source,house_distribution=distribution)
                with patch('thermal_pilot.coordinator.plan',wraps=actual_plan) as planner:
                    await self.c._async_update_data()
                self.assertTrue(planner.called)
                for call in planner.call_args_list:self.assertEqual(call.args[0]['minimum_pause_minutes'],15)

    async def test_read_only_default(self):
        result=await self.c._async_update_data()
        self.assertTrue(result['simulation_only']);self.assertTrue(result['rooms'])
        self.hass.services.async_call.assert_not_awaited()
        self.assertEqual(self.c.history_db.size()['rows'],1)

    async def test_offset_timer_updates_suggestions_without_device_commands(self):
        from thermal_pilot.model import thermostat_timing
        from datetime import timedelta
        rows=[{'start':(now+timedelta(hours=1)).isoformat(),'end':(now+timedelta(hours=2)).isoformat(),'heat':True}]
        timing=thermostat_timing(rows,{**DEFAULTS,'maximum':23},20,now)
        self.c.data={'rooms':{'test':{'plan':timing}}}
        with patch('thermal_pilot.coordinator.async_track_point_in_utc_time',return_value=lambda:None) as track:
            self.c.arm_command_timer(self.c.data,now)
            self.assertEqual(track.call_args.args[2],now+timedelta(minutes=55))
            await self.c.update_command_state(now+timedelta(minutes=55))
            self.assertEqual(self.c.data['rooms']['test']['plan']['setpoint'],21.5)
            self.assertEqual(track.call_args.args[2],now+timedelta(hours=1,minutes=50))
            await self.c.update_command_state(now+timedelta(hours=1,minutes=50))
            self.assertEqual(self.c.data['rooms']['test']['plan']['setpoint'],19)
            self.assertIsNone(self.c._command_timer)
        self.hass.services.async_call.assert_not_awaited()

    async def test_simulation_never_applies_boost_or_reduction_even_with_stale_confirmation(self):
        from thermal_pilot.model import thermostat_timing
        self.c.settings.update(simulation_enabled=True,live_control_confirmed=True,
                               apply_season_setpoints=False,boost=2,setback=-1)
        rid=self.c.settings['rooms'][0]['id']
        rows=[{'start':now.isoformat(),'end':(now+timedelta(hours=1)).isoformat(),'heat':True,'mode':'boost'},
              {'start':(now+timedelta(hours=1)).isoformat(),'end':(now+timedelta(hours=2)).isoformat(),'heat':False,'mode':'reduced'},
              {'start':(now+timedelta(hours=2)).isoformat(),'end':(now+timedelta(hours=3)).isoformat(),'heat':False,'mode':'normal'}]
        timing={**thermostat_timing(rows,self.c.settings,20,now),'slots':rows}
        self.c._plan_settings=deepcopy(self.c.settings)
        self.c.data={'rooms':{rid:{'plan':timing}}}
        for moment in (now,now+timedelta(hours=1),now+timedelta(hours=2)):
            await self.c.update_command_state(moment)
        self.hass.services.async_call.assert_not_awaited()
        self.assertFalse(self.c.managed_rooms)
        # The independent opt-in can apply normal season targets in simulation,
        # but it must never use either scheduled adjustment.
        self.c.settings['apply_season_setpoints']=True
        await self.c.apply_season_targets(True)
        self.hass.services.async_call.assert_awaited_once_with('climate','set_temperature',
            {'entity_id':'climate.room','temperature':20},blocking=True)

    async def test_live_control_applies_offsets_and_releases_on_simulation(self):
        from thermal_pilot.model import thermostat_timing
        self.c.settings.update(simulation_enabled=False,live_control_confirmed=True)
        rows=[{'start':(now+timedelta(hours=1)).isoformat(),'end':(now+timedelta(hours=2)).isoformat(),'heat':True}]
        timing=thermostat_timing(rows,{**DEFAULTS,'maximum':23},20,now)
        timing['slots']=[{**rows[0],'start':now.isoformat()}]
        self.c._plan_settings=deepcopy(self.c.settings)
        self.c.data={'rooms':{'11111111-1111-4111-8111-111111111111':{'plan':timing}}}
        await self.c.update_command_state(now+timedelta(minutes=55))
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],21.5)
        self.hass.states['climate.room'].attributes['temperature']=21.5
        await self.c.update_command_state(now+timedelta(hours=1,minutes=50))
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],19)
        self.hass.states['climate.room'].attributes['temperature']=19
        self.c.settings.update(simulation_enabled=True,live_control_confirmed=False)
        await self.c._async_update_data()
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],20)
        self.assertFalse(self.c.managed_rooms)

    async def test_live_timer_restores_normal_after_temporary_reduction(self):
        from thermal_pilot.model import thermostat_timing
        self.c.settings.update(simulation_enabled=False,live_control_confirmed=True)
        rid=self.c.settings['rooms'][0]['id']
        rows=[{'start':now.isoformat(),'end':(now+timedelta(hours=1)).isoformat(),'heat':True,'mode':'boost'},
              {'start':(now+timedelta(hours=1)).isoformat(),'end':(now+timedelta(hours=2)).isoformat(),'heat':False,'mode':'reduced'},
              {'start':(now+timedelta(hours=2)).isoformat(),'end':(now+timedelta(hours=3)).isoformat(),'heat':False,'mode':'normal'}]
        timing={**thermostat_timing(rows,self.c.settings,20,now),'slots':rows}
        self.c._plan_settings=deepcopy(self.c.settings)
        self.c.data={'rooms':{rid:{'plan':timing}}}
        with patch('thermal_pilot.coordinator.async_track_point_in_utc_time',return_value=lambda:None) as timer:
            await self.c.update_command_state(now)
            self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],21.5)
            self.assertEqual(timer.call_args.args[2],now+timedelta(minutes=50))
            self.hass.states['climate.room'].attributes['temperature']=21.5
            await self.c.update_command_state(now+timedelta(minutes=50))
            self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],20)
            self.assertEqual(timer.call_args.args[2],now+timedelta(hours=1))
            self.hass.states['climate.room'].attributes['temperature']=20
            await self.c.update_command_state(now+timedelta(hours=1))
            self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],19)
            self.assertEqual(timer.call_args.args[2],now+timedelta(hours=2))
            self.hass.states['climate.room'].attributes['temperature']=19
            await self.c.update_command_state(now+timedelta(hours=2))
            self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],20)
            self.assertEqual(self.c.data['rooms'][rid]['plan']['mode'],'normal')

    async def test_live_missing_inputs_and_expired_plan_use_normal_target(self):
        self.c.settings.update(simulation_enabled=False,live_control_confirmed=True)
        self.hass.states['climate.room'].attributes['temperature']=22
        self.hass.states['sensor.room'].state='unavailable'
        data=await self.c._async_update_data()
        self.assertEqual(data['control']['fallback_rooms'],['Study'])
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],20)
        self.hass.states['sensor.room'].state='20'
        self.hass.states['sensor.price'].state='unavailable'
        data=await self.c._async_update_data()
        self.assertEqual(data['control']['targets']['11111111-1111-4111-8111-111111111111'],20)
        self.hass.states['sensor.price'].state='10'
        data=await self.c._async_update_data()
        self.c.data=data
        self.hass.states['climate.room'].attributes['temperature']=22
        await self.c.update_command_state(now+timedelta(days=2))
        self.assertEqual(self.c.data['control']['fallback_rooms'],['Study'])
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],20)

    async def test_changed_settings_block_stale_timer_and_removed_room_restores_target(self):
        self.c.settings.update(simulation_enabled=False,live_control_confirmed=True)
        data=await self.c._async_update_data()
        self.c.data=data
        self.c.settings['boost']=2
        self.hass.services.async_call.reset_mock()
        await self.c.update_command_state(now+timedelta(minutes=1))
        self.hass.services.async_call.assert_not_awaited()
        self.hass.states['climate.room'].attributes['temperature']=22
        self.c.settings['rooms']=[]
        await self.c._async_update_data()
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],20)
        self.assertFalse(self.c.managed_rooms)

    async def test_source_recovery_is_debounced_and_listener_cleanup(self):
        from unittest.mock import Mock
        self.c.listen_sources()
        with patch('thermal_pilot.coordinator.async_track_point_in_utc_time',return_value=Mock()) as track:
            self.c.source_changed(types.SimpleNamespace(data={'entity_id':'sensor.price','old_state':State('unavailable'),'new_state':State('10')}))
            self.assertEqual(track.call_args.args[2],now+timedelta(seconds=5))
            self.c.source_changed(types.SimpleNamespace(data={'entity_id':'sensor.room','old_state':State('20'),'new_state':State('21')}))
            self.assertEqual(track.call_count,1)
            self.c.async_request_refresh=AsyncMock()
            await track.call_args.args[1](now+timedelta(seconds=5))
            self.c.async_request_refresh.assert_awaited_once()
        self.c.stop()
        self.assertIsNone(self.c._source_unsubscribe)

    async def test_routine_temperature_changes_share_five_minute_refresh(self):
        from unittest.mock import Mock

        self.c.listen_sources()
        await self.c._async_update_data()
        event = types.SimpleNamespace(data={
            'entity_id': 'sensor.water', 'old_state': State('34'), 'new_state': State('25'),
        })
        cancel = Mock()
        with patch('thermal_pilot.coordinator.async_track_point_in_utc_time', return_value=cancel) as track:
            for seconds in (15, 45, 90, 120):
                with patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=now + timedelta(seconds=seconds)):
                    self.c.source_changed(event)
            track.assert_called_once()
            self.assertEqual(track.call_args.args[2], now + timedelta(minutes=5))
            with patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=now + timedelta(minutes=5)):
                await self.c._async_update_data()
            self.assertTrue(cancel.called)
            self.assertIsNone(self.c._source_timer)

    async def test_control_and_availability_events_can_advance_queued_plan_refresh(self):
        from unittest.mock import Mock

        relay = 'binary_sensor.room_relay'
        self.c.settings['rooms'][0]['activity_entity'] = relay
        self.hass.states[relay] = State('off')
        self.c.listen_sources()
        await self.c._async_update_data()
        cancel_routine, cancel_relay, cancel_urgent = Mock(), Mock(), Mock()
        current = now + timedelta(minutes=1)
        with (patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=current),
              patch('thermal_pilot.coordinator.async_track_point_in_utc_time',
                    side_effect=[cancel_routine, cancel_relay, cancel_urgent]) as track):
            self.c.source_changed(types.SimpleNamespace(data={
                'entity_id': 'sensor.water', 'old_state': State('34'), 'new_state': State('25'),
            }))
            self.c.source_changed(types.SimpleNamespace(data={
                'entity_id': relay, 'old_state': State('off'), 'new_state': State('on'),
            }))
            cancel_routine.assert_called_once()
            self.assertEqual(track.call_args.args[2], current + timedelta(seconds=30))
            self.c.source_changed(types.SimpleNamespace(data={
                'entity_id': 'sensor.water', 'old_state': State('25'), 'new_state': State('unavailable'),
            }))
            cancel_relay.assert_called_once()
            self.assertEqual(track.call_args.args[2], current + timedelta(seconds=5))

    async def test_live_passive_uses_winter_and_summer_fallbacks(self):
        self.c.settings.update(simulation_enabled=False,live_control_confirmed=True,heating_enabled=False)
        self.hass.states['climate.room'].attributes['temperature']=22
        winter=await self.c._async_update_data()
        self.assertEqual(winter['control']['mode'],'paused')
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],20)
        self.hass.config.latitude=60.9
        self.hass.states['sensor.out'].state='12'
        with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=now.replace(month=6,day=1)):
            summer=await self.c._async_update_data()
        self.assertEqual(summer['fallback_season']['season'],'summer')
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],10)
        self.assertEqual(self.c.history_db.size()['rows'],0)

    async def test_live_restart_restores_ownership_and_keeps_activation(self):
        self.c.settings.update(simulation_enabled=False,live_control_confirmed=True)
        await self.c._async_update_data()
        saved=self.c.storage_data()
        self.c.managed_rooms={}
        self.c.store.saved=deepcopy(saved)
        await self.c.load()
        self.assertIn('climate.room',self.c.managed_rooms)
        self.hass.states['climate.room'].attributes['temperature']=22
        self.c.settings.update(simulation_enabled=True,live_control_confirmed=False)
        await self.c._async_update_data()
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],20)

    async def restarted_live_coordinator(self, reported_target):
        """New process: only settings/model ownership survive, never old commands."""
        self.c.settings.update(simulation_enabled=False,live_control_confirmed=True)
        saved=deepcopy(self.c.storage_data())
        entry=types.SimpleNamespace(entry_id='test',data=deepcopy(self.c.settings),options={})
        restarted=PilotCoordinator(self.hass,entry)
        restarted.store.saved=saved
        await restarted.load()
        self.hass.states['climate.room'].attributes['temperature']=reported_target
        self.hass.services.async_call.reset_mock()
        return restarted

    async def test_one_hour_outage_replans_and_applies_current_target_both_directions(self):
        from thermal_pilot.model import thermostat_timing
        restarted_at=now+timedelta(hours=1)
        for was_heating,heat_now in [(True,False),(False,True)]:
            with self.subTest(was_heating=was_heating,heat_now=heat_now):
                from thermal_pilot.model import initial_model
                rid=self.c.settings['rooms'][0]['id']
                self.c.models[rid]={**initial_model(self.c.settings['rooms'][0]),'response':0.8}
                self.c.previous[rid]={'time':now.timestamp(),'temperature':20}
                restarted=await self.restarted_live_coordinator(21.5 if was_heating else 19)
                self.assertFalse(restarted.previous)
                # Simulate the fresh planner; the pre-crash plan must not be reused.
                def fresh_plan(settings,model,temperature,outdoors,slots,current,*args):
                    self.assertEqual(current,restarted_at)
                    self.assertIsNone(settings['committed_session'])
                    self.assertEqual(model['response'],0)
                    rows=[{'start':current.isoformat(),'end':(current+timedelta(hours=2)).isoformat(),'heat':heat_now,'predicted_demand':heat_now,'temperature':20.5}]
                    return {**thermostat_timing(rows,settings,20,current),'slots':rows,'scheduled_heat':heat_now}
                with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=restarted_at), patch('thermal_pilot.coordinator.plan',side_effect=fresh_plan) as planner, patch('thermal_pilot.coordinator.async_track_point_in_utc_time',return_value=lambda:None) as timer:
                    data=await restarted._async_update_data()
                planner.assert_called_once()
                self.assertEqual(self.hass.services.async_call.await_count,1)
                self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],21.5 if heat_now else 19)
                self.assertEqual(data['control']['mode'],'live')
                self.assertGreater(timer.call_args.args[2],restarted_at)
                restarted.stop()

    async def test_restart_writes_current_target_even_when_restored_attribute_matches(self):
        restarted=await self.restarted_live_coordinator(20)
        self.hass.states['sensor.price'].state='unavailable'
        data=await restarted._async_update_data()
        self.assertEqual(data['control']['fallback_rooms'],['Study'])
        self.hass.services.async_call.assert_awaited_once_with('climate','set_temperature',{'entity_id':'climate.room','temperature':20},blocking=True)
        await restarted._async_update_data()
        self.assertEqual(self.hass.services.async_call.await_count,1)
        restarted.stop()

    async def test_restart_missing_sources_uses_fallback_then_replans_on_recovery(self):
        restarted=await self.restarted_live_coordinator(21.5)
        self.hass.states['sensor.price'].state='unavailable'
        restart_time=now+timedelta(hours=1)
        with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=restart_time):
            data=await restarted._async_update_data()
        self.assertEqual(data['control']['targets'][self.c.settings['rooms'][0]['id']],20)
        self.hass.states['climate.room'].attributes['temperature']=20
        self.hass.states['sensor.price'].state='10'
        with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=restart_time+timedelta(seconds=5)):
            recovered=await restarted._async_update_data()
        self.assertFalse(recovered['control']['fallback_rooms'])
        self.assertIsNotNone(next(iter(recovered['rooms'].values()))['plan'])
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],next(iter(recovered['rooms'].values()))['plan']['setpoint'])
        restarted.stop()

    async def test_restart_unavailable_thermostat_retries_when_device_returns(self):
        restarted=await self.restarted_live_coordinator(10)
        restarted.settings['heating_enabled']=False
        self.hass.states['climate.room'].state='unavailable'
        data=await restarted._async_update_data()
        self.assertTrue(data['control']['errors'])
        self.hass.services.async_call.assert_not_awaited()
        self.hass.states['climate.room'].state='heat'
        self.hass.states['climate.room'].attributes['temperature']=20
        await restarted._async_update_data()
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],20)
        restarted.stop()

    async def test_restart_sources_and_thermostat_take_ten_minutes_to_recover(self):
        restarted=await self.restarted_live_coordinator(21.5)
        entities=['sensor.out','sensor.water','sensor.price','sensor.room']
        for entity in entities:
            self.hass.states[entity].state='unavailable'
        self.hass.states['climate.room'].state='unavailable'
        restart_time=now+timedelta(hours=1)
        for minutes in (0,5,10):
            with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=restart_time+timedelta(minutes=minutes)):
                data=await restarted._async_update_data()
            self.assertEqual(data['control']['fallback_rooms'],['Study'])
            self.assertIsNone(next(iter(data['rooms'].values()))['plan'])
            self.assertFalse(restarted.previous)
        self.hass.services.async_call.assert_not_awaited()
        # Device recovers first: comfort fallback can be sent without source data.
        self.hass.states['climate.room'].state='heat'
        with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=restart_time+timedelta(minutes=10,seconds=5)):
            data=await restarted._async_update_data()
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],20)
        self.assertEqual(data['control']['fallback_rooms'],['Study'])
        for entity,value in zip(entities,['-10','32','10','20']):
            self.hass.states[entity].state=value
        self.hass.states['climate.room'].attributes['temperature']=20
        # Existing event listener requests recovery after five seconds.
        with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=restart_time+timedelta(minutes=11)), patch('thermal_pilot.coordinator.async_track_point_in_utc_time',return_value=lambda:None) as timer:
            restarted.source_changed(types.SimpleNamespace(data={'entity_id':'sensor.room','old_state':State('unavailable'),'new_state':State('20')}))
            self.assertEqual(timer.call_args.args[2],restart_time+timedelta(minutes=11,seconds=5))
            async def refresh():
                restarted.data=await restarted._async_update_data()
            restarted.async_request_refresh=refresh
            recovery=timer.call_args.args[1]
            with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=restart_time+timedelta(minutes=11,seconds=5)):
                await recovery(restart_time+timedelta(minutes=11,seconds=5))
        self.assertFalse(restarted.data['control']['fallback_rooms'])
        self.assertIsNotNone(next(iter(restarted.data['rooms'].values()))['plan'])
        self.assertTrue(restarted.data['source_status']['prices'])
        restarted.stop()

    async def test_restart_passive_recomputes_season_from_location_and_current_temperature(self):
        restarted=await self.restarted_live_coordinator(20)
        restarted.settings['heating_enabled']=False
        self.hass.config.latitude=60.9
        self.hass.states['sensor.out'].state='12'
        with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=now.replace(month=6,day=1)):
            data=await restarted._async_update_data()
        self.assertEqual(data['fallback_season']['season'],'summer')
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],10)
        restarted.stop()

    async def test_passive_cancels_offset_timer(self):
        from unittest.mock import Mock
        cancel=Mock();self.c._command_timer=cancel
        self.c.settings['heating_enabled']=False
        await self.c._async_update_data()
        cancel.assert_called_once()
        self.assertIsNone(self.c._command_timer)

    async def test_thermostat_relay_uses_on_off_states(self):
        room=self.c.settings['rooms'][0]
        for entity in ('switch.relay','binary_sensor.relay'):
            room['activity_entity']=entity
            self.hass.states[entity]=State('on')
            self.assertEqual(self.c.activity(room),1.0)
            self.hass.states[entity]=State('off')
            self.assertEqual(self.c.activity(room),0.0)
            self.hass.states[entity]=State('unknown')
            self.assertIsNone(self.c.activity(room))
        room['activity_entity']=''
        self.hass.states['climate.room'].attributes['hvac_action']='heating'
        self.assertEqual(self.c.activity(room),1.0)

    async def test_climate_supply_water_uses_measured_attribute(self):
        self.c.settings['water_entity']='climate.panasonic_heat_pump_main_z1_temp'
        self.c.settings['water_reference']=32
        self.hass.states[self.c.settings['water_entity']]=State('heat',{'temperature':35,'current_temperature':28})
        with patch('thermal_pilot.coordinator.plan',return_value=None) as planner:
            await self.c._async_update_data()
        self.assertAlmostEqual(planner.call_args.args[7],(28-20)/(32-20))

    async def test_plan_filters_air_temperature_spikes_but_prefers_weather_forecast(self):
        room_id = self.c.settings['rooms'][0]['id']
        self.c.forecast_type = 'hourly'
        forecast = [{'datetime': (now + timedelta(minutes=30)).isoformat(), 'temperature': -8}]
        with (patch.object(self.c, 'get_forecast', return_value=forecast),
              patch('thermal_pilot.coordinator.plan', return_value=None) as planner):
            for minute, inside, outside in ((0, 20, -10), (5, 20.1, -11), (10, 22, 2), (11, 22, 2)):
                self.hass.states['sensor.room'].state = str(inside)
                self.hass.states['sensor.out'].state = str(outside)
                with patch('thermal_pilot.coordinator.dt_util.utcnow',
                           return_value=now + timedelta(minutes=minute)):
                    data = await self.c._async_update_data()

        self.assertEqual(planner.call_args.args[2], 20.1)
        self.assertEqual(planner.call_args.args[3][0], -10)
        self.assertIn(-8, planner.call_args.args[3])
        self.assertEqual(data['rooms'][room_id]['temperature'], 22)
        self.assertEqual(data['outdoor'], 2)
        latest = self.c.history_db.read(0)[-1]
        self.assertEqual(latest['temperature'], 22)
        self.assertEqual(latest['outdoor'], 2)

    async def test_air_filter_tracks_sustained_change_and_lets_room_limits_through(self):
        with patch('thermal_pilot.coordinator.plan', return_value=None) as planner:
            for minute, inside, outside in ((0, 20, -10), (5, 20, -10), (10, 18, -10),
                                             (15, 21, -6), (20, 21, -6), (25, 21, -6)):
                self.hass.states['sensor.room'].state = str(inside)
                self.hass.states['sensor.out'].state = str(outside)
                with patch('thermal_pilot.coordinator.dt_util.utcnow',
                           return_value=now + timedelta(minutes=minute)):
                    await self.c._async_update_data()
            # The cold reading crossed the minimum and must reach the planner.
            self.assertEqual(planner.call_args_list[2].args[2], 18)
            self.assertEqual(planner.call_args.args[2], 21)
            self.assertEqual(planner.call_args.args[3][0], -6)

            self.c.settings['outdoor_entity'] = 'sensor.replacement_outdoor'
            self.hass.states['sensor.replacement_outdoor'] = State('-4')
            self.hass.states['sensor.room'].state = 'unavailable'
            planner.reset_mock()
            with patch('thermal_pilot.coordinator.dt_util.utcnow',
                       return_value=now + timedelta(minutes=26)):
                await self.c._async_update_data()
            planner.assert_not_called()

            self.hass.states['sensor.room'].state = '19.5'
            with patch('thermal_pilot.coordinator.dt_util.utcnow',
                       return_value=now + timedelta(minutes=27)):
                await self.c._async_update_data()
            self.assertEqual(planner.call_args.args[2], 19.5)
            self.assertEqual(planner.call_args.args[3][0], -4)

    async def test_global_thermal_parameters_override_legacy_room_values(self):
        room=self.c.settings['rooms'][0]
        room.update(lag_hours=10,curve_warm_temp=10,curve_cold_temp=-30,water_reference=45,design_room_temp=25)
        self.c.settings.update(lag_hours=2,curve_warm_temp=0,curve_cold_temp=-18,water_reference=32)
        with patch('thermal_pilot.coordinator.plan',return_value=None) as planner:
            await self.c._async_update_data()
        effective=planner.call_args.args[0]
        for key in ('lag_hours','curve_warm_temp','curve_cold_temp','water_reference'):
            self.assertEqual(effective[key],self.c.settings[key])
        expected_room={**effective,'baseline':20}
        from thermal_pilot.model import initial_model
        self.assertEqual(self.c.models[room['id']]['base_gain'],initial_model(expected_room)['base_gain'])
    async def test_passive_stops_plans_and_history(self):
        self.c.settings['heating_enabled']=False
        result=await self.c._async_update_data()
        self.assertFalse(result['heating_active']);self.assertEqual(result['rooms'],{})
        self.assertEqual(self.c.history_db.size()['rows'],0)
    async def test_summer_target_opt_in(self):
        self.c.settings.update(heating_enabled=False,apply_season_setpoints=True,summer_setpoint=10)
        self.hass.config.latitude=60.9
        self.hass.states['sensor.out'].state='12'
        with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=now.replace(month=6,day=1)):
            await self.c._async_update_data()
        self.hass.services.async_call.assert_awaited_once_with('climate','set_temperature',{'entity_id':'climate.room','temperature':10},blocking=True)
        with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=now.replace(month=6,day=1)):
            await self.c._async_update_data()
        self.assertEqual(self.hass.services.async_call.await_count,1)
    async def test_active_restores_room_target(self):
        self.c.settings.update(heating_enabled=False,apply_season_setpoints=True)
        await self.c._async_update_data()
        self.c.settings['heating_enabled']=True
        await self.c._async_update_data()
        self.assertEqual(self.hass.services.async_call.await_args.args[2]['temperature'],20)
    async def test_legacy_helper_no_longer_blocks_operation(self):
        self.c.settings['activation_entity']='input_boolean.heating';self.hass.states['input_boolean.heating'].state='off'
        result=await self.c._async_update_data()
        self.assertTrue(result['heating_active']);self.assertEqual(self.c.history_db.size()['rows'],1)
    async def test_missing_room_sensor_suppresses_plan(self):
        self.hass.states.pop('sensor.room')
        result=await self.c._async_update_data()
        self.assertIsNone(next(iter(result['rooms'].values()))['plan'])
    async def test_missing_optional_water_preserves_plan_and_learning(self):
        await self.c._async_update_data()
        self.hass.states.pop('sensor.water')
        with patch('thermal_pilot.coordinator.dt_util.utcnow',return_value=now+timedelta(minutes=5)):
            result=await self.c._async_update_data()
        self.assertTrue(all(room['plan'] is not None for room in result['rooms'].values()))
        self.assertTrue(self.c.previous)
        self.assertTrue(all(row['water_factor']==1 for row in self.c.previous.values()))
        self.assertEqual(self.c.history_db.size()['rows'],2)
        self.hass.services.async_call.assert_not_awaited()

    async def test_plan_uses_recent_median_when_supply_dips_after_restart(self):
        from thermal_pilot.model import plan

        for minute, supply in ((0, 31), (5, 32), (10, 31), (15, 30), (20, 31)):
            self.hass.states['sensor.water'].state = str(supply)
            with patch('thermal_pilot.coordinator.dt_util.utcnow',
                       return_value=now + timedelta(minutes=minute)):
                await self.c._async_update_data()

        entry = types.SimpleNamespace(entry_id='test', data=self.c.settings, options={})
        restarted = PilotCoordinator(self.hass, entry)
        restarted.store.saved = deepcopy(self.c.store.saved)
        self.hass.states['sensor.water'].state = '23'
        current = now + timedelta(minutes=25)
        with (patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=current),
              patch('thermal_pilot.coordinator.plan', wraps=plan) as planner):
            await restarted.load()
            result = await restarted._async_update_data()
        self.assertEqual(result['water'], 23)
        self.assertAlmostEqual(planner.call_args.args[7], (31 - 20) / (32 - 20))
        room_id = self.c.settings['rooms'][0]['id']
        latest = restarted.history_db.read(current.timestamp())[-1]
        self.assertEqual(latest['room_id'], room_id)
        self.assertEqual(latest['water'], 23)
        self.assertEqual(latest['water_factor'], .25)

        # The median follows a sustained change as older buckets expire.
        self.hass.states['sensor.water'].state = '28'
        with patch('thermal_pilot.coordinator.plan', wraps=plan) as planner:
            for minute in range(30, 86, 5):
                with patch('thermal_pilot.coordinator.dt_util.utcnow',
                           return_value=now + timedelta(minutes=minute)):
                    await restarted._async_update_data()
        self.assertAlmostEqual(planner.call_args.args[7], (28 - 20) / (32 - 20))

        # A replacement sensor should never use the previous source's history.
        restarted.settings['water_entity'] = 'sensor.replacement_water'
        self.hass.states['sensor.replacement_water'] = State('35')
        with (patch('thermal_pilot.coordinator.dt_util.utcnow', return_value=now + timedelta(minutes=90)),
              patch('thermal_pilot.coordinator.plan', wraps=plan) as planner):
            await restarted._async_update_data()
        self.assertAlmostEqual(planner.call_args.args[7], (35 - 20) / (32 - 20))

    async def test_hydronic_plan_survives_a_recorded_supply_dip_at_restart(self):
        from thermal_pilot.config import learning_fingerprint

        # Rounded observations from a floor-heated home's backup. Use relative
        # times and a simplified tariff, since the original forecast is absent.
        supply_history = [31, 31, 32, 31, 31, 31, 31, 31, 31, 31, 31, 31,
                          31, 32, 31, 32, 31, 31, 30, 30, 29, 29, 33, 30]
        self.c.settings.update(
            house_heat_source='air_to_water', house_distribution='water_floor',
            start_offset_minutes=5, stop_offset_minutes=5, minimum_run_minutes=60,
            minimum=18, maximum=24, boost=1.5, pricing_mode='flexible',
        )
        room = self.c.settings['rooms'][0]
        room['baseline'] = 19
        self.hass.states['sensor.room'].state = '19.7'
        self.hass.states['sensor.out'].state = '-0.8'
        self.hass.states['sensor.price'].attributes['today'] = [26] * 32 + [18] * 24 + [50] * 40
        fingerprint = learning_fingerprint(room, self.c.settings)
        self.c.history_db.append([
            {
                'room_id': room['id'], 'time': (now - timedelta(minutes=5 * (24 - index))).timestamp(),
                'temperature': 19.7, 'outdoor': -0.8, 'water': supply, 'activity': None,
                'forecast_context': fingerprint,
            }
            for index, supply in enumerate(supply_history)
        ], (now - timedelta(days=1)).timestamp())
        entry = types.SimpleNamespace(entry_id='test', data=self.c.settings, options={})
        restarted = PilotCoordinator(self.hass, entry)
        restarted.store.saved = deepcopy(self.c.store.saved)
        self.hass.states['sensor.water'].state = '23'
        await restarted.load()

        result = await restarted._async_update_data()
        self.assertEqual(result['water'], 23)
        plan_after_dip = result['rooms'][room['id']]['plan']
        self.assertTrue(plan_after_dip['sessions'])
        observed = restarted.history_db.read(now.timestamp())[-1]
        self.assertEqual(observed['water'], 23)

        # Recalculate the same instant with the normal supply temperature. The
        # reading changes, but the saved history should yield the same plan.
        self.hass.states['sensor.water'].state = '31'
        reference = PilotCoordinator(self.hass, entry)
        reference.store.saved = deepcopy(self.c.store.saved)
        await reference.load()
        reference_plan = (await reference._async_update_data())['rooms'][room['id']]['plan']
        self.assertEqual(plan_after_dip['sessions'], reference_plan['sessions'])
        self.assertEqual([row['temperature'] for row in plan_after_dip['slots']],
                         [row['temperature'] for row in reference_plan['slots']])

    async def test_two_hour_water_median_stays_stable_through_forty_minute_dip(self):
        room = self.c.settings['rooms'][0]
        for minute in range(0, 120, 5):
            supply = 23 if minute >= 80 else 33
            planning_water = await self.c.planning_water_temperature(
                supply, [room], now + timedelta(minutes=minute),
            )
        self.assertEqual(planning_water, 33)
        for minute in range(120, 145, 5):
            planning_water = await self.c.planning_water_temperature(
                23, [room], now + timedelta(minutes=minute),
            )
        self.assertEqual(planning_water, 23)

    async def test_passive_transition_compacts(self):
        self.c.settings['season_archive_enabled']=False  # Removed legacy preference is ignored.
        await self.c._async_update_data()
        self.c.settings['heating_enabled']=False
        await self.c._async_update_data()
        self.assertEqual(len(self.c.history_db.summaries()),1)
    async def test_failed_season_write_is_retried(self):
        self.c.settings.update(heating_enabled=False,apply_season_setpoints=True)
        self.hass.services.async_call.side_effect=RuntimeError('offline')
        result=await self.c._async_update_data()
        self.assertTrue(any('failed' in w for w in result['warnings']))
        self.hass.services.async_call.side_effect=None
        await self.c._async_update_data()
        self.assertEqual(self.hass.services.async_call.await_count,2)

class GarageCoordinatorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.hass=Hass(self.temp.name)
        self.floor={**ROOM_DEFAULTS,'id':'11111111-1111-4111-8111-111111111111','name':'Floor room','thermostat':'climate.room','temperature_entity':'sensor.room'}
        self.garage={**ROOM_DEFAULTS,'id':'22222222-2222-4222-8222-222222222222','name':'Garage','thermostat':'climate.garage','temperature_entity':'sensor.garage','is_garage':True,'garage_heat_source':'air_to_air'}
        self.hass.states.update({'sensor.garage':State('4'),'climate.garage':State('fan_only',{'hvac_modes':['heat','fan_only','off'],'fan_modes':['low','high'],'swing_modes':['off','both'],'temperature':20,'min_temp':16,'max_temp':30,'hvac_action':'fan'})})
        entry=types.SimpleNamespace(entry_id='garage',data={**DEFAULTS,'price_entity':'sensor.price','outdoor_entity':'sensor.out','water_entity':'sensor.water','rooms':[self.floor]},options={})
        self.c=PilotCoordinator(self.hass,entry);await self.c.load()
    async def asyncTearDown(self):self.temp.cleanup()
    async def test_adding_garage_preserves_floor_model_and_uses_no_water_offsets(self):
        await self.c._async_update_data();fingerprint=deepcopy(self.c.config_fingerprint[self.floor['id']]);model=self.c.models[self.floor['id']];model['samples']=123
        self.c.settings['rooms'].append(self.garage)
        self.c.settings['apply_season_setpoints']=True
        data=await self.c._async_update_data()
        self.assertEqual(fingerprint,self.c.config_fingerprint[self.floor['id']]);self.assertIs(model,self.c.models[self.floor['id']]);self.assertEqual(model['samples'],123)
        garage=data['rooms'][self.garage['id']]
        self.assertEqual(garage['plan']['comfort_floor'],5);self.assertEqual(garage['pump_suggestion']['target'],16)
        self.assertEqual(self.c.previous[self.garage['id']]['water_factor'],1);self.assertIsNone(self.c.previous[self.garage['id']]['water'])
        self.assertFalse(any(call.args[2].get('entity_id')=='climate.garage' for call in self.hass.services.async_call.call_args_list))
    async def test_live_garage_ignores_missing_prices_and_has_separate_device_target(self):
        self.c.settings.update(rooms=[self.garage],price_entity='',simulation_enabled=False,live_control_confirmed=True)
        self.hass.states.pop('sensor.price')
        data=await self.c._async_update_data()
        self.assertFalse(data['source_status']['prices_required']);self.assertEqual(data['control']['mode'],'live')
        self.assertFalse(any('price' in w.lower() for w in data['warnings']))
        self.assertEqual(self.hass.services.async_call.call_args.args[1:3],('set_hvac_mode',{'entity_id':'climate.garage','hvac_mode':'heat'}))
        self.hass.states['climate.garage'].state='heat';self.c.data=data
        await self.c.update_command_state(now+timedelta(seconds=10))
        writes=[call for call in self.hass.services.async_call.call_args_list if call.args[1]=='set_temperature']
        self.assertEqual([call.args[2]['temperature'] for call in writes],[16])

    async def test_price_aware_garage_publishes_and_applies_a_pause_then_resumes(self):
        self.garage.update(garage_strategy='price_aware_limits', garage_minimum=7, garage_maximum=10)
        self.c.settings.update(rooms=[self.garage], simulation_enabled=False, live_control_confirmed=True)
        self.hass.states['sensor.garage'].state = '8.5'
        pump = self.hass.states['climate.garage']
        pump.state = 'heat'
        pump.attributes.update(hvac_action='heating', temperature=16)
        self.hass.states['sensor.price'].attributes['today'] = [40] * 4 + [12] * 92
        data = await self.c._async_update_data()
        garage = data['rooms'][self.garage['id']]
        self.assertTrue(data['source_status']['prices_required'])
        self.assertTrue(garage['plan']['slots'][0]['garage_price_pause'])
        self.assertEqual(garage['pump_suggestion']['mode'], 'fan_only')
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'], 'fan_only')

        pump.state = 'fan_only'
        self.c.data = data
        await self.c.update_command_state(now + timedelta(hours=1))
        suggestion = self.c.data['rooms'][self.garage['id']]['pump_suggestion']
        self.assertEqual(suggestion['mode'], 'heat')
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'], 'heat')

    async def test_garage_minimum_run_survives_replanning_until_the_deadline(self):
        self.garage.update(garage_strategy='price_aware_limits', garage_minimum=7, garage_maximum=10,
                           garage_minimum_run_minutes=30)
        self.c.settings.update(rooms=[self.garage], simulation_enabled=False, live_control_confirmed=True,
                               minimum_run_minutes=60)
        self.hass.states['sensor.garage'].state = '6.9'
        self.hass.states['sensor.price'].attributes['today'] = [40] * 4 + [12] * 92
        room_id = self.garage['id']
        self.c.data = await self.c._async_update_data()
        self.assertEqual(self.c.data['rooms'][room_id]['pump_suggestion']['mode'], 'heat')

        pump = self.hass.states['climate.garage']
        pump.state = 'heat'
        pump.attributes.update(hvac_action='heating', temperature=16)
        await self.c.update_command_state(now + timedelta(minutes=1))
        self.hass.states['sensor.garage'].state = '8.5'
        with patch.object(dt, 'utcnow', return_value=now + timedelta(minutes=15)):
            data = await self.c._async_update_data()
        self.assertTrue(data['rooms'][room_id]['plan']['slots'][0]['heat'])
        self.assertEqual(data['rooms'][room_id]['pump_suggestion']['mode'], 'heat')

        with patch.object(dt, 'utcnow', return_value=now + timedelta(minutes=31)):
            data = await self.c._async_update_data()
        self.assertTrue(data['rooms'][room_id]['plan']['slots'][0]['garage_price_pause'])
        self.assertEqual(data['rooms'][room_id]['pump_suggestion']['mode'], 'fan_only')
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'], 'fan_only')

    async def test_simulation_and_relinquish_are_separate_from_floor_targets(self):
        self.c.settings.update(rooms=[self.garage],price_entity='')
        await self.c._async_update_data();self.hass.services.async_call.assert_not_awaited()
        self.c.settings.update(simulation_enabled=False,live_control_confirmed=True)
        await self.c._async_update_data()
        self.hass.states['climate.garage'].state='heat';self.hass.services.async_call.reset_mock()
        self.c.settings['simulation_enabled']=True
        await self.c._async_update_data()
        self.assertEqual([call.args[1] for call in self.hass.services.async_call.call_args_list],['set_hvac_mode'])
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'],'fan_only')
        self.hass.services.async_call.reset_mock();await self.c._async_update_data();self.hass.services.async_call.assert_not_awaited()
    async def test_shared_zone_commands_only_one_climate_entity(self):
        from thermal_pilot.const import ZONE_DEFAULTS
        main={**self.garage,'is_garage':False,'baseline':20,'thermostat':'','heating_zone_id':'zone'}
        member={**self.floor,'thermostat':'','heating_zone_id':'zone'}
        zone={**ZONE_DEFAULTS,'id':'zone','name':'House pump','thermostat':'climate.garage','main_room_id':main['id'],'temperature_policy':'coldest','heating_enabled':True}
        self.hass.states['sensor.garage'].state='18'
        self.c.settings.update(rooms=[main,member],heating_zones=[zone],simulation_enabled=False,live_control_confirmed=True)
        data=await self.c._async_update_data()
        self.assertFalse(data['rooms'][member['id']].get('air_control'))
        self.assertIn('zone',data['zones'])
        writes=[call for call in self.hass.services.async_call.call_args_list if call.args[0]=='climate']
        self.assertEqual(len(writes),1);self.assertEqual(writes[0].args[2]['entity_id'],'climate.garage')
    async def test_release_retries_until_fan_only_is_reported(self):
        self.c.settings.update(rooms=[self.garage],price_entity='',simulation_enabled=False,live_control_confirmed=True)
        await self.c._async_update_data()
        self.hass.states['climate.garage'].state='heat';self.c.settings['simulation_enabled']=True
        self.hass.services.async_call.reset_mock()
        data=await self.c._async_update_data()
        self.assertIn('climate.garage',self.c.managed_rooms)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'],'fan_only')
        self.c.data=data
        await self.c.update_command_state(now+timedelta(seconds=60))
        self.assertEqual(self.hass.services.async_call.await_count,2)
        self.assertIn('climate.garage',self.c.managed_rooms)
        self.hass.states['climate.garage'].state='fan_only'
        await self.c.update_command_state(now+timedelta(seconds=70))
        self.assertNotIn('climate.garage',self.c.managed_rooms)

    async def test_zone_control_opt_in_and_release(self):
        from thermal_pilot.const import ZONE_DEFAULTS
        main={**self.garage,'is_garage':False,'baseline':20,'thermostat':'','heating_zone_id':'zone'}
        zone={**ZONE_DEFAULTS,'id':'zone','name':'House pump','thermostat':'climate.garage','main_room_id':main['id']}
        self.hass.states['sensor.garage'].state='18'
        self.c.settings.update(rooms=[main],heating_zones=[zone],simulation_enabled=False,live_control_confirmed=True)
        await self.c._async_update_data();self.hass.services.async_call.assert_not_awaited()
        zone['heating_enabled']=True
        await self.c._async_update_data();self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'],'heat')
        self.hass.states['climate.garage'].state='heat';zone['heating_enabled']=False
        self.hass.services.async_call.reset_mock();await self.c._async_update_data()
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'],'fan_only')
        self.hass.states['climate.garage'].state='fan_only'
        self.hass.services.async_call.reset_mock();await self.c._async_update_data()
        self.hass.services.async_call.assert_not_awaited()

    async def test_cooling_zone_has_no_heating_plan_and_excludes_cooling_learning(self):
        from thermal_pilot.const import ZONE_DEFAULTS
        from unittest.mock import patch
        main={**self.garage,'is_garage':False,'baseline':20,'thermostat':'','heating_zone_id':'zone'}
        zone={**ZONE_DEFAULTS,'id':'zone','name':'Summer pump','thermostat':'climate.garage','main_room_id':main['id'],'climate_mode':'cool','heating_enabled':True}
        self.hass.states['climate.garage'].attributes['hvac_modes']=['heat','cool','fan_only','off']
        self.hass.states['sensor.garage'].state='26'
        self.c.settings.update(rooms=[main],heating_zones=[zone],simulation_enabled=False,live_control_confirmed=True)
        with patch('thermal_pilot.coordinator.fallback_season',return_value={'summer':True,'days':{}}):
            data=await self.c._async_update_data()
            self.assertIsNone(data['zones']['zone']['plan'])
            self.assertIsNotNone(data['rooms'][main['id']]['plan'])
            self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'],'cool')
            self.hass.states['climate.garage'].state='cool'
            await self.c._async_update_data()
            self.assertTrue(self.c.previous[main['id']]['excluded'])

    async def test_cooling_zone_keeps_primary_heating_model_unchanged(self):
        from thermal_pilot.const import ZONE_DEFAULTS
        from thermal_pilot.model import heat_retention
        self.c.settings.update(rooms=[self.floor])
        await self.c._async_update_data()
        rid=self.floor['id'];model=self.c.models[rid]
        model.update(loss=.008,heated_hours=30,idle_hours=40,parameter_updates=12,xx=100,xy=20,gain=2)
        before=heat_retention(model)
        self.floor['heating_zone_id']='cool-zone'
        self.c.settings['heating_zones']=[{**ZONE_DEFAULTS,'id':'cool-zone','name':'Summer','thermostat':'climate.garage','main_room_id':rid,'climate_mode':'cool'}]
        await self.c._async_update_data()
        after=heat_retention(self.c.models[rid])
        self.assertEqual(after['drop_6h'],before['drop_6h'])
        self.assertEqual(after['hours_per_degree'],before['hours_per_degree'])
        self.assertTrue(after['updated'])
        self.assertEqual(self.c.models[rid]['xx'],100)
        self.assertEqual(self.c.models[rid]['heated_hours'],30)
        # A replacement room sensor preserves the existing model.
        self.hass.states['sensor.new_room']=State('20')
        self.floor['temperature_entity']='sensor.new_room'
        await self.c._async_update_data()
        self.assertIs(self.c.models[rid],model)
        self.assertEqual(self.c.models[rid]['loss'],.008)
        self.assertTrue(heat_retention(self.c.models[rid])['updated'])

    async def test_entity_replacements_keep_learning_and_resume_after_transition(self):
        self.hass.services.async_call.return_value={}
        from unittest.mock import patch
        from thermal_pilot.model import learn
        self.c.settings['rooms']=[self.floor]
        await self.c._async_update_data()
        rid=self.floor['id'];model=self.c.models[rid]
        model.update(loss=.008,gain=.42,samples=123,parameter_updates=7,
                     wind_loss=.001,wind_updates=5,wind_statistics={'retained':True},
                     solar_gain=.1,solar_updates=6,solar_statistics={'retained':True})
        for key,source in [('temperature_entity','sensor.new_room'),('thermostat','climate.new_room'),
                           ('activity_entity','binary_sensor.new_relay'),('outdoor_entity','sensor.new_out'),
                           ('wind_entity','sensor.new_wind'),('weather_entity','weather.new_home')]:
            proposed=deepcopy(self.c.settings)
            target=proposed['rooms'][0] if key in ('temperature_entity','thermostat','activity_entity') else proposed
            target[key]=source
            self.assertEqual(self.c.learning_changes(proposed),[],key)
            self.hass.states[source]=State('heat',{'temperature':20,'hvac_action':'idle','min_temp':5,'max_temp':35}) if key=='thermostat' else State('off' if key=='activity_entity' else '-10' if key=='outdoor_entity' else '20')
            previous=deepcopy(self.c.previous[rid]);previous['time']-=600
            self.c.previous[rid]=previous
            before=deepcopy(model);self.c.settings=proposed
            with patch('thermal_pilot.coordinator.learn',wraps=learn) as fit:
                await self.c._async_update_data()
                fit.assert_not_called()
            self.assertIs(self.c.models[rid],model)
            # Source tracking changes, but every learned value stays intact.
            for context_key in ('wind_source','solar_context'):
                if context_key in model:before[context_key]=deepcopy(model[context_key])
            self.assertEqual(model,before,key)
        # Simultaneous replacements are also compatible with stored fingerprints.
        proposed=deepcopy(self.c.settings);proposed['outdoor_entity']='sensor.final_out';proposed['rooms'][0]['thermostat']='climate.final_room'
        self.assertEqual(self.c.learning_changes(proposed),[])
        # Continue from the first observation of the new sources, with no reset.
        self.c.previous[rid]['time']-=600
        with patch('thermal_pilot.coordinator.learn',wraps=learn) as fit:
            await self.c._async_update_data()
            fit.assert_called_once()
        self.assertGreater(model['samples'],123)

    async def test_response_and_solar_setting_changes_preserve_all_learning(self):
        from unittest.mock import patch
        from thermal_pilot.model import learn
        self.c.settings['rooms']=[self.floor]
        await self.c._async_update_data()
        rid=self.floor['id'];model=self.c.models[rid]
        model.update(loss=.008,gain=.42,samples=123,parameter_updates=7,
                     solar_gain=.1,solar_updates=6,solar_statistics={'retained':True})
        for key,value in [('lag_hours',9),('curve_cold_temp',-25),('house_distribution','water_radiators'),
                          ('solar_direction','south'),('solar_exposure','shaded')]:
            proposed=deepcopy(self.c.settings)
            target=proposed['rooms'][0] if key.startswith('solar_') else proposed
            target[key]=value
            self.assertEqual(self.c.learning_changes(proposed),[])
            self.c.previous[rid]['time']-=600
            before=deepcopy(model);self.c.settings=proposed
            with patch('thermal_pilot.coordinator.learn',wraps=learn) as fit:
                await self.c._async_update_data()
                fit.assert_not_called()
            before['solar_context']=deepcopy(model['solar_context'])
            self.assertIs(self.c.models[rid],model)
            self.assertEqual(model,before,key)

    async def test_only_explicit_reset_removes_room_or_zone_learning(self):
        self.c.settings['rooms']=[self.floor]
        await self.c._async_update_data()
        rid=self.floor['id'];room_model=self.c.models[rid]
        rows=deepcopy(self.c.history_db.read(0))
        for key in ('zone:sample','zone:sample:member','zone:other'):
            self.c.models[key]={'samples':100};self.c.previous[key]={'time':now.timestamp()}
        self.c.reset_learning('zone:sample')
        self.assertNotIn('zone:sample',self.c.models)
        self.assertNotIn('zone:sample:member',self.c.models)
        self.assertNotIn('zone:sample:member',self.c.previous)
        self.assertIn('zone:other',self.c.models)
        self.assertIs(self.c.models[rid],room_model)
        self.c.reset_learning(rid)
        self.assertNotIn(rid,self.c.models);self.assertNotIn(rid,self.c.previous)
        self.assertEqual(self.c.history_db.read(0),rows)
        await self.c._async_update_data()
        self.assertIsNot(self.c.models[rid],room_model)
        self.assertEqual(self.c.models[rid]['samples'],0)

    async def test_water_sensor_switch_preserves_learning_and_skips_transition(self):
        self.c.settings['rooms']=[self.floor]
        await self.c._async_update_data()
        rid=self.floor['id'];model=self.c.models[rid]
        model.update(loss=.008,gain=.42,samples=123,parameter_updates=7)
        original=deepcopy(model)
        original_rows=len(self.c.history_db.read(0))
        for source in ('sensor.replacement_water','','sensor.water'):
            proposed=deepcopy(self.c.settings);proposed['water_entity']=source
            self.assertEqual(self.c.learning_changes(proposed),[])
            # Both sensor and response setting changes preserve learning.
            changed=deepcopy(proposed);changed['lag_hours']+=1
            self.assertEqual(self.c.learning_changes(changed),[])
            self.c.settings=proposed
            self.hass.states['sensor.replacement_water']=State('35')
            # If this interval were fitted, samples and statistics would change.
            self.c.previous[rid]={'time':now.timestamp()-600,'temperature':19,'outdoor':0,'activity':1,'water_factor':1}
            await self.c._async_update_data()
            self.assertIs(self.c.models[rid],model)
            self.assertEqual(model,original)
            self.assertEqual(self.c.config_fingerprint[rid][11],source)
            self.assertEqual(self.c.previous[rid]['time'],now.timestamp())
        self.assertGreaterEqual(len(self.c.history_db.read(0)),original_rows)

    async def test_settings_changes_do_not_request_or_mutate_learning_resets(self):
        from thermal_pilot.const import ZONE_DEFAULTS
        self.c.settings.update(rooms=[self.floor])
        await self.c._async_update_data()
        rid=self.floor['id'];self.c.models[rid].update(loss=.008,samples=100,parameter_updates=3)
        original=deepcopy(self.c.models)
        proposed=deepcopy(self.c.settings);proposed['rooms'][0]['name']='Renamed'
        self.assertEqual(self.c.learning_changes(proposed),[])
        proposed['rooms'][0]['heating_zone_id']='summer'
        proposed['heating_zones']=[{**ZONE_DEFAULTS,'id':'summer','name':'Summer','thermostat':'climate.garage','main_room_id':rid,'climate_mode':'cool'}]
        self.assertEqual(self.c.learning_changes(proposed),[])
        proposed['rooms'][0]['temperature_entity']='sensor.changed'
        self.assertEqual(self.c.learning_changes(proposed),[])
        proposed['lag_hours']+=1
        self.assertEqual(self.c.learning_changes(proposed),[])
        self.assertEqual(self.c.models,original)

    async def test_air_room_history_records_heat_cool_idle_and_mode_fallback(self):
        self.c.settings['rooms']=[self.garage]
        pump=self.hass.states['climate.garage']
        for action,expected in [('heating','heat'),('cooling','cool'),('idle',None),('fan',None)]:
            pump.state='heat';pump.attributes['hvac_action']=action
            await self.c._async_update_data()
            row=next(row for row in self.c.history_db.read(now.timestamp()-300) if row['room_id']==self.garage['id'])
            self.assertEqual(row['pump_mode'],expected)
            self.assertEqual(row['pump_basis'],'activity')
        pump.attributes.pop('hvac_action');pump.state='cool'
        await self.c._async_update_data()
        row=next(row for row in self.c.history_db.read(now.timestamp()-300) if row['room_id']==self.garage['id'])
        self.assertEqual((row['pump_mode'],row['pump_basis']),('cool','operating_mode'))

    async def test_zone_history_uses_activity_and_records_even_when_control_disabled(self):
        from thermal_pilot.const import ZONE_DEFAULTS
        self.c.settings['heating_zones']=[{**ZONE_DEFAULTS,'id':'observed','name':'Observed pump','thermostat':'climate.garage','heating_enabled':False}]
        pump=self.hass.states['climate.garage'];pump.state='cool';pump.attributes['hvac_action']='idle'
        self.assertIsNone(self.c.zone_observations(now)[0]['zone_mode'])
        pump.attributes['hvac_action']='cooling'
        self.assertEqual(self.c.zone_observations(now)[0]['zone_mode'],'cool')
        pump.attributes.pop('hvac_action');pump.state='heat'
        row=self.c.zone_observations(now)[0]
        self.assertEqual((row['zone_mode'],row['zone_basis']),('heat','operating_mode'))
        pump.state='unavailable';self.assertIsNone(self.c.zone_observations(now)[0]['zone_mode'])
        await self.c._async_update_data()
        rows=self.c.history_db.read(now.timestamp()-300)
        self.assertTrue(any(row.get('zone_id')=='observed' for row in rows))

    async def test_initial_garage_prior_is_four_hours_and_fitted_loss_is_preserved(self):
        from thermal_pilot.model import initial_model,heat_retention
        fresh=initial_model(self.garage)
        self.assertEqual(heat_retention(fresh)['hours_per_degree'],4)
        self.assertFalse(heat_retention(fresh)['updated'])
        self.c.settings['rooms']=[self.garage]
        await self.c._async_update_data()
        rid=self.garage['id'];model=self.c.models[rid]
        model.update(loss=.007,samples=200,heated_hours=20,idle_hours=30,parameter_updates=0)
        await self.c._async_update_data()
        self.assertEqual(heat_retention(self.c.models[rid])['hours_per_degree'],4)
        self.assertFalse(heat_retention(self.c.models[rid])['updated'])
        self.assertEqual(self.c.models[rid]['samples'],200)
        model.update(loss=.012,parameter_updates=3)
        await self.c._async_update_data()
        self.assertEqual(self.c.models[rid]['loss'],.012)

    async def test_construction_reference_changes_badge_context_without_resetting_room_model(self):
        from thermal_pilot.const import HOUSE_COOLING_REFERENCES
        from thermal_pilot.model import heat_retention,initial_model,cooling_reference
        self.c.settings['rooms']=[self.floor]
        await self.c._async_update_data()
        rid=self.floor['id'];model=self.c.models[rid]
        model.update(loss=.008,parameter_updates=3,heated_hours=30,idle_hours=40)
        original=heat_retention(model)
        proposed=deepcopy(self.c.settings);proposed['house_construction']='wooden_detached'
        self.assertEqual(self.c.learning_changes(proposed),[])
        self.c.settings=proposed
        data=await self.c._async_update_data()
        self.assertIs(self.c.models[rid],model)
        self.assertEqual(data['rooms'][rid]['heat_retention']['drop_6h'],original['drop_6h'])
        self.assertAlmostEqual(data['rooms'][rid]['heat_retention']['reference_hours'],2.12,places=2)
        self.assertEqual(data['rooms'][rid]['heat_retention']['reference_type'],'wooden_detached')
        for kind in HOUSE_COOLING_REFERENCES:
            room={**self.floor,'house_construction':kind}
            self.assertAlmostEqual(heat_retention(initial_model(room))['hours_per_degree'],round(cooling_reference(room)['reference_hours'],2))
            self.assertFalse(heat_retention(initial_model(room))['updated'])
        # Garage metadata is separate and never borrows an occupied-house reference.
        for kind in ['unknown','timber_frame','masonry','lightweight_metal']:
            garage={**self.garage,'garage_construction':kind,'house_construction':'heavy_masonry_apartment'}
            self.assertIsNone(cooling_reference(garage))
            self.assertEqual(heat_retention(initial_model(garage))['hours_per_degree'],4)

    async def test_cooling_only_secondary_zone_preserves_live_winter_floor_heating(self):
        from thermal_pilot.const import ZONE_DEFAULTS
        from thermal_pilot.config import resolved_rooms, learning_fingerprint
        rid=self.floor['id']
        await self.c._async_update_data()
        fingerprint=learning_fingerprint(self.floor,self.c.settings)
        model=self.c.models[rid];model.update(loss=.008,samples=100,heated_hours=20,idle_hours=30,parameter_updates=4)
        self.floor['heating_zone_id']='summer'
        self.c.settings.update(rooms=[self.floor],heating_zones=[{**ZONE_DEFAULTS,'id':'summer','name':'Summer cooling','thermostat':'climate.garage','main_room_id':rid,'climate_mode':'cool','heating_enabled':True}],simulation_enabled=False,live_control_confirmed=True)
        self.hass.states['climate.garage'].state='off'
        self.hass.states['sensor.room'].state='18'
        self.hass.states['climate.room'].attributes['temperature']=18
        result=await self.c._async_update_data()
        self.assertEqual(resolved_rooms(self.c.settings)[0]['thermostat'],'climate.room')
        self.assertEqual(self.c.config_fingerprint[rid],fingerprint)
        self.assertIs(self.c.models[rid],model)
        self.assertEqual(model['samples'],100)
        self.assertFalse(result['rooms'][rid]['air_control'])
        self.assertIsNotNone(result['rooms'][rid]['plan'])
        self.assertNotIn('pump_suggestion',result['rooms'][rid])
        self.assertIsNone(result['zones']['summer']['plan'])
        self.assertEqual(result['zones']['summer']['pump_suggestion']['mode'],'off')
        writes=[call.args[2] for call in self.hass.services.async_call.call_args_list]
        self.assertTrue(any(write['entity_id']=='climate.room' and write.get('temperature',0)>18 for write in writes))
        self.assertFalse(any(write['entity_id']=='climate.garage' and write.get('hvac_mode')!='off' for write in writes))
        self.assertIsNotNone(self.c.previous[rid]['water'])
        self.assertEqual(self.c.previous['zone:summer']['water_factor'],1)

    async def test_secondary_tariff_zone_has_own_plan_model_and_sensor_aggregation(self):
        from thermal_pilot.const import ZONE_DEFAULTS
        rid=self.floor['id'];self.floor['heating_zone_id']='secondary'
        other={**self.floor,'id':'33333333-3333-4333-8333-333333333333','name':'Other','thermostat':'climate.other','temperature_entity':'sensor.other'}
        self.hass.states['climate.other']=State('heat',{'temperature':20,'hvac_action':'idle','min_temp':5,'max_temp':35})
        self.hass.states['sensor.other']=State('18')
        self.c.settings.update(rooms=[self.floor,other],heating_zones=[{**ZONE_DEFAULTS,'id':'secondary','name':'Secondary','thermostat':'climate.garage','main_room_id':rid,'temperature_policy':'average','heating_strategy':'tariff'}])
        result=await self.c._async_update_data()
        self.assertEqual(result['zones']['secondary']['temperature'],19)
        self.assertTrue(result['zones']['secondary']['plan']['air_control'])
        self.assertFalse(result['rooms'][rid]['air_control'])
        self.assertIsNot(result['zones']['secondary']['plan'],result['rooms'][rid]['plan'])
        self.assertIn('zone:secondary',self.c.models)
        self.assertNotIn('zone:secondary',result['rooms'])
        self.assertFalse(any(row['room_id'].startswith('zone:') and not row.get('zone_id') for row in self.c.history_db.read(now.timestamp()-300)))

    async def test_legacy_zone_override_migrates_without_discarding_retained_model(self):
        from thermal_pilot.const import ZONE_DEFAULTS
        from thermal_pilot.config import learning_fingerprint
        rid=self.floor['id'];self.floor['heating_zone_id']='summer'
        self.c.settings['rooms']=[self.floor]
        self.c.settings['heating_zones']=[{**ZONE_DEFAULTS,'id':'summer','thermostat':'climate.garage','main_room_id':rid,'climate_mode':'cool'}]
        old_room={**self.floor,'thermostat':'climate.garage','heat_control':'air_to_air','secondary_zone':True}
        self.c.config_fingerprint[rid]=learning_fingerprint(old_room,self.c.settings)
        from thermal_pilot.model import initial_model
        retained=initial_model(self.floor);retained.update(loss=.008,samples=120,heated_hours=20,idle_hours=30,parameter_updates=5)
        self.c.models[rid]=retained
        await self.c._async_update_data()
        self.assertIs(self.c.models[rid],retained)
        self.assertEqual(retained['loss'],.008)
        self.assertEqual(retained['samples'],120)
        self.assertEqual(self.c.config_fingerprint[rid][0],'climate.room')

class ChartTemperatureTests(unittest.IsolatedAsyncioTestCase):
    async def test_chart_uses_current_sensors_and_the_control_zone_temperature_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            hass=Hass(directory)
            hass.states.update({'sensor.room':State('20.7'),'sensor.second':State('18.2'),'sensor.garage':State('7.5')})
            first={**ROOM_DEFAULTS,'id':'first','name':'Kitchen','thermostat':'climate.room','temperature_entity':'sensor.room','heating_zone_id':'zone'}
            second={**ROOM_DEFAULTS,'id':'second','name':'Bedroom','thermostat':'climate.second','temperature_entity':'sensor.second','heating_zone_id':'zone'}
            garage={**ROOM_DEFAULTS,'id':'garage','name':'Garage','thermostat':'climate.garage','temperature_entity':'sensor.garage','is_garage':True,'garage_heat_source':'air_to_air'}
            from thermal_pilot.const import ZONE_DEFAULTS
            zone={**ZONE_DEFAULTS,'id':'zone','name':'Heat pump','thermostat':'climate.zone','main_room_id':'first','temperature_policy':'main','climate_mode':'cool','heating_enabled':False}
            entry=types.SimpleNamespace(entry_id='chart',data={**DEFAULTS,'rooms':[first,second,garage],'heating_zones':[zone],'heating_enabled':False},options={})
            coordinator=PilotCoordinator(hass,entry)
            self.assertEqual(coordinator.chart_temperatures()['rooms'],{'first':20.7,'second':18.2,'garage':7.5})
            for policy,expected in [('main',20.7),('average',19.45),('coldest',18.2)]:
                coordinator.settings['heating_zones'][0]['temperature_policy']=policy
                self.assertAlmostEqual(coordinator.chart_temperatures()['zones']['zone'],expected)
            coordinator.settings['heating_zones'][0].update(temperature_policy='main',main_room_id='second')
            self.assertEqual(coordinator.chart_temperatures()['zones']['zone'],18.2)
            hass.states['sensor.room']=State('unavailable')
            self.assertIsNone(coordinator.chart_temperatures()['rooms']['first'])
            self.assertIsNone(coordinator.chart_temperatures()['zones']['zone'])
            self.assertEqual(coordinator.chart_temperatures()['rooms']['garage'],7.5)
            hass.states.update({'climate.room':State('heat',{'temperature':21}),
                                'climate.second':State('heat',{'temperature':19}),
                                'climate.zone':State('cool',{'temperature':24}),
                                'climate.garage':State('off',{'temperature':7.5})})
            self.assertEqual(coordinator.chart_temperatures()['targets'],{'rooms':{'first':21,'second':19,'garage':7.5},'zones':{'zone':24}})
            hass.states['climate.zone']=State('unavailable',{'temperature':24})
            self.assertIsNone(coordinator.chart_temperatures()['targets']['zones']['zone'])
            hass.states['climate.room']=State('heat',{})
            self.assertIsNone(coordinator.chart_temperatures()['targets']['rooms']['first'])

