"""Exercise the isolated read-only websocket handler without HA imports."""
import ast
from pathlib import Path
import types
import unittest

SOURCE=Path(__file__).resolve().parents[1]/'custom_components/thermal_pilot/__init__.py'
class Coordinator:
    def chart_temperatures(self):return {'rooms':{'room':20.7},'zones':{'zone':19.2}}
    def __init__(self,name='Home'):
        self.entry=types.SimpleNamespace(title=name)
        self.settings={'language':'fi','rooms':[{'id':'room','name':'Garage','is_garage':True,'thermostat':'climate.private'}], 'secret':'not public'}
        self.data={'rooms':{'room':{'name':'Old','heat_retention':{'drop_6h':1.49,'hours_per_degree':4},'model':{'private':'details'}}}}
class Connection:
    user = types.SimpleNamespace(is_admin=False)
    def send_result(self,identifier,value):self.result=value
    def send_error(self,*args):self.error=args
class EndpointTests(unittest.TestCase):
    def setUp(self):
        tree=ast.parse(SOURCE.read_text());handler=next(item for item in tree.body if isinstance(item,ast.FunctionDef) and item.name=='ws_retention')
        self.assertFalse(any(isinstance(item,ast.Attribute) and item.attr=='require_admin' for item in handler.decorator_list))
        handler.decorator_list=[];module=ast.Module(body=[handler],type_ignores=[]);namespace={'PilotCoordinator':Coordinator,'DOMAIN':'thermal_pilot','retention_history_entities':lambda hass,c:{'room':{'drop_6h':'sensor.room_loss'}}}
        exec(compile(module,str(SOURCE),'exec'),namespace);self.handler=namespace['ws_retention'];self.connection=Connection();self.hass=types.SimpleNamespace(data={'thermal_pilot':{'_registered':True,'one':Coordinator()}})
    def test_only_dashboard_data_and_integration_language(self):
        self.handler(self.hass,self.connection,{'id':1})
        data=self.connection.result
        self.assertEqual(data['language'],'fi');self.assertEqual(data['entry_id'],'one')
        self.assertEqual(data['rooms'],[{'id':'room','name':'Garage','is_garage':True,'heat_retention':{'drop_6h':1.49,'hours_per_degree':4},'history_entities':{'drop_6h':'sensor.room_loss'}}])
        self.assertNotIn('settings',data);self.assertNotIn('model',data['rooms'][0])
    def test_multiple_integrations_require_selection(self):
        self.hass.data['thermal_pilot']['two']=Coordinator('Garage')
        self.handler(self.hass,self.connection,{'id':1})
        self.assertTrue(self.connection.result['requires_selection']);self.assertEqual(self.connection.result['rooms'],[])
        self.handler(self.hass,self.connection,{'id':1,'entry_id':'two'})
        self.assertEqual(self.connection.result['entry_id'],'two')
    def test_unloaded_entry_and_empty_data(self):
        self.handler(self.hass,self.connection,{'id':1,'entry_id':'missing'})
        self.assertEqual(self.connection.error[1],'not_loaded')
        self.hass.data['thermal_pilot']['one'].data=None
        self.handler(self.hass,self.connection,{'id':1})
        self.assertEqual(self.connection.result['rooms'],[])

class CardRegistrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_automatic_module_loading_once_after_static_path_registration(self):
        tree=ast.parse(SOURCE.read_text())
        setup=next(node for node in tree.body if isinstance(node,ast.AsyncFunctionDef) and node.name=='async_setup_entry')
        # Run the real registration portion, before unrelated coordinator startup.
        setup.body=setup.body[:2]+[ast.Return(value=ast.Constant(value=True))]
        ast.fix_missing_locations(setup)
        events=[]
        async def register_paths(paths):events.append(('paths',paths))
        frontend=types.SimpleNamespace(add_extra_js_url=lambda hass,url:events.append(('module',url)))
        namespace={'DOMAIN':'thermal_pilot','VERSION':'test-version','Path':Path,'__file__':str(SOURCE),
                   'StaticPathConfig':lambda *args:args,'frontend':frontend,'BackupView':lambda hass: 'backup-view',
                   'websocket_api':types.SimpleNamespace(async_register_command=lambda hass,handler:None)}
        for name in ('ws_get','ws_subscribe_notifications','ws_retention','ws_plan_chart','ws_save','ws_history','ws_reset','ws_manual','ws_manual_heating_card','ws_away','ws_away_calendar_card','ws_status_card','ws_test_sources'):namespace[name]=object()
        exec(compile(ast.Module(body=[setup],type_ignores=[]),str(SOURCE),'exec'),namespace)
        hass=types.SimpleNamespace(data={},http=types.SimpleNamespace(async_register_static_paths=register_paths,register_view=lambda view:events.append(('view',view))))
        await namespace['async_setup_entry'](hass,None)
        await namespace['async_setup_entry'](hass,None)
        self.assertEqual([event[0] for event in events],['paths','module','module','module','module','module','module','view'])
        self.assertIn('/thermal_pilot/heat-retention-card.js',[path[0] for path in events[0][1]])
        self.assertIn('/thermal_pilot/localization.js',[path[0] for path in events[0][1]])
        self.assertIn('/thermal_pilot/card-header.js',[path[0] for path in events[0][1]])
        self.assertIn('/thermal_pilot/languages',[path[0] for path in events[0][1]])
        self.assertEqual(events[1][1],'/thermal_pilot/heat-retention-card.js?v=test-version')

        self.assertEqual(events[2][1],'/thermal_pilot/plan-chart-card.js?v=test-version')
        self.assertIn('/thermal_pilot/manual-heating-card.js', [path[0] for path in events[0][1]])
        self.assertEqual(events[3][1], '/thermal_pilot/manual-heating-card.js?v=test-version')
        self.assertIn('/thermal_pilot/away-calendar-card.js', [path[0] for path in events[0][1]])
        self.assertEqual(events[4][1], '/thermal_pilot/away-calendar-card.js?v=test-version')
        self.assertIn('/thermal_pilot/status-card.js', [path[0] for path in events[0][1]])
        self.assertEqual(events[5][1], '/thermal_pilot/status-card.js?v=test-version')
        self.assertIn('/thermal_pilot/history-chart-card.js', [path[0] for path in events[0][1]])
        self.assertEqual(events[6][1], '/thermal_pilot/history-chart-card.js?v=test-version')

class PlanChartEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from datetime import datetime, timezone
        tree=ast.parse(SOURCE.read_text());handler=next(item for item in tree.body if isinstance(item,ast.AsyncFunctionDef) and item.name=='ws_plan_chart')
        self.assertFalse(any(isinstance(item,ast.Attribute) and item.attr=='require_admin' for item in handler.decorator_list))
        handler.decorator_list=[];namespace={'PilotCoordinator':Coordinator,'DOMAIN':'thermal_pilot','HISTORY_HOUR_SECONDS':3600,'chart_history_entities':lambda hass,c:{'rooms':{'room':'sensor.room'},'zones':{'zone':'sensor.zone'}},'dt_util':types.SimpleNamespace(utcnow=lambda:datetime(2026,10,15,tzinfo=timezone.utc))}
        exec(compile(ast.Module(body=[handler],type_ignores=[]),str(SOURCE),'exec'),namespace);self.handler=namespace['ws_plan_chart'];self.connection=Connection();self.coordinator=Coordinator()
        self.coordinator.manual_controls = lambda: {'room': {'modes': ['heat']}}
        self.coordinator.settings.update(house_heat_source='air_to_water',heating_zones=[{'id':'zone','name':'Zone','thermostat':'climate.secret','heating_strategy':'tariff'}])
        self.coordinator.data['zones']={'zone':{'plan':{'commands':[{'time':'zone-later','action':'raise','setpoint':24}],'slots':[{'end':'zone-end'}]}}}
        self.coordinator.data['weather_forecast']=[{'datetime':'weather-time','temperature':12.1,'condition':'cloudy','private':'secret'}]
        self.coordinator.data['weather_forecast_history']=[{'datetime':'past','temperature':1,'condition':'snowy','issued':123,'private':'secret'}]
        self.coordinator.data['price_chart']=[{'start':'start','end':'end','price':10,'internal':'secret'}]
        self.coordinator.data['rooms']['room'].update(air_control=True,plan={'commands':[{'time':'later','action':'raise','setpoint':24}],'slots':[{'end':'end','temperature':20}],'reason':'private'})
        self.rows=[{'room_id':'room','time':1,'pump_mode':'heat','temperature':7,'forecast_context':['secret']},{'room_id':'zone:zone','zone_id':'zone','time':1,'zone_mode':'cool'}]
        async def read_plan_history(hours, now):
            self.assertEqual(hours, 48)
            return self.rows
        self.coordinator.read_plan_history=read_plan_history
        self.hass=types.SimpleNamespace(data={'thermal_pilot':{'one':self.coordinator}})
    async def test_read_only_snapshot_keeps_chart_fields_and_excludes_internal_data(self):
        self.coordinator.settings['fireplaces'] = [
            {'id': 'stove', 'name': 'Fireplace', 'surface_temperature_entity': 'sensor.private_surface'},
        ]
        await self.handler(self.hass,self.connection,{'id':1})
        result=self.connection.result
        self.assertEqual(result['settings']['language'],'fi')
        self.assertEqual(result['settings']['fireplaces'], [{'id': 'stove', 'name': 'Fireplace'}])
        self.assertNotIn('secret',result['settings']);self.assertNotIn('thermostat',result['settings']['heating_zones'][0])
        self.assertNotIn('model',result['data']['rooms']['room']);self.assertEqual(result['data']['chart_temperatures'],{'rooms':{'room':20.7},'zones':{'zone':19.2}})
        self.assertEqual(result['data']['rooms']['room']['plan'],{'commands':[{'time':'later','action':'raise'}],'slots':[{'end':'end'}]})
        self.assertEqual(result['data']['zones']['zone']['plan']['commands'],[{'time':'zone-later','action':'raise'}])
        self.assertEqual(result['history'][0],{'room_id':'room','time':1,'pump_mode':'heat'})
        self.assertEqual(result['history'][1]['zone_mode'],'cool')
        self.assertNotIn('internal',result['data']['price_chart'][0])
        self.assertEqual(result['data']['weather_forecast'],[{'datetime':'weather-time','temperature':12.1,'condition':'cloudy'}])
        self.assertEqual(result['data']['weather_forecast_history'],[{'datetime':'past','temperature':1,'condition':'snowy','issued':123}])

    async def test_dashboard_history_requires_admin_and_skips_forecast_matching(self):
        from unittest.mock import Mock

        summary = {'rows': [{'room_id': 'room', 'time': 3600, 'heat_seconds': 600,
                             'cool_seconds': 120, 'suggested_seconds': 300, 'temperature': 19}],
                   'outdoor': [{'time': 3600, 'outdoor': 3}], 'prices': [{'time': 3600, 'price': 17}]}
        raw = [{'room_id': 'room', 'time': 3600, 'activity': 1, 'price': 17, 'outdoor': 3,
                'temperature': 19, 'forecast_1h': 20}]
        self.coordinator.history_db = types.SimpleNamespace(
            read_chart=Mock(return_value=raw), read_hourly_chart=Mock(return_value=summary))
        async def run_executor(func, *args):
            return func(*args)
        self.hass.async_add_executor_job = run_executor

        await self.handler(self.hass, self.connection, {'id': 1, 'history_hours': 48})
        self.assertEqual(self.connection.error[1], 'unauthorized')
        self.coordinator.history_db.read_chart.assert_not_called()
        self.connection.user = types.SimpleNamespace(is_admin=True)
        await self.handler(self.hass, self.connection, {'id': 2, 'history_hours': 48, 'include_manual_controls': True})
        result = self.connection.result
        self.coordinator.history_db.read_chart.assert_called_once()
        self.assertEqual(self.coordinator.history_db.read_chart.call_args.args[1:], (None, True))
        self.assertEqual(result['history'], [{'room_id': 'room', 'time': 3600, 'activity': 1, 'price': 17, 'outdoor': 3}])
        self.assertNotIn('manual_controls', result)
        self.assertNotIn('temperature_history_entities', result['data'])

        await self.handler(self.hass, self.connection, {'id': 3, 'history_hours': 720})
        self.coordinator.history_db.read_hourly_chart.assert_called_once()
        self.assertIs(self.coordinator.history_db.read_hourly_chart.call_args.args[2], False)
        self.assertEqual(self.connection.result['hourly_history'], {key: summary[key] for key in ('outdoor', 'prices')})
        self.assertEqual(self.connection.result['history'][0]['heat_seconds'], 600)
        self.assertNotIn('temperature', self.connection.result['history'][0])

    async def test_panel_plan_uses_same_history_path_as_card(self):
        handler = next(item for item in ast.parse(SOURCE.read_text()).body
                       if isinstance(item, ast.AsyncFunctionDef) and item.name == 'ws_history')
        self.assertTrue(any(isinstance(item, ast.Attribute) and item.attr == 'require_admin'
                            for item in handler.decorator_list))
        handler.decorator_list = []
        namespace = {**self.handler.__globals__, 'get_coordinator': lambda *_: self.coordinator}
        exec(compile(ast.Module(body=[handler], type_ignores=[]), str(SOURCE), 'exec'), namespace)
        self.connection.user = types.SimpleNamespace(is_admin=True)
        await namespace['ws_history'](self.hass, self.connection, {'id': 1, 'hours': 48, 'chart': 'plan'})
        self.assertEqual(self.connection.result, self.rows)

    async def test_card_cop_capability_follows_heat_source_and_sensor(self):
        self.coordinator.settings['heat_pump_cop_entity'] = 'sensor.private_cop'
        self.coordinator.data['heat_pump_cop'] = {
            'observed': [{'time': 1, 'cop': 3, 'outdoor': 0}], 'forecast': [],
        }
        await self.handler(self.hass, self.connection, {'id': 1, 'metadata_only': True})
        self.assertEqual(self.connection.result, {'entries': [
            {'entry_id': 'one', 'title': 'Home', 'language': 'fi', 'cop_available': True},
        ]})
        await self.handler(self.hass, self.connection, {'id': 1})
        self.assertEqual(self.connection.result['data']['heat_pump_cop'],
                         self.coordinator.data['heat_pump_cop'])
        self.assertNotIn('heat_pump_cop_entity', self.connection.result['settings'])
        self.coordinator.settings['house_heat_source'] = 'air_to_air'
        await self.handler(self.hass, self.connection, {'id': 1})
        self.assertFalse(self.connection.result['cop_available'])
        self.assertIsNone(self.connection.result['data']['heat_pump_cop'])

    async def test_manual_controls_require_administrator_and_opt_in(self):
        request = {'id': 1, 'include_manual_controls': True}
        await self.handler(self.hass, self.connection, request)
        self.assertNotIn('manual_controls', self.connection.result)
        self.connection.user = types.SimpleNamespace(is_admin=True)
        await self.handler(self.hass, self.connection, {'id': 1})
        self.assertNotIn('manual_controls', self.connection.result)
        await self.handler(self.hass, self.connection, request)
        self.assertEqual(self.connection.result['manual_controls'], {'room': {'modes': ['heat']}})

    async def test_dashboard_keeps_adjustment_data_for_every_viewer(self):
        self.coordinator.settings['rooms'][0]['baseline'] = 20
        self.coordinator.data['rooms']['room']['plan'].update(mode='boost', heat=True, setpoint=21.5)
        self.coordinator.data['rooms']['room']['heating_assistance'] = {'floor_target': 21.5, 'private': 123}
        await self.handler(self.hass, self.connection, {'id': 1})
        result = self.connection.result
        self.assertEqual(result['settings']['rooms'][0]['baseline'], 20)
        room = result['data']['rooms']['room']
        self.assertEqual(room['plan']['mode'], 'boost')
        self.assertTrue(room['plan']['heat'])
        self.assertEqual(room['plan']['setpoint'], 21.5)
        self.assertEqual(room['heating_assistance'], {'floor_target': 21.5})

    async def test_multiple_integrations_and_unloaded_selection(self):
        self.hass.data['thermal_pilot']['two']=Coordinator('Other')
        await self.handler(self.hass,self.connection,{'id':1})
        self.assertTrue(self.connection.result['requires_selection'])
        await self.handler(self.hass,self.connection,{'id':1,'entry_id':'missing'})
        self.assertEqual(self.connection.error[1],'not_loaded')


