"""Run with python -m unittest discover -s tests. No HA installation needed."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]/'custom_components/thermal_pilot'
pkg=types.ModuleType('thermal_pilot');pkg.__path__=[str(ROOT)];sys.modules.setdefault('thermal_pilot',pkg)
from thermal_pilot.const import DEFAULTS, ROOM_DEFAULTS
from thermal_pilot.model import MAX_RAW_PRICE_ROWS, Slot, price_slots, initial_model, learn, learning_progress, plan, thermostat_state
from thermal_pilot.config import room_settings, validate, stored_settings
UTC=timezone.utc
NOW=datetime(2026,1,2,tzinfo=UTC)


class PriceTests(unittest.TestCase):
    def config(self, **kw):
        return {**DEFAULTS,**kw}
    def test_internal_hourly_average(self):
        prices=[1,2,3,4]*24
        slots=price_slots({'today':prices},self.config(pricing_mode='hourly'),NOW,UTC)
        self.assertEqual(len(slots),24);self.assertEqual(slots[0].price,2.5)
    def test_hourly_lists_detected_without_setting(self):
        for legacy in ('hourly', 'quarterly'):
            slots=price_slots({'today':list(range(24))},self.config(price_format=legacy),NOW,UTC)
            self.assertEqual(len(slots),96)
            self.assertEqual([slot.price for slot in slots[:5]],[0,0,0,0,1])
    def test_resolution_detected_independently_for_each_day(self):
        slots=price_slots({'today':[10]*24,'tomorrow':[20]*96},self.config(),NOW,UTC)
        self.assertEqual(len(slots),192)
        self.assertEqual(slots[95].price,10);self.assertEqual(slots[96].price,20)
    def test_incomplete_or_unsupported_lists_rejected(self):
        for count in (23,25,48,94,95,97):
            with self.subTest(count=count),self.assertRaisesRegex(ValueError,'24 hourly or 96 quarter-hour'):
                price_slots({'today':[10]*count},self.config(),NOW,UTC)
    def test_timestamped_prices_preferred_over_plain_list(self):
        raw=[{'start':NOW.isoformat(),'end':(NOW+timedelta(hours=1)).isoformat(),'value':7}]
        slots=price_slots({'raw_today':raw,'today':[100]*94},self.config(),NOW,UTC)
        self.assertEqual(len(slots),4);self.assertEqual(slots[0].price,7)
    def test_final_quarter_prices_are_not_marked_up(self):
        slots=price_slots({'today':[10]*96},self.config(pricing_mode='flexible',prices_include_transfer=False,margin=.456),NOW,UTC)
        self.assertAlmostEqual(slots[0].price,10)
        self.assertAlmostEqual(slots[7*4].price,10)
        self.assertAlmostEqual(slots[22*4].price,10)
        self.assertEqual(len(slots),96)
    def test_final_euro_conversion_without_added_vat(self):
        slots=price_slots({'today':[.1]*96},self.config(price_unit='€/kWh',prices_include_vat=False,vat_percent=25.5),NOW,UTC)
        self.assertAlmostEqual(slots[0].price,10)
    def test_missing_tomorrow_does_not_invent_prices(self):
        slots=price_slots({'today':[10]*96},self.config(),NOW+timedelta(hours=23),UTC)
        self.assertEqual(len(slots),4)
    def test_all_available_prices_ignore_legacy_horizon(self):
        slots=price_slots({'today':[10]*96,'tomorrow':[20]*96},self.config(horizon_hours=6),NOW,UTC)
        self.assertEqual(len(slots),192)
        self.assertEqual(slots[-1].end,NOW+timedelta(days=2))
    def test_negative_prices(self):
        slots=price_slots({'today':[-10]*96},self.config(),NOW,UTC)
        self.assertEqual(slots[0].price,-10)
    def test_dst_raw_timestamps(self):
        tz = ZoneInfo('Europe/Helsinki')
        for date, hours in ((datetime(2026, 3, 29, tzinfo=tz), 23), (datetime(2026, 10, 25, tzinfo=tz), 25)):
            start = date.astimezone(UTC)
            tomorrow = start + timedelta(hours=hours)
            raw = [
                {'start': (start + timedelta(minutes=i * 15)).astimezone(tz).isoformat(),
                 'end': (start + timedelta(minutes=(i + 1) * 15)).astimezone(tz).isoformat(), 'value': i}
                for i in range((hours + 24) * 4)
            ]
            for mode, slots_per_hour in (('hourly', 1), ('flexible', 4)):
                with self.subTest(date=date.date(), mode=mode):
                    slots = price_slots({'raw_today': raw[:hours * 4], 'raw_tomorrow': raw[hours * 4:]},
                                        self.config(pricing_mode=mode), date, tz)
                    self.assertEqual(len(slots), (hours + 24) * slots_per_hour)
                    self.assertEqual(slots[hours * slots_per_hour].start, tomorrow)
                    self.assertEqual(slots[-1].end, tomorrow + timedelta(days=1))
                    self.assertEqual(slots[0].price, 1.5 if mode == 'hourly' else 0)
    def test_dst_list_rejected(self):
        with self.assertRaises(ValueError):
            price_slots({'today':[10]*100},self.config(),datetime(2026,10,24,21,tzinfo=UTC),ZoneInfo('Europe/Helsinki'))
    def test_gap_stops_horizon(self):
        raw=[{'start':NOW.isoformat(),'end':(NOW+timedelta(minutes=15)).isoformat(),'value':10}, {'start':(NOW+timedelta(minutes=30)).isoformat(),'end':(NOW+timedelta(minutes=45)).isoformat(),'value':1}]
        self.assertEqual(len(price_slots({'raw_today':raw},self.config(),NOW,UTC)),1)
    def test_overlap_rejected(self):
        row={'start':NOW.isoformat(),'end':(NOW+timedelta(hours=1)).isoformat(),'value':10}
        with self.assertRaises(ValueError):price_slots({'raw_today':[row,row]},self.config(),NOW,UTC)

    def test_timestamped_intervals_weighted_across_slot_boundaries(self):
        raw = [
            {'start': (NOW + timedelta(minutes=start)).isoformat(),
             'end': (NOW + timedelta(minutes=end)).isoformat(), 'value': value}
            for start, end, value in ((-5, 5, 6), (5, 25, 12), (25, 45, 24), (45, 60, 30))
        ]
        prices = {'raw_today': raw[::-1]}
        quarters = price_slots(prices, self.config(pricing_mode='quarterly'), NOW, UTC)
        self.assertEqual([slot.price for slot in quarters], [10, 16, 24, 30])
        hours = price_slots(prices, self.config(pricing_mode='hourly'), NOW, UTC)
        self.assertEqual([slot.price for slot in hours], [20])

    def test_combined_price_row_limit_is_checked_before_parsing(self):
        attrs = {'raw_today': [None] * MAX_RAW_PRICE_ROWS, 'raw_tomorrow': [None]}
        with self.assertRaisesRegex(ValueError, 'too many intervals'):
            price_slots(attrs, self.config(), NOW, UTC)

    def test_overlong_price_interval_rejected(self):
        row = {'start': NOW.isoformat(), 'end': (NOW + timedelta(hours=2)).isoformat(), 'value': 1}
        with self.assertRaisesRegex(ValueError, 'longer than one hour'):
            price_slots({'raw_today': [row]}, self.config(), NOW, UTC)

    def test_price_horizon_is_bounded_from_local_midnight(self):
        tz = ZoneInfo('Europe/Helsinki')
        midnight = NOW - timedelta(hours=2)
        latest = midnight + timedelta(hours=72)
        row = {'start': (latest - timedelta(minutes=15)).isoformat(), 'end': latest.isoformat(), 'value': 10}
        near = {'start': NOW.isoformat(), 'end': (NOW + timedelta(minutes=15)).isoformat(), 'value': 1}
        attrs = {'raw_today': [near], 'raw_tomorrow': [row]}
        self.assertEqual(len(price_slots(attrs, self.config(), NOW, tz)), 1)
        row['end'] = (latest + timedelta(seconds=1)).isoformat()
        with self.assertRaisesRegex(ValueError, '72 hours from local midnight'):
            price_slots(attrs, self.config(), NOW, tz)


class PlannerTests(unittest.TestCase):
    def room(self, **kw):
        return {**ROOM_DEFAULTS,'boost':DEFAULTS['boost'],'setback':DEFAULTS['setback'],'minimum':19,'maximum':23,'minimum_run_minutes':60,'terminal_reserve_hours':2,**kw}
    def slots(self, prices, minutes=60):
        return [Slot(NOW+timedelta(minutes=i*minutes),NOW+timedelta(minutes=(i+1)*minutes),p) for i,p in enumerate(prices)]

    def test_price_flex_tracks_the_total_tariff_and_heats_before_reaching_the_floor(self):
        room = self.room(
            baseline=19.5, lag_hours=.25, minimum=19, terminal_reserve_hours=0,
            price_flex_enabled=True, price_flex_threshold=25, price_flex_reduction=-1,
        )
        model = {**initial_model(room), 'loss': .012, 'gain': .7, 'base_gain': .08}
        prices = [35] * 24 + [25] * 6 + [7] * 8
        # Reverse the cost ranking to verify that COP cannot trigger flexibility.
        slots = [Slot(slot.start, slot.end, slot.price, 5 if slot.price == 35 else 40)
                 for slot in self.slots(prices, minutes=15)]
        result = plan(room, model, 19.4, [0] * len(slots), slots, NOW, room['baseline'])
        expensive_rows = result['slots'][:24]
        self.assertEqual(thermostat_state(result, NOW)['setpoint'], 19)
        self.assertFalse(expensive_rows[0]['predicted_demand'])
        self.assertTrue(any(row['predicted_demand'] for row in expensive_rows))
        self.assertGreaterEqual(min(row['temperature'] for row in expensive_rows), 19)
        self.assertTrue(all(row['price_flex_target'] == 19 for row in expensive_rows))
        self.assertFalse(any('price_flex_target' in row for row in result['slots'][24:]))
        self.assertEqual(thermostat_state(result, slots[24].start)['setpoint'], 19.5)

        opted_out = plan({**room, 'price_flex_enabled': False}, model, 19.4, [0] * len(slots),
                         slots, NOW, room['baseline'])
        self.assertTrue(opted_out['slots'][0]['predicted_demand'])
        self.assertFalse(any('price_flex_target' in row for row in opted_out['slots']))
    def test_cross_day_gap_requires_bridge_heating(self):
        r=self.room();m=initial_model(r)
        p=plan(r,m,20,[-15]*48,self.slots([1]*4+[9]*15+[50]*4+[9]*21+[1]*4),NOW,20)
        self.assertTrue(any(s['heat'] for s in p['slots'][4:44]))
        self.assertTrue(any(s['heat'] for s in p['slots'][4:19]))
    def test_started_session_survives_replanning_and_keeps_original_offsets(self):
        start=NOW+timedelta(minutes=15);end=start+timedelta(hours=1)
        r=self.room(committed_session={'start':start.isoformat(),'end':end.isoformat()})
        m=initial_model(r)
        prices=self.slots([100]*12,15)
        # High room temperature and high prices would normally choose no boost.
        for minute in (10,15,20,35,60,65,70):
            current=NOW+timedelta(minutes=minute)
            remaining=[slot for slot in prices if slot.end>current]
            current_room={**r,'previous_suggested_heat':current>=start,'previous_run_hours':max(0,(current-start).total_seconds()/3600)}
            p=plan(current_room,m,22,[5]*len(remaining),remaining,current,20)
            self.assertEqual(p['sessions'][0]['start'],start.isoformat())
            self.assertGreaterEqual(datetime.fromisoformat(p['sessions'][0]['end']),end)
            self.assertEqual(p['commands'][0]['time'],(start-timedelta(minutes=5)).isoformat())
            window=p['thermostat_windows'][0]
            self.assertGreaterEqual((datetime.fromisoformat(window['end'])-datetime.fromisoformat(window['start'])).total_seconds(),55*60)
            for slot in p['slots']:
                if datetime.fromisoformat(slot['start'])<end and datetime.fromisoformat(slot['end'])>start:
                    self.assertTrue(slot['heat'])

    def test_long_saved_session_can_shorten_after_minimum_run(self):
        # Representative learned parameters and measurements from the reported
        # 36-hour plan. Prices/weather are held constant to isolate commitment.
        room = self.room(
            minimum=18, maximum=24, baseline=19.5, lag_hours=3,
            start_offset_minutes=5, stop_offset_minutes=5,
            terminal_reserve_hours=0, wind_speed=2.0167,
            previous_suggested_heat=True, previous_control_mode='boost',
            previous_run_hours=15,
            committed_session={
                'start': (NOW - timedelta(hours=15)).isoformat(),
                'end': (NOW + timedelta(hours=21)).isoformat(),
            },
        )
        model = {**initial_model(room), 'loss': .01095674, 'gain': .7160302,
                 'base_gain': .0805, 'response': 0, 'wind_loss': .0000049577}
        slots = self.slots([100] * 16 + [23.436] * 80, 15)
        replanned = plan(room, model, 19.85, [6.8] * 96, slots, NOW, 19.5, 1.57613)
        fresh = plan({**room, 'committed_session': None}, model, 19.85,
                     [6.8] * 96, slots, NOW, 19.5, 1.57613)
        self.assertFalse(replanned['heat'])
        self.assertEqual(replanned['setpoint'], 19.5)
        self.assertLess(replanned['suggested_heating_hours'], 3)
        self.assertEqual(replanned['sessions'], fresh['sessions'])
        # The later run must not inherit yesterday's start and bridge the pause.
        self.assertGreater(datetime.fromisoformat(replanned['sessions'][0]['start']), NOW)
        self.assertGreater(datetime.fromisoformat(replanned['commands'][0]['time']), NOW)

    def test_warm_kitchen_does_not_keep_old_fourteen_hour_boost(self):
        room = self.room(
            baseline=20, boost=2, minimum=18, maximum=24,
            terminal_reserve_hours=0, previous_suggested_heat=True,
            previous_control_mode='boost', previous_run_hours=10,
            committed_session={
                'start': (NOW - timedelta(hours=10)).isoformat(),
                'end': (NOW + timedelta(hours=4)).isoformat(),
            },
        )
        result = plan(room, initial_model(room), 21.3, [6.8] * 96,
                      self.slots([23.436] * 96, 15), NOW, 20, 1.6542)
        self.assertFalse(result['heat'])
        self.assertEqual(result['setpoint'], 20)
        self.assertEqual(result['sessions'], [])

    def test_repeated_replans_do_not_restart_minimum_duration(self):
        start = NOW
        saved = {'start': start.isoformat(), 'end': (start + timedelta(hours=14)).isoformat()}
        room = self.room(terminal_reserve_hours=0, lag_hours=3)
        model = initial_model(room)
        for minutes in (30, 40, 65):
            current = NOW + timedelta(minutes=minutes)
            slots = [slot for slot in self.slots([100] * 16, 15) if slot.end > current]
            settings = {**room, 'committed_session': saved,
                        'previous_suggested_heat': True, 'previous_control_mode': 'boost',
                        'previous_run_hours': minutes / 60}
            result = plan(settings, model, 22, [10] * len(slots), slots, current, 20)
            if minutes < 60:
                self.assertTrue(result['heat'])
                saved = result['sessions'][0]
                self.assertEqual(saved['start'], start.isoformat())
                self.assertEqual(saved['end'], (start + timedelta(hours=1)).isoformat())
            else:
                self.assertFalse(result['heat'])

    def test_flexible_minimum_run(self):
        r=self.room(terminal_reserve_hours=0)
        p=plan(r,initial_model(r),20,[-10]*48,self.slots([1,1,1,1,1,50,50,50]*6,15),NOW,20)
        run=0
        for s in p['slots']:
            if s['heat']:run+=1
            elif run:self.assertGreaterEqual(run,4);run=0
        if run:self.assertGreaterEqual(run,4)
    def test_remaining_current_slot(self):
        r=self.room(terminal_reserve_hours=0)
        p=plan(r,initial_model(r),20,[-10]*8,self.slots([2]*8),NOW+timedelta(minutes=45),20)
        self.assertEqual(p['slots'][0]['start'],(NOW+timedelta(minutes=45)).isoformat())
        self.assertEqual(p['known_price_hours'],7.25)
    def test_no_prices_no_plan(self):
        r=self.room();self.assertIsNone(plan(r,initial_model(r),20,[],[],NOW,20))
    def test_learning_requires_real_activity(self):
        r=self.room();m=initial_model(r)
        old={'time':0,'temperature':20,'outdoor':0,'activity':None}
        self.assertIsNone(learn(m,r,old,{**old,'time':900}));self.assertEqual(m['samples'],0)
    def test_gap_excluded_from_learning(self):
        r=self.room();m=initial_model(r)
        old={'time':0,'temperature':20,'outdoor':0,'activity':1}
        self.assertIsNone(learn(m,r,old,{**old,'time':3600}));self.assertEqual(m['samples'],0)
    def test_fireplace_excluded_from_learning(self):
        r=self.room();m=initial_model(r)
        old={'time':0,'temperature':20,'outdoor':0,'activity':1,'excluded':True}
        self.assertIsNotNone(learn(m,r,old,{**old,'time':900}));self.assertEqual(m['samples'],0)
    def test_initial_model_unchanged_without_excitation(self):
        r=self.room();m=initial_model(r);original=m['gain']
        for i in range(20):
            old={'time':i*900,'temperature':20,'outdoor':0,'activity':0}
            learn(m,r,old,{**old,'time':(i+1)*900,'temperature':19.95})
        self.assertEqual(m['gain'],original)


class SettingsTests(unittest.TestCase):
    def test_price_flex_defaults_and_eligibility(self):
        room = {'name': 'Study', 'thermostat': 'climate.study', 'temperature_entity': 'sensor.study'}
        settings = stored_settings({'price_entity': 'sensor.price', 'rooms': [room]}, {})
        self.assertEqual(settings['price_flex_threshold'], 25)
        self.assertEqual(settings['price_flex_reduction'], -.5)
        room = settings['rooms'][0]
        self.assertFalse(room['allow_price_flex'])
        self.assertNotIn('price_flex_enabled', room_settings(room, settings))
        room['allow_price_flex'] = True
        self.assertTrue(room_settings(room, settings)['price_flex_enabled'])
        self.assertNotIn('price_flex_enabled', room_settings({**room, 'is_garage': True}, settings))
        self.assertNotIn('price_flex_enabled', room_settings(room, {**settings, 'price_entity': 'static'}))
        self.assertNotIn('price_flex_enabled', room_settings(room, {**settings, 'price_entity': ''}))

    def test_price_flex_reduction_accepts_only_tenths_in_range(self):
        settings = {'price_entity': 'sensor.price', 'outdoor_entity': 'sensor.outdoor'}
        for value in (-5, -.5, -.1):
            self.assertEqual(validate({**settings, 'price_flex_reduction': value})['price_flex_reduction'], value)
        for value in (-5.1, -.51, 0):
            with self.assertRaisesRegex(ValueError, 'Allowed temperature flexibility'):
                validate({**settings, 'price_flex_reduction': value})

    def test_unconfigured_price_can_be_saved_before_heating_system_setup(self):
        # Settings and house heat source are on separate tabs. Neither tab may
        # force a made-up tariff just to complete configuration on the other.
        for source in ['air_to_water','electric_resistance','wood_boiler','oil_boiler',
                       'gas_boiler','pellet_boiler','district_heating']:
            for rooms in [[],[{**ROOM_DEFAULTS,'id':'11111111-1111-4111-8111-111111111111',
                               'name':'Study','thermostat':'climate.room','temperature_entity':'sensor.room'}]]:
                settings=validate({**DEFAULTS,'outdoor_entity':'sensor.out',
                                   'house_heat_source':source,'price_entity':'','rooms':rooms})
                self.assertEqual(settings['price_entity'],'')
        with self.assertRaisesRegex(ValueError,'Select an outdoor temperature source'):
            validate({**DEFAULTS,'house_heat_source':'wood_boiler','price_entity':''})

    def test_negative_idle_adjustment_and_legacy_conversion(self):
        original={'setback':1.5}
        converted=stored_settings(original,{})
        self.assertEqual(converted['setback'],-1.5)
        self.assertEqual(original['setback'],1.5)
        self.assertEqual(stored_settings(converted,{})['setback'],-1.5)
        for value in (-5,-1.5,0):
            self.assertEqual(validate({**DEFAULTS,'price_entity':'sensor.price','outdoor_entity':'sensor.out','water_entity':'sensor.water','setback':value})['setback'],value)
        for value in (-5.1,1):
            with self.assertRaises(ValueError):
                validate({**DEFAULTS,'price_entity':'sensor.price','outdoor_entity':'sensor.out','water_entity':'sensor.water','setback':value})
    def test_fireplace_compensation_range(self):
        room={**ROOM_DEFAULTS,'name':'Test','thermostat':'climate.test','temperature_entity':'sensor.test'}
        for value in (-100,-20,0):
            result=validate({**DEFAULTS,'price_entity':'sensor.price','outdoor_entity':'sensor.out','water_entity':'sensor.water','rooms':[{**room,'fireplace_reduction':value}]})
            self.assertEqual(result['rooms'][0]['fireplace_reduction'],value)
        for value in (-101,1):
            with self.assertRaises(ValueError):
                validate({**DEFAULTS,'price_entity':'sensor.price','outdoor_entity':'sensor.out','water_entity':'sensor.water','rooms':[{**room,'fireplace_reduction':value}]})

    def test_legacy_fireplace_compensation_preserves_effect(self):
        original={'rooms':[{**ROOM_DEFAULTS,'fireplace_reduction':20}]}
        converted=stored_settings(original,{})
        self.assertEqual(converted['rooms'][0]['fireplace_reduction'],-20)
        self.assertEqual(original['rooms'][0]['fireplace_reduction'],20)
        self.assertEqual(stored_settings(converted,{})['rooms'][0]['fireplace_reduction'],-20)

    def test_invalid_bounds(self):
        r={**ROOM_DEFAULTS,'name':'Test','thermostat':'climate.test','temperature_entity':'sensor.test'}
        with self.assertRaises(ValueError):validate({**DEFAULTS,'minimum':22,'price_entity':'sensor.price','outdoor_entity':'sensor.out','water_entity':'sensor.water','rooms':[r]})
    def test_thermostat_duplicate(self):
        r={**ROOM_DEFAULTS,'name':'Test','thermostat':'climate.test','temperature_entity':'sensor.test'}
        with self.assertRaises(ValueError):validate({**DEFAULTS,'price_entity':'sensor.price','outdoor_entity':'sensor.out','water_entity':'sensor.water','rooms':[r,r]})
    def test_unknown_mode_cannot_enable_control(self):
        result=validate({**DEFAULTS,'price_entity':'sensor.price','outdoor_entity':'sensor.out','water_entity':'sensor.water','control_enabled':True})
        self.assertNotIn('control_enabled',result)
    def test_no_actuator_commands(self):
        import ast
        for path in ROOT.glob('*.py'):
            tree=ast.parse(path.read_text())
            for n in ast.walk(tree):
                if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='async_call':
                    if path.name=='notifications.py' and n.args[0].value=='notify':
                        self.assertEqual(n.args[0].value,'notify')
                        if isinstance(n.args[1],ast.Name):
                            self.assertEqual(n.args[1].id,'service')
                        else:
                            self.assertEqual(n.args[1].value,'send_message')
                        continue
                    if path.name=='air_control.py':
                        self.assertEqual(n.args[0].value,'climate')
                        self.assertIsInstance(n.args[1],ast.Name)
                        self.assertEqual(n.args[1].id,'service')
                        commands={node.elts[0].value for node in ast.walk(tree) if isinstance(node,ast.Tuple) and node.elts and isinstance(node.elts[0],ast.Constant) and str(node.elts[0].value).startswith('set_')}
                        self.assertEqual(commands,{'set_hvac_mode','set_temperature','set_fan_mode','set_swing_mode'})
                        continue
                    self.assertIn((n.args[0].value,n.args[1].value),{('weather','get_forecasts'),('nordpool','get_prices_for_date'),('tibber','get_prices'),('climate','set_temperature'),('persistent_notification','create')})
                    if n.args[0].value=='climate':
                        method=next(f for f in ast.walk(tree) if isinstance(f,ast.AsyncFunctionDef) and n in list(ast.walk(f)))
                        self.assertIn((path.name,method.name),{('coordinator.py','apply_season_targets'),('control.py','apply')})

if __name__=='__main__':unittest.main()

class FlexibleRunExampleTests(unittest.TestCase):
    def test_can_choose_75_minute_run(self):
        room={**ROOM_DEFAULTS,'boost':DEFAULTS['boost'],'setback':DEFAULTS['setback'],'lag_hours':.5,'minimum_run_minutes':60,'terminal_reserve_hours':3}
        # Enough heating capacity to use the five cheap quarter-hours as one run.
        model={**initial_model(room),'gain':1.5,'loss':.02,'base_gain':0}
        slots=[Slot(NOW+timedelta(minutes=i*15),NOW+timedelta(minutes=(i+1)*15),1 if i<5 else 40) for i in range(32)]
        result=plan(room,model,20.2,[-10]*32,slots,NOW,20)
        lengths=[];run=0
        for row in result['slots']:
            if row['heat']:run+=15
            elif run:lengths.append(run);run=0
        if run:lengths.append(run)
        self.assertIn(75,lengths)


class LearningProgressTests(unittest.TestCase):
    def test_initial_percent_requires_both_states(self):
        p=learning_progress({'heated_hours':24,'idle_hours':0},NOW)
        self.assertEqual(p['percent'],50);self.assertFalse(p['initial_complete'])
        self.assertIsNone(p['estimated_days_to_initial'])
        p=learning_progress({'heated_hours':12,'idle_hours':12},NOW)
        self.assertEqual(p['percent'],100);self.assertTrue(p['initial_complete'])
        self.assertEqual(p['estimated_days_to_initial'],0)
    def test_eta_uses_wall_time_and_requires_full_day(self):
        model={'heated_hours':4,'idle_hours':12,'learning_rate_since':NOW.timestamp()-86400,
               'learning_rates':[{'time':NOW.timestamp()-3600,'heat':4,'idle':12}]}
        self.assertEqual(learning_progress(model,NOW)['estimated_days_to_initial'],2)
        self.assertEqual(learning_progress(model,NOW)['estimated_initial_completion'],(NOW+timedelta(days=2)).isoformat())
        model['learning_rate_since']=NOW.timestamp()-23*3600
        self.assertIsNone(learning_progress(model,NOW)['estimated_days_to_initial'])
    def test_missing_heating_rate_does_not_invent_eta(self):
        model={'heated_hours':0,'idle_hours':24,'learning_rate_since':NOW.timestamp()-86400,
               'learning_rates':[{'time':NOW.timestamp()-3600,'heat':0,'idle':24}]}
        self.assertIsNone(learning_progress(model,NOW)['estimated_days_to_initial'])
    def test_rate_tracking_is_bounded_and_exclusions_do_not_count(self):
        room={**ROOM_DEFAULTS,**DEFAULTS,'baseline':20}
        model=initial_model(room)
        model['learning_rates']=[{'time':NOW.timestamp()-8*86400,'heat':10,'idle':10}]
        old={'time':NOW.timestamp(),'temperature':20,'outdoor':0,'activity':1}
        learn(model,room,old,{**old,'time':NOW.timestamp()+900,'temperature':20.01})
        self.assertEqual(len(model['learning_rates']),1)
        self.assertEqual(model['learning_rates'][0]['heat'],.25)
        learn(model,room,{**old,'excluded':True},{**old,'time':NOW.timestamp()+900})
        self.assertEqual(model['learning_rates'][0]['heat'],.25)

class PriceForecastTests(unittest.TestCase):
    def forecast(self, values):
        return {'forecast':[{'timestamp':(NOW+timedelta(hours=i)).timestamp()*1000,'value':v} for i,v in enumerate(values)]}
    def test_expensive_outlook_increases_reserve_without_mixing_price_units(self):
        from thermal_pilot.model import price_forecast_reserve
        for values in ([40]*6+[5]*18,[140]*6+[105]*18,[.4]*6+[.05]*18):
            result=price_forecast_reserve(self.forecast(values),NOW)
            self.assertTrue(result['available']);self.assertEqual(result['reserve_hours'],12)
    def test_cheap_or_flat_outlook_preserves_normal_comfort_reserve(self):
        from thermal_pilot.model import price_forecast_reserve
        for values in ([5]*6+[40]*18,[5]*24):
            self.assertEqual(price_forecast_reserve(self.forecast(values),NOW)['reserve_hours'],6)
    def test_stale_gapped_invalid_and_short_forecasts_do_not_replace_confirmed_prices(self):
        from thermal_pilot.model import price_forecast_reserve
        invalid=self.forecast([10]*24);invalid['forecast'][10]['timestamp']='invalid'
        stale=self.forecast([10]*24)
        for attrs,end in [({},NOW),(self.forecast([10]*5),NOW),(invalid,NOW),(stale,NOW+timedelta(days=2))]:
            result=price_forecast_reserve(attrs,end)
            self.assertFalse(result['available']);self.assertEqual(result['reserve_hours'],6)

class PlannerExplanationTests(unittest.TestCase):
    def test_idle_plan_reports_forecast_floor_and_later_sessions_are_not_hidden(self):
        room={**DEFAULTS,**ROOM_DEFAULTS,'baseline':20,'minimum':19}
        slots=[Slot(NOW+timedelta(minutes=i*15),NOW+timedelta(minutes=(i+1)*15),20) for i in range(128)]
        result=plan(room,initial_model(room),21.4,[4]*128,slots,NOW,20)
        self.assertEqual(result['suggested_heating_hours'],0)
        self.assertEqual(result['comfort_floor'],19)
        self.assertEqual(result['forecast_minimum'],min(row['temperature'] for row in result['slots']))
        self.assertIn('lowest forecast',result['reason'])
        self.assertNotIn('stored heat is sufficient',result['reason'])
        result=plan({**room,'minimum':19.5},initial_model(room),20.2,[4]*128,slots,NOW,20)
        self.assertGreater(result['suggested_heating_hours'],0)
        if not result['scheduled_heat']:self.assertIn('planned later',result['reason'])


class RoomComfortGoalTests(unittest.TestCase):
    def prices(self, price=20):
        return [Slot(NOW+timedelta(minutes=i*15),NOW+timedelta(minutes=(i+1)*15),price) for i in range(128)]
    def test_room_target_requires_heating_before_the_global_minimum(self):
        room={**DEFAULTS,**ROOM_DEFAULTS,'baseline':20,'minimum':19}
        result=plan(room,initial_model(room),20.2,[4]*128,self.prices(),NOW,20)
        self.assertGreater(result['suggested_heating_hours'],0)
        self.assertGreaterEqual(result['forecast_minimum'],19.99)
        self.assertEqual(result['comfort_target'],20)
        self.assertEqual(result['comfort_floor'],19)
        lower={**room,'baseline':19}
        result=plan(lower,initial_model(lower),20.2,[4]*128,self.prices(),NOW,19)
        self.assertLess(result['suggested_heating_hours'],2.75)
    def test_expensive_prices_do_not_turn_idle_setpoint_into_comfort_goal(self):
        room={**DEFAULTS,**ROOM_DEFAULTS,'baseline':20,'minimum':19,'setback':-2}
        result=plan(room,initial_model(room),20.2,[4]*128,self.prices(1000),NOW,20)
        self.assertGreater(result['suggested_heating_hours'],0)
        self.assertGreaterEqual(result['forecast_minimum'],19.99)
        self.assertEqual(result['reduced_setpoint'],19)
    def test_minimum_limit_overrides_price_when_room_is_already_cold(self):
        room={**DEFAULTS,**ROOM_DEFAULTS,'baseline':20,'minimum':19}
        result=plan(room,initial_model(room),18.8,[-10]*128,self.prices(1000),NOW,20)
        self.assertTrue(result['scheduled_heat'])
        self.assertEqual(result['setpoint'],21.5)

class ThreeStatePlanningTests(unittest.TestCase):
    def run_plan(self, temperature, previous='normal', prices=None):
        room={**DEFAULTS,**ROOM_DEFAULTS,'baseline':20,'previous_control_mode':previous,'previous_suggested_heat':previous=='boost','previous_run_hours':1,'terminal_reserve_hours':0}
        prices=prices or [40]*8+[5]*8
        slots=[Slot(NOW+timedelta(minutes=i*15),NOW+timedelta(minutes=(i+1)*15),p) for i,p in enumerate(prices)]
        model=initial_model(room)
        if previous in ('boost','reduced'):model['response']=.3
        return plan(room,model,temperature,[4]*len(slots),slots,NOW,20)
    def test_no_previous_session_defaults_to_normal_instead_of_indefinite_reduction(self):
        result=self.run_plan(22)
        self.assertTrue(all(row['mode']=='normal' for row in result['slots']))
        self.assertEqual(result['mode'],'normal');self.assertEqual(result['setpoint'],20)
    def test_stored_warmth_bridges_expensive_hours_then_restores_normal(self):
        result=self.run_plan(21,previous='boost')
        self.assertEqual(result['slots'][0]['mode'],'normal')
        self.assertTrue(any(row['mode']=='reduced' for row in result['slots'][1:8]))
        self.assertEqual(result['slots'][-1]['mode'],'normal')
        self.assertTrue(any(c['action']=='restore' for c in result['commands']))
    def test_reduction_ends_if_room_is_below_target_despite_high_price(self):
        result=self.run_plan(19.8,previous='reduced',prices=[100]*8+[5]*8)
        self.assertNotEqual(result['slots'][0]['mode'],'reduced')
        self.assertTrue(all(row['setpoint']>=19 for row in result['slots']))

    def test_reduction_avoids_demand_when_residual_slab_heat_can_restore_comfort(self):
        room={**DEFAULTS,**ROOM_DEFAULTS,'baseline':20,'terminal_reserve_hours':0,
              'previous_control_mode':'reduced','reduction_available':True}
        model={**initial_model(room),'response':.8}
        slots=[Slot(NOW+timedelta(minutes=i*15),NOW+timedelta(minutes=(i+1)*15),40 if i<8 else 5) for i in range(16)]
        reduced=plan(room,model,19.98,[4]*16,slots,NOW,20)
        normal=plan({**room,'reduction_available':False},model,19.98,[4]*16,slots,NOW,20)
        self.assertEqual(reduced['slots'][0]['mode'],'reduced')
        self.assertFalse(reduced['slots'][0]['predicted_demand'])
        self.assertGreaterEqual(reduced['slots'][0]['temperature'],20)
        self.assertTrue(normal['slots'][0]['predicted_demand'])
        self.assertEqual(reduced['slots'][-1]['mode'],'normal')


class HeatRetentionTests(unittest.TestCase):
    def test_same_reference_conditions_allow_room_comparison(self):
        from thermal_pilot.model import heat_retention
        slower=heat_retention({'loss':.005,'gain':3,'response':1,'base_gain':5})
        faster=heat_retention({'loss':.02,'gain':0,'response':0,'base_gain':0})
        self.assertLess(slower['drop_6h'],faster['drop_6h'])
        self.assertGreater(slower['hours_per_degree'],faster['hours_per_degree'])
        self.assertEqual(heat_retention({'loss':.005}),slower)
        self.assertEqual(slower['indoor'],20);self.assertEqual(slower['outdoor'],-10)
    def test_invalid_parameters_and_honest_initial_or_adapting_state(self):
        from thermal_pilot.model import heat_retention
        for loss in [None,0,-1,float('nan')]:self.assertIsNone(heat_retention({'loss':loss}))
        self.assertFalse(heat_retention({'loss':.007,'heated_hours':20,'idle_hours':20})['updated'])
        self.assertTrue(heat_retention({'loss':.008,'heated_hours':20,'idle_hours':20})['updated'])
        self.assertTrue(heat_retention({'loss':.007,'parameter_updates':1})['updated'])
    def test_reference_cooling_follows_loss_equation(self):
        from thermal_pilot.model import heat_retention
        import math
        result=heat_retention({'loss':.007})
        self.assertAlmostEqual(result['drop_6h'],30*(1-math.exp(-.007*6)),places=3)
        self.assertAlmostEqual(30*(1-math.exp(-.007*result['hours_per_degree'])),1,places=2)


class WindModelTests(unittest.TestCase):
    def test_missing_wind_is_normal_loss_and_correction_is_bounded(self):
        from thermal_pilot.model import effective_loss
        model={'loss':.007,'wind_loss':.001}
        self.assertEqual(effective_loss(model,None),.007)
        self.assertEqual(effective_loss(model,-1),.007)
        self.assertEqual(effective_loss(model,3),.007)
        self.assertGreater(effective_loss(model,10),effective_loss(model,0))
        self.assertLessEqual(effective_loss({'loss':.04,'wind_loss':10},60),.05)
    def test_learning_requires_varied_wind_and_sufficient_observations(self):
        from thermal_pilot.model import learn_wind
        model={**initial_model(ROOM_DEFAULTS),'heated_hours':20,'idle_hours':20}
        for _ in range(200):learn_wind(model,ROOM_DEFAULTS,-30,.5,-.05,4,.25)
        self.assertNotIn('wind_loss',model)
        model={**initial_model(ROOM_DEFAULTS),'heated_hours':20,'idle_hours':20}
        for i in range(240):
            wind=1 if i%4<2 else 5;y=i%2;x=-30
            z=.007*x+.3*y+.0005*x*(wind-3)
            learn_wind(model,ROOM_DEFAULTS,x,y,z,wind,.25)
        self.assertGreater(model.get('wind_updates',0),0)
        self.assertGreater(model['wind_loss'],0)
        self.assertLessEqual(model['wind_loss'],model['loss']/6)

class SolarTests(unittest.TestCase):
    def test_seasonal_daylight_clouds_and_window_direction(self):
        from thermal_pilot.model import solar_signal
        summer=datetime(2026,6,21,10,tzinfo=UTC)
        winter=datetime(2026,12,21,10,tzinfo=UTC)
        clear=solar_signal(summer,60,25,{'condition':'sunny'},'south')
        self.assertGreater(clear,solar_signal(winter,60,25,{'condition':'sunny'},'south'))
        self.assertGreater(clear,solar_signal(summer,60,25,{'cloud_coverage':100},'south'))
        self.assertEqual(solar_signal(summer,60,25,{'condition':'sunny'},'north'),0)
        self.assertEqual(solar_signal(datetime(2026,3,21,22,tzinfo=UTC),60,25,None),0)
        self.assertIsNone(solar_signal(summer,60,25,None))
        self.assertIsNone(solar_signal(summer,None,25,{'condition':'sunny'}))
    def test_learning_requires_idle_sunshine_and_starts_at_zero(self):
        from thermal_pilot.model import learn_solar, solar_gain
        model=initial_model({**DEFAULTS,**ROOM_DEFAULTS});model.update(heated_hours=12,idle_hours=12,response=0)
        previous={'solar':.8,'activity':1};current={'solar':.8}
        learn_solar(model,previous,current,.25,.3)
        self.assertNotIn('solar_statistics',model)
        previous['activity']=0
        for _ in range(40):learn_solar(model,previous,current,.25,.3)
        self.assertEqual(solar_gain(model,.8),0)
        for _ in range(160):learn_solar(model,previous,current,.25,.3)
        self.assertGreater(solar_gain(model,.8),0)
        self.assertLessEqual(solar_gain(model,10),.5)
        self.assertEqual(solar_gain(model,None),0)
        self.assertEqual(solar_gain(model,.8,False),0)
    def test_daytime_solar_learning_does_not_bias_ordinary_loss(self):
        room={**DEFAULTS,**ROOM_DEFAULTS,'solar_direction':'south'}
        model=initial_model(room);old_xx=model['xx']
        previous={'time':NOW.timestamp(),'temperature':20,'outdoor':0,'activity':0,'solar':.8}
        current={**previous,'time':NOW.timestamp()+900,'temperature':20.01}
        learn(model,room,previous,current)
        self.assertEqual(model['xx'],old_xx)
        self.assertIn('solar_statistics',model)
        previous['solar']=current['solar']=0
        learn(model,room,previous,current)
        self.assertGreater(model['xx'],old_xx)
    def test_forecast_uses_half_learned_gain_only_when_enabled_and_known(self):
        room={**DEFAULTS,**ROOM_DEFAULTS,'solar_direction':'south','solar_forecast':[1]*8,'minimum_run_minutes':15}
        model=initial_model(room);model['solar_gain']=.5
        slots=[Slot(NOW+timedelta(minutes=15*i),NOW+timedelta(minutes=15*(i+1)),10) for i in range(8)]
        result=plan(room,model,22,[10]*8,slots,NOW,20)
        self.assertTrue(all(row['solar_gain']==.25 for row in result['slots']))
        off=plan({**room,'solar_direction':'disabled'},model,22,[10]*8,slots,NOW,20)
        missing=plan({**room,'solar_forecast':[None]*8},model,22,[10]*8,slots,NOW,20)
        self.assertTrue(all(row['solar_gain']==0 for row in off['slots']+missing['slots']))
        self.assertTrue(all(room['minimum']<=row['setpoint']<=room['maximum'] for row in result['slots']))

class SolarExposureTests(unittest.TestCase):
    def test_shading_reduces_forecast_without_changing_learned_gain(self):
        from thermal_pilot.model import solar_facing
        room={**DEFAULTS,**ROOM_DEFAULTS,'solar_direction':'south','solar_forecast':[1]*8,'minimum_run_minutes':15}
        model=initial_model(room);model['solar_gain']=.5
        slots=[Slot(NOW+timedelta(minutes=15*i),NOW+timedelta(minutes=15*(i+1)),10) for i in range(8)]
        for exposure,expected in [('clear',.25),('partly_shaded',.1625),('mostly_shaded',.075)]:
            result=plan({**room,'solar_exposure':exposure},model,22,[10]*8,slots,NOW,20)
            self.assertTrue(all(row['solar_gain']==expected for row in result['slots']))
        self.assertEqual(model['solar_gain'],.5)
        for direction in ['north','northeast','east','southeast','south','southwest','west','northwest']:
            self.assertTrue(0<=solar_facing(NOW,60,25,direction)<=1)
    def test_legacy_solar_settings_migrate_to_disabled_or_direction(self):
        for legacy,expected in [({},'disabled'),({'solar_heating':False,'solar_direction':'south'},'disabled'),({'solar_heating':True},'south'),({'solar_direction':'northwest'},'northwest')]:
            result=stored_settings({'rooms':[legacy]}, {})['rooms'][0]
            self.assertEqual(result['solar_direction'],expected)
            self.assertEqual(result['solar_exposure'],'clear')
            self.assertNotIn('solar_heating',result)

class HouseSettingsTests(unittest.TestCase):
    def test_legacy_defaults_and_conditional_water_validation(self):
        legacy=stored_settings({}, {})
        self.assertEqual(legacy['house_distribution'],'water_floor')
        self.assertEqual(legacy['house_heat_source'],'air_to_water')
        self.assertEqual(legacy['lag_hours'],3)
        payload={**DEFAULTS,'price_entity':'sensor.price','outdoor_entity':'sensor.out','water_entity':''}
        for distribution in ['electric_floor','electric_ceiling','electric_panels','warm_air','mixed_dry']:
            self.assertEqual(validate({**payload,'house_distribution':distribution})['house_distribution'],distribution)
        for distribution in ['water_floor','water_radiators','mixed','other']:
            self.assertEqual(validate({**payload,'house_distribution':distribution})['water_entity'],'')
        with self.assertRaises(ValueError):validate({**payload,'house_distribution':'unsupported'})

    def test_changed_heat_source_and_distribution_must_be_compatible(self):
        previous = {**DEFAULTS, 'outdoor_entity': 'sensor.out'}
        choices = {
            'air_to_water': ('water_floor', 'water_radiators', 'mixed'),
            'air_to_air': ('warm_air',),
            'electric_resistance': ('electric_floor', 'mixed_dry', 'water_radiators'),
            'ground_source': ('water_floor', 'warm_air'),
            'district_heating': ('water_radiators', 'mixed'),
            'other': ('other', 'mixed_dry'),
        }
        for source, distributions in choices.items():
            for distribution in distributions:
                with self.subTest(source=source, distribution=distribution):
                    proposed = {**previous, 'house_heat_source': source, 'house_distribution': distribution}
                    self.assertEqual(validate(proposed, previous_settings=previous)['house_distribution'],
                                     distribution)

        for source, distribution in (('air_to_water', 'electric_floor'), ('air_to_water', 'warm_air'),
                                     ('air_to_water', 'mixed_dry'), ('air_to_air', 'water_floor'),
                                     ('oil_boiler', 'electric_panels'), ('district_heating', 'mixed_dry')):
            with self.subTest(source=source, distribution=distribution):
                proposed = {**previous, 'house_heat_source': source, 'house_distribution': distribution}
                with self.assertRaisesRegex(ValueError, 'Choose a heat distribution'):
                    validate(proposed, previous_settings=previous)

    def test_existing_legacy_distribution_can_be_retained_during_an_unrelated_edit(self):
        saved = {**DEFAULTS, 'outdoor_entity': 'sensor.out', 'house_distribution': 'electric_floor'}
        self.assertEqual(validate(saved)['house_distribution'], 'electric_floor')  # Backup validation.
        unrelated_edit = {**saved, 'language': 'fi'}
        self.assertEqual(validate(unrelated_edit, previous_settings=saved)['house_distribution'], 'electric_floor')
        corrected = {**saved, 'house_distribution': 'water_floor'}
        self.assertEqual(validate(corrected, previous_settings=saved)['house_distribution'], 'water_floor')


class LanguageSettingsTests(unittest.TestCase):
    def test_language_default_validation_and_saved_preference(self):
        self.assertEqual(stored_settings({}, {})['language'],'en')
        payload={**DEFAULTS,'price_entity':'sensor.price','outdoor_entity':'sensor.out'}
        for language in ['en','fi']:
            self.assertEqual(validate({**payload,'language':language})['language'],language)
        self.assertEqual(stored_settings({}, {'language':'fi'})['language'],'fi')
        with self.assertRaises(ValueError):validate({**payload,'language':'invalid'})

class NonElectricSettingsTests(unittest.TestCase):
    def test_price_optional_and_live_control_disabled_for_other_heat_sources(self):
        from thermal_pilot.config import confirm_control_settings
        for source in ['gas_boiler','oil_boiler','wood_boiler','pellet_boiler','district_heating','other']:
            config=validate({**DEFAULTS,'house_heat_source':source,'outdoor_entity':'sensor.out','simulation_enabled':False})
            result=confirm_control_settings(config,{},True)
            self.assertEqual(result['price_entity'],'')
            self.assertTrue(result['simulation_enabled']);self.assertFalse(result['live_control_confirmed'])

class FireplaceStateSettingsTests(unittest.TestCase):
    def test_binary_contact_state_validation_rejects_display_names(self):
        state=types.SimpleNamespace(state='on',attributes={'device_class':'opening'})
        hass=types.SimpleNamespace(states=types.SimpleNamespace(get=lambda entity:state))
        payload={**DEFAULTS,'price_entity':'sensor.price','outdoor_entity':'sensor.out','fireplace_entity':'binary_sensor.damper'}
        for value in ['on','off']:
            self.assertEqual(validate({**payload,'fireplace_active_state':value},hass)['fireplaces'][0]['fireplace_active_state'],value)
        with self.assertRaises(ValueError):validate({**payload,'fireplace_active_state':'Open'},hass)


class MinimumPauseTests(unittest.TestCase):
    room=PlannerTests.room
    slots=PlannerTests.slots
    def test_advance_offsets_never_shorten_planned_pause_below_fifteen_minutes(self):
        slots=self.slots(([1]*4+[80])*6,15)
        for start_offset,stop_offset in [(0,0),(5,5),(20,0),(7,12)]:
            room=self.room(minimum_pause_minutes=15,start_offset_minutes=start_offset,stop_offset_minutes=stop_offset,terminal_reserve_hours=0)
            result=plan(room,initial_model(room),20.5,[-15]*len(slots),slots,NOW,20)
            windows=result['thermostat_windows']
            self.assertGreaterEqual(len(windows),2)
            for left,right in zip(windows,windows[1:]):
                self.assertGreaterEqual((datetime.fromisoformat(right['start'])-datetime.fromisoformat(left['end'])).total_seconds(),15*60)

    def test_recent_closing_command_cannot_reopen_at_next_five_minute_replan(self):
        current=NOW+timedelta(minutes=7);resume=NOW+timedelta(minutes=20)
        slots=self.slots(([1]*4+[80])*6,15);slots=[slot for slot in slots if slot.end>current]
        room=self.room(minimum_pause_minutes=15,start_offset_minutes=5,stop_offset_minutes=5,terminal_reserve_hours=0,previous_suggested_heat=True,previous_control_mode='boost',previous_run_hours=.9,boost_resume_after=resume.isoformat())
        result=plan(room,initial_model(room),20.5,[-15]*len(slots),slots,current,20)
        self.assertTrue(result['thermostat_windows'])
        self.assertFalse(result['heat'])
        self.assertTrue(all(datetime.fromisoformat(window['start'])>=resume for window in result['thermostat_windows']))

    def test_elapsed_pause_counts_actual_minutes_not_slot_count(self):
        current=NOW+timedelta(minutes=12)
        slots=self.slots(([1]*4+[80])*6,15);slots=[slot for slot in slots if slot.end>current]
        room=self.room(start_offset_minutes=0,stop_offset_minutes=0,previous_suggested_heat=False,previous_pause_hours=2/60,terminal_reserve_hours=0)
        result=plan(room,initial_model(room),20.5,[-15]*len(slots),slots,current,20)
        self.assertTrue(result['thermostat_windows'])
        self.assertTrue(all(datetime.fromisoformat(window['start'])>=NOW+timedelta(minutes=25) for window in result['thermostat_windows']))


class StaticPriceTests(unittest.TestCase):
    def test_static_tariff_uses_fixed_cents_and_ignores_sensor_lists_and_unit(self):
        settings={**DEFAULTS,'price_entity':'static','static_price':12.34,'price_unit':'€/kWh'}
        slots=price_slots({'today':[99]*24},settings,NOW,UTC)
        self.assertEqual(len(slots),192)
        self.assertEqual({slot.price for slot in slots},{12.34})
        self.assertEqual(slots[0].start,NOW)
        self.assertEqual(slots[-1].end,NOW+timedelta(days=2))
        self.assertTrue(all(a.end==b.start for a,b in zip(slots,slots[1:])))

    def test_static_tariff_handles_local_dst_days_in_elapsed_time(self):
        tz=ZoneInfo('Europe/Helsinki')
        for month,day,hours in [(3,29,47),(10,25,49)]:
            start=datetime(2026,month,day,tzinfo=tz)
            for mode,per_hour in [('hourly',1),('flexible',4),('quarterly',4)]:
                slots=price_slots({}, {**DEFAULTS,'price_entity':'static','static_price':0,'pricing_mode':mode},start,tz)
                self.assertEqual(len(slots),hours*per_hour)
                self.assertEqual(slots[-1].end.astimezone(tz).hour,0)

    def test_static_price_validation_and_legacy_defaults(self):
        from types import SimpleNamespace
        hass=SimpleNamespace(states={'sensor.out':object()})
        settings={**DEFAULTS,'price_entity':'static','static_price':7.5,'outdoor_entity':'sensor.out'}
        self.assertEqual(validate(settings,hass)['static_price'],7.5)
        for invalid in [None,float('nan'),float('inf'),10001,-1001]:
            with self.assertRaises(ValueError):validate({**settings,'static_price':invalid},hass)
            with self.assertRaises(ValueError):price_slots({}, {**settings,'static_price':invalid},NOW,UTC)
        for valid in [0,-1]:
            self.assertEqual(validate({**settings,'static_price':valid},hass)['static_price'],valid)
        with self.assertRaises(ValueError):validate({**settings,'price_entity':'static.invalid'},hass)
        self.assertEqual(stored_settings({'price_entity':'sensor.price'}, {})['price_entity'],'sensor.price')


class TransferTariffTests(unittest.TestCase):
    def settings(self, **changes):
        return {**DEFAULTS,'price_entity':'static','static_price':8,
                'transfer_tariff':'day_night','transfer_day_price':7.45,
                'transfer_night_price':5.68,**changes}

    def test_fixed_energy_and_daily_transfer_boundaries(self):
        slots=price_slots({},self.settings(),NOW,UTC)
        prices={slot.start.strftime('%H:%M'):slot.price for slot in slots[:96]}
        self.assertAlmostEqual(prices['00:00'],13.68)
        self.assertAlmostEqual(prices['06:45'],13.68)
        self.assertAlmostEqual(prices['07:00'],15.45)
        self.assertAlmostEqual(prices['21:45'],15.45)
        self.assertAlmostEqual(prices['22:00'],13.68)

    def test_variable_energy_is_converted_before_adding_fees(self):
        settings=self.settings(price_entity='sensor.price',price_unit='€/kWh')
        slots=price_slots({'today':[.08]*24},settings,NOW,UTC)
        self.assertAlmostEqual(slots[0].price,13.68)
        self.assertAlmostEqual(slots[28].price,15.45)
        fixed=price_slots({'today':[.08]*24},{**settings,'transfer_tariff':'fixed','transfer_fixed_price':4},NOW,UTC)
        self.assertEqual({slot.price for slot in fixed},{12})
        included=price_slots({'today':[.08]*24},{**settings,'transfer_tariff':'included'},NOW,UTC)
        self.assertEqual({slot.price for slot in included},{8})

    def test_non_aligned_boundary_uses_elapsed_duration_average(self):
        slots=price_slots({},self.settings(transfer_day_start='07:05'),NOW,UTC)
        slot=next(slot for slot in slots if slot.start.hour==7 and slot.start.minute==0)
        self.assertAlmostEqual(slot.price,8+(5*5.68+10*7.45)/15)
        hourly=price_slots({},self.settings(pricing_mode='hourly',transfer_day_start='07:30'),NOW,UTC)
        self.assertAlmostEqual(hourly[7].price,8+(5.68+7.45)/2)

    def test_day_window_can_cross_midnight(self):
        slots=price_slots({},self.settings(transfer_day_start='22:00',transfer_night_start='07:00'),NOW,UTC)
        self.assertAlmostEqual(slots[0].price,15.45)
        self.assertAlmostEqual(slots[28].price,13.68)
        self.assertAlmostEqual(slots[88].price,15.45)

    def test_local_dst_hours_use_local_tariff_without_missing_or_duplicating_time(self):
        tz=ZoneInfo('Europe/Helsinki')
        for month,day,hours in [(3,29,47),(10,25,49)]:
            start=datetime(2026,month,day,tzinfo=tz)
            slots=price_slots({},self.settings(),start,tz)
            self.assertEqual(len(slots),hours*4)
            for slot in slots:
                local=slot.start.astimezone(tz)
                fee=7.45 if 7<=local.hour<22 else 5.68
                self.assertAlmostEqual(slot.price,8+fee)
            self.assertTrue(all(a.end==b.start for a,b in zip(slots,slots[1:])))

    def test_transfer_settings_are_validated_and_old_settings_add_nothing(self):
        settings=self.settings(outdoor_entity='sensor.out')
        self.assertEqual(validate(settings)['transfer_day_start'],'07:00')
        for changes in [dict(transfer_tariff='invalid'),dict(transfer_day_start='7:00'),
                        dict(transfer_day_start='24:00'),dict(transfer_night_start='07:00'),
                        dict(transfer_day_price=-1),dict(transfer_fixed_price=float('nan'))]:
            with self.assertRaises(ValueError):validate({**settings,**changes})
        legacy=stored_settings({'price_entity':'sensor.price'}, {})
        self.assertEqual(legacy['transfer_tariff'],'included')
        for price in [-2,0,10]:
            slots=price_slots({},self.settings(static_price=price,transfer_tariff='included'),NOW,UTC)
            self.assertEqual(slots[0].price,price)


class FloorResponseTests(unittest.TestCase):
    def setUp(self):
        self.model = {'loss': .01, 'gain': .65, 'base_gain': .08}
        self.room = {'lag_hours': 3}
        self.fingerprint = ['climate.floor', 'sensor.room']

    def observations(self, lag):
        from thermal_pilot.model import response_step

        temperature = 20
        response = 0
        rows = []
        for index in range(12 * 96):
            activity = int(index % 96 < 28)
            rows.append({
                'time': NOW.timestamp() + index * 900, 'temperature': temperature,
                'activity': activity, 'suggested_heat': not activity, 'outdoor': -5,
                'forecast_context': self.fingerprint + ['sensor.wind'],
            })
            response, average = response_step(response, activity, .25, lag)
            temperature += .25 * (.01 * (-5 - temperature) + .65 * average + .08)
        return rows

    def test_learns_from_relay_history_and_validates_on_later_windows(self):
        from thermal_pilot.floor_response import estimate_floor_response

        rows = self.observations(12)
        profile = estimate_floor_response(rows, self.fingerprint, self.room, self.model)
        self.assertEqual(profile.lag, 12)
        stored = profile.response
        self.assertTrue(profile.advance({'time': profile.time + 300, 'activity': 1}))
        self.assertLess(profile.response, stored)
        self.assertFalse(profile.advance({'time': profile.time + 1800, 'activity': 0}))
        self.assertIsNone(estimate_floor_response(self.observations(3), self.fingerprint, self.room, self.model))
        rows[-4 * 96:] = self.observations(3)[-4 * 96:]
        self.assertIsNone(estimate_floor_response(rows, self.fingerprint, self.room, self.model))

    def test_unreliable_or_unmatched_history_keeps_configured_lag(self):
        from thermal_pilot.floor_response import estimate_floor_response

        rows = self.observations(12)
        for observations in (
            rows[:96], rows[:-10] + rows[-1:],
            [{**row, 'activity': 0} for row in rows],
            [{**row, 'forecast_context': ['other']} for row in rows],
            [{**row, 'excluded': True} for row in rows],
            rows[:-1] + [{**rows[-1], 'activity': None}],
        ):
            self.assertIsNone(estimate_floor_response(observations, self.fingerprint, self.room, self.model))


class PreheatingSearchTests(unittest.TestCase):
    def test_expensive_morning_is_not_hidden_by_a_higher_afternoon_peak(self):
        room = {
            **DEFAULTS, **ROOM_DEFAULTS, 'minimum': 18, 'maximum': 24,
            'lag_hours': 3, 'minimum_run_minutes': 60, 'boost': 1.5, 'setback': -1,
            'flexible_floor_heating': True,
        }
        model = {**initial_model(room), 'loss': .012, 'gain': .7, 'base_gain': .08}
        rates = [18]*26 + [30]*12 + [40]*20 + [54]*16 + [38]*10 + [27]*12
        slots = PlannerTests().slots(rates, minutes=15)
        planned = plan(room, model, 20.5, [-7]*len(slots), slots, NOW, 19.5)
        demand = [row['price'] for row in planned['slots'] if row['predicted_demand']]
        self.assertIn(18, demand)
        self.assertNotIn(40, demand)
        self.assertNotIn(54, demand)
        self.assertFalse(planned['comfort_risk'])
        self.assertGreaterEqual(planned['forecast_minimum'], 19.5)

        # A tariff spike can disappear after accounting for heat pump COP.
        flat_cost = [Slot(slot.start, slot.end, slot.price, 20) for slot in slots]
        regular = plan({**room, 'flexible_floor_heating': False}, model, 20.5,
                       [-7]*len(slots), flat_cost, NOW, 19.5)
        self.assertEqual(plan(room, model, 20.5, [-7]*len(slots), flat_cost, NOW, 19.5), regular)

    def test_cold_slab_starts_charging_the_previous_evening(self):
        from thermal_pilot.floor_response import FloorResponse

        room = {
            **DEFAULTS, **ROOM_DEFAULTS, 'minimum': 18, 'maximum': 24,
            'lag_hours': 3, 'minimum_run_minutes': 60, 'boost': 1.5, 'setback': -1,
            'flexible_floor_heating': True,
        }
        model = {**initial_model(room), 'loss': .009, 'gain': .47, 'base_gain': .08}
        rates = [25]*12 + [23]*12 + [19]*20 + [26]*8 + [33]*6 + [40]*20 + [52]*20 + [44]*6 + [34]*6 + [27]*6
        evening = NOW - timedelta(hours=5)
        slots = [Slot(slot.start - timedelta(hours=5), slot.end - timedelta(hours=5), slot.price)
                 for slot in PlannerTests().slots(rates, minutes=15)]
        outdoor = [-5]*20 + [-7]*40 + [-9]*(len(slots) - 60)
        regular = plan(room, model, 20.4, outdoor, slots, evening, 19.5, 1.08)
        room['floor_profile'] = FloorResponse(12, .17, evening.timestamp(), 0)
        stored = plan(room, model, 20.4, outdoor, slots, evening, 19.5, 1.08)

        def demand(result):
            return [row['price'] for row in result['slots'] if row['predicted_demand']]

        self.assertGreater(sum(row['predicted_demand'] for row in stored['slots'][:20]),
                           sum(row['predicted_demand'] for row in regular['slots'][:20]))
        self.assertIn(40, demand(regular))
        self.assertLess(max(demand(stored)), 40)
        self.assertLess(sum(demand(stored)), sum(demand(regular)))
        self.assertFalse(stored['comfort_risk'])
        self.assertGreaterEqual(stored['forecast_minimum'], 19.5)
        self.assertLessEqual(stored['forecast_maximum'], room['maximum'])
        self.assertEqual(model['response'], 0)
        self.assertEqual(room['lag_hours'], 3)

    def test_flexible_floor_moves_heating_from_peak_to_cheaper_overnight_slots(self):
        room = {
            **DEFAULTS, **ROOM_DEFAULTS, 'minimum': 18, 'maximum': 24,
            'lag_hours': 3, 'minimum_run_minutes': 60, 'boost': 1.5, 'setback': -1,
        }
        model = {
            **initial_model(room), 'loss': .012, 'gain': .65, 'base_gain': .08, 'response': 0,
        }
        rates = [26] * 22 + [18] * 13 + [23] * 13 + [34] * 8 + [50] * 42 + [27] * 10
        slots = PlannerTests().slots(rates, minutes=15)
        outdoor = [-1] * 48 + [-3] * (len(slots) - 48)
        regular = plan(room, model, 20, outdoor, slots, NOW, 20)
        updated = plan({**room, 'flexible_floor_heating': True}, model, 20, outdoor, slots, NOW, 20)

        regular_demand = [row['price'] for row in regular['slots'] if row['predicted_demand']]
        updated_demand = [row['price'] for row in updated['slots'] if row['predicted_demand']]
        self.assertIn(50, regular_demand)
        self.assertNotIn(50, updated_demand)
        self.assertGreater(sum(rate <= 23 for rate in updated_demand),
                           sum(rate <= 23 for rate in regular_demand))
        self.assertLess(sum(updated_demand), sum(regular_demand))
        self.assertLessEqual(updated['target_shortfall_degree_hours'], regular['target_shortfall_degree_hours'])
        self.assertFalse(updated['comfort_risk'])
        self.assertEqual([row['price'] for row in updated['slots']], rates)

    def test_floor_response_requires_recent_uninterrupted_matching_observations(self):
        from thermal_pilot.model import floor_response_from_history

        now = NOW.timestamp()
        fingerprint = ['climate.room', 'sensor.room']
        rows = [
            {'time': now - 300 * (12 - index), 'activity': 1,
             'forecast_context': fingerprint + ['weather.home']}
            for index in range(13)
        ]
        lag = .25
        self.assertGreater(floor_response_from_history(rows, fingerprint, now, lag), .95)
        self.assertIsNone(floor_response_from_history(rows, fingerprint, now + 1860, lag))
        self.assertIsNone(floor_response_from_history(rows[:6] + rows[9:], fingerprint, now, lag))

        rows[6]['forecast_context'] = ['climate.previous', 'sensor.room']
        self.assertIsNone(floor_response_from_history(rows, fingerprint, now, lag))

    def test_warm_floor_can_wait_for_a_cheaper_full_run(self):
        # A brief tariff dip is followed by another peak and then a cheaper
        # hour. Retain a schedule that can coast to the latter on a warm floor.
        room = {
            **DEFAULTS, **ROOM_DEFAULTS, 'minimum': 18, 'maximum': 24,
            'lag_hours': 3, 'start_offset_minutes': 5, 'stop_offset_minutes': 5,
        }
        model = {
            **initial_model(room), 'loss': .02, 'gain': .53,
            'base_gain': .18, 'response': .07,
        }
        now = NOW + timedelta(minutes=2)
        rates = [23, 23, 20, 22, 24, 27, 20, 21, 23, 23]
        rates += [24, 25, 22, 24] * 6 + [21, 20, 19, 19, 18, 18, 18, 18]
        slots = PlannerTests().slots(rates, minutes=15)
        outdoor = [-1] * len(slots)
        regular = plan(room, model, 19.9, outdoor, slots, now, 19, .92)
        room['flexible_floor_heating'] = True
        delayed = plan(room, model, 19.9, outdoor, slots, now, 19, .92)

        self.assertTrue(regular['heat'])
        self.assertFalse(delayed['heat'])
        self.assertEqual(delayed['setpoint'], 19)
        self.assertGreaterEqual(delayed['forecast_minimum'], 19)
        self.assertGreaterEqual(
            datetime.fromisoformat(delayed['sessions'][0]['start']), NOW + timedelta(minutes=90)
        )

        def tariff_cost(result):
            return sum(
                slot.planning_rate * (slot.end - max(now, slot.start)).total_seconds() / 3600
                for slot, row in zip(slots, result['slots']) if row['predicted_demand']
            )

        self.assertLess(tariff_cost(delayed), tariff_cost(regular))

        # An active minimum-length run survives the same choice of prices.
        committed_start = now - timedelta(minutes=20)
        room.update(
            committed_session={
                'start': committed_start.isoformat(),
                'end': (committed_start + timedelta(hours=3)).isoformat(),
            },
            previous_suggested_heat=True,
            previous_run_hours=20 / 60,
        )
        committed = plan(room, model, 19.9, outdoor, slots, now, 19, .92)
        self.assertTrue(committed['heat'])
        self.assertEqual(committed['sessions'][0]['start'], committed_start.isoformat())
        self.assertTrue(all(row['heat'] for row in committed['slots'][:3]))

    def test_floor_cannot_wait_for_a_cheaper_run_when_room_is_cold(self):
        room = {
            **DEFAULTS, **ROOM_DEFAULTS, 'minimum': 18, 'maximum': 24,
            'lag_hours': 3, 'flexible_floor_heating': True,
        }
        model = {
            **initial_model(room), 'loss': .02, 'gain': .6, 'response': .02,
        }
        slots = PlannerTests().slots([25] * 12 + [8] * 20, minutes=15)
        result = plan(room, model, 19.05, [-5] * len(slots), slots, NOW, 19)
        self.assertTrue(result['heat'])

    def test_night_storage_alternatives_survive_until_the_expensive_daytime(self):
        # Controlled profiles based on three observed floor-heated room models.
        # These do not replay the original forecast: backups do not retain it.
        # No solar gains or varying water temperature are assumed in this case.
        tz=ZoneInfo('Europe/Helsinki')
        now=NOW+timedelta(hours=14,minutes=37)
        tomorrow=(now.astimezone(tz)+timedelta(days=1)).date()
        end=datetime.combine(tomorrow+timedelta(days=1),datetime.min.time(),tzinfo=tz).astimezone(UTC)
        start=now.replace(minute=30,second=0,microsecond=0)
        weather=[(0,3.9),(2,3.2),(4,2.2),(6,1.3),(8,1.0),(10,2.2),
                 (12,3.7),(14,4.5),(16,2.9),(18,.6),(20,.3),(22,.5),(24,.5)]
        slots=[]
        outdoor=[]
        while start<end:
            local=start.astimezone(tz)
            hour=local.hour+local.minute/60
            expensive=local.date()==tomorrow and 8.5<=hour<21
            slots.append(Slot(start,start+timedelta(minutes=15),29 if expensive else 8))
            temperature=5.5
            if local.date()==tomorrow:
                for (a,first),(b,second) in zip(weather,weather[1:]):
                    if a<=hour<=b:
                        temperature=first+(second-first)*(hour-a)/(b-a)
                        break
            outdoor.append(temperature)
            start+=timedelta(minutes=15)
        profiles=[
            # loss, gain, background gains, wind loss, current temperature,
            # comfort target, measured water factor, previous normal-run hours
            (.0103801274,.7374795781,.084,.0002998129,21.3,20,1.0934579439,3),
            (.0108739402,.700593644,.0805,.0000118907,20.35,19.5,1.0858369099,3),
            (.0123686389,.7331561699,.084,0,21.3,20,1.0934579439,3),
        ]
        for loss,gain,background,wind,current,baseline,water,pause in profiles:
            with self.subTest(loss=loss):
                room={**DEFAULTS,**ROOM_DEFAULTS,'lag_hours':3,'boost':2,'setback':-1,
                      'minimum':18,'maximum':24,'minimum_run_minutes':60,
                      'previous_control_mode':'normal','previous_pause_hours':pause,
                      'wind_speed':2.15,'solar_direction':'disabled','terminal_reserve_hours':6}
                model={**initial_model(room),'loss':loss,'gain':gain,'base_gain':background,
                       'wind_loss':wind,'response':0}
                result=plan(room,model,current,outdoor,slots,now,baseline,water)
                self.assertTrue(result['sessions'])
                expensive_demand=[row for row in result['slots'] if row['price']==29 and row['predicted_demand']]
                self.assertEqual(expensive_demand,[])
                self.assertGreaterEqual(min(row['temperature'] for row in result['slots']),baseline-.001)
                self.assertLessEqual(max(row['temperature'] for row in result['slots']),24)
                for session in result['sessions']:
                    duration=(datetime.fromisoformat(session['end'])-datetime.fromisoformat(session['start'])).total_seconds()/60
                    self.assertGreaterEqual(duration,60)


    def test_preheating_covers_daytime_with_fast_and_slow_response(self):
        slots = [
            Slot(NOW + timedelta(minutes=15 * index),
                 NOW + timedelta(minutes=15 * (index + 1)),
                 30 if 56 <= index < 108 else 8)
            for index in range(120)
        ]
        profiles = [
            # Loss, gain, response lag, starting temperature, outdoor temperature.
            (.007, .7, 1, 20.1, -8),
            (.011, .7, 3, 21.3, 0),
        ]
        for loss, gain, lag, temperature, outside in profiles:
            with self.subTest(lag=lag):
                room = {
                    **DEFAULTS, **ROOM_DEFAULTS, 'minimum': 18, 'maximum': 24,
                    'boost': 2, 'setback': -1, 'lag_hours': lag,
                    'minimum_run_minutes': 60, 'terminal_reserve_hours': 6,
                }
                model = {
                    **initial_model(room), 'loss': loss, 'gain': gain,
                    'base_gain': .08, 'response': 0,
                }
                result = plan(room, model, temperature, [outside] * 120, slots, NOW, 20)
                daytime_demand = [
                    row for row in result['slots']
                    if row['price'] == 30 and row['predicted_demand']
                ]
                self.assertEqual(daytime_demand, [])
                self.assertGreaterEqual(result['forecast_minimum'], 19.999)
                self.assertLessEqual(result['forecast_maximum'], 24)

    def test_daytime_heating_remains_available_when_night_storage_is_insufficient(self):
        # A long cold daytime period cannot always be bridged within the boost
        # target. Price optimization must still preserve comfort and end reserve.
        from thermal_pilot.model import response_step

        slots = [
            Slot(NOW + timedelta(minutes=15 * index),
                 NOW + timedelta(minutes=15 * (index + 1)),
                 30 if 56 <= index < 108 else 8)
            for index in range(120)
        ]
        for loss, temperature, outside in [(.011, 20.1, -8), (.016, 21.3, 0)]:
            with self.subTest(loss=loss):
                room = {
                    **DEFAULTS, **ROOM_DEFAULTS, 'minimum': 18, 'maximum': 24,
                    'boost': 2, 'setback': -1, 'lag_hours': 1,
                    'minimum_run_minutes': 60, 'terminal_reserve_hours': 6,
                }
                model = {
                    **initial_model(room), 'loss': loss, 'gain': .4,
                    'base_gain': .08, 'response': 0,
                }
                result = plan(room, model, temperature, [outside] * 120, slots, NOW, 20)
                self.assertTrue(any(
                    row['price'] == 30 and row['predicted_demand']
                    for row in result['slots']
                ))
                self.assertGreaterEqual(result['forecast_minimum'], 19.999)
                self.assertLessEqual(result['forecast_maximum'], 24)

                # Reconstruct the forecast's residual response, then coast with
                # heating off. Cheap prefixes must not exhaust warmth exactly
                # when the known price horizon ends.
                response = 0
                for row in result['slots']:
                    response, _ = response_step(
                        response, float(row['predicted_demand']), .25, 1
                    )
                _, average_response = response_step(response, 0, 6, 1)
                final_temperature = result['slots'][-1]['temperature']
                coasting_temperature = final_temperature + 6 * (
                    loss * (outside - final_temperature)
                    + .4 * average_response + .08
                )
                self.assertGreaterEqual(coasting_temperature, 19.999)

    def test_price_peaks_can_be_in_the_evening_overnight_or_repeated(self):
        patterns = {
            'evening': [(16, 22)],
            'overnight': [(22, 30)],
            'repeated_across_days': [(8, 12), (18, 24), (32, 38), (48, 54)],
        }
        room = {
            **DEFAULTS, **ROOM_DEFAULTS, 'minimum': 18, 'maximum': 24,
            'boost': 2, 'setback': -1, 'lag_hours': 3,
            'minimum_run_minutes': 60, 'terminal_reserve_hours': 6,
        }
        model = {
            **initial_model(room), 'loss': .011, 'gain': .7,
            'base_gain': .08, 'response': 0,
        }
        for name, peaks in patterns.items():
            with self.subTest(pattern=name):
                slots = []
                for index in range(288):
                    hour = index / 4
                    expensive = any(start <= hour < end for start, end in peaks)
                    slots.append(Slot(
                        NOW + timedelta(minutes=15 * index),
                        NOW + timedelta(minutes=15 * (index + 1)),
                        30 if expensive else 8,
                    ))
                result = plan(room, model, 21.3, [0] * 288, slots, NOW, 20)
                self.assertFalse(any(
                    row['price'] == 30 and row['predicted_demand']
                    for row in result['slots']
                ))
                self.assertGreaterEqual(result['forecast_minimum'], 19.999)
                self.assertLessEqual(result['forecast_maximum'], 24)

    def test_two_day_price_peak_preserves_comfort_and_shifts_heat_to_cheaper_edges(self):
        # Storage cannot cover 48 expensive hours. Compare against a feasible
        # flat-price schedule to check useful shifting without forbidding heat
        # during the expensive interval or assuming a midnight price reset.
        for minimum_run in (60, 90):
            with self.subTest(minimum_run=minimum_run):
                room = {
                    **DEFAULTS, **ROOM_DEFAULTS, 'minimum': 18, 'maximum': 24,
                    'boost': 2, 'setback': -1, 'lag_hours': 3,
                    'minimum_run_minutes': minimum_run, 'terminal_reserve_hours': 6,
                }
                model = {
                    **initial_model(room), 'loss': .011, 'gain': .7,
                    'base_gain': .08, 'response': 0,
                }
                slots = []
                flat_slots = []
                for index in range(288):
                    start = NOW + timedelta(minutes=15 * index)
                    end = start + timedelta(minutes=15)
                    price = 30 if 12 <= index / 4 < 60 else 8
                    slots.append(Slot(start, end, price))
                    flat_slots.append(Slot(start, end, 8))
                result = plan(room, model, 21.3, [0] * 288, slots, NOW, 20)
                flat = plan(room, model, 21.3, [0] * 288, flat_slots, NOW, 20)
                self.assertTrue(any(
                    row['price'] == 30 and row['predicted_demand']
                    for row in result['slots']
                ))
                self.assertGreaterEqual(result['forecast_minimum'], 19.999)
                self.assertLessEqual(result['forecast_maximum'], 24)
                actual_cost = sum(
                    slot.price * .25 for slot, row in zip(slots, result['slots'])
                    if row['predicted_demand']
                )
                flat_schedule_cost = sum(
                    slot.price * .25 for slot, row in zip(slots, flat['slots'])
                    if row['predicted_demand']
                )
                self.assertLess(actual_cost, flat_schedule_cost)
                for session in result['sessions']:
                    duration = (
                        datetime.fromisoformat(session['end'])
                        - datetime.fromisoformat(session['start'])
                    ).total_seconds() / 60
                    self.assertGreaterEqual(duration, minimum_run)

    def test_longer_earlier_heating_can_cost_less_than_shorter_later_heating(self):
        room = {
            **DEFAULTS, **ROOM_DEFAULTS, 'minimum': 18, 'maximum': 24,
            'boost': 2, 'setback': -1, 'lag_hours': 6,
            'minimum_run_minutes': 60, 'terminal_reserve_hours': 0,
        }
        model = {
            **initial_model(room), 'loss': .014, 'gain': .5,
            'base_gain': .08, 'response': 0,
        }
        slots = []
        flat_slots = []
        for index in range(144):
            start = NOW + timedelta(minutes=15 * index)
            end = start + timedelta(minutes=15)
            price = 40 if 14 <= index / 4 < 22 else 8
            slots.append(Slot(start, end, price))
            flat_slots.append(Slot(start, end, 8))
        result = plan(room, model, 20.3, [0] * 144, slots, NOW, 20)
        flat = plan(room, model, 20.3, [0] * 144, flat_slots, NOW, 20)
        heating_hours = sum(.25 for row in result['slots'] if row['predicted_demand'])
        flat_hours = sum(.25 for row in flat['slots'] if row['predicted_demand'])
        total_cost = sum(
            slot.price * .25 for slot, row in zip(slots, result['slots'])
            if row['predicted_demand']
        )
        flat_schedule_cost = sum(
            slot.price * .25 for slot, row in zip(slots, flat['slots'])
            if row['predicted_demand']
        )
        # Compare both feasible schedules at the real prices. Extra heating is
        # worthwhile here because it replaces substantially dearer later heat.
        self.assertGreater(heating_hours, flat_hours)
        self.assertLess(total_cost, flat_schedule_cost)
        self.assertGreaterEqual(result['forecast_minimum'], 19.999)
        self.assertLessEqual(result['forecast_maximum'], 24)
        self.assertFalse(any(
            row['price'] == 40 and row['predicted_demand']
            for row in result['slots']
        ))
