"""Capability-aware garage and zone control; services are test doubles."""
import sys,types,unittest
from pathlib import Path
from copy import deepcopy
from unittest.mock import AsyncMock
ROOT=Path(__file__).resolve().parents[1]/'custom_components/thermal_pilot'
pkg=types.ModuleType('thermal_pilot');pkg.__path__=[str(ROOT)];sys.modules.setdefault('thermal_pilot',pkg)
from thermal_pilot.const import DEFAULTS,ROOM_DEFAULTS,ZONE_DEFAULTS
from thermal_pilot.config import validate,room_settings,resolved_rooms,zone_rooms,stored_settings
from thermal_pilot.air_control import AirHeatPumpControl,zone_temperature

def state(value,attrs=None):return types.SimpleNamespace(state=value,attributes=attrs or {})
class AirTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.room={**ROOM_DEFAULTS,'id':'00000000-0000-4000-8000-000000000001','name':'Garage','is_garage':True,'garage_heat_source':'air_to_air','thermostat':'climate.garage','temperature_entity':'sensor.garage','garage_fan_heat':'high','garage_fan_idle':'low','garage_fan_presence':'medium','garage_swing':'both'}
        self.settings={**deepcopy(DEFAULTS),'outdoor_entity':'sensor.out','rooms':[self.room]}
        self.pump=state('fan_only',{'hvac_modes':['heat','fan_only','off'],'fan_modes':['low','medium','high'],'swing_modes':['off','both'],'temperature':16,'min_temp':16,'max_temp':30,'fan_mode':'low','swing_mode':'off'})
        self.hass=types.SimpleNamespace(states={'climate.garage':self.pump,'sensor.garage':state('6'),'sensor.out':state('-2')},services=types.SimpleNamespace(async_call=AsyncMock()))
        self.control=AirHeatPumpControl(self.hass)
    def intent(self,now=0,**kw):return self.control.intent(self.room,self.settings,now,**kw)
    def test_setpoint_control_keeps_heat_selected_during_schedule_and_fallback(self):
        self.room.update(is_garage=False, heat_control='air_to_air', baseline=21)
        self.settings.update(air_use_fan_only=False, air_fan_heat='high', air_swing='both',
                             air_fan_idle='low', air_swing_idle='off')
        self.hass.states['sensor.garage'].state = '21'
        for mode, target, fan, swing in (
            ('boost', 22.5, 'high', 'both'),
            ('normal', 21, 'low', 'off'),
            ('reduced', 20, 'low', 'off'),
            ('normal', 21, 'low', 'off'),
        ):
            with self.subTest(mode=mode, target=target):
                intent = self.intent(planned={'mode': mode, 'heat': mode == 'boost', 'setpoint': target})
                self.assertEqual((intent['mode'], intent['target']), ('heat', target))
                self.assertEqual((intent['fan'], intent['swing']), (fan, swing))
        self.hass.states['sensor.out'].state = 'unavailable'
        intent = self.intent(planned={'mode': 'boost', 'heat': True, 'setpoint': 22.5})
        self.assertEqual((intent['target'], intent['fan'], intent['swing']), (21, 'low', 'off'))
        self.assertEqual(self.intent(release=True)['mode'], 'heat')
        self.assertEqual(self.intent(enabled=False)['mode'], 'heat')

    def test_shared_pump_options_follow_heating_and_fan_only_standby(self):
        self.room.update(is_garage=False, heat_control='air_to_air', baseline=21)
        self.settings.update(air_use_fan_only=True, air_fan_heat='high', air_swing='both',
                             air_fan_idle='low', air_swing_idle='off')
        self.hass.states['sensor.garage'].state = '21'
        intent = self.intent(planned={'heat': False, 'setpoint': 20})
        self.assertEqual((intent['mode'], intent['fan'], intent['swing']), ('fan_only', 'low', 'off'))
        intent = self.intent(planned={'heat': True, 'setpoint': 22})
        self.assertEqual((intent['mode'], intent['fan'], intent['swing']), ('heat', 'high', 'both'))

    def test_independent_pump_settings_drive_planning_and_control(self):
        self.room.update(is_garage=False, heat_control='air_to_air', baseline=21)
        self.settings.update(air_use_fan_only=False, air_minimum=17, air_maximum=22,
                             air_boost=0.5, air_setback=-3, minimum=19, maximum=23)
        self.hass.states['sensor.garage'].state = '20'
        planned_room = room_settings(self.room, self.settings)
        self.assertEqual(tuple(planned_room[key] for key in ('minimum', 'maximum', 'boost', 'setback')),
                         (17, 22, 0.5, -3))
        main_room = room_settings({**self.room, 'heat_control': 'house'}, self.settings)
        self.assertEqual((main_room['minimum'], main_room['maximum']), (19, 23))
        self.assertEqual(self.intent(planned={'setpoint': 18})['target'], 18)
        self.room['solar_session'] = True
        self.assertEqual(self.intent()['target'], 21.5)
        self.hass.states['sensor.garage'].state = '22'
        self.assertEqual(self.intent()['target'], 18)
        self.settings['air_minimum'] = 23
        with self.assertRaisesRegex(ValueError, 'Heat pump: minimum'):
            validate(self.settings, self.hass)

    async def test_garage_setpoint_is_clamped_after_heat_acknowledgement(self):
        self.room['garage_use_fan_only'] = False
        self.pump.attributes.update(temperature=20, min_temp=0, max_temp=1)
        intents = {self.room['id']: self.intent()}
        await self.control.apply([self.room], intents, 0, lambda: True)
        self.assertEqual(self.hass.services.async_call.await_args.args[2]['hvac_mode'], 'heat')
        self.pump.state = 'heat'
        self.pump.attributes.update(min_temp=16, max_temp=30)
        errors = await self.control.apply([self.room], intents, 10, lambda: True)
        self.assertEqual(self.hass.services.async_call.await_args.args[2]['temperature'], 16)
        self.assertEqual(self.control.results[self.room['id']]['target'], 16)
        self.assertIn('Using 16 °C', errors[0])

    def test_setpoint_garage_retains_door_pause(self):
        self.room.update(garage_use_fan_only=False, garage_door_entities=['binary_sensor.door'])
        self.hass.states['binary_sensor.door'] = state('off')
        self.pump.state = 'heat'
        self.pump.attributes['hvac_action'] = 'heating'
        self.assertEqual(self.intent(0)['mode'], 'heat')
        self.hass.states['binary_sensor.door'].state = 'on'
        self.assertEqual(self.intent(1)['mode'], 'heat')
        self.assertEqual(self.intent(61)['mode'], 'fan_only')
        self.hass.states['binary_sensor.door'].state = 'off'
        self.assertEqual(self.intent(62)['mode'], 'heat')

    def test_setpoint_garage_without_door_sensors_can_use_heat_only_device(self):
        self.room['garage_use_fan_only'] = False
        self.pump.attributes['hvac_modes'] = ['heat']
        self.pump.state = 'heat'
        self.pump.attributes['min_temp'] = 18  # Saved fan-only mode used 16 °C.
        result = validate(self.settings, self.hass)
        self.assertFalse(result['rooms'][0]['garage_use_fan_only'])

    async def test_hysteresis_and_warm_off(self):
        self.assertEqual(self.intent()['mode'],'fan_only')
        for value,expected in [('4.9','heat'),('8.9','heat'),('9','fan_only'),('6','fan_only')]:
            self.hass.states['sensor.garage'].state=value;self.assertEqual(self.intent()['mode'],expected)
        self.hass.states['sensor.out'].state='5';self.assertEqual(self.intent()['mode'],'fan_only')
        self.hass.states['sensor.out'].state='5.1';self.assertEqual(self.intent()['mode'],'off')
        self.hass.states['sensor.out'].state='unknown';self.assertEqual(self.intent()['mode'],'fan_only');self.assertTrue(self.intent()['errors'])
    async def test_tariff_preheating_upper_guard_and_no_price_fallback(self):
        self.room['garage_strategy']='tariff'
        self.assertEqual(self.intent(planned={'heat':True})['mode'],'heat')
        self.assertEqual(self.intent(planned=None)['mode'],'heat')
        self.hass.states['sensor.garage'].state='9';self.assertEqual(self.intent(planned={'heat':True})['mode'],'fan_only')
        self.room['garage_strategy']='temperature';self.hass.states['sensor.garage'].state='7'
        self.assertEqual(self.intent(planned={'heat':True})['mode'],'fan_only')

    async def test_garage_cycle_resumes_above_start_limit_after_door_pause(self):
        self.room.update(
            garage_minimum=7, garage_maximum=10, garage_heat_target=18,
            garage_door_entities=['binary_sensor.door'],
            garage_fan_heat='', garage_fan_idle='', garage_swing='',
        )
        door = self.hass.states['binary_sensor.door'] = state('off')
        sensor = self.hass.states['sensor.garage']
        sensor.state = '6.9'

        async def apply_intent(now, mode):
            intent = self.intent(now)
            self.assertEqual(intent['mode'], mode)
            await self.control.apply([self.room], {self.room['id']: intent}, now, lambda: True)

        await apply_intent(0, 'heat')
        self.pump.state = 'heat'
        self.pump.attributes.update(temperature=18, hvac_action='idle')
        sensor.state = '7'
        await apply_intent(10, 'heat')

        door.state = 'on'
        await apply_intent(20, 'heat')
        await apply_intent(80, 'fan_only')
        self.pump.state = 'fan_only'
        sensor.state = '7.5'
        await apply_intent(90, 'fan_only')

        door.state = 'off'
        await apply_intent(100, 'heat')
        self.pump.state = 'heat'
        sensor.state = '9.9'
        await apply_intent(110, 'heat')
        sensor.state = '10'
        await apply_intent(120, 'fan_only')
        self.pump.state = 'fan_only'
        sensor.state = '9.9'
        await apply_intent(130, 'fan_only')

        requested_modes = [
            call.args[2]['hvac_mode'] for call in self.hass.services.async_call.await_args_list
            if call.args[1] == 'set_hvac_mode'
        ]
        self.assertEqual(requested_modes, ['heat', 'fan_only', 'heat', 'fan_only'])

    def test_garage_at_seven_to_ten_degrees_recovers_cycle_from_live_pump_mode(self):
        # The garage uses a separate room sensor. The pump's own target is
        # 18 °C, and its compressor may briefly report idle while in Heat.
        self.room.update(garage_minimum=7, garage_maximum=10, garage_heat_target=18,
                         garage_use_fan_only=True, garage_strategy='temperature')
        self.hass.states['sensor.out'].state = '-6'
        sensor = self.hass.states['sensor.garage']
        sensor.state = '7'
        self.assertEqual(self.intent()['mode'], 'fan_only')
        sensor.state = '6.9'
        self.assertEqual(self.intent(300)['mode'], 'heat')

        self.pump.state = 'heat'
        self.pump.attributes.update(temperature=18, hvac_action='idle')
        self.control = AirHeatPumpControl(self.hass)
        for time, temperature in ((600, 7.1), (900, 8.8), (1200, 9.9)):
            with self.subTest(temperature=temperature):
                sensor.state = str(temperature)
                intent = self.intent(time)
                self.assertEqual(intent['mode'], 'heat')
                self.assertEqual(intent['target'], 18)

        sensor.state = '10'
        self.assertEqual(self.intent(1500)['mode'], 'fan_only')
        self.pump.state = 'fan_only'
        sensor.state = '9.9'
        self.assertEqual(self.intent(1800)['mode'], 'fan_only')

    def test_garage_door_pause_does_not_resume_after_reaching_upper_limit(self):
        self.room.update(garage_minimum=7, garage_maximum=10, garage_door_entities=['binary_sensor.door'])
        door = self.hass.states['binary_sensor.door'] = state('off')
        sensor = self.hass.states['sensor.garage']
        self.assertEqual(self.intent()['mode'], 'heat')
        door.state = 'on'
        self.assertEqual(self.intent(10)['mode'], 'heat')
        self.assertEqual(self.intent(70)['mode'], 'fan_only')
        sensor.state = '10'
        self.assertEqual(self.intent(80)['mode'], 'fan_only')
        door.state = 'off'
        sensor.state = '9.9'
        self.assertEqual(self.intent(90)['mode'], 'fan_only')

    def test_garage_minimum_run_setting_defaults_and_validates_whole_minutes(self):
        for minutes in (15, 20, 30, 120):
            self.room['garage_minimum_run_minutes'] = minutes
            self.assertEqual(validate(self.settings, self.hass)['rooms'][0]['garage_minimum_run_minutes'], minutes)
        for minutes in (14, 20.5, 121):
            self.room['garage_minimum_run_minutes'] = minutes
            with self.assertRaises(ValueError):
                validate(self.settings, self.hass)
        del self.room['garage_minimum_run_minutes']
        self.assertEqual(stored_settings(self.settings, {})['rooms'][0]['garage_minimum_run_minutes'], 15)

    def test_price_aware_garage_pauses_and_resumes_inside_its_limits(self):
        self.room.update(garage_strategy='price_aware_limits', garage_minimum=7, garage_maximum=10,
                         garage_minimum_run_minutes=30)
        self.assertEqual(validate(self.settings, self.hass)['rooms'][0]['garage_strategy'], 'price_aware_limits')
        expensive = {'garage_price_pause': True}
        sensor = self.hass.states['sensor.garage']
        for fan_only, standby, active_target in ((True, 'fan_only', 16), (False, 'heat', 10)):
            with self.subTest(fan_only=fan_only):
                self.control = AirHeatPumpControl(self.hass)
                self.room['garage_use_fan_only'] = fan_only
                idle_target = None if fan_only else 7
                sensor.state = '8'
                intent = self.intent()
                self.assertEqual((intent['mode'], intent['target']), (standby, idle_target))
                sensor.state = '6.9'
                intent = self.intent(planned=expensive)
                self.assertEqual((intent['mode'], intent['target']), ('heat', active_target))
                sensor.state = '8'
                intent = self.intent(1799, planned=expensive)
                self.assertEqual((intent['mode'], intent['target']), ('heat', active_target))
                self.assertEqual(self.control.garage_run_until(self.room), 1800)
                intent = self.intent(1800, planned=expensive)
                self.assertEqual((intent['mode'], intent['target']), (standby, idle_target))
                self.assertEqual(intent['reason'], 'Tariff standby')
                # Once the price plan expires, a new run gets a new minimum.
                self.assertEqual(self.intent(1810)['target'], active_target)
                self.assertEqual(self.control.garage_run_until(self.room), 3610)
                sensor.state = '10'
                intent = self.intent(1820)
                self.assertEqual((intent['mode'], intent['target']), (standby, idle_target))
                sensor.state = '9.9'
                self.assertEqual(self.intent(1830)['target'], idle_target)

    async def test_presence_fan_and_door_pause(self):
        self.room.update(garage_door_entities=['binary_sensor.door'],garage_presence_entities=['binary_sensor.presence'])
        self.hass.states.update({'binary_sensor.door':state('off'),'binary_sensor.presence':state('on')})
        self.hass.states['sensor.garage'].state='4'
        intent=self.intent();self.assertEqual((intent['mode'],intent['target'],intent['fan']),('heat',16,'medium'))
        self.hass.states['binary_sensor.door'].state='on'
        self.assertEqual(self.intent(10)['mode'],'heat');self.assertEqual(self.intent(69)['mode'],'heat');self.assertEqual(self.intent(70)['mode'],'fan_only')
        self.hass.states['binary_sensor.door'].state='off';self.assertEqual(self.intent(71)['mode'],'heat')
    async def test_stage_and_countermand(self):
        self.hass.states['sensor.garage'].state='4';intent=self.intent()
        await self.control.apply([self.room],{self.room['id']:intent},0,lambda:True)
        self.assertEqual([c.args[1] for c in self.hass.services.async_call.call_args_list],['set_hvac_mode'])
        self.pump.state='heat'
        await self.control.apply([self.room],{self.room['id']:intent},5,lambda:True);self.assertEqual(self.hass.services.async_call.await_count,1)
        await self.control.apply([self.room],{self.room['id']:intent},10,lambda:True)
        self.assertEqual([c.args[1] for c in self.hass.services.async_call.call_args_list],['set_hvac_mode','set_temperature'])
        await self.control.apply([self.room],{self.room['id']:intent},20,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_fan_mode')
        await self.control.apply([self.room],{self.room['id']:intent},30,lambda:True)
        self.assertEqual(self.hass.services.async_call.await_count,3) # fan still not acknowledged
        self.pump.attributes['fan_mode']='high'
        await self.control.apply([self.room],{self.room['id']:intent},40,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_swing_mode')
        self.hass.states['sensor.garage'].state='9'
        await self.control.apply([self.room],{self.room['id']:self.intent(41)},41,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'],'fan_only')
        self.assertNotIn(self.room['thermostat'],self.control.ready)
    async def test_unsupported_and_disabled_never_write(self):
        self.hass.states['sensor.garage'].state='4';intent=self.intent()
        await self.control.apply([self.room],{self.room['id']:intent},0,lambda:False);self.hass.services.async_call.assert_not_awaited()
        self.pump.attributes['swing_modes']=['off']
        self.assertTrue(await self.control.apply([self.room],{self.room['id']:intent},1,lambda:True));self.hass.services.async_call.assert_not_awaited()
    async def test_permission_rechecked_between_writes(self):
        self.pump.state='heat';self.pump.attributes['temperature']=20;self.hass.states['sensor.garage'].state='4';allowed=[True]
        async def write(*args,**kwargs):allowed[0]=False
        self.hass.services.async_call.side_effect=write
        await self.control.apply([self.room],{self.room['id']:self.intent()},0,lambda:allowed[0])
        self.assertEqual(self.hass.services.async_call.await_count,1)
    def test_garage_5_to_9_with_16_device_target_and_no_required_prices(self):
        result=validate(self.settings,self.hass);effective=room_settings(result['rooms'][0],result)
        self.assertEqual((effective['minimum'],effective['maximum'],effective['lag_hours']),(5,9,10/60));self.assertEqual(result['rooms'][0]['baseline'],20)
        self.assertEqual((result['minimum'],result['maximum']),(19,23));self.assertEqual(result['price_entity'],'')
        self.room['garage_minimum']=9
        with self.assertRaises(ValueError):validate(self.settings,self.hass)
    def test_zone_policies_guard_and_missing_member(self):
        main={**self.room,'is_garage':False,'heat_control':'air_to_air'};member={**ROOM_DEFAULTS,'id':'two','name':'Second','thermostat':'climate.garage','temperature_entity':'sensor.second','heat_control':'zone_member'}
        settings={**self.settings,'rooms':[main,member]};self.hass.states['sensor.garage'].state='20';self.hass.states['sensor.second']=state('18')
        for policy,expected in [('main',20),('average',19),('coldest',18)]:
            settings['air_zone_temperature']=policy;self.assertEqual(zone_temperature(self.hass,main,settings),(expected,False))
        self.hass.states['sensor.second'].state='23';self.assertTrue(zone_temperature(self.hass,main,settings)[1])
        self.hass.states['sensor.second'].state='unknown';self.assertEqual(zone_temperature(self.hass,main,settings),(None,False))

    def test_garage_warm_weather_decision_uses_celsius_outdoor_temperature(self):
        for unit, cold, warm in [('°C', 0, 6), ('°F', 32, 42.8), ('K', 273.15, 279.15)]:
            with self.subTest(unit=unit):
                self.hass.states['sensor.garage'] = state('4')
                self.hass.states['sensor.out'] = state(str(cold), {'unit_of_measurement': unit})
                self.assertEqual(self.intent()['mode'], 'heat')
                self.hass.states['sensor.out'].state = str(warm)
                self.assertEqual(self.intent()['mode'], 'off')
        self.hass.states['sensor.out'] = state('0', {'unit_of_measurement': 'unsupported'})
        intent = self.intent()
        self.assertEqual(intent['mode'], 'fan_only')
        self.assertTrue(intent['errors'])

    def test_shared_zone_lower_guard_uses_celsius_member_temperature(self):
        self.room.update(is_garage=False, heat_control='air_to_air')
        self.hass.states['sensor.garage'] = state('21')
        self.settings['rooms'].append({
            **ROOM_DEFAULTS, 'id': 'member', 'temperature_entity': 'sensor.member',
            'thermostat': self.room['thermostat'], 'heat_control': 'zone_member',
        })
        for unit, cold, limit in [('°C', 18, 19), ('°F', 64.4, 66.2), ('K', 291.15, 292.15)]:
            with self.subTest(unit=unit):
                self.hass.states['sensor.member'] = state(str(cold), {'unit_of_measurement': unit})
                self.assertEqual(self.intent(planned={'heat': False, 'setpoint': 20})['mode'], 'heat')
                self.hass.states['sensor.member'].state = str(limit)
                self.assertEqual(self.intent(planned={'heat': False, 'setpoint': 20})['mode'], 'fan_only')

    def test_zones_have_one_secondary_controller_and_preserve_primary_thermostats(self):
        main={**self.room,'is_garage':False,'heat_control':'house','heating_zone_id':'00000000-0000-4000-8000-000000000003','thermostat':'climate.floor1'}
        second={**main,'id':'00000000-0000-4000-8000-000000000002','name':'Second','temperature_entity':'sensor.second','thermostat':'climate.floor2'}
        self.hass.states['sensor.second']=state('20')
        self.hass.states['climate.floor1']=state('heat',{'min_temp':5,'max_temp':35})
        self.hass.states['climate.floor2']=state('heat',{'min_temp':5,'max_temp':35})
        zone={**ZONE_DEFAULTS,'id':main['heating_zone_id'],'name':'House pump','thermostat':'climate.garage','main_room_id':main['id']}
        settings={**self.settings,'price_entity':'sensor.price','rooms':[main,second],'heating_zones':[zone]};self.hass.states['sensor.price']=state('10',{'today':[10]*96})
        validated=validate(settings,self.hass)
        self.assertEqual([r['thermostat'] for r in resolved_rooms(validated)],['climate.floor1','climate.floor2'])
        self.assertEqual([r['heat_control'] for r in zone_rooms(validated)],['air_to_air','zone_member'])
        self.assertEqual(zone_rooms(validated)[0]['id'],'zone:'+zone['id'])
        zone['main_room_id']='bad'
        with self.assertRaises(ValueError):validate(settings,self.hass)
    def test_zone_airflow_overrides_use_device_options_and_preserve_shared_defaults(self):
        zone_id = '00000000-0000-4000-8000-000000000003'
        self.room.update(is_garage=False, heat_control='air_to_air', heating_zone_id=zone_id, baseline=21)
        self.hass.states['sensor.garage'].state = '21'
        self.pump.attributes['hvac_modes'].append('cool')
        zone = {
            'id': zone_id, 'name': 'House pump', 'thermostat': 'climate.garage',
            'main_room_id': self.room['id'], 'heating_enabled': True, 'climate_mode': 'both',
            'heating_strategy': 'tariff',
        }
        self.settings.update(heating_zones=[zone], air_fan_heat='high', air_swing='both',
                             air_fan_idle='medium', air_swing_idle='both',
                             air_fan_cool='medium', air_swing_cool='both')

        def zone_intent(plan):
            controller = zone_rooms(self.settings)[0]
            return self.control.intent(controller, self.settings, 0, planned=plan)

        heating = {'mode': 'boost', 'heat': True, 'setpoint': 22}
        standby = {'mode': 'normal', 'heat': False, 'setpoint': 21}
        saved = validate(self.settings, self.hass)
        self.assertFalse(saved['heating_zones'][0]['zone_airflow_override'])
        self.assertEqual((zone_intent(heating)['fan'], zone_intent(heating)['swing']), ('high', 'both'))
        self.assertEqual((zone_intent(standby)['fan'], zone_intent(standby)['swing']), ('medium', 'both'))

        zone.update(zone_airflow_override=True, air_fan_heat='medium', air_swing='off',
                    air_fan_idle='low', air_swing_idle='')
        self.settings['air_fan_heat'] = 'another_pump_only'
        saved = validate(self.settings, self.hass)
        self.assertEqual(stored_settings({}, saved)['heating_zones'][0]['air_fan_idle'], 'low')

        for fan_only in (True, False):
            with self.subTest(fan_only=fan_only):
                self.settings['air_use_fan_only'] = fan_only
                intent = zone_intent(heating)
                self.assertEqual((intent['mode'], intent['fan'], intent['swing']), ('heat', 'medium', 'off'))
                intent = zone_intent(standby)
                expected_mode = 'fan_only' if fan_only else 'heat'
                self.assertEqual((intent['mode'], intent['fan'], intent['swing']), (expected_mode, 'low', ''))

        controller = zone_rooms(self.settings)[0]
        idle = self.control.cooling_intent(controller, self.settings, 0, enabled=True)
        self.assertEqual((idle['mode'], idle['fan'], idle['swing']), ('fan_only', 'low', ''))
        self.hass.states['sensor.garage'].state = '26'
        active = self.control.cooling_intent(controller, self.settings, 0, enabled=True)
        self.assertEqual((active['mode'], active['fan'], active['swing']), ('cool', 'medium', 'both'))

        zone['air_fan_heat'] = 'unsupported'
        with self.assertRaisesRegex(ValueError, 'House pump: Heating fan speed'):
            validate(self.settings, self.hass)
        zone['zone_airflow_override'] = False
        self.settings['air_fan_heat'] = 'high'
        self.hass.states['sensor.garage'].state = '21'
        saved = validate(self.settings, self.hass)
        self.assertEqual(saved['heating_zones'][0]['air_fan_heat'], 'unsupported')
        intent = zone_intent(heating)
        self.assertEqual((intent['fan'], intent['swing']), ('high', 'both'))

    async def test_open_door_does_not_start_new_heating_before_pause_timer(self):
        self.room['garage_door_entity']='binary_sensor.door';self.hass.states['binary_sensor.door']=state('on');self.hass.states['sensor.garage'].state='4'
        self.assertEqual(self.intent(0)['mode'],'fan_only')
        self.hass.states['binary_sensor.door'].state='off';self.assertEqual(self.intent(1)['mode'],'heat')
    def test_fireplace_zone_preserves_room_controllers_and_validates_contact_value(self):
        room={**self.room,'is_garage':False,'heating_zone_id':'00000000-0000-4000-8000-000000000003'}
        zone={**ZONE_DEFAULTS,'id':room['heating_zone_id'],'name':'Fireplace','source_type':'fireplace','fireplace_entity':'binary_sensor.damper'}
        self.hass.states['binary_sensor.damper']=state('on')
        self.hass.states['sensor.price']=state('10',{'today':[10]*96})
        settings={**self.settings,'rooms':[room],'heating_zones':[zone],'price_entity':'sensor.price'}
        migrated = validate(settings, self.hass)
        resolved = resolved_rooms(migrated)[0]
        self.assertEqual(resolved['thermostat'], self.room['thermostat'])
        self.assertEqual(resolved['heat_control'], 'house')
        self.assertEqual(migrated['heating_zones'], [])
        self.assertEqual(migrated['fireplaces'][0]['id'], zone['id'])
        self.assertEqual(migrated['fireplaces'][0]['fireplace_entity'], 'binary_sensor.damper')
        self.assertEqual(migrated['fireplaces'][0]['room_ids'], [room['id']])
        zone['fireplace_active_state']='Open'
        with self.assertRaises(ValueError):validate(settings,self.hass)
    def test_fireplace_override_uses_zone_options_and_releases_for_protection(self):
        self.room.update(
            is_garage=False, heat_control='air_to_air', baseline=21,
            active_fireplaces=['Living room', 'Study'], fireplace_fan='medium', fireplace_swing='both',
        )
        self.settings['air_use_fan_only'] = False
        self.hass.states['sensor.garage'].state = '21'
        planned = {'setpoint': 22}
        intent = self.intent(planned=planned)
        self.assertEqual(intent['mode'], 'fan_only')
        self.assertEqual((intent['fan'], intent['swing']), ('medium', 'both'))
        self.assertEqual(intent['fireplaces'], ['Living room', 'Study'])

        self.hass.states['sensor.garage'].state = '18'
        self.assertEqual(self.intent(planned=planned)['mode'], 'heat')
        self.hass.states['sensor.garage'].state = 'unavailable'
        self.assertEqual(self.intent(planned=planned)['mode'], 'heat')
        self.hass.states['sensor.garage'].state = '21'
        self.room['manual_session'] = {'ends': 60, 'mode': 'heat', 'target': 23}
        self.assertEqual(self.intent(planned=planned)['reason'], 'Manual heating')
        del self.room['manual_session']
        self.room['active_fireplaces'] = []
        self.assertEqual((self.intent(planned=planned)['mode'], self.intent(planned=planned)['target']),
                         ('heat', 22))

    def test_cooling_demand_takes_priority_over_fireplace_circulation(self):
        self.room.update(is_garage=False, heat_control='air_to_air', heating_zone_id='downstairs',
                         zone_climate_mode='both', active_fireplaces=['Living room'])
        self.pump.attributes['hvac_modes'].append('cool')
        self.hass.states['sensor.garage'].state = '26'
        self.assertEqual(self.intent(summer=True)['mode'], 'cool')
        self.hass.states['sensor.garage'].state = '23'
        self.assertEqual(self.intent(summer=True)['reason'], 'Fireplace air circulation')

    def test_legacy_fireplaces_preserve_room_scope_without_enabling_circulation(self):
        local_room_id = '00000000-0000-4000-8000-000000000004'
        local_zone_id = '00000000-0000-4000-8000-000000000005'
        self.room.update(is_garage=False, fireplace_reduction=20)
        local_room = {**self.room, 'id': local_room_id, 'heating_zone_id': local_zone_id}
        uncompensated_room = {**self.room, 'id': 'uncompensated', 'fireplace_reduction': 0}
        garage = {**self.room, 'id': 'garage', 'is_garage': True}
        settings = {**self.settings, 'rooms': [self.room, local_room, uncompensated_room, garage],
                    'language': 'fi',
                    'fireplace_entity': 'binary_sensor.house_fireplace',
                    'heating_zones': [{**ZONE_DEFAULTS, 'id': local_zone_id, 'name': 'Study',
                                       'fireplace_entity': 'binary_sensor.study_fireplace'}]}
        migrated = stored_settings(settings, {})
        local, house = migrated['fireplaces']
        self.assertEqual(local['name'], 'Study')
        self.assertEqual(house['name'], 'Tulisija')
        self.assertEqual(local['room_ids'], [local_room_id])
        self.assertEqual(house['room_ids'], [self.room['id']])
        self.assertFalse(migrated['heating_zones'][0]['fireplace_circulation'])
        self.assertEqual(stored_settings(migrated, {}), migrated)

    def test_legacy_house_sensor_keeps_empty_scope_until_rooms_are_selected(self):
        self.room.update(is_garage=False, fireplace_reduction=0)
        settings = {**self.settings, 'fireplace_entity': 'binary_sensor.house_fireplace',
                    'fireplace_active_state': 'off'}
        migrated = stored_settings(settings, {})
        fireplace = migrated['fireplaces'][0]
        self.assertEqual(fireplace['room_ids'], [])
        self.assertEqual(fireplace['fireplace_entity'], 'binary_sensor.house_fireplace')
        self.assertEqual(fireplace['fireplace_active_state'], 'off')

        fireplace['name'] = 'Living room stove'
        fireplace['room_ids'] = [self.room['id']]
        reloaded = stored_settings(settings, {**migrated, 'language': 'fi'})
        self.assertEqual(reloaded['fireplaces'], [fireplace])

    def test_legacy_house_fireplace_name_uses_every_supported_language(self):
        settings = {**self.settings, 'fireplace_entity': 'binary_sensor.house_fireplace'}
        catalogs = ROOT / 'frontend' / 'languages'
        for path in sorted(catalogs.glob('*.json')):
            language = path.stem
            with self.subTest(language=language):
                migrated = stored_settings(settings, {'language': language})
                name = migrated['fireplaces'][0]['name']
                self.assertTrue(name)
                if language == 'en':
                    self.assertEqual(name, 'Fireplace')
                else:
                    self.assertNotEqual(name, 'Fireplace')

        migrated = stored_settings(settings, {'language': 'unsupported'})
        self.assertEqual(migrated['fireplaces'][0]['name'], 'Fireplace')

    async def test_shared_lower_guard_works_even_with_main_room_temperature_policy(self):
        self.room.update(is_garage=False,heat_control='air_to_air');self.hass.states['sensor.garage'].state='21'
        member={**ROOM_DEFAULTS,'id':'member','temperature_entity':'sensor.member','thermostat':self.room['thermostat'],'heat_control':'zone_member'}
        self.hass.states['sensor.member']=state('18');self.settings['rooms'].append(member)
        self.assertEqual(self.intent(planned={'heat':False,'setpoint':20})['mode'],'heat')
        self.hass.states['sensor.member'].state='23';self.assertEqual(self.intent(planned={'heat':True,'setpoint':21})['mode'],'fan_only')

    async def test_five_doors_share_timer_and_only_all_closed_reset_it(self):
        doors=[f'binary_sensor.door_{i}' for i in range(5)]
        self.room['garage_door_entities']=doors
        for entity in doors:self.hass.states[entity]=state('off')
        self.hass.states['sensor.garage'].state='4';self.assertEqual(self.intent(0)['mode'],'heat')
        self.hass.states[doors[0]].state='on';self.assertEqual(self.intent(10)['mode'],'heat')
        self.hass.states[doors[4]].state='on';self.assertEqual(self.intent(40)['mode'],'heat')
        self.hass.states[doors[0]].state='off';self.assertEqual(self.intent(69)['mode'],'heat')
        self.assertEqual(self.intent(70)['mode'],'fan_only');self.assertEqual(self.control.doors[self.room['id']],10)
        self.hass.states[doors[4]].state='off';self.assertEqual(self.intent(71)['mode'],'heat');self.assertNotIn(self.room['id'],self.control.doors)
        self.hass.states[doors[2]].state='on';self.assertEqual(self.intent(80)['mode'],'heat');self.assertEqual(self.intent(139)['mode'],'heat');self.assertEqual(self.intent(140)['mode'],'fan_only')
    async def test_many_presence_sensors_any_one_lowers_fan(self):
        sensors=[f'binary_sensor.presence_{i}' for i in range(5)];self.room['garage_presence_entities']=sensors
        for entity in sensors:self.hass.states[entity]=state('off')
        self.hass.states['sensor.garage'].state='4';self.assertEqual(self.intent()['fan'],'high')
        self.hass.states[sensors[-1]].state='on';self.assertEqual(self.intent()['fan'],'medium')
        self.hass.states[sensors[0]].state='on';self.hass.states[sensors[-1]].state='off';self.assertEqual(self.intent()['fan'],'medium')
        self.hass.states[sensors[0]].state='off';self.assertEqual(self.intent()['fan'],'high')
    def test_sensor_list_migration_and_validation(self):
        from thermal_pilot.config import stored_settings
        self.room.update(garage_door_entity='binary_sensor.door',garage_door_entity_2='binary_sensor.second',garage_presence_entity='binary_sensor.presence',garage_manual_entity='input_boolean.old',garage_guard_entity='sensor.old')
        migrated=stored_settings(self.settings,{})['rooms'][0]
        self.assertEqual(migrated['garage_door_entities'],['binary_sensor.door','binary_sensor.second']);self.assertEqual(migrated['garage_presence_entities'],['binary_sensor.presence'])
        self.assertNotIn('garage_manual_entity',migrated);self.assertNotIn('garage_guard_entity',migrated)
        for entity in migrated['garage_door_entities']+migrated['garage_presence_entities']:self.hass.states[entity]=state('off')
        valid=validate(self.settings,self.hass);self.assertEqual(valid['rooms'][0]['garage_door_entities'],migrated['garage_door_entities'])
        self.room['garage_door_entities']=['sensor.garage']
        with self.assertRaises(ValueError):validate(self.settings,self.hass)

    async def test_off_pump_starts_then_waits_for_each_stage_and_retries(self):
        self.pump.state='off';self.pump.attributes.update(supported_features=256,temperature=20)
        self.hass.states['sensor.garage'].state='4';intent=self.intent()
        async def apply(t):return await self.control.apply([self.room],{self.room['id']:intent},t,lambda:True)
        await apply(0);self.assertEqual(self.hass.services.async_call.call_args.args[1],'turn_on')
        await apply(10);await apply(59);self.assertEqual(self.hass.services.async_call.await_count,1)
        self.assertTrue(await apply(60));self.assertEqual(self.hass.services.async_call.call_args.args[1],'turn_on')
        self.pump.state='fan_only';await apply(70);self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_hvac_mode')
        await apply(80);self.assertEqual(self.hass.services.async_call.await_count,3)
        self.pump.state='heat';await apply(90);self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_temperature')
        await apply(100);self.assertEqual(self.hass.services.async_call.await_count,4)
        self.assertTrue(await apply(150));self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_temperature')
        self.pump.attributes['temperature']=16;await apply(160);self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_fan_mode')
        self.assertTrue(await apply(220));self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_fan_mode')
        self.pump.attributes['fan_mode']='high';await apply(230);self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_swing_mode')
        self.assertTrue(await apply(290));self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_swing_mode')
        self.assertFalse(self.control.results[self.room['id']]['confirmed'])
        self.pump.attributes['swing_mode']='both';await apply(300);self.assertTrue(self.control.results[self.room['id']]['confirmed'])
    async def test_failed_stage_does_not_advance_and_is_retried(self):
        self.pump.state='off';self.pump.attributes['supported_features']=256
        self.hass.states['sensor.garage'].state='4';intent=self.intent()
        self.hass.services.async_call.side_effect=RuntimeError('offline')
        self.assertTrue(await self.control.apply([self.room],{self.room['id']:intent},0,lambda:True))
        await self.control.apply([self.room],{self.room['id']:intent},10,lambda:True);self.assertEqual(self.hass.services.async_call.await_count,1)
        await self.control.apply([self.room],{self.room['id']:intent},60,lambda:True);self.assertEqual(self.hass.services.async_call.await_count,2)
        self.assertEqual([c.args[1] for c in self.hass.services.async_call.call_args_list],['turn_on','turn_on'])
    async def test_off_countermand_cancels_inflight_power_on_even_if_cached_state_is_off(self):
        self.pump.state='off';self.pump.attributes['supported_features']=256
        self.hass.states['sensor.garage'].state='4';intent=self.intent()
        self.control.reconciled.add((self.room['thermostat'],'hvac_mode'))
        await self.control.apply([self.room],{self.room['id']:intent},0,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[1],'turn_on')
        self.hass.states['sensor.out'].state='6';intent=self.intent(1)
        await self.control.apply([self.room],{self.room['id']:intent},1,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'],'off')
    def test_empty_zone_is_valid_but_has_no_controller_rooms(self):
        zone={**ZONE_DEFAULTS,'id':'00000000-0000-4000-8000-000000000003','name':'Empty zone','thermostat':'climate.garage'}
        self.hass.states['sensor.price']=state('10',{'today':[10]*96})
        settings={**self.settings,'rooms':[],'heating_zones':[zone],'price_entity':'sensor.price'}
        result=validate(settings,self.hass)
        self.assertEqual(resolved_rooms(result),[])
        zone['main_room_id']=self.room['id']
        with self.assertRaises(ValueError):validate(settings,self.hass)
    async def test_standby_swing_is_applied_after_mode_and_fan_acknowledgements(self):
        self.room['garage_swing_idle']='both';self.pump.state='heat';self.hass.states['sensor.garage'].state='9'
        intent=self.intent();self.assertEqual((intent['mode'],intent['swing']),('fan_only','both'))
        await self.control.apply([self.room],{self.room['id']:intent},0,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_hvac_mode')
        self.pump.state='fan_only'
        await self.control.apply([self.room],{self.room['id']:intent},10,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_swing_mode')
        self.pump.attributes['swing_mode']='both'
        await self.control.apply([self.room],{self.room['id']:intent},20,lambda:True)
        self.assertTrue(self.control.results[self.room['id']]['confirmed'])

    def test_save_ignores_fan_only_temperature_range_but_checks_heat_range(self):
        self.pump.attributes.update(min_temp=0,max_temp=1)
        self.assertEqual(validate(self.settings,self.hass)['rooms'][0]['garage_heat_target'],16)
        self.pump.state='heat';self.pump.attributes.update(min_temp=17,max_temp=30)
        with self.assertRaisesRegex(ValueError,'16 °C.*17–30 °C'):
            validate(self.settings,self.hass)
        self.room['garage_heat_target']=18
        self.assertEqual(validate(self.settings,self.hass)['rooms'][0]['garage_heat_target'],18)

    async def test_mode_specific_bounds_wait_for_heat_and_reject_safely(self):
        self.pump.attributes.update(min_temp=0,max_temp=1)
        self.hass.states['sensor.garage'].state='4';intent=self.intent()
        await self.control.apply([self.room],{self.room['id']:intent},0,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_hvac_mode')
        self.pump.state='heat'
        await self.control.apply([self.room],{self.room['id']:intent},5,lambda:True)
        self.assertEqual(self.hass.services.async_call.await_count,1)
        self.pump.attributes.update(min_temp=16,max_temp=30)
        await self.control.apply([self.room],{self.room['id']:intent},10,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[1],'set_temperature')
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],16)
        intent['target']=15
        errors=await self.control.apply([self.room],{self.room['id']:intent},20,lambda:True)
        self.assertTrue(errors)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'],'fan_only')
        self.pump.state='fan_only';self.pump.attributes.update(min_temp=0,max_temp=1)
        count=self.hass.services.async_call.await_count
        await self.control.apply([self.room],{self.room['id']:intent},30,lambda:True)
        self.assertEqual(self.hass.services.async_call.await_count,count)
        intent['target']=18
        await self.control.apply([self.room],{self.room['id']:intent},40,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'],'heat')

    async def test_price_aware_garage_resumes_when_heat_bounds_arrive_late(self):
        self.room.update(garage_strategy='price_aware_limits', garage_minimum=7,
                         garage_maximum=10, garage_heat_target=18, garage_use_fan_only=True)
        sensor = self.hass.states['sensor.garage']
        sensor.state = '6.9'
        self.pump.attributes.update(min_temp=0, max_temp=1)
        room_id = self.room['id']

        async def apply(now, plan=None):
            intent = self.intent(now, planned=plan)
            return await self.control.apply([self.room], {room_id: intent}, now, lambda: True)

        await apply(0)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'], 'heat')
        self.pump.state = 'heat'
        for now in (10, 20, 30):
            self.assertEqual(await apply(now), [])
            self.assertEqual(self.control.results[room_id]['stage'], 'temperature')
            self.assertEqual(self.control.deadlines[-1], now + 10)
        self.assertEqual(self.hass.services.async_call.await_count, 1)
        self.assertFalse(self.control.rejected_targets)
        self.assertEqual(validate(self.settings, self.hass)['rooms'][0]['garage_heat_target'], 18)

        self.pump.attributes.update(min_temp=16, max_temp=30)
        await apply(40)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'], 18)

        sensor.state = '8'
        self.assertEqual(self.intent(50, planned={'garage_price_pause': True})['mode'], 'heat')
        await apply(900, {'garage_price_pause': True})
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'], 'fan_only')
        self.pump.state = 'fan_only'
        self.pump.attributes.update(min_temp=0, max_temp=1)
        await apply(910)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'], 'heat')
        self.pump.state = 'heat'
        self.assertEqual(await apply(920), [])

        # A temperature limit must still interrupt a pending heat request.
        sensor.state = '10'
        await apply(930)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'], 'fan_only')

    def cooling_zone(self,mode='cool'):
        self.room.update(is_garage=False,heat_control='air_to_air',heating_zone_id='zone',zone_climate_mode=mode,zone_cooling_target=24,zone_policy='main')
        self.pump.attributes['hvac_modes']=['heat','cool','fan_only','off']
        self.hass.states['sensor.garage'].state='25'
        return self.room

    def test_cooling_only_never_heats_and_both_has_exclusive_seasons(self):
        self.cooling_zone()
        self.assertEqual(self.control.intent(self.room,self.settings,0,summer=False)['mode'],'fan_only')
        # A new stable season is adopted after a full day, not each forecast update.
        self.assertEqual(self.control.intent(self.room,self.settings,1,summer=True)['mode'],'fan_only')
        self.assertEqual(self.control.intent(self.room,self.settings,86401,summer=True)['mode'],'cool')
        self.room['zone_climate_mode']='heat'
        self.assertEqual(self.control.intent(self.room,self.settings,86402,summer=True)['mode'],'fan_only')
        self.room['zone_climate_mode']='both'
        self.assertEqual(self.control.intent(self.room,self.settings,86403,summer=True)['mode'],'cool')
        self.assertEqual(self.control.intent(self.room,self.settings,86404,summer=False)['mode'],'cool')
        self.hass.states['sensor.garage'].state='18'
        self.assertEqual(self.control.intent(self.room,self.settings,172804,summer=False)['mode'],'heat')

    def test_cooling_hysteresis_and_missing_reading_stop(self):
        self.cooling_zone()
        for value,expected in [('24.4','fan_only'),('24.5','cool'),('24.2','cool'),('24','fan_only'),('24.4','fan_only'),('unknown','fan_only')]:
            self.hass.states['sensor.garage'].state=value
            self.assertEqual(self.control.intent(self.room,self.settings,0,summer=True)['mode'],expected)
        self.assertEqual(self.control.intent(self.room,self.settings,0,summer=True,enabled=False)['mode'],'fan_only')

    def test_shared_zone_cooling_stops_at_member_limit_in_any_unit(self):
        self.cooling_zone()
        self.room['zone_policy'] = 'average'
        self.hass.states['sensor.garage'] = state('28')
        self.settings['rooms'].append({
            **ROOM_DEFAULTS, 'id': 'member', 'temperature_entity': 'sensor.member',
            'thermostat': self.room['thermostat'], 'heat_control': 'zone_member',
        })
        for unit, warm, limit in [('°C', 25, 24), ('°F', 77, 75.2), ('K', 298.15, 297.15)]:
            with self.subTest(unit=unit):
                self.hass.states['sensor.member'] = state(str(warm), {'unit_of_measurement': unit})
                self.assertEqual(self.intent(summer=True)['mode'], 'cool')
                self.hass.states['sensor.member'].state = str(limit)
                self.assertEqual(self.intent(summer=True)['mode'], 'fan_only')
        self.hass.states['sensor.member'] = state('25', {'unit_of_measurement': 'unsupported'})
        intent = self.intent(summer=True)
        self.assertEqual(intent['mode'], 'fan_only')
        self.assertTrue(intent['errors'])

    async def test_cooling_stages_and_ten_minute_reversal_pause(self):
        self.cooling_zone();self.pump.state='heat'
        intent=self.control.intent(self.room,self.settings,0,summer=True)
        await self.control.apply([self.room],{self.room['id']:intent},0,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'],'fan_only')
        self.pump.state='fan_only';self.pump.attributes.update(min_temp=0,max_temp=1)
        await self.control.apply([self.room],{self.room['id']:intent},10,lambda:True)
        await self.control.apply([self.room],{self.room['id']:intent},609,lambda:True)
        self.assertEqual(self.hass.services.async_call.await_count,1)
        await self.control.apply([self.room],{self.room['id']:intent},610,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'],'cool')
        self.pump.state='cool';self.pump.attributes.update(min_temp=16,max_temp=30)
        await self.control.apply([self.room],{self.room['id']:intent},620,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['temperature'],24)
        self.assertNotIn('heat_cool',[c.args[2].get('hvac_mode') for c in self.hass.services.async_call.call_args_list])
        self.hass.services.async_call.reset_mock()
        await self.control.apply([self.room],{self.room['id']:intent},630,lambda:False)
        self.hass.services.async_call.assert_not_awaited()

    async def test_reversal_pause_survives_an_intermediate_standby_request(self):
        self.cooling_zone();self.pump.state='heat'
        standby={'mode':'fan_only','target':None,'fan':'','swing':'','errors':[]}
        await self.control.apply([self.room],{self.room['id']:standby},0,lambda:True)
        self.pump.state='fan_only';self.hass.services.async_call.reset_mock()
        cooling={'mode':'cool','target':24,'fan':'','swing':'','errors':[]}
        await self.control.apply([self.room],{self.room['id']:cooling},10,lambda:True)
        self.hass.services.async_call.assert_not_awaited()
        self.assertIn('climate.garage',self.control.reversals)
        await self.control.apply([self.room],{self.room['id']:cooling},610,lambda:True)
        self.assertEqual(self.hass.services.async_call.call_args.args[2]['hvac_mode'],'cool')

    def test_zone_temperature_strategy_ignores_tariff_plan(self):
        self.room.update(is_garage=False,heat_control='air_to_air',heating_zone_id='zone',zone_heating_strategy='temperature',baseline=20)
        self.hass.states['sensor.garage'].state='19.7'
        self.assertEqual(self.intent(planned={'heat':False,'setpoint':18})['mode'],'heat')
        self.hass.states['sensor.garage'].state='20.3'
        self.assertEqual(self.intent(planned={'heat':True,'setpoint':22})['mode'],'fan_only')

    async def test_manual_cooling_and_heating_keep_garage_door_protection(self):
        self.room.update(garage_door_entities=['binary_sensor.door'],
                         manual_session={'mode':'cool','target':20,'ends':1000})
        self.pump.state='cool'
        self.hass.states['sensor.garage'].state='27'
        self.hass.states['binary_sensor.door']=state('off')
        self.assertEqual(self.intent(0)['mode'],'cool')
        self.hass.states['binary_sensor.door'].state='on'
        self.assertEqual(self.intent(1)['mode'],'cool')
        self.assertEqual(self.intent(61)['mode'],'fan_only')
        self.hass.states['binary_sensor.door'].state='off'
        self.assertEqual(self.intent(62)['mode'],'cool')
        self.room['manual_session']={'mode':'heat','target':20,'ends':1000}
        self.assertEqual(self.intent(63)['mode'],'heat')
        self.hass.states['sensor.garage'].state='unavailable'
        self.assertEqual(self.intent(64)['mode'],'fan_only')