class NotificationSubscriptionTests(unittest.TestCase):
    def test_sends_active_notices_and_recovery_only_when_data_changes(self):
        tree = ast.parse(SOURCE.read_text())
        handler = next(node for node in tree.body
                       if isinstance(node, ast.FunctionDef) and node.name == 'ws_subscribe_notifications')
        self.assertTrue(any(isinstance(item, ast.Attribute) and item.attr == 'require_admin'
                            for item in handler.decorator_list))
        handler.decorator_list = []
        events = []
        listeners = set()

        def subscribe(listener):
            listeners.add(listener)
            return lambda: listeners.remove(listener)

        coordinator = types.SimpleNamespace(
            data={'warnings': ['Thermostat control: unavailable'], 'rooms': {'private': {}}},
            async_add_listener=subscribe,
            settings={'away_automatic': False},
        )
        namespace = {'callback': lambda function: function,
                     'get_coordinator': lambda *_: coordinator}
        exec(compile(ast.Module(body=[handler], type_ignores=[]), str(SOURCE), 'exec'), namespace)
        connection = types.SimpleNamespace(
            subscriptions={},
            send_result=lambda message_id: events.append(('ready', message_id)),
            send_event=lambda message_id, payload: events.append((message_id, payload)),
        )

        namespace['ws_subscribe_notifications'](None, connection, {'id': 4, 'entry_id': 'home'})
        self.assertEqual(events, [
            ('ready', 4),
            (4, {'away_automatic': False, 'warnings': ['Thermostat control: unavailable'], 'price_outlook': {}}),
        ])
        listener = next(iter(listeners))
        coordinator.data['updated'] = 'another update'
        listener()
        self.assertEqual(len(events), 2)
        coordinator.settings['away_automatic'] = True
        listener()
        self.assertTrue(events[-1][1]['away_automatic'])
        self.assertEqual(len(events), 3)
        coordinator.data['warnings'].clear()
        coordinator.data['price_outlook'] = {'enabled': True, 'available': False, 'reason': 'No forecast',
                                             'reserve_hours': 6}
        listener()
        self.assertEqual(events[-1], (4, {'away_automatic': True, 'warnings': [], 'price_outlook': {
            'enabled': True, 'available': False, 'reason': 'No forecast',
        }}))
        connection.subscriptions.pop(4)()
        self.assertFalse(listeners)


class ManualHeatingCardEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_card_metadata_and_selected_state(self):
        handler = next(node for node in ast.parse(SOURCE.read_text()).body
                       if isinstance(node, ast.AsyncFunctionDef) and node.name == 'ws_manual_heating_card')
        self.assertIn('require_admin', [item.attr for item in handler.decorator_list if isinstance(item, ast.Attribute)])
        handler.decorator_list = []
        namespace = {'PilotCoordinator': Coordinator, 'DOMAIN': 'thermal_pilot'}
        exec(compile(ast.Module(body=[handler], type_ignores=[]), str(SOURCE), 'exec'), namespace)
        endpoint = namespace['ws_manual_heating_card']
        connection = Connection()
        home = Coordinator()
        home.settings['rooms'].append({'id': 'cool', 'name': 'Cool only'})
        home.manual_controls = lambda: {
            'room': {'modes': ['heat'], 'schedule': {'target': 10}},
            'cool': {'modes': ['cool']},
            'zone:pump': {'modes': ['heat']},
        }
        home.data['rooms']['room']['actual_activity'] = 1
        hass = types.SimpleNamespace(data={'thermal_pilot': {'_registered': True, 'home': home}})
        await endpoint(hass, connection, {'id': 1})
        self.assertEqual(connection.result['entries'], [{
            'entry_id': 'home', 'title': 'Home', 'language': 'fi',
            'rooms': [{'id': 'room', 'name': 'Garage'}],
        }])
        await endpoint(hass, connection, {'id': 2, 'rooms': ['home/room', 'missing/room']})
        entry, = connection.result['entries']
        self.assertEqual(entry['settings']['rooms'][0]['thermostat'], 'climate.private')
        self.assertEqual(entry['manual_controls'], {'room': home.manual_controls()['room']})
        self.assertEqual(entry['data']['rooms']['room']['actual_activity'], 1)
        self.assertNotIn('model', entry['data']['rooms']['room'])
        await endpoint(hass, connection, {'id': 3, 'rooms': []})
        self.assertEqual(connection.result['entries'], [])
