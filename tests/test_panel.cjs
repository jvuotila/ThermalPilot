const {readFrontendSource}=require('./frontend_source.cjs');
/* Template tests without a browser. This does not verify visual rendering. */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
let Component;
class Element {
  getBoundingClientRect(){return {left:0,top:0,right:context.window?.innerWidth||1280,bottom:context.window?.innerHeight||800};}
  attachShadow(){this.shadowRoot={innerHTML:'',querySelectorAll:()=>[],querySelector:()=>null};}
}
const context={HTMLElement:Element,customElements:{get:()=>undefined,define:(name,value)=>{Component=value;}},
  structuredClone,Date,Number,String,Object,Math,JSON,Infinity,console,setInterval,clearInterval,setTimeout,clearTimeout,confirm:()=>true};
vm.createContext(context);
vm.runInContext(readFrontendSource(path.join(__dirname,'../custom_components/thermal_pilot/frontend/panel.js')),context);
const panel=new Component();
{
 const copPanel=new Component();
 const now=Date.now();
 const at=hours=>new Date(now+hours*3600000).toISOString();
 copPanel.settings={rooms:[],house_heat_source:'air_to_water',heat_pump_cop_entity:'sensor.heating_cop',language:'fi'};
 copPanel._hass={states:{
  'sensor.heating_cop':{entity_id:'sensor.heating_cop',state:'3.2',attributes:{device_class:'power_factor',state_class:'measurement'}},
  'sensor.other_cop':{entity_id:'sensor.other_cop',state:'unavailable',attributes:{device_class:'power_factor',unit_of_measurement:'%'}},
  'sensor.unitless':{entity_id:'sensor.unitless',state:'3.1',attributes:{state_class:'measurement'}},
  'sensor.temperature':{entity_id:'sensor.temperature',state:'10',attributes:{device_class:'temperature',unit_of_measurement:'°C'}},
  'input_number.cop':{entity_id:'input_number.cop',state:'3',attributes:{}},
 }};
 copPanel.info={source_fields:[
  ['house_heat_source','Heat source','select:air_to_water,ground_source'],
  ['house_distribution','Heat distribution','select:water_floor'],
  ['heat_pump_cop_entity','Heat pump COP sensor (optional)','sensor',{}],
 ],data:{
  price_chart:[{start:at(-6),end:at(6),price:10}],
  weather_forecast:[{datetime:at(1),temperature:0,condition:'cloudy'}],
  heat_pump_cop:{
   observed:[{time:now/1000-3600,cop:2.4,outdoor:-3},{time:now/1000-1800,cop:2.8,outdoor:-2}],
   forecast:[{time:now/1000+3600,cop:3.3,outdoor:0},{time:now/1000+7200,cop:3.5,outdoor:1,basis:'initial'}],
  },
 }};
 const copSettings=()=>copPanel.settingsView('rooms');
 const houseFields=[...copSettings().matchAll(/data-field="source\.([^"]+)"/g)].map(match=>match[1]);
 const heatSourceIndex=houseFields.indexOf('house_heat_source');
 assert.notEqual(heatSourceIndex,-1);
 assert.deepEqual(houseFields.slice(heatSourceIndex,heatSourceIndex+3),['house_heat_source','heat_pump_cop_entity','house_distribution']);
 assert.match(copSettings(),/value="sensor.heating_cop" selected/);
 assert.match(copSettings(),/value="sensor.other_cop"/);
 const copPicker=()=>copSettings().match(/<select data-field="source\.heat_pump_cop_entity">[\s\S]*?<\/select>/)[0];
 assert.match(copPicker(),/value="sensor\.temperature"/);
 assert.match(copPicker(),/value="sensor\.unitless"/);
 assert.doesNotMatch(copPicker(),/value="input_number\.cop"/);
 copPanel.settings.heat_pump_cop_entity='sensor.unitless';
 assert.match(copPicker(),/value="sensor\.unitless" selected/);
 copPanel.settings.heat_pump_cop_entity='sensor.missing_cop';
 assert.match(copPicker(),/<option selected value="sensor\.missing_cop"/);
 copPanel.settings.heat_pump_cop_entity='sensor.heating_cop';
 copPanel.settings.house_heat_source='ground_source';
 assert.doesNotMatch(copSettings(),/source.heat_pump_cop_entity/);
 copPanel.settings.house_heat_source='air_to_water';
 const latest=copPanel.copTimeline({
  data:{forecast:[
   {time:now/1000-4500,end:now/1000-900,cop:6.9,outdoor:-2},
   {time:now/1000-900,end:now/1000+2700,cop:2.5,outdoor:-7.5},
   {time:now/1000+2700,end:now/1000+6300,cop:3.3,outdoor:0},
  ]},
  start:now-7200000,end:now+7200000,left:100,width:240,now,
  detailAttributes:detail=>`aria-label="${detail}"`,
 });
 assert.match(latest.svg,/data-cop-series="forecast"><path d="M220 [^"]* L/);
 assert.doesNotMatch(latest.svg,/COP: 6,9/);
 assert.doesNotMatch(latest.svg,/<circle[^>]* r="2"/);
 assert.match(latest.svg,/<circle[^>]* r="6" fill="transparent"/);
 for(const width of [320,1200]){
  copPanel.priceChartWidth=width;
  const chart=copPanel.priceChart();
  assert.match(chart,/data-cop-timeline[\s\S]*data-cop-series="observed"[\s\S]*data-cop-series="forecast"[\s\S]*data-weather/);
  const measuredSeries=chart.match(/<g data-cop-series="observed">([^]*?)<\/g>/)[1];
  assert.doesNotMatch(measuredSeries,/<path\b/,'Measured samples are dots only');
  assert.equal((measuredSeries.match(/data-chart-detail=/g)||[]).length,2,'Only actual samples have tooltips');
  assert.equal((measuredSeries.match(/<circle[^>]* r="2"/g)||[]).length,2);
  assert.match(chart,/data-cop-series="forecast"><path d="M[^"]* L[^"]*"[^>]*stroke-dasharray/);
  assert.match(chart,/COP-ennuste · COP: 3,3/);
  assert.match(chart,/COP-ennuste · Alkuarvio · COP: 3,5/);
 }
 assert.doesNotMatch(copPanel.priceChart(true),/data-cop-timeline/);
 copPanel.info.data.heat_pump_cop=null;
 assert.doesNotMatch(copPanel.priceChart(),/data-cop-timeline/);
}
const quarterRows=vm.runInContext('quarterHourObservations',context);
const hour=new Date(2026,9,10,0,0,0).getTime()/1000;
const samples=[
 {room_id:'history-room',time:hour+3*60,temperature:20,prediction:20.1,suggested_heat:1,activity:0,suggested_setpoint:21.5},
 {room_id:'history-room',time:hour+12*60,temperature:20.2,prediction:20.3,suggested_heat:0,activity:1,suggested_setpoint:19},
 {room_id:'history-room',time:hour+21*60,temperature:20.4,prediction:null,suggested_heat:null,activity:null,suggested_setpoint:null},
];
const quarters=quarterRows(samples.slice().reverse());
assert.equal(quarters.length,2);assert.equal(quarters[0].time,hour+12*60);assert.equal(quarters[1].interval_start,hour+15*60);
const historyPanel=new Component();historyPanel.settings={rooms:[{id:'history-room',name:'Study'}]};historyPanel.info={data:{}};historyPanel.history=samples.map(row=>({...row,time:Date.now()/1000-1800+(row.time-hour)}));
historyPanel.tab='history';
historyPanel.roomDisclosureState.set('history:history-room',true);
assert.doesNotMatch(historyPanel.historyView(),/data-temperature-time-tick/,'Closed room group skips even an open room');
historyPanel.historySectionOpen('history:room-cards-accordion',false);
historyPanel.saveHistorySection('history:room-cards-accordion',true);
const readableHistory=historyPanel.historyView();
assert.match(readableHistory,/Measured temperature/);assert.match(readableHistory,/Saved 3-hour forecast/);assert.match(readableHistory,/No completed 3-hour forecasts/);
assert.match(readableHistory,/data-temperature-time-tick/);
assert.doesNotMatch(readableHistory,/<th>15-minute interval<|Each row shows the latest observation|Table shows up to 288 intervals/);
assert.doesNotMatch(readableHistory,/data-room-history|Suggested heating and relay history|Loading Home Assistant history|Relay On means/);assert.match(readableHistory,/data-history-period/);assert.doesNotMatch(readableHistory,/Open full Home Assistant history|room-history-link/);
assert.doesNotMatch(readableHistory,/Suggested thermostat target \(°C\)|not an average/);
assert.doesNotMatch(readableHistory,/>Idle<|>Inactive<|>Heating</);
const chartWithLargePrediction=historyPanel.chart([{time:hour,temperature:20,prediction:25}],'temperature','prediction');
assert.match(chartWithLargePrediction,/25.1 °C/);assert.match(chartWithLargePrediction,/stroke-dasharray/);
console.log('Readable history tests passed (quarter-hour latest observations, legends, compact cards without the raw table, scale includes both lines).');

const accordionPanel=new Component();accordionPanel.settings={rooms:[{id:'room-a',name:'Study'}],heating_enabled:true};
accordionPanel.info={data:{rooms:{'room-a':{name:'Study',learning_progress:{percent:62.5}}}}};accordionPanel.tab='overview';
assert.doesNotMatch(accordionPanel.overview(),/data-room-accordion="room-a" open/);
assert.match(accordionPanel.overview(),/63% initial data/);
accordionPanel.roomDisclosureState.set('overview:room-a',true);
assert.match(accordionPanel.overview(),/data-room-accordion="room-a" open/);
accordionPanel.tab='history';assert.doesNotMatch(accordionPanel.historyView(),/data-room-accordion="room-a" open/);
assert.match(accordionPanel.historyView(),/63% initial data/);
accordionPanel.roomDisclosureState.set('history:room-a',true);
assert.match(accordionPanel.historyView(),/data-room-accordion="room-a" open/);
accordionPanel.roomDisclosureState.set('history:room-a',false);
assert.doesNotMatch(accordionPanel.historyView(),/data-room-accordion="room-a" open/);
const dateLearning=accordionPanel.learningView({model:{heated_hours:6,idle_hours:12},learning_progress:{percent:75,estimated_days_to_initial:2,estimated_initial_completion:'2026-10-13T12:00:00+00:00',rate_history_hours:48}});
assert.match(dateLearning,/Estimated initial-data completion/);assert.match(dateLearning,/2026/);assert.match(dateLearning,/75%/);
console.log('Room accordion tests passed (closed by default, summary learning progress, independently remembered Plan/History states).');

(async()=>{
 let ToastPanel,nextTimer=0;const timers=new Map(),callbacks=[];
 const toastContext={...context,customElements:{get:()=>undefined,define:(_,value)=>ToastPanel=value},
  setTimeout:(callback,delay)=>{assert.equal(delay,5000);callbacks.push(callback);timers.set(++nextTimer,callback);return nextTimer;},clearTimeout:id=>timers.delete(id)};
 vm.createContext(toastContext);vm.runInContext(readFrontendSource(path.join(__dirname,'../custom_components/thermal_pilot/frontend/panel.js')),toastContext);
 const toastPanel=new ToastPanel();toastPanel._hass={states:{}};toastPanel.settings={rooms:[]};toastPanel.info={source_fields:[],room_fields:[]};toastPanel.tab='settings';
 const handlers={},form={addEventListener:(name,handler)=>handlers[name]=handler,querySelector:()=>null,querySelectorAll:()=>[]};let removed=0;
 toastPanel.shadowRoot.querySelector=selector=>selector==='#settings'?form:selector==='.save-toast'?{remove:()=>removed++}:null;
 toastPanel.call=async()=>{};toastPanel.render();await handlers.submit({preventDefault(){}});
 assert.match(toastPanel.shadowRoot.innerHTML,/<div class="message save-toast notice-info" role="status"/);
 assert.match(toastPanel.shadowRoot.innerHTML,/position:fixed;bottom:/);
 assert.equal(timers.size,1);
 await handlers.submit({preventDefault(){}});assert.equal(timers.size,1);
 const timer=[...timers.values()][0];timer();assert.equal(toastPanel.message,'');assert.equal(removed,1);
 console.log('Save notification tests passed (bottom overlay, five-second dismissal, replacement on repeat save).');
})().catch(error=>{console.error(error);process.exitCode=1;});
// Saving feedback must describe the current attempt, including repeated saves and failure.
(async()=>{
 const savePanel=new Component();savePanel._hass={states:{}};
 savePanel.settings={rooms:[]};savePanel.info={source_fields:[],room_fields:[]};savePanel.tab='settings';
 const handlers={},button={textContent:'Save settings'},control={disabled:false};let removed=0;
 const form={addEventListener:(name,handler)=>handlers[name]=handler,querySelector:()=>button,querySelectorAll:()=>[control,button]};
 savePanel.shadowRoot.querySelector=selector=>selector==='#settings'?form:selector==='.message'?{remove:()=>removed++}:null;
 savePanel.message='Old save confirmation';savePanel.render();handlers.input({});
 assert.equal(savePanel.message,'');assert.equal(removed,1);
 let finish,calls=0;savePanel.call=()=>{calls++;return new Promise(resolve=>finish=resolve);};
 const first=handlers.submit({preventDefault(){}});
 assert.equal(button.textContent,'Saving…');assert.equal(control.disabled,true);assert.equal(savePanel.message,'');
 await handlers.submit({preventDefault(){}});assert.equal(calls,1);
 finish();await first;assert.match(savePanel.message,/^Settings saved at /);assert.equal(savePanel.saving,false);
 handlers.change();assert.equal(savePanel.message,'');
 const second=handlers.submit({preventDefault(){}});assert.equal(calls,2);finish();await second;
 assert.match(savePanel.message,/^Settings saved at /);
 savePanel.call=async()=>{throw new Error('Connection lost');};
 await handlers.submit({preventDefault(){}});assert.equal(savePanel.message,'Settings were not saved: Connection lost');
 console.log('Save feedback tests passed (clear on edit, saving state, duplicate prevention, repeat success and failure).');
})().catch(error=>{console.error(error);process.exitCode=1;});
panel._hass={states:{'sensor.price':{entity_id:'sensor.price',attributes:{friendly_name:'<script>alert(1)</script>'}}}};
panel.settings={heating_enabled:true,apply_season_setpoints:false,rooms:[]};
panel.info={settings:panel.settings,source_fields:[['price_entity','Price sensor','sensor']],room_fields:[],room_defaults:{},data:{warnings:[],rooms:{},history_info:{rows:0,bytes:0},collection:{collecting:false},heating_active:true}};
panel.tab='settings';panel.render();assert.match(panel.shadowRoot.innerHTML,/Save settings/);assert.match(panel.shadowRoot.innerHTML,/data-field="source.price_entity"/);assert.match(panel.shadowRoot.innerHTML,/&lt;script&gt;/);assert.doesNotMatch(panel.shadowRoot.innerHTML,/<script>alert/);
panel.tab='overview';panel.render();assert.match(panel.shadowRoot.innerHTML,/ThermalPilot status/);assert.doesNotMatch(panel.shadowRoot.innerHTML,/Set passive/);assert.match(panel.shadowRoot.innerHTML,/Simulation is active\. ThermalPilot does not control heating\./);
panel.settings.apply_season_setpoints=true;panel.render();assert.match(panel.shadowRoot.innerHTML,/season transitions can change thermostat targets/);
panel.tab='history';panel.history=[];panel.render();assert.match(panel.shadowRoot.innerHTML,/Last heating season/);assert.doesNotMatch(panel.shadowRoot.innerHTML,/Download observations|id="export"/);
console.log('Panel template tests passed (settings, status, history, command-mode banner, escaping).');

// Exercise the actual click handler with and without secure-context UUID support.
for(const mode of ['native','http','missing']){
  let serial=0;
  if(mode==='native')context.crypto={randomUUID:()=>`00000000-0000-4000-8000-${String(++serial).padStart(12,'0')}`};
  else if(mode==='http')context.crypto={getRandomValues:bytes=>{require('node:crypto').randomFillSync(bytes);return bytes;}};
  else delete context.crypto;
  const testPanel=new Component();let click;
  testPanel._hass={states:{}};
  testPanel.tab='rooms';
  testPanel.settings={rooms:[],price_entity:'sensor.original'};
  testPanel.info={source_fields:[],room_fields:[],room_defaults:{name:'',baseline:20}};
  testPanel.shadowRoot.querySelector=selector=>selector==='#add'?{addEventListener:(event,handler)=>{assert.equal(event,'click');click=handler;}}:null;
  testPanel.shadowRoot.querySelectorAll=selector=>selector==='[data-field]'?[{dataset:{field:'source.price_entity'},type:'text',value:'sensor.unsaved'}]:[];
  testPanel.render();
  assert.equal(typeof click,'function');click();click();
  assert.equal(testPanel.settings.price_entity,'sensor.unsaved');
  assert.equal(testPanel.settings.rooms.length,2);
  assert.equal(testPanel.settings.rooms[0].baseline,20);
  const ids=testPanel.settings.rooms.map(room=>room.id);
  ids.forEach(id=>assert.match(id,/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i));
  assert.notEqual(ids[0],ids[1]);
  assert.match(testPanel.shadowRoot.innerHTML,/New room/);
}
console.log('Add Room click tests passed (native UUID, HTTP-compatible crypto, no crypto, unsaved settings).');

// Shared fixtures also exercise the Python setup-selector rules.
const cases=JSON.parse(fs.readFileSync(path.join(__dirname,'entity_selector_cases.json'),'utf8'));
const matches=vm.runInContext('entityMatches',context);
for(const item of cases){
  for(const kind of ['temperature','power','price','target','activity','relay','water'])assert.equal(matches(item,{kind}),item.matches.includes(kind),`${item.entity_id}: ${kind}`);
}
const filterPanel=new Component();filterPanel._hass={states:Object.fromEntries(cases.map(item=>[item.entity_id,item]))};
for(const [key,domain,kind,expected] of [
  ['temperature_entity','sensor','temperature',['sensor.room','sensor.template','sensor.temperature_state']],
  ['power_entity','sensor','power',['sensor.power','sensor.power_template']],
  ['price_entity','sensor','price',['sensor.price','sensor.price_legacy']],
  ['baseline_entity','input_number,number,sensor','target',['input_number.target','number.target','sensor.room','sensor.template','sensor.temperature_state']],
  ['water_entity','sensor,climate','water',['sensor.room','sensor.template','sensor.temperature_state','climate.panasonic_heat_pump_main_z1_temp']],
  ['activity_entity','sensor,binary_sensor,switch','activity',['sensor.state','sensor.custom_state','sensor.digital','binary_sensor.heat','switch.valve']],
  ['activity_entity','switch','relay',['switch.valve']],
]){
 const html=filterPanel.field([key,key,domain,{kind}],{[key]:''},'source');
 for(const item of cases)assert.equal(html.includes(`value="${item.entity_id}"`),expected.includes(item.entity_id),`${key}: ${item.entity_id}`);
}
const retained=filterPanel.field(['temperature_entity','Temperature','sensor',{kind:'temperature'}],{temperature_entity:'sensor.humidity'},'room0');
assert.match(retained,/selected value="sensor.humidity"/);assert.match(retained,/does not match filter/);
const missing=filterPanel.field(['temperature_entity','Temperature','sensor',{kind:'temperature'}],{temperature_entity:'sensor.missing'},'room0');assert.match(missing,/unavailable/);
assert.equal(matches({entity_id:'sensor.room',state:'20',attributes:{device_class:'temperature',valve:'open'}},{kind:'activity'},{activity_attribute:'valve'}),true);
console.log('Typed selector tests passed (temperature, power, prices, targets, activity, retained selections).');

const sortedPanel=new Component();sortedPanel._hass={states:{}};sortedPanel.tab='rooms';sortedPanel.history=[];
sortedPanel.settings={rooms:[{id:'z',name:'Zulu'},{id:'b',name:'beta'},{id:'a',name:'Alpha'},{id:'new',name:''}]};
sortedPanel.info={source_fields:[],room_fields:[['name','Room name','text']],room_defaults:{},data:{rooms:{z:{name:'Zulu'},b:{name:'beta'},a:{name:'Alpha'}}}};
const settingsHTML=sortedPanel.settingsView();
assert.doesNotMatch(settingsHTML,/<details[^>]*\bopen\b/);
assert.equal((settingsHTML.match(/<details(?:\s[^>]*)?>/g)||[]).length,4);
assert.ok(settingsHTML.indexOf('<summary><span data-user-text>Alpha')<settingsHTML.indexOf('<summary><span data-user-text>beta'));
assert.ok(settingsHTML.indexOf('<summary><span data-user-text>beta')<settingsHTML.indexOf('<summary><span data-user-text>Zulu'));
assert.ok(settingsHTML.indexOf('<summary><span data-user-text>Zulu')<settingsHTML.indexOf('<summary><span data-user-text>New room'));
assert.match(settingsHTML,/<summary><span data-user-text>Alpha[\s\S]*?<\/summary>[\s\S]*?data-field="room2.name"/);
assert.deepEqual(sortedPanel.settings.rooms.map(r=>r.id),['z','b','a','new']);
const overviewHTML=sortedPanel.overview(),historyHTML=sortedPanel.historyView();
for(const html of [overviewHTML,historyHTML])assert.ok(html.indexOf('<h2><span data-user-text>Alpha')<html.indexOf('<h2><span data-user-text>beta')&&html.indexOf('<h2><span data-user-text>beta')<html.indexOf('<h2><span data-user-text>Zulu'));
let removalButtons=[];
sortedPanel.shadowRoot.querySelectorAll=selector=>{
 if(selector==='[data-field]')return [{dataset:{field:'room0.name'},type:'text',value:'Zulu edited'}];
 if(selector==='[data-remove]')return removalButtons=[...sortedPanel.shadowRoot.innerHTML.matchAll(/data-remove="(\d+)"/g)].map(m=>({dataset:{remove:m[1]}}));
 return [];
};
sortedPanel.render();context.confirm=()=>false;removalButtons.find(b=>b.dataset.remove==='2').onclick();
assert.equal(sortedPanel.settings.rooms.length,4);
context.confirm=()=>true;removalButtons.find(b=>b.dataset.remove==='2').onclick();
assert.deepEqual(sortedPanel.settings.rooms.map(r=>r.id),['z','b','new']);
assert.equal(sortedPanel.settings.rooms[0].name,'Zulu edited');
console.log('Alphabetical room tests passed (Settings, Plan, History, stable IDs, editing and removal).');

// Cancelling a learning reset must never contact the integration.
(async()=>{
 const resetPanel=new Component();resetPanel._hass={states:{}};
 resetPanel.settings={rooms:[{id:'reset-room',name:'Study'}]};
 resetPanel.info={source_fields:[],room_fields:[]};resetPanel.tab='rooms';
 let resetButton,calls=0;
 resetPanel.shadowRoot.querySelectorAll=selector=>selector==='[data-reset]'?[resetButton={dataset:{reset:'reset-room'}}]:[];
 resetPanel.call=async(type,args)=>{assert.equal(type,'reset');assert.equal(args.room_id,'reset-room');calls++;};
 resetPanel.render();
 assert.match(resetPanel.shadowRoot.innerHTML,/title="Reset learning for this room"/);
 assert.match(resetPanel.shadowRoot.innerHTML,/title="Remove room"/);
 assert.doesNotMatch(resetPanel.shadowRoot.innerHTML,/>Remove room<|>Reset learning for this room</);
 context.confirm=()=>false;await resetButton.onclick();assert.equal(calls,0);
 context.confirm=()=>true;await resetButton.onclick();assert.equal(calls,1);
 console.log('Room action tests passed (icon tooltips, cancelled deletion, confirmed/cancelled learning reset).');
})().catch(error=>{console.error(error);process.exitCode=1;});

const namePanel=new Component();namePanel._hass={states:{
 'sensor.bedroom_temperature':{entity_id:'sensor.bedroom_temperature',attributes:{device_class:'temperature',friendly_name:'Bedroom temperature'}},
 'sensor.other':{entity_id:'sensor.other',attributes:{device_class:'temperature',friendly_name:'Bedroom temperature'}},
 'sensor.humidity':{entity_id:'sensor.humidity',attributes:{device_class:'humidity',friendly_name:'Bedroom humidity'}},
}};
const friendlyHTML=namePanel.field(['temperature_entity','Temperature','sensor',{kind:'temperature'}],{temperature_entity:'sensor.bedroom_temperature'},'room0');
assert.match(friendlyHTML,/<option data-user-text value="sensor.bedroom_temperature" selected>Bedroom temperature<\/option>/);
assert.match(friendlyHTML,/<option data-user-text value="sensor.other" >Bedroom temperature<\/option>/);
const visibleLabels=[...friendlyHTML.matchAll(/<option[^>]*>([^<]*)<\/option>/g)].map(m=>m[1]);
assert.ok(visibleLabels.every(label=>!label.includes('sensor.')&&!label.includes(' · ')));
const retainedName=namePanel.field(['temperature_entity','Temperature','sensor',{kind:'temperature'}],{temperature_entity:'sensor.humidity'},'room0');
assert.match(retainedName,/>Bedroom humidity \(does not match filter\)<\/option>/);
console.log('Friendly-name selector tests passed (selected names, distinct IDs for duplicate names, retained names).');

const groupedPanel=new Component();groupedPanel._hass={states:{}};
groupedPanel.settings={boost:1.5,setback:1,lag_hours:3,water_reference:32,price_entity:'',rooms:[]};
groupedPanel.info={source_fields:[['price_entity','Price','sensor',{kind:'price'}],['boost','Boost','number',0,5],['setback','Reduction','number',0,5],['lag_hours','Lag','number',.25,12]],room_fields:[]};
const groupedHTML=groupedPanel.settingsView();
const sharedSection=groupedHTML.match(/<section class="settings-shared"><h2>Shared room and zone settings<\/h2>[\s\S]*?<\/section>/)[0];
for(const key of ['boost','setback']){
 assert.match(sharedSection,new RegExp(`data-field="source.${key}"`));
 assert.equal(groupedHTML.split(`data-field="source.${key}"`).length-1,1);
}
assert.ok(!sharedSection.includes('source.price_entity'));assert.ok(!sharedSection.includes('source.lag_hours'));assert.match(groupedHTML.match(/<section class="settings-house">[\s\S]*?<\/section>/)[0],/source.lag_hours/);
console.log('Shared-room section tests passed (global controls grouped once, source fields separate).');

const pumpSettingsPanel=new Component();
pumpSettingsPanel._hass={states:{}};
pumpSettingsPanel.settings={rooms:[],house_heat_source:'air_to_air',air_use_fan_only:true};
pumpSettingsPanel.info={source_fields:[
 ['air_heat_target','Pump target','number',12,30],
 ['air_fan_heat','Heating fan','text'],
 ['air_swing','Heating swing','text'],
 ['air_fan_idle','Standby fan','text'],
 ['air_swing_idle','Standby swing','text'],
],room_fields:[]};
const pumpFields=()=>[...pumpSettingsPanel.settingsView().matchAll(/data-field="source\.(air_[^"]+)"/g)].map(match=>match[1]);
assert.deepEqual(pumpFields(),['air_heat_target','air_fan_idle','air_swing_idle','air_fan_heat','air_swing']);
pumpSettingsPanel.settings.air_use_fan_only=false;
assert.deepEqual(pumpFields(),['air_fan_idle','air_swing_idle','air_fan_heat','air_swing']);


const preview=fs.readFileSync(path.join(__dirname,'../PREVIEW.html'),'utf8');
const previewInfo=JSON.parse(preview.match(/const demo=([\s\S]*?);const states=/)[1]);
const previewPanel=new Component();previewPanel._hass={states:{}};previewPanel.settings=previewInfo.settings;previewPanel.info=previewInfo;
const previewSettings=previewPanel.settingsView();
for(const field of previewInfo.source_fields){
 assert.equal(previewSettings.split(`data-field="source.${field[0]}"`).length-1,['fireplace_entity','fireplace_active_state','air_heat_target','static_price','nordpool_entry','nordpool_area','nordpool_vat','nordpool_margin','tibber_price_entity','transfer_fixed_price','transfer_day_start','transfer_day_price','transfer_night_start','transfer_night_price'].includes(field[0])?0:1,`${field[0]} must follow the preview settings`);
}
assert.match(previewSettings,/<h3>Electricity price settings<\/h3>/);
assert.match(previewSettings,/<h3>Integration settings<\/h3>/);
assert.match(previewSettings,/<h3>Thermostat settings<\/h3>/);
assert.match(previewSettings,/value="hourly">hourly average<\/option>/);
assert.match(previewSettings,/value="quarterly">15 minutes<\/option>/);
assert.match(previewSettings,/value="flexible">flexible<\/option>/);
const sourcesSection=previewSettings.match(/<section class="settings-sources">[\s\S]*?<\/section>/)[0];
assert.match(sourcesSection,/source.simulation_enabled/);
assert.match(previewSettings,/Shared room and zone settings/);
assert.match(previewSettings,/source.start_offset_minutes/);assert.match(previewSettings,/source.stop_offset_minutes/);
assert.doesNotMatch(previewSettings,/standing charge|room\d+\.activity_attribute|room\d+\.active_value|room\d+\.design_room_temp/i);
for(const field of [...previewInfo.source_fields,...previewInfo.room_fields])assert.ok(!/, C$/.test(field[1]),field[1]);
assert.match(previewSettings,/Target temperature \(°C\)/);
const flexPanel=new Component();
flexPanel.info=previewInfo;
flexPanel._hass={states:{}};
flexPanel.settings={...structuredClone(previewInfo.settings),language:'fi',minimum:18};
const flexRoom={...flexPanel.settings.rooms.find(room=>!room.is_garage),baseline:19.5};
let flexSettings=flexPanel.settingsView();
assert.match(flexSettings,/data-field="source.price_flex_threshold" value="25" required/);
assert.match(flexSettings,/data-field="source.price_flex_reduction" value="-0.5" required/);
assert.match(flexPanel.roomSettingsFields(flexRoom,0),/data-field="room0.allow_price_flex"/);
assert.match(flexPanel.priceFlexHelp(flexRoom,'room0'),/ylittää 25 c\/kWh.*vähintään 19,0 °C:ssa/);
flexPanel.shadowRoot.querySelector=selector=>selector==='[data-field="room0.baseline"]'?{value:'20.2',valueAsNumber:20.2}:null;
assert.match(flexPanel.priceFlexHelp(flexRoom,'room0',true),/vähintään 19,7 °C:ssa/);
flexPanel.settings.price_flex_reduction=-5;
assert.match(flexPanel.priceFlexHelp(flexRoom,'room0'),/vähintään 18,0 °C:ssa/);
assert.doesNotMatch(flexPanel.roomSettingsFields({...flexRoom,is_garage:true},0),/allow_price_flex/);
flexPanel.settings.price_entity='static';
flexSettings=flexPanel.settingsView();
assert.doesNotMatch(flexSettings,/source.price_flex_(threshold|reduction)/);
assert.doesNotMatch(flexPanel.roomSettingsFields(flexRoom,0),/allow_price_flex/);
const planHTML=previewPanel.overview();assert.match(planHTML,/Thermostat timing/);assert.match(planHTML,/Change target at/);
console.log('Version 0.9.21 preview tests passed (offset controls, simplified rooms, Celsius labels, timing table).');
for(const [value,color] of [[-5,'#88ad91'],[0,'#88ad91'],[14.99,'#88ad91'],[15,'#a8b782'],[20,'#c3b577'],[25,'#c7a46e'],[35,'#cc936c'],[50,'#c9796b'],[60,'#ac605c'],[90,'#ac605c']])assert.equal(vm.runInContext(`priceColor(${value})`,context),color);
const pricePanel=new Component();pricePanel.settings={rooms:Array.from({length:10},(_,i)=>({id:'r'+i,name:'Room '+i}))};pricePanel.clientWidth=3300;pricePanel.historyHours=48;
const priceTime=Date.now()-300000;
pricePanel.info={data:{price_chart:[{start:new Date(priceTime).toISOString(),end:new Date(priceTime+900000).toISOString(),price:-5}],rooms:{r0:{plan:{commands:[{time:new Date(priceTime).toISOString(),action:'raise'},{time:new Date(priceTime+600000).toISOString(),action:'lower'}]}}}}};
let priceHTML=pricePanel.priceChart();assert.match(priceHTML,/height:630px/);assert.match(priceHTML,/id="price-accordion" open/);assert.match(priceHTML,/Suggested heating On/);assert.doesNotMatch(priceHTML,/NaN/);pricePanel.clientWidth=1200;assert.match(pricePanel.priceChart(),/height:630px/);
pricePanel.history=[{room_id:'r0',time:priceTime/1000,price:60,suggested_heat:1,activity:1}];priceHTML=pricePanel.priceChart(true);assert.match(priceHTML,/height:810px/);assert.match(priceHTML,/Actual relay On/);assert.match(priceHTML,/#ac605c/);pricePanel.history=[{room_id:'r0',time:priceTime/1000}];assert.match(pricePanel.priceChart(true),/Total electricity price/);const savedPublished=pricePanel.info.data.price_chart;pricePanel.info.data.price_chart=[];assert.match(pricePanel.priceChart(true),/No electricity prices are available for this period/);pricePanel.info.data.price_chart=savedPublished;
console.log('Electricity chart checks passed: thresholds, negative prices, real windows, missing history, ten rooms, fixed height.');
// Size the SVG from its rendered viewport immediately and on resize.
let sizingComponent,resizeCallback,replacedHTML,disconnects=0;
const sizingContext={...context,document:{createElement:()=>{const template={innerHTML:''};template.content={querySelector:()=>({html:template.innerHTML})};return template;}},customElements:{get:()=>undefined,define:(name,value)=>sizingComponent=value},ResizeObserver:class{constructor(callback){resizeCallback=callback;}observe(){}disconnect(){disconnects++;}}};
vm.createContext(sizingContext);vm.runInContext(readFrontendSource(path.join(__dirname,'../custom_components/thermal_pilot/frontend/panel.js')),sizingContext);
const sized=new sizingComponent();sized.settings=pricePanel.settings;sized.info=pricePanel.info;sized.tab='overview';
const viewport={clientWidth:3024,querySelector:()=>({clientWidth:3000,replaceWith:svg=>replacedHTML=svg.html})};sized.shadowRoot.querySelector=()=>viewport;sized.mountPriceChartSizing();
assert.equal(sized.priceChartWidth,3000);assert.match(replacedHTML,/viewBox="0 0 3000 630"/);resizeCallback([{contentRect:{width:1800}}]);assert.match(replacedHTML,/viewBox="0 0 1800 630"/);resizeCallback([{contentRect:{width:0}}]);assert.equal(sized.priceChartWidth,1800);sized.mountPriceChartSizing();assert.equal(disconnects,1);
console.log('Price chart layout checks passed (immediate container measurement, resize, collapsed container, observer cleanup).');

{
 const storage=new Map();
 context.localStorage={getItem:key=>storage.get(key)||null,setItem:(key,value)=>storage.set(key,value)};
 const panel=new Component();
 panel.settings=pricePanel.settings;
 panel.info=pricePanel.info;
 panel.historyHours=48;
 panel.history=[{room_id:'r0',time:priceTime/1000,price:60,suggested_heat:1,activity:1}];
 const marks=(html,fill)=>[...html.matchAll(/<rect data-chart-detail="[\s\S]*?"[^>]* x="([^"]+)" y="([^"]+)" width="([^"]+)"[^>]* fill="([^"]+)"/g)]
   .filter(mark=>mark[4]===fill).map(mark=>({x:Number(mark[1]),y:Number(mark[2]),width:Number(mark[3])}));
 const stripes='url(#suggested-heating-stripes)';
 let historyHTML=panel.priceChart(true);
 assert.match(historyHTML,/<label class="history-plan-toggle"><span>Hide past plans<\/span><input/);
 assert.match(historyHTML,/\.history-plan-toggle\{[^}]*flex-direction:row/);
 assert.match(historyHTML,/role="switch" data-history-plan-toggle >/);
 assert.equal(marks(historyHTML,stripes).length,2);
 const chartViewport={};
 panel.shadowRoot.querySelector=selector=>selector==='.price-chart-viewport'?chartViewport:null;
 panel.replacePriceChartSvg=(_viewport,history)=>{historyHTML=panel.priceChart(history);};
 panel.setPastHeatingSuggestions(false);
 assert.match(historyHTML,/role="switch" data-history-plan-toggle checked/);
 const upcoming=marks(historyHTML,stripes);
 const [recorded]=marks(historyHTML,'#EC7063');
 assert.equal(upcoming.length,1);
 assert.equal(upcoming[0].y,recorded.y);
 assert.ok(upcoming[0].x>=recorded.x+recorded.width-0.000001);
 assert.match(historyHTML,/Actual relay On/);
 assert.match(historyHTML,/Upcoming plan in displayed period/);
 assert.match(historyHTML,/height:630px/);
 const restored=new Component();
 assert.equal(restored.historySectionOpen('chart:suggested-heating'),false);
 assert.match(panel.priceChart(false),/Suggested heating On/);
 assert.doesNotMatch(panel.priceChart(false),/role="switch" data-history-plan-toggle/);
 panel.setPastHeatingSuggestions(true);
 assert.match(historyHTML,/role="switch" data-history-plan-toggle >/);
 const separatePlans=marks(historyHTML,stripes);
 assert.equal(separatePlans.length,2);
 assert.notEqual(separatePlans[1].y,marks(historyHTML,'#EC7063')[0].y);
 assert.match(historyHTML,/height:810px/);
 const enabled=new Component();
 assert.equal(enabled.historySectionOpen('chart:suggested-heating',false),true);
 delete context.localStorage;
}

const trend=new Component();trend.info={data:{price_chart:[{start:'2026-10-10T00:00:00Z',end:'2026-10-12T00:00:00Z'}]}};
const trendStart=Date.parse('2026-10-10T00:00:00Z')/1000;
trend.statusHistory=[{time:trendStart,outdoor:4,water:31},{time:trendStart+300,outdoor:4.5,water:32}];
const spark=trend.statusSparkline('outdoor','#2196f3');assert.match(spark,/status-sparkline/);assert.match(spark,/L300.00,/);assert.doesNotMatch(spark,/NaN/);assert.equal(trend.statusSparkline('missing','#16b957'),'');
console.log('Status temperature trends use observations within the price chart period and fill the card width.');

for(const [temperature,color] of [[-40,'#154360'],[-30,'#154360'],[-25,'#1B4F72'],[-20,'#2874A6'],[-10,'#3498DB'],[-5,'#85C1E9'],[0,'#82E0AA'],[5,'#2ECC71'],[10,'#239B56'],[20,'#186A3B'],[25,'#B7950B'],[30,'#CB4335'],[35,'#E74C3C'],[40,'#E74C3C']])assert.equal(vm.runInContext(`outdoorColor(${temperature})`,context).toLowerCase(),color.toLowerCase());
assert.match(trend.statusSparkline('outdoor','#2196f3'),/linearGradient/);assert.doesNotMatch(trend.statusSparkline('water','#16b957'),/linearGradient/);
console.log('Outdoor temperature gradient checks passed for every threshold and out-of-range readings.');

pricePanel.history=[{room_id:'r0',time:priceTime/1000,price:20,suggested_heat:1,activity:1}];
const spacedLabels=pricePanel.priceChart(true);assert.match(spacedLabels,/<foreignObject x="20"[^>]*width="190"/);assert.doesNotMatch(spacedLabels,/>Suggested<\/text>|>Relay<\/text>/);assert.match(spacedLabels,/text-overflow:ellipsis/);
console.log('History room names and activity labels occupy separate columns; long names retain a tooltip.');

const axisHTML=pricePanel.priceChart(true);
const shortAxisLabels=Array.from(axisHTML.matchAll(/>(\d{2}\.\d{2}\. \d{2}:(\d{2}))<\/text>/g));
assert.ok(shortAxisLabels.length>0);
for(const match of shortAxisLabels)assert([0,15,30,45].includes(Number(match[2])));
assert.doesNotMatch(axisHTML,/>\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}<\/text>/);
assert.match(axisHTML,/Start: \d{2}\.\d{2}\.\d{4} \d{2}:\d{2}/);
pricePanel.history=[];assert.match(pricePanel.priceChart(true),/Total electricity price/);
console.log('History chart uses known past source prices without old observation prices, and labels quarter-hour boundaries.');

pricePanel.history=[{room_id:'r0',time:priceTime/1000-86400,price:99,activity:1,suggested_heat:1}];
const focusedHistory=pricePanel.priceChart(true);assert.doesNotMatch(focusedHistory,/Selected period: 48 hours/);assert.match(focusedHistory,/99.00 c\/kWh/);assert.doesNotMatch(focusedHistory,/Price color thresholds/);assert.match(focusedHistory,/Now<\/text>/);assert.match(focusedHistory,/Total electricity price/);
console.log('History chart includes selected past days and omits the numeric color key.');

const statusPanel=new Component();statusPanel.settings={rooms:[],heating_enabled:true,water_entity:'sensor.heating_water'};statusPanel.info={data:{rooms:{},history_info:{started_at:1791590400}}};const statusOrder=statusPanel.overview();const order=['Operation','Outdoor temperature','Heating water temperature','Data collection','Latest recorded observation','Last update'];for(let i=1;i<order.length;i++)assert(statusOrder.indexOf('<dt>'+order[i-1])<statusOrder.indexOf('<dt>'+order[i]));assert.doesNotMatch(statusOrder,/toggle-active/);assert.match(statusOrder,/Collection started:/);
statusPanel.render();assert.match(statusPanel.shadowRoot.innerHTML,/role="tablist"/);assert.match(statusPanel.shadowRoot.innerHTML,/role="tabpanel"/);assert.match(statusPanel.shadowRoot.innerHTML,/aria-selected="true"/);assert.match(statusPanel.shadowRoot.innerHTML,/status-pill.active\{background:#2ecc7126/);
console.log('Tabs and status cards checks passed (accessible roles, green active badges, order, collection date, no duplicate passive button).');

assert.doesNotMatch(statusOrder,/Current outdoor reading\.|Measured heating-water temperature\.|Room observations for learning\./);
const badgePanel=new Component();badgePanel.settings={rooms:[{id:'a'},{id:'b'}],simulation_enabled:true};
badgePanel.info={data:{updated:'2026-10-11T12:00:00Z',history_info:{started_at:new Date('2026-08-01T12:00:00Z').getTime()/1000},collection_evidence:{rooms:2,heating_hours:120,idle_hours:120},source_status:{prices:true,outdoor:true,water:true}}};
assert.equal(badgePanel.collectionQuality().label,'High');
for(const [hours,label] of [[0,'Low'],[3,'Limited'],[12,'Developing'],[48,'Good'],[120,'High']]){badgePanel.info.data.collection_evidence.heating_hours=hours;assert.equal(badgePanel.collectionQuality().label,label);}
badgePanel.info.data.history_info.started_at=new Date('2026-10-11T00:00:00Z').getTime()/1000;assert.equal(badgePanel.collectionQuality().label,'Low');
assert.match(badgePanel.controlBadges(),/Sources ready/);
badgePanel.info.data.source_status.water=false;assert.match(badgePanel.controlBadges(),/Sources missing/);assert.match(badgePanel.controlBadges(),/Missing or unusable: Heating water temperature/);
badgePanel.settings.simulation_enabled=false;assert.match(badgePanel.controlBadges(),/Confirmation required/);assert.doesNotMatch(badgePanel.controlBadges(),/>Live control</);
badgePanel.settings.simulation_enabled=true;badgePanel.settings.apply_season_setpoints=true;assert.match(badgePanel.controlBadges(),/Season setpoint control/);
assert.equal(vm.runInContext("dateLabel(new Date(2026,9,11,12))",context),'11.10.2026');
assert.equal(vm.runInContext("timeLabel(new Date(2026,9,11,12,15))",context),'11.10.2026 12:15');
console.log('Collection coverage levels, source readiness, honest control modes and Finnish dates passed.');

assert.match(statusPanel.overview(),/Data coverage: Low/);

const operationBadgeView=statusPanel.overview();
assert.doesNotMatch(operationBadgeView,/<div class="status-heading">[^]*?status-badges[^]*?<dl/);
assert.match(operationBadgeView,/<dt>Operation<\/dt>[^]*?status-badges[^]*?Sources not checked[^]*?<dt>Outdoor temperature/);

const flamePanel=new Component();flamePanel.settings={rooms:[{id:'flame',name:'Room',activity_entity:'switch.relay',thermostat:'climate.room'}]};
assert.match(flamePanel.roomHeatingBadge({actual_activity:1,plan:{heat:false}},'flame'),/room-heating actual/);
assert.match(flamePanel.roomHeatingBadge({actual_activity:0,plan:{heat:true}},'flame'),/room-heating idle/);
assert.match(flamePanel.roomHeatingBadge({actual_activity:0,plan:{heat:false}},'flame'),/room-heating idle/);
assert.match(flamePanel.roomHeatingBadge({actual_activity:null},'flame'),/room-heating unknown/);
flamePanel._hass={states:{'switch.relay':{state:'off'}}};assert.match(flamePanel.roomHeatingBadge({actual_activity:1,plan:{heat:false}},'flame'),/room-heating idle/);
flamePanel._hass.states['switch.relay'].state='on';assert.match(flamePanel.roomHeatingBadge({actual_activity:0},'flame'),/Actual heating: On/);
flamePanel._hass.states['switch.relay'].state='unavailable';assert.match(flamePanel.roomHeatingBadge({actual_activity:1},'flame'),/room-heating unknown/);
flamePanel.settings.rooms[0].activity_entity='';flamePanel._hass.states['climate.room']={state:'heat',attributes:{hvac_action:'heating'}};assert.match(flamePanel.roomHeatingBadge({},'flame'),/room-heating actual/);
flamePanel.info={data:{rooms:{flame:{name:'Room',actual_activity:1}}}};flamePanel.history=[];
assert.match(flamePanel.overview(),/<summary><h2><span data-user-text>Room<\/span> [^]*?room-heating actual/);
assert.match(flamePanel.historyView(),/<summary id="history-room-[^"]+"><h2><span data-user-text>Room<\/span> [^]*?room-heating actual/);
console.log('Room-header flame checks passed: Plan/History, current demand, Off/Unknown, unavailable relay and climate fallback.');

assert.doesNotMatch(flamePanel.roomHeatingBadge({actual_activity:0,plan:{heat:true}},'flame'),/Suggested heating|suggested/);

// The menu event must escape the panel's shadow root to reach Home Assistant.
context.CustomEvent=class{constructor(type,options){this.type=type;Object.assign(this,options);}};
const mobile=new Component();let menuEvent;
mobile.dispatchEvent=event=>{menuEvent=event;};mobile.openSidebar();
assert.equal(menuEvent.type,'hass-toggle-menu');assert.equal(menuEvent.bubbles,true);assert.equal(menuEvent.composed,true);
mobile.settings=pricePanel.settings;mobile.info=pricePanel.info;mobile.history=pricePanel.history;
for(const screen of [320,390,600]){
 mobile.clientWidth=screen;mobile.priceChartWidth=Math.max(240,screen-100);
 for(const history of [false,true]){
  const html=mobile.priceChart(history),width=Number(html.match(/<svg data-range-start[^>]*viewBox="0 0 (\d+)/)[1]);
  assert.equal(width,mobile.priceChartWidth);assert.doesNotMatch(html,/min-width:900px|NaN/);
  assert.equal((html.match(/<foreignObject x="20"/g)||[]).length,10);
  // Mobile names sit above their own lanes; no left column eats the chart width.
  assert.match(html,/foreignObject x="20" y="349"/);
  const firstLane=html.match(/<rect x="(\d+)" y="374" width="([\d.]+)" height="14"/);
  assert.ok(firstLane);assert.ok(Number(firstLane[1])+Number(firstLane[2])<=width);
 }
 const temperature=mobile.chart(samples,'temperature','prediction');
 const width=Number(temperature.match(/viewBox="0 0 (\d+)/)[1]);
 assert.ok(width<=screen);assert.doesNotMatch(temperature,/NaN/);
}
resizeCallback([{contentRect:{width:280}}]);assert.match(replacedHTML,/viewBox="0 0 280 976"/);
resizeCallback([{contentRect:{width:1800}}]);assert.match(replacedHTML,/viewBox="0 0 1800 630"/);
console.log('Mobile checks passed: bubbling Home Assistant menu event, ten readable room lanes, narrow temperature charts and desktop/mobile resizing.');

// History retains activity when all price data is missing, for every selected period.
const periodPanel=new Component();periodPanel.settings={rooms:[{id:'period-room',name:'Room'}]};
periodPanel.info={data:{price_chart:[],rooms:{}}};
const periodNow=Date.now();
for(const hours of [24,48,168]){
 periodPanel.historyHours=hours;
 periodPanel.history=[{room_id:'period-room',time:(periodNow-3600000)/1000,activity:1,suggested_heat:1}];
 const html=periodPanel.priceChart(true);
 assert.match(html,/No electricity prices are available for this period/);assert.match(html,/Actual relay On/);assert.match(html,/Suggested heating On/);assert.doesNotMatch(html,/NaN|Infinity/);
 const start=Number(html.match(/data-range-start="(\d+)"/)[1]),end=Number(html.match(/data-range-end="(\d+)"/)[1]);
 assert.ok(Math.abs(start-(periodNow-hours*3600000))<900000);assert.ok(Math.abs(end-periodNow)<900000);
}
periodPanel.historyHours=24;periodPanel.history=[{room_id:'period-room',time:(periodNow-48*3600000)/1000,activity:1}];
assert.doesNotMatch(periodPanel.priceChart(true),/Actual relay On/);
periodPanel.info.data.price_chart=[{start:new Date(periodNow+3600000).toISOString(),end:new Date(periodNow+7200000).toISOString(),price:77}];
assert.match(periodPanel.priceChart(true),/77.00 c\/kWh/);assert.match(periodPanel.priceChart(false),/77.00 c\/kWh/);
console.log('History period checks passed: all periods, no prices, retained activity, omitted out-of-range activity and included published future prices.');

const tomorrowEnd=new Date(periodNow);tomorrowEnd.setHours(0,0,0,0);tomorrowEnd.setDate(tomorrowEnd.getDate()+2);
periodPanel.info.data.price_chart=[{start:new Date(periodNow).toISOString(),end:tomorrowEnd.toISOString(),price:15}];
periodPanel.historyHours=24;
const todayTomorrow=periodPanel.priceChart(true);
assert.ok(Number(todayTomorrow.match(/data-range-end="(\d+)"/)[1])>=tomorrowEnd.getTime());
assert.ok(Number(todayTomorrow.match(/data-range-start="(\d+)"/)[1])<=periodNow-24*3600000);
assert.match(todayTomorrow,/Today and tomorrow are included when prices are published/);
periodPanel.historyHours=168;
const extended=periodPanel.priceChart(true);
assert.ok(Number(extended.match(/data-range-start="(\d+)"/)[1])<=periodNow-168*3600000);
assert.ok(Number(extended.match(/data-range-end="(\d+)"/)[1])>=tomorrowEnd.getTime());
console.log('History includes the selected past period plus published today/tomorrow prices, even with 24 hours selected.');

const detailsPanel=new Component();detailsPanel.settings={rooms:[{id:'detail',name:'Study'}]};detailsPanel.historyHours=24;
detailsPanel.info={data:{price_chart:[{start:new Date(periodNow-3600000).toISOString(),end:new Date(periodNow).toISOString(),price:12.34}],rooms:{}}};
const d=periodNow/1000-1800;
detailsPanel.history=[{room_id:'detail',time:d,activity:0},{room_id:'detail',time:d+300,activity:1},{room_id:'detail',time:d+600,activity:1},{room_id:'detail',time:d+900,activity:0},{room_id:'detail',time:d+1200,activity:1}];
const detailed=detailsPanel.priceChart(true);
assert.match(detailed,/data-chart-detail="Electricity price: 12.34 c\/kWh\nStart:/);
assert.equal((detailed.match(/data-chart-detail="Study · Actual relay On/g)||[]).length,2);
assert.match(detailed,/Actual relay On\nStart: [^\n]+\nStop:/);assert.match(detailed,/Observed until:/);
const handlers={},box={hidden:true,style:{},getBoundingClientRect:()=>({width:180,height:80})};
const tooltipHost={addEventListener:(type,handler)=>handlers[type]=handler,querySelector:()=>box};
context.window={innerWidth:320,innerHeight:600};detailsPanel.bindChartDetails(tooltipHost);
const mark={dataset:{chartDetail:'Study · Actual relay On\nStart: 12.10.2026 10:00\nStop: 12.10.2026 11:00'},getBoundingClientRect:()=>({left:20,top:30,width:60})};
const ev={target:{closest:selector=>selector==='[data-chart-detail]'?mark:null},clientX:310,clientY:590};
handlers.pointermove(ev);assert.equal(box.hidden,false);assert.equal(box.textContent,mark.dataset.chartDetail);assert.equal(box.style.left,'132px');assert.equal(box.style.top,'512px');
// A docked panel is narrower than the browser; chart details use the same bounds.
context.window={innerWidth:1280,innerHeight:800};
detailsPanel.getBoundingClientRect=()=>({left:255,top:56,right:600,bottom:700});
handlers.pointermove({...ev,clientX:590,clientY:690});
assert.ok(parseFloat(box.style.left)>=263);assert.ok(parseFloat(box.style.left)+180<=592);
assert.ok(parseFloat(box.style.top)>=64);assert.ok(parseFloat(box.style.top)+80<=692);
detailsPanel.getBoundingClientRect=Element.prototype.getBoundingClientRect;
handlers.keydown({key:'Escape'});assert.equal(box.hidden,true);
handlers.click(ev);assert.equal(box.hidden,false);handlers.click(ev);assert.equal(box.hidden,true);
handlers.focusin({target:ev.target});assert.equal(box.hidden,false);handlers.focusout({});assert.equal(box.hidden,true);
console.log('Chart detail checks passed: price intervals, grouped heating periods, observed boundaries, hover/focus/tap, dismissal and phone-safe positioning.');

const accuracyPanel=new Component();
const accuracyRows=[{time:Date.now()/1000,temperature:21,forecast_3h:20.5,forecast_3h_details:{issued:-800,due:10000,error:.5,persistence_error:1,heating_match:1}}];
let accuracyHTML=accuracyPanel.forecastHistoryView(accuracyRows);
assert.match(accuracyHTML,/Saved 3-hour forecast/);assert.match(accuracyHTML,/forecast-metrics-title">Mean error:/);assert.match(accuracyHTML,/forecast-metric-value">0.50 °C/);assert.doesNotMatch(accuracyHTML,/No-change error:|Similar heating error:|with similar heating/);assert.doesNotMatch(accuracyHTML,/comparisons|1 comparison/);
assert.doesNotMatch(accuracyHTML,/Model prediction using actual heating|No completed 3-hour forecasts/);
accuracyPanel.forecastHours=6;accuracyHTML=accuracyPanel.forecastHistoryView(accuracyRows);assert.match(accuracyHTML,/No completed 6-hour forecasts/);
console.log('Saved forecast UI checks passed: fixed horizons, completed comparisons, no-change benchmark and honest missing-data state.');

const dirtyPanel=new Component();dirtyPanel.tab='settings';dirtyPanel.settings={heating_enabled:true,rooms:[{id:'a',baseline:20}]};dirtyPanel.info={settings:structuredClone(dirtyPanel.settings)};
assert.equal(dirtyPanel.hasUnsavedSettings(),false);
dirtyPanel.settings.heating_enabled=false;assert.equal(dirtyPanel.hasUnsavedSettings(),true);
dirtyPanel.settings.heating_enabled=true;assert.equal(dirtyPanel.hasUnsavedSettings(),false);
dirtyPanel.settings.rooms[0].baseline=20.5;assert.equal(dirtyPanel.hasUnsavedSettings(),true);
let switched=0;dirtyPanel.capture=()=>{};dirtyPanel.load=()=>switched++;context.confirm=()=>false;
dirtyPanel.switchTab('history');assert.equal(dirtyPanel.tab,'settings');assert.equal(switched,0);assert.equal(dirtyPanel.settings.rooms[0].baseline,20.5);
context.confirm=()=>true;dirtyPanel.switchTab('history');assert.equal(switched,1);
dirtyPanel.info.settings=structuredClone(dirtyPanel.settings);assert.equal(dirtyPanel.hasUnsavedSettings(),false);
dirtyPanel.settings.rooms.push({id:'b',baseline:19.5});assert.equal(dirtyPanel.hasUnsavedSettings(),true);
console.log('Unsaved settings checks passed: edits, toggles, undo, saved baseline, room additions and cancel/confirm tab navigation.');

const retentionPanel=new Component();retentionPanel.info={data:{rooms:{fast:{name:'Fast cooling',heat_retention:{drop_6h:2,hours_per_degree:3,heating_hours:20,idle_hours:30,updated:true}},slow:{name:'Slow <cooling>',heat_retention:{drop_6h:.7,hours_per_degree:8,heating_hours:0,idle_hours:3,updated:false}}}}};
let retentionHTML=retentionPanel.heatRetentionView();
assert.ok(retentionHTML.indexOf('Fast cooling')<retentionHTML.indexOf('Slow &lt;cooling&gt;'));
assert.match(retentionHTML,/2.00 °C/);assert.match(retentionHTML,/3.0 hours/);assert.doesNotMatch(retentionHTML,/0.70 °C|8.0 hours|<th>Model<\/th>|Initial estimate|Adapting/);assert.match(retentionHTML,/data-retention-rating="learning"/);assert.match(retentionHTML,/not measured energy efficiency/);
assert.match(retentionHTML,/id="retention-accordion" open/);retentionPanel.retentionOpen=false;assert.doesNotMatch(retentionPanel.heatRetentionView(),/id="retention-accordion" open/);
retentionPanel.info.data.rooms.garageZ={name:'Garage Z',is_garage:true,heat_retention:{drop_6h:.1,hours_per_degree:10,updated:false}};
retentionPanel.info.data.rooms.garageA={name:'Garage A',heat_retention:{drop_6h:4,hours_per_degree:1,updated:false}};
retentionPanel.settings={rooms:[{id:'garageA',is_garage:true}]};
retentionHTML=retentionPanel.heatRetentionView();
assert.ok(retentionHTML.indexOf('Fast cooling')<retentionHTML.indexOf('Garage A'));
assert.ok(retentionHTML.indexOf('Garage A')<retentionHTML.indexOf('Garage Z'));
assert.match(retentionHTML,/<table class="retention-table" lang="en">/);
assert.match(retentionHTML,/retention-garage-spacer" aria-hidden="true"><td><\/td><td class="retention-numeric"><\/td><td class="retention-numeric"><\/td><td><\/td><\/tr>/);
assert.match(retentionHTML,/class="garage-retention-row"><td><span data-user-text>Garage A/);
assert.match(retentionHTML,/class="garage-retention-row garage-retention-row-alt"><td><span data-user-text>Garage Z/);
console.log('Room retention UI checks passed: common reference, alphabetical default sorting, escaped names, data labels and accordion state.');

const windMatches=vm.runInContext('entityMatches',context);
assert.equal(windMatches({entity_id:'sensor.netatmo_tuuli_ms',attributes:{unit_of_measurement:'m/s'}},{kind:'wind'}),true);
assert.equal(windMatches({entity_id:'sensor.temperature',attributes:{unit_of_measurement:'°C'}},{kind:'wind'}),false);
const weatherFields=vm.runInContext('sourceSettingColumns.flat()',context).find(group=>group[0]==='Weather and forecast settings')[1];
assert.ok(weatherFields.includes('wind_entity'));
assert.match(vm.runInContext('settingHelp.wind_entity',context),/planning and heating continue/);
console.log('Optional wind settings checks passed: m\/s selector, weather group and fallback help.');

const messageLevel=vm.runInContext('statusMessageLevel',context),notice=vm.runInContext('statusNotice',context);
assert.equal(messageLevel('ThermalPilot is passive. Planning, collection and learning are stopped.'),'info');
assert.equal(messageLevel('Optional wind sensor unavailable or stale; heating continues.'),'warning');
assert.equal(messageLevel('Thermostat control: Winter fallback targets are being used because required data is unavailable.'),'warning');
assert.equal(messageLevel('Thermostat control: Study: applying target failed; will retry.'),'error');
assert.match(notice('Save failed <retry>','error','message'),/notice-error message" role="alert"/);
assert.match(notice('Save failed <retry>','error'),/&lt;retry&gt;/);
console.log('Status-level checks passed: passive information, optional-source and fallback warnings, command errors and escaped alerts.');

const messageIcon=vm.runInContext('statusIcon',context);
for(const level of ['error','warning','info']){
 assert.match(notice('Example',level),/class="notice-icon"/);
 assert.match(messageIcon(level),/aria-hidden="true"/);
 assert.ok(messageIcon(level).includes(level[0].toUpperCase()+level.slice(1)+': '));
}
assert.notEqual(messageIcon('error'),messageIcon('info'));
assert.notEqual(messageIcon('warning'),messageIcon('error'));
console.log('Message icons passed: distinct error/warning/info shapes, decorative SVG and accessible level labels.');

const duration=vm.runInContext('durationLabel',context);
assert.equal(duration(10*3600000+60000),'10 h 1 min');
assert.equal(duration(3600000),'1 h');assert.equal(duration(15*60000),'15 min');
assert.equal(duration(10000),'Less than 1 min');
assert.match(detailed,/Observed duration: 10 min/);
detailsPanel.info.data.rooms.detail={plan:{commands:[{time:new Date(periodNow-300000).toISOString(),action:'raise'},{time:new Date(periodNow+3600000).toISOString(),action:'restore'}]}};
assert.match(detailsPanel.priceChart(false),/Duration: 1 h 5 min/);
assert.match(detailsPanel.priceChart(true),/Suggested heating On[^"]*Duration:/);
console.log('Heating duration checks passed: grouped observed periods and planned windows on both charts, hours/minutes and short intervals.');

const solarField=panel.field(['solar_direction','Window direction','select:disabled,north,northeast,east,southeast,south,southwest,west,northwest'],{solar_direction:'south'},'room0');
assert.doesNotMatch(solarField,/setting-toggle/);assert.match(solarField,/value="south"/);
assert.match(solarField,/No additional physical solar heating system is needed/);
assert.match(solarField,/south-facing windows/);
const exposureField=['solar_exposure','Sun exposure','select:clear,partly_shaded,mostly_shaded'];
assert.match(panel.field(exposureField,{solar_direction:'disabled',solar_exposure:'clear'},'room0'),/data-solar-exposure hidden/);
assert.doesNotMatch(panel.field(exposureField,{solar_direction:'south',solar_exposure:'clear'},'room0'),/data-solar-exposure hidden/);
assert.match(panel.field(exposureField,{solar_direction:'south'},'room0'),/Partly shaded/);
console.log('Solar settings checks passed: Disabled and eight directions, conditional exposure, readable options and ordinary-sunlight tooltip.');

detailsPanel.statusHistory=detailsPanel.history;
const planWithActual=detailsPanel.priceChart(false);
assert.match(planWithActual,/data-chart-detail="Study · Actual relay On/);
assert.match(planWithActual,/Observed duration: 10 min/);
assert.match(planWithActual,/fill="#EC7063"/);
assert.match(planWithActual,/data-heating-legend/);
assert.match(planWithActual,/Suggested heating On/);
detailsPanel.statusHistory=[{room_id:'detail',time:periodNow/1000+3600,activity:1}];
assert.doesNotMatch(detailsPanel.priceChart(false),/data-chart-detail="Study · Actual relay On/);
console.log('Plan relay history checks passed: observed amber periods, duration tooltips, future teal suggestions and no future relay history.');

const isWater=vm.runInContext('waterDistribution',context);
for(const distribution of ['electric_floor','electric_ceiling','electric_panels','warm_air','mixed_dry'])assert.equal(isWater({house_distribution:distribution}),false);
for(const distribution of ['water_floor','water_radiators','mixed','other'])assert.equal(isWater({house_distribution:distribution}),true);
const houseSettings=previewPanel.settingsView();
assert.ok(houseSettings.indexOf('settings-sources')<houseSettings.indexOf('settings-house'));
assert.ok(houseSettings.indexOf('settings-house')<houseSettings.indexOf('settings-shared'));
for(const distribution of ['electric_floor','mixed_dry']){
 previewPanel.settings.house_distribution=distribution;
 assert.match(previewPanel.settingsView(),/data-water-group hidden/);
}
for(const distribution of ['mixed','water_floor']){
 previewPanel.settings.house_distribution=distribution;
 assert.doesNotMatch(previewPanel.settingsView(),/data-water-group hidden/);
}
const distributionPicker=()=>previewPanel.settingsView().match(
 /<select data-field="source\.house_distribution"[^>]*>[\s\S]*?<\/select>/
)[0];
const distributionOptions=()=>[...distributionPicker().matchAll(/<option value="([^"]+)"/g)].map(match=>match[1]);
assert.deepEqual(distributionOptions(),['water_floor','water_radiators','mixed']);
previewPanel.settings.house_distribution='electric_floor';
assert.match(distributionPicker(),/value="electric_floor" selected/,'retains an existing legacy selection');
const capture=previewPanel.capture;
previewPanel.capture=()=>{previewPanel.settings.house_heat_source='air_to_air';};
previewPanel.captureHouseHeatSource();
assert.equal(previewPanel.settings.house_distribution,'warm_air');
assert.deepEqual(distributionOptions(),['warm_air']);
assert.doesNotMatch(previewPanel.settingsView(),/data-field="source.house_heated_floor"/);
previewPanel.capture=()=>{previewPanel.settings.house_heat_source='air_to_water';};
previewPanel.captureHouseHeatSource();
assert.equal(previewPanel.settings.house_distribution,'');
assert.match(distributionPicker(),/value="" disabled selected/);
assert.deepEqual(distributionOptions(),['water_floor','water_radiators','mixed']);
previewPanel.settings.house_distribution='water_floor';
previewPanel.capture=capture;
console.log('House settings checks passed: card order, moved controls, conditional water groups and distribution classification.');

const translate=vm.runInContext('translateText',context);
assert.equal(translate('Settings','fi'),'Asetukset');assert.equal(translate('Settings','en'),'Settings');
assert.equal(translate('Price forecast available · No extra heat storage needed.','fi'),'Hintaennuste saatavilla · Lisälämmön varastointia ei tarvita.');
assert.equal(translate('Remove room "South"? Save settings to apply this change.','fi'),'Poistetaanko huone "South"? Muutos tulee voimaan tallentamalla asetukset.');
const fiPanel=new Component();fiPanel.settings={language:'fi'};
assert.ok(fiPanel.tDetails('South · Actual relay On\nObserved duration: 2 h').startsWith('South · Todellinen reletila Päällä'));
const languageHTML=fiPanel.field(['language','Language','select:en,fi'],{language:'en'},'source');
assert.match(languageHTML,/class="language-flag"/);assert.match(languageHTML,/data-language="en"/);assert.match(languageHTML,/data-language="fi"/);assert.match(languageHTML,/type="hidden" data-field="source.language" value="en"/);assert.doesNotMatch(languageHTML,/🇬🇧|🇫🇮/);
const savedDocument=context.document;
const nodes=[{nodeValue:'Save settings',parentElement:{closest:()=>null}},{nodeValue:'South',parentElement:{closest:()=>true}},{nodeValue:'body{}',parentElement:{closest:()=>true}}];let nodeIndex=0;
context.document={createTreeWalker:()=>({nextNode:()=>nodes[nodeIndex++]||null})};
fiPanel.translateRoot({querySelectorAll:()=>[]});context.document=savedDocument;
assert.equal(nodes[0].nodeValue,'Tallenna asetukset');assert.equal(nodes[1].nodeValue,'South');assert.equal(nodes[2].nodeValue,'body{}');
console.log('Finnish language checks passed: default labels/flags, translation, preserved user names, CSS exclusion and unchanged English.');

const electricityMode=vm.runInContext('electricHeating',context);
assert.equal(electricityMode({house_heat_source:'gas_boiler'}),false);
assert.equal(electricityMode({house_heat_source:'air_to_water'}),true);
const originalPreviewRooms=previewPanel.settings.rooms,originalPreviewZones=previewPanel.settings.heating_zones;
const originalPreviewFireplaces=previewPanel.settings.fireplaces;
previewPanel.settings.heating_zones=[];
previewPanel.settings.fireplaces=[];
previewPanel.settings.rooms=originalPreviewRooms.filter(room=>!room.is_garage&&room.heat_control!=='air_to_air');
previewPanel.settings.house_heat_source='gas_boiler';
assert.match(previewPanel.settingsView(),/data-electric-group hidden/);
assert.doesNotMatch(previewPanel.overview(),/class="price-card"/);
assert.match(previewPanel.controlBadges(),/Comfort planning/);
previewPanel.settings.rooms=originalPreviewRooms;previewPanel.settings.heating_zones=originalPreviewZones;
previewPanel.settings.fireplaces=originalPreviewFireplaces;
assert.equal(electricityMode(previewPanel.settings),true,'An electric garage remains supported beside a non-electric house');
previewPanel.settings.house_heat_source='air_to_water';
console.log('Non-electric UI checks passed: optional hidden prices, comfort-mode label and no scheduling chart.');

const flagSVG=vm.runInContext('languageFlag',context);
assert.match(flagSVG('fi'),/viewBox="0 0 18 11"/);assert.match(flagSVG('fi'),/#003580/);
assert.match(flagSVG('en'),/viewBox="0 0 60 30"/);assert.match(flagSVG('en'),/#012169/);
const pickerPanel=new Component();const pickerHandlers={},triggerHandlers={},optionHandlers=[{},{}];let focused='',changed=false;
const trigger={setAttribute:(key,value)=>trigger[key]=value,addEventListener:(key,fn)=>triggerHandlers[key]=fn,focus:()=>focused='trigger'};
const options=['en','fi'].map((code,index)=>({dataset:{language:code},addEventListener:(key,fn)=>optionHandlers[index][key]=fn,focus:()=>focused=code}));
const field={value:'en',dispatchEvent:()=>changed=true};
const list={hidden:true,querySelectorAll:()=>options};
const picker={querySelector:key=>key==='.language-trigger'?trigger:key==='.language-options'?list:field,addEventListener:(key,fn)=>pickerHandlers[key]=fn,contains:()=>false};
pickerPanel.shadowRoot.querySelector=key=>key==='.language-picker'?picker:key==='.language-trigger'?trigger:null;
context.Event=class{constructor(type,options){this.type=type;this.bubbles=options.bubbles;}};
pickerPanel.mountLanguagePicker();const prevented={preventDefault:()=>{}};
triggerHandlers.click(prevented);assert.equal(list.hidden,false);assert.equal(trigger['aria-expanded'],'true');assert.equal(focused,'en');
optionHandlers[0].keydown({key:'ArrowDown',preventDefault:()=>{}});assert.equal(focused,'fi');
optionHandlers[1].click(prevented);assert.equal(field.value,'fi');assert.equal(changed,true);assert.equal(list.hidden,true);assert.equal(focused,'trigger');
triggerHandlers.click(prevented);optionHandlers[1].keydown({key:'Escape',preventDefault:()=>{}});assert.equal(list.hidden,true);
console.log('SVG language picker checks passed: flag artwork, no emoji dependency, selection, change event, keyboard arrows and Escape.');

assert.equal(translate('About 116 more days to the initial thresholds at recent observation rates.','fi'),'Alkutietojen vähimmäismäärät saavutetaan arviolta 116 päivän kuluttua nykyisellä havaintotahdilla.');
assert.equal(translate('About less than 1 more day to the initial thresholds at recent observation rates.','fi'),'Alkutietojen vähimmäismäärät saavutetaan arviolta alle päivässä nykyisellä havaintotahdilla.');
assert.equal(translate('26 comparisons · 25 with similar heating','fi'),'26 vertailua · 25 vastaavalla lämmityksellä');
assert.equal(translate('Similar heating error: 0.05 °C','fi'),'Vastaavan lämmityksen virhe: 0.05 °C');
assert.equal(translate('No-change error: 0.03 °C','fi'),'Muuttumattoman lämpötilan virhe: 0.03 °C');
console.log('Room Finnish regression checks passed: dynamic learning ETA, comparison counts and accuracy descriptions.');

const initialBadgePanel=new Component();
assert.match(initialBadgePanel.learningBadge({model:{heated_hours:12,idle_hours:12}}),/Forecast data pending/);
assert.match(initialBadgePanel.learningBadge({model:{heated_hours:0,idle_hours:12}}),/50% initial data/);
assert.match(initialBadgePanel.learningBadge({learning_progress:{percent:100}}),/Forecast data pending/);
console.log('Initial collection badge checks passed: progress shown before completion and removed at 100 percent.');

const forecastBadgeRoom={learning_progress:{percent:100},forecast_accuracy:{'3':{count:30,mae:.1,persistence_mae:.03,similar_heating_mae:.12,similar_heating_count:20}}};
assert.match(initialBadgePanel.learningBadge(forecastBadgeRoom),/Forecast: Okay · 0.10 °C/);
assert.match(initialBadgePanel.learningBadge(forecastBadgeRoom),/30 comparisons/);
assert.match(initialBadgePanel.learningBadge(forecastBadgeRoom),/No-change benchmark: 0.03 °C/);
assert.match(initialBadgePanel.learningBadge(forecastBadgeRoom),/not a live-control readiness guarantee/);
assert.doesNotMatch(initialBadgePanel.learningBadge(forecastBadgeRoom),/100% initial data/);
initialBadgePanel.settings={language:'fi'};
assert.match(initialBadgePanel.learningBadge(forecastBadgeRoom),/Ennuste: Kohtalainen · 0,10 °C/);
assert.match(initialBadgePanel.learningBadge(forecastBadgeRoom),/Muuttumattoman lämpötilan oletus oli yhtä hyvä tai parempi/);
assert.doesNotMatch(initialBadgePanel.learningBadge(forecastBadgeRoom),/Assuming no temperature change/);
const missingBenchmarkRoom=structuredClone(forecastBadgeRoom);delete missingBenchmarkRoom.forecast_accuracy['3'].persistence_mae;
assert.match(initialBadgePanel.learningBadge(missingBenchmarkRoom),/Vertailutulos puuttuu, joten luokitus ei ole vihreä/);
initialBadgePanel.settings.house_heat_source='gas_boiler';assert.equal(initialBadgePanel.learningBadge(forecastBadgeRoom),'');
console.log('Completed collection forecast badges passed: measured MAE, evidence context, benchmark, Finnish and no readiness claim.');

const rateForecast=vm.runInContext('forecastRating',context);
for(const [mae,level] of [[.19,4],[.3,3],[.5,2],[.8,1],[1.2,0]])assert.equal(rateForecast({mae,count:30,persistence_mae:2}).level,level);
assert.equal(rateForecast({mae:.19,count:10,persistence_mae:1}).level,null);
assert.equal(rateForecast({mae:.19,count:30,persistence_mae:.03}).level,2);
assert.equal(rateForecast({mae:.19,count:30}).level,2);
assert.equal(rateForecast({mae:-1,count:30}).level,null);
initialBadgePanel.settings={language:'en'};
assert.match(initialBadgePanel.learningBadge(forecastBadgeRoom),/quality-2/);
assert.match(initialBadgePanel.learningBadge(forecastBadgeRoom),/not an integration fault/);
console.log('Forecast rating checks passed: five deviation levels, evidence minimum, benchmark guard and honest missing data.');

const fireplaceOptions=vm.runInContext('fireplaceStateOptions',context);
const damper={entity_id:'binary_sensor.damper',state:'on',attributes:{device_class:'opening'}};
assert.equal(JSON.stringify(fireplaceOptions(damper,'on')),JSON.stringify([{value:'on',label:'Open'},{value:'off',label:'Closed'}]));
const enumStates=fireplaceOptions({entity_id:'sensor.fire',state:'burning',attributes:{options:['idle','burning']}},'burning');
assert.equal(JSON.stringify(enumStates.map(option=>option.value)),JSON.stringify(['idle','burning']));
const damperPanel=new Component();damperPanel._hass={states:{'binary_sensor.damper':damper}};
const stateField=damperPanel.field(['fireplace_active_state','Fireplace active when','text'],{fireplace_entity:'binary_sensor.damper',fireplace_active_state:'on'},'source');
assert.match(stateField,/<select data-field="source.fireplace_active_state">/);assert.match(stateField,/value="on" selected>Open/);assert.match(stateField,/value="off" >Closed/);
assert.doesNotMatch(stateField,/<input data-field="source.fireplace_active_state"/);
console.log('Fireplace state selector checks passed: Open/Closed map to on/off, enum sensor options and no free-text entry.');

const currentFireplace=vm.runInContext('fireplaceCurrentState',context);
assert.equal(currentFireplace(damper),'Open');
assert.equal(currentFireplace({...damper,state:'off'}),'Closed');
assert.equal(currentFireplace({...damper,state:'unknown'}),'Unknown');assert.equal(currentFireplace(null),'Unavailable');
assert.match(damperPanel.field(['fireplace_active_state','Fireplace active when','text'],{fireplace_entity:'binary_sensor.damper',fireplace_active_state:'off'},'source'),/Current state: Open/);
const hint={textContent:'',dataset:{currentFireplace:'source'}};damperPanel.settings={language:'fi',fireplace_entity:'binary_sensor.damper'};
damperPanel.shadowRoot.querySelectorAll=selector=>selector==='[data-current-fireplace]'?[hint]:[];
damperPanel.shadowRoot.querySelector=selector=>selector==='[data-field="source.fireplace_entity"]'?{value:'binary_sensor.damper'}:null;
damperPanel.updateFireplaceReading();assert.equal(hint.textContent,'Nykyinen tila: Auki');
damperPanel._hass.states['binary_sensor.damper'].state='off';damperPanel.updateFireplaceReading();assert.equal(hint.textContent,'Nykyinen tila: Kiinni');
assert.equal(damperPanel.settings.fireplace_active_state,undefined);
console.log('Current fireplace state checks passed: contact labels, unknown/missing data, Finnish and updates without changing settings.');

const reading=vm.runInContext('sourceReading',context);
assert.equal(reading('price_entity','sensor.price',{state:'0',attributes:{unit_of_measurement:'c/kWh'}}),'0 c/kWh');
assert.equal(reading('wind_entity','sensor.wind',{state:'4.2',attributes:{unit_of_measurement:'m/s'}}),'4.2 m/s');
assert.equal(reading('water_entity','climate.water',{state:'heat',attributes:{temperature:40,current_temperature:31}}),'31 °C');
assert.equal(reading('water_entity','climate.water',{state:'heat',attributes:{temperature:40}}),'No temperature reading');
assert.equal(reading('weather_entity','weather.home',{state:'cloudy',attributes:{temperature:5,temperature_unit:'°C'}}),'Cloudy · 5 °C');
assert.equal(reading('outdoor_entity','sensor.out',null),'Unavailable');assert.equal(reading('outdoor_entity','',null),'Not selected');
const readingPanel=new Component();readingPanel.settings={language:'fi'};readingPanel._hass={states:{'sensor.unsaved':{state:'7',attributes:{unit_of_measurement:'°C'}}}};
const readingHint={dataset:{sourceReading:'outdoor_entity'},textContent:''};
readingPanel.shadowRoot.querySelectorAll=()=>[readingHint];readingPanel.shadowRoot.querySelector=()=>({value:'sensor.unsaved'});
readingPanel.updateSourceReadings();assert.equal(readingHint.textContent,'Nykyinen tila: 7 °C');
assert.equal(readingPanel.settings.outdoor_entity,undefined);
assert.match(previewPanel.field(['outdoor_entity','Outdoor temperature','sensor',{kind:'temperature'}],{outdoor_entity:''},'source'),/data-source-reading="outdoor_entity"/);
readingPanel._hass.states['sensor.unsaved'].entity_id='sensor.unsaved';
readingPanel._hass.states['sensor.stove_surface']={entity_id:'sensor.stove_surface',state:'43.2',attributes:{unit_of_measurement:'°C'}};
readingPanel._hass.states['sensor.stove_power']={entity_id:'sensor.stove_power',state:'500',attributes:{unit_of_measurement:'W'}};
const surfaceField=readingPanel.field(
  ['surface_temperature_entity','Fireplace surface temperature sensor','sensor',{kind:'temperature'}],
  {surface_temperature_entity:'sensor.stove_surface'},'fireplace0',
);
assert.match(surfaceField,/fireplace0\.surface_temperature_entity/);
assert.match(surfaceField,/sensor\.stove_surface/);
assert.doesNotMatch(surfaceField,/sensor\.stove_power/);
assert.equal(readingPanel.t('Fireplace surface temperature sensor'),'Tulisijan pintalämpöanturi');
console.log('Selected-source reading checks passed: units, zero values, measured climate water, weather, missing data and unsaved selection updates.');

const headerPanel=new Component();headerPanel.settings={simulation_enabled:true,heating_enabled:true};
assert.match(headerPanel.headerStatus(),/header-simulation/);assert.match(headerPanel.headerStatus(),/>Simulation</);
headerPanel.settings.simulation_enabled=false;assert.match(headerPanel.headerStatus(),/header-paused/);
headerPanel.settings.live_control_confirmed=true;assert.match(headerPanel.headerStatus(),/header-live/);
headerPanel.settings.heating_enabled=false;assert.match(headerPanel.headerStatus(),/Live control paused/);assert.doesNotMatch(headerPanel.headerStatus(),/header-live/);
headerPanel.settings={language:'fi',simulation_enabled:true};assert.match(headerPanel.headerStatus(),/>Simulointi</);assert.doesNotMatch(headerPanel.headerStatus(),/SIMULOINTI/);
console.log('Header control badge checks passed: simulation red, confirmed live green, paused/unconfirmed distinct and Finnish normal case.');

// Each selectable language must cover the same interface catalog and preserve dynamic values.
const allLanguages=vm.runInContext('languageNames',context),catalogs=vm.runInContext('languageText',context),fiKeys=vm.runInContext('Object.keys(finnishText)',context);
assert.equal(Object.keys(allLanguages).length,25);
for(const [code,catalog] of Object.entries(catalogs)){
 for(const key of fiKeys)assert.ok(catalog[key],`${code}: missing ${key}`);
 const translated=translate('Settings',code);assert.notEqual(translated,'Settings');
 const langPanel=new Component();langPanel.settings={language:code,simulation_enabled:true,rooms:[]};
 assert.match(langPanel.headerStatus(),new RegExp(catalog['Simulation']));
 assert.ok(langPanel.headerStatus().includes(catalog['Simulation is active. ThermalPilot does not control heating.']));
 const selector=langPanel.field(['language','Language','select:en,fi'],{language:code},'source');
 assert.ok(selector.includes(`value="${code}"`));
 for(const candidate of Object.keys(allLanguages))assert.ok(selector.includes(`data-language="${candidate}"`));
 assert.match(flagSVG(code),/viewBox="0 0 24 16"/);assert.doesNotMatch(flagSVG(code),/#012169/);
 const eta=translate('About 116 more days to the initial thresholds at recent observation rates.',code);
 assert.ok(eta.includes('116'));assert.doesNotMatch(eta,/more days|initial thresholds/);
 const counts=translate('26 comparisons · 25 with similar heating',code);
 assert.ok(counts.includes('26'));assert.ok(counts.includes('25'));assert.doesNotMatch(counts,/comparisons|with similar heating/);
 const removal=translate('Remove room "South <test>"? Save settings to apply this change.',code);
 assert.ok(removal.includes('South <test>'));assert.doesNotMatch(removal,/Save settings/);
 // Parentheses in source text must be literal, and replacements must be single-pass.
 assert.ok(translate('Target (°C): 20',code).includes(catalog['Target (°C)']));
}
console.log('All 25 language options passed: catalog coverage, SVG flags, selection, parameterized room messages.');

const planImage=fs.readFileSync(path.join(__dirname,'../custom_components/thermal_pilot/frontend/rooms-floor-plan.png'));
assert.equal(planImage.subarray(0,8).toString('hex'),'89504e470d0a1a0a');
assert.equal(vm.runInContext('roomFloorPlanAsset',context),'/thermal_pilot/rooms-floor-plan.png');
const assetDeclaration=readFrontendSource(path.join(__dirname,'../custom_components/thermal_pilot/frontend/panel.js')).match(/const roomFloorPlanAsset=.*?;/)[0];
assert.equal(vm.runInNewContext(assetDeclaration+'roomFloorPlanAsset',{location:{pathname:'/preview/PREVIEW.html'}}),'./custom_components/thermal_pilot/frontend/rooms-floor-plan.png');
console.log('Bundled floor-plan image passed: PNG asset, Home Assistant URL and local-preview URL.');

const languageOrderPanel=new Component();languageOrderPanel.settings={language:'en'};
const languageOrderHTML=languageOrderPanel.field(['language','Language','select:en,fi'],{language:'en'},'source');
const shownLanguages=[...languageOrderHTML.matchAll(/data-language="([^"]+)"/g)].map(match=>match[1]);
const alphabeticalLanguages=Object.keys(allLanguages).sort((a,b)=>allLanguages[a].localeCompare(allLanguages[b],'en',{sensitivity:'base'}));
assert.deepEqual(shownLanguages,alphabeticalLanguages);
console.log('Language picker alphabetical ordering passed for all displayed names.');

const scrollPanel=new Component();let accordionClick,frames=[],scrollCalls=[];
const scrollSummary={addEventListener:(name,handler)=>{if(name==='click')accordionClick=handler;}};
let accordionBounds={bottom:1000,height:900};
const scrollDetails={open:false,isConnected:true,querySelector:()=>scrollSummary,getBoundingClientRect:()=>accordionBounds,scrollIntoView:options=>scrollCalls.push(options)};
scrollPanel.shadowRoot.querySelectorAll=()=>[scrollDetails];
context.innerHeight=700;context.requestAnimationFrame=callback=>frames.push(callback);context.matchMedia=()=>({matches:false});
scrollPanel.mountAccordionScrolling();assert.equal(scrollCalls.length,0);
accordionClick({defaultPrevented:false});scrollDetails.open=true;frames.shift()();
assert.equal(scrollCalls.length,1);assert.equal(scrollCalls[0].behavior,'smooth');assert.equal(scrollCalls[0].block,'start');
accordionBounds={bottom:800,height:200};accordionClick({defaultPrevented:false});frames.shift()();assert.equal(scrollCalls[1].block,'nearest');
accordionBounds={bottom:500,height:200};accordionClick({defaultPrevented:false});frames.shift()();assert.equal(scrollCalls.length,2);
scrollDetails.open=false;accordionClick({defaultPrevented:false});frames.shift()();assert.equal(scrollCalls.length,2);
scrollDetails.open=true;accordionBounds={bottom:800,height:200};context.matchMedia=()=>({matches:true});accordionClick({defaultPrevented:false});frames.shift()();assert.equal(scrollCalls[2].behavior,'instant');
accordionClick({defaultPrevented:true});assert.equal(frames.length,0);
console.log('Accordion scrolling passed: opening below viewport, visible content unchanged, closing/restoration unchanged and reduced motion respected.');

const zonePanel=new Component();zonePanel._hass={states:{'climate.pump':{entity_id:'climate.pump',state:'fan_only',attributes:{fan_modes:['low','medium','high'],swing_modes:['off','vertical','both']}},'climate.other':{entity_id:'climate.other',state:'heat',attributes:{fan_modes:['low','high'],swing_modes:['off']}}}};
zonePanel.settings={rooms:[{id:'g',name:'Garage',thermostat:'climate.pump',is_garage:true,garage_minimum:5,garage_maximum:9,garage_swing:'both'},{id:'room',name:'Room',thermostat:'climate.pump',heat_control:'air_to_air',heating_zone_id:'zone'}],heating_zones:[{id:'zone',name:'House pump',thermostat:'climate.pump',source_type:'air_to_air',main_room_id:'room',temperature_policy:'average'}],air_swing:''};
zonePanel.info={source_fields:[['air_swing','Heating swing mode','text']],room_fields:[['name','Room name','text'],['is_garage','Garage','bool'],['heating_zone_id','Zone (optional)','text'],['thermostat','Thermostat','climate'],['baseline','Target temperature (°C)','number',5,30],['garage_minimum','Garage lower temperature limit (°C)','number',-5,25],['garage_maximum','Garage upper temperature limit (°C)','number',-5,30],['garage_swing','Garage heating swing mode','text']],zone_fields:[['name','Zone name','text'],['thermostat','Zone heat pump','climate'],['main_room_id','Main room','text'],['temperature_policy','Zone temperature','select:main,average,coldest']],data:{rooms:{}}};
const zoneHTML=zonePanel.settingsView();
assert.match(zoneHTML,/data-reset="zone:zone"/);assert.match(zoneHTML,/title="Reset learning"/);
assert.match(zoneHTML,/<h2>Zones<\/h2>/);assert.match(zoneHTML,/data-field="zone0.main_room_id"/);assert.match(zoneHTML,/data-field="room0.garage_minimum"/);assert.doesNotMatch(zoneHTML,/data-field="room0.baseline"/);assert.doesNotMatch(zoneHTML,/data-field="room1.garage_minimum"/);assert.match(zoneHTML,/data-field="room1.thermostat"/);
assert.match(zoneHTML,/5–9 °C/);
const swingHTML=zonePanel.field(['garage_swing','Garage heating swing mode','text'],zonePanel.settings.rooms[0],'room0');
assert.match(swingHTML,/<select/);assert.match(swingHTML,/value="vertical"/);assert.match(swingHTML,/value="both" selected/);assert.match(swingHTML,/Leave unchanged/);assert.doesNotMatch(swingHTML,/<input/);
zonePanel.settings.rooms.push({id:'other',thermostat:'climate.other',heat_control:'air_to_air'});
const commonSwing=zonePanel.field(['air_swing','Heating swing mode','text'],zonePanel.settings,'source');assert.match(commonSwing,/value="off"/);assert.doesNotMatch(commonSwing,/value="vertical"/);
const policyHTML=zonePanel.field(['temperature_policy','Zone temperature','select:main,average,coldest'],zonePanel.settings.heating_zones[0],'zone0');
for(const label of ['Main room sensor','Average of room sensors','Coldest room sensor'])assert.ok(policyHTML.includes(label));
zonePanel.settings.language='fi';assert.equal(zonePanel.t('Zones'),'Vyöhykkeet');assert.equal(zonePanel.t('Garage heating strategy'),'Autotallin lämmitystapa');assert.equal(zonePanel.t('Fan only'),'Vain puhallus');
console.log('Garage/zone UI passed: conditional limits, linked room controllers, capability-derived swing selections, shared capability intersection, three temperature policies and Finnish labels.');

zonePanel.settings.rooms[0].garage_door_entities=Array.from({length:5},(_,i)=>`binary_sensor.door_${i}`);
for(const id of zonePanel.settings.rooms[0].garage_door_entities)zonePanel._hass.states[id]={entity_id:id,state:'off',attributes:{friendly_name:id}};
const listHTML=zonePanel.field(['garage_door_entities','Garage door sensors (optional)','entities:binary_sensor'],zonePanel.settings.rooms[0],'room0');
assert.equal((listHTML.match(/data-entity-item/g)||[]).length,5);assert.equal((listHTML.match(/data-remove-sensor=/g)||[]).length,5);assert.match(listHTML,/data-add-sensor/);assert.match(listHTML,/One shared timer/);
const originalQuery=zonePanel.shadowRoot.querySelectorAll;
const fakeList={dataset:{entityList:'room0.garage_door_entities'},querySelectorAll:()=>[{value:'binary_sensor.door_0'},{value:''},{value:'binary_sensor.door_4'}]};
zonePanel.shadowRoot.querySelectorAll=selector=>selector==='[data-entity-list]'?[fakeList]:[];
zonePanel.capture(true);assert.equal(zonePanel.settings.rooms[0].garage_door_entities.length,3);
zonePanel.capture();assert.deepEqual([...zonePanel.settings.rooms[0].garage_door_entities],['binary_sensor.door_0','binary_sensor.door_4']);
zonePanel.shadowRoot.querySelectorAll=originalQuery;
zonePanel.info.room_fields.push(['fireplace_reduction','Fireplace heating compensation','number',-100,0]);
assert.doesNotMatch(zonePanel.settingsView(),/data-field="room0.fireplace_reduction"/);
assert.match(zonePanel.settingsView(),/data-field="room1.fireplace_reduction"/);
const sharedGroups=vm.runInContext('sharedSettingGroups.map(group=>group[0])',context);assert.equal(sharedGroups[0],'Thermostat settings');assert.equal(sharedGroups[1],'Air-to-air heat pump settings');
console.log('Dynamic garage sensor lists passed: five choices, add/remove controls, capture, shared-timer tooltip, hidden fireplace compensation and shared settings order.');
zonePanel.settings.language='en';zonePanel.info.data.rooms={g:{name:'Garage',air_control:true,pump_control:{confirmed:false,stage:'fan_mode'},pump_suggestion:{mode:'heat',target:16,reason:'Garage below lower limit'},model:{}}};
assert.match(zonePanel.overview(),/Waiting for pump confirmation: <span>Fan speed<\/span>/);
zonePanel.info.data.rooms.g.pump_control.confirmed=true;assert.doesNotMatch(zonePanel.overview(),/Waiting for pump confirmation:/);
console.log('Pump stage feedback passed: unconfirmed fan stage shown and cleared after confirmation.');
const newZonePanel=new Component();let addZoneClick;const newZoneDetails={open:false};
newZonePanel.tab='rooms';newZonePanel.settings={rooms:[],heating_zones:[]};newZonePanel.info={source_fields:[],room_fields:[],zone_fields:[],zone_defaults:{name:'',thermostat:''}};newZonePanel._hass={states:{}};
newZonePanel.shadowRoot.querySelector=selector=>selector==='#add-zone'?{addEventListener:(_,fn)=>addZoneClick=fn}:selector.startsWith('[data-settings-disclosure=')?newZoneDetails:null;
newZonePanel.render();addZoneClick();assert.equal(newZonePanel.settings.heating_zones.length,1);assert.equal(newZoneDetails.open,true);
console.log('Adding a zone opens the new accordion immediately.');

const memberPanel=new Component();memberPanel.tab='rooms';memberPanel._hass={states:{}};
memberPanel.settings={rooms:[{id:'a',name:'Living room',temperature_entity:'sensor.a',heating_zone_id:''},{id:'b',name:'Study',temperature_entity:'sensor.b',heating_zone_id:'other'},{id:'g',name:'Garage',temperature_entity:'sensor.g',is_garage:true}],heating_zones:[{id:'z',name:'Main zone',main_room_id:''},{id:'other',name:'Other zone',main_room_id:'b'}]};
memberPanel.info={source_fields:[],room_fields:[],zone_fields:[],settings:structuredClone(memberPanel.settings)};
memberPanel.zoneRoomDrafts={z:['']};const memberHTML=memberPanel.field(['zone_rooms','Rooms','rooms'],memberPanel.settings.heating_zones[0],'zone0');
assert.match(memberHTML,/>Add room<\/button>/);assert.match(memberHTML,/value="a"/);assert.match(memberHTML,/value="b"[^>]*disabled/);assert.doesNotMatch(memberHTML,/value="g"/);
let chosenRoom='a';const memberList={dataset:{entityList:'zone0.zone_rooms'},querySelectorAll:()=>[{value:chosenRoom}]};
memberPanel.shadowRoot.querySelectorAll=selector=>selector==='[data-entity-list]'?[memberList]:[];
memberPanel.capture();assert.equal(memberPanel.settings.rooms[0].heating_zone_id,'z');assert.equal(memberPanel.settings.heating_zones[0].main_room_id,'a');assert.equal(memberPanel.settings.rooms[1].heating_zone_id,'other');
chosenRoom='';memberPanel.capture();assert.equal(memberPanel.settings.rooms[0].heating_zone_id,'');assert.equal(memberPanel.settings.heating_zones[0].main_room_id,'');

const removeMemberPanel=new Component();removeMemberPanel.tab='rooms';removeMemberPanel._hass={states:{}};
removeMemberPanel.settings={rooms:[{id:'a',name:'Living room',temperature_entity:'sensor.a',heating_zone_id:'z'},{id:'b',name:'Study',temperature_entity:'sensor.b',heating_zone_id:'z'}],heating_zones:[{id:'z',name:'House pump',main_room_id:'a'}]};removeMemberPanel.zoneRoomDrafts={z:['a','b']};removeMemberPanel.info={source_fields:[],room_fields:[],zone_fields:[]};
const removeMemberButton={dataset:{remove:'0'}};removeMemberPanel.shadowRoot.querySelectorAll=selector=>selector==='[data-remove]'?[removeMemberButton]:[];
const previousConfirm=context.confirm;let removalPrompt;context.confirm=prompt=>{removalPrompt=prompt;return false;};removeMemberPanel.render();removeMemberButton.onclick();assert.equal(removeMemberPanel.settings.rooms.length,2);assert.match(removalPrompt,/also removes its zone membership/);assert.match(removalPrompt,/House pump/);
context.confirm=()=>true;removeMemberButton.onclick();assert.equal(removeMemberPanel.settings.rooms.length,1);assert.deepEqual([...removeMemberPanel.zoneRoomDrafts.z],['b']);assert.equal(removeMemberPanel.settings.heating_zones[0].main_room_id,'b');context.confirm=previousConfirm;
console.log('Zone room membership passed: configured-room choices, occupied-zone exclusion, linking/removing rooms, main-room updates, and cancel/confirm deletion warning with membership cleanup.');

const garageRetention=previewPanel.heatRetentionView();assert.match(garageRetention,/<tr[^>]* class="garage-retention-row"><td><span data-user-text>Garage \(example\)/);console.log('Preview includes an example garage with a distinct retention row.');
// Save failures stay visible near the save controls until dismissed or edited.
const errorPanel=new Component();errorPanel._hass={states:{}};errorPanel.settings={rooms:[],language:'fi'};
errorPanel.info={source_fields:[],room_fields:[]};errorPanel.tab='settings';errorPanel.messageLevel='error';
errorPanel.message='Settings were not saved: Autotalli: heat pump heating setpoint 16 °C is outside device limits (17–30 °C).';
let dismissError,focusedError=false,removedError=false;
errorPanel.shadowRoot.querySelector=selector=>selector==='#dismiss-save-error'?{addEventListener:(_,fn)=>dismissError=fn}:selector==='.save-error'?{focus:options=>{assert.equal(options.preventScroll,true);focusedError=true;},remove:()=>removedError=true}:null;
errorPanel.render();
assert.match(errorPanel.shadowRoot.innerHTML,/save-toast notice-error save-error/);
assert.match(errorPanel.shadowRoot.innerHTML,/role="alert" aria-live="assertive"/);
assert.match(errorPanel.shadowRoot.innerHTML,/Asetuksia ei tallennettu: Autotalli: Pumpun lämmityksen asetuslämpötila 16 °C/);
assert.doesNotMatch(errorPanel.shadowRoot.innerHTML,/heat pump heating setpoint/);
assert.equal(errorPanel.saveMessageTimer,undefined);assert.equal(focusedError,true);
dismissError();assert.equal(errorPanel.message,'');assert.equal(removedError,true);
const translatedError=vm.runInContext('translateText',context);
assert.match(translatedError('Settings were not saved: Autotalli: heat pump heating setpoint is outside device limits.','fi'),/Pumpun lämmityksen asetuslämpötila/);
console.log('Save errors passed: persistent fixed alert, Finnish device limits, focus without scrolling and explicit dismissal.');
const emptyAirPanel=new Component();emptyAirPanel._hass={states:{}};
emptyAirPanel.settings={house_heat_source:'air_to_water',rooms:[{id:'garage',is_garage:true,thermostat:'climate.garage'}],heating_zones:[],air_fan_heat:''};
emptyAirPanel.info={source_fields:[['air_fan_heat','Heating fan speed','text']],room_fields:[],zone_fields:[],data:{rooms:{}}};
assert.match(emptyAirPanel.settingsView(),/data-air-group hidden/);
assert.doesNotMatch(emptyAirPanel.settingsView(),/Heating response is learned automatically/);
let emptyFan=emptyAirPanel.field(emptyAirPanel.info.source_fields[0],emptyAirPanel.settings,'source');
assert.match(emptyFan,/data-field="source.air_fan_heat" disabled/);assert.match(emptyFan,/Select a heat pump in a room or zone first/);
emptyAirPanel.settings.rooms.push({id:'house',is_garage:false,heat_control:'air_to_air',thermostat:'climate.house'});
assert.doesNotMatch(emptyAirPanel.settingsView(),/data-air-group hidden/);
emptyFan=emptyAirPanel.field(emptyAirPanel.info.source_fields[0],emptyAirPanel.settings,'source');assert.match(emptyFan,/does not report options/);
emptyAirPanel._hass.states['climate.house']={attributes:{fan_modes:['quiet','high']}};
emptyFan=emptyAirPanel.field(emptyAirPanel.info.source_fields[0],emptyAirPanel.settings,'source');assert.match(emptyFan,/value="quiet"/);assert.doesNotMatch(emptyFan,/disabled|does not report options/);
emptyAirPanel.settings.rooms.push({id:'second',heat_control:'air_to_air',thermostat:'climate.second'});
emptyAirPanel._hass.states['climate.second']={attributes:{fan_modes:['auto']}};
assert.match(emptyAirPanel.field(emptyAirPanel.info.source_fields[0],emptyAirPanel.settings,'source'),/no common options/);
console.log('Shared air settings passed: garage-only section hidden, automatic-learning text removed, empty capability explanations and reported options.');
zonePanel.info.zone_fields.push(['heating_enabled','Control zone heat pump','bool']);
zonePanel.settings.heating_zones[0].heating_enabled=false;
let zoneOptInHTML=zonePanel.settingsView();
assert.match(zoneOptInHTML,/Control zone heat pump/);
assert.match(zoneOptInHTML,/role="switch" data-field="zone0.heating_enabled" >/);
zonePanel.settings.heating_zones[0].heating_enabled=true;
assert.match(zonePanel.settingsView(),/data-field="zone0.heating_enabled" checked/);
assert.match(zoneOptInHTML,/<h2>Shared room and zone settings<\/h2>/);
console.log('Zone heating opt-in switch and shared room/zone heading passed.');
zonePanel.info.zone_fields.push(['climate_mode','Heat pump use','select:heat,cool,both'],['cooling_target','Cooling target temperature (°C)','number',16,30,.5]);
zonePanel.settings.heating_zones[0].climate_mode='cool';zonePanel.settings.heating_zones[0].cooling_target=24;
const coolingZoneHTML=zonePanel.settingsView();
assert.match(coolingZoneHTML,/value="cool">Cooling only/);assert.match(coolingZoneHTML,/data-field="zone0.cooling_target" value="24"/);
zonePanel.settings.heating_zones[0].climate_mode='heat';assert.doesNotMatch(zonePanel.settingsView(),/data-field="zone0.cooling_target"/);
console.log('Zone heating/cooling selection and conditional cooling target passed.');

const localAirflowFields=[
 ['zone_airflow_override','Use custom airflow settings','bool'],
 ['air_fan_heat','Heating fan speed','text'],
 ['air_swing','Heating swing mode','text'],
 ['air_fan_idle','Standby fan speed','text'],
 ['air_swing_idle','Standby swing mode','text'],
];
zonePanel.info.zone_fields.push(...localAirflowFields);
const airflowZone=zonePanel.settings.heating_zones[0];
assert.match(zonePanel.settingsView(),/role="switch" data-field="zone0.zone_airflow_override" >/);
assert.doesNotMatch(zonePanel.settingsView(),/data-field="zone0.air_/);
assert.equal(translate('Use custom airflow settings','fi'),'Käytä omia puhallusasetuksia');
const zoneState=zonePanel._hass.states[airflowZone.thermostat];
zoneState.attributes.fan_modes=['zone-only'];
zonePanel._hass.states['climate.other'].attributes.fan_modes=['shared-only'];
airflowZone.zone_airflow_override=true;
const airflowHTML=zonePanel.zoneAirflowSettings(airflowZone,0);
for(const [key] of localAirflowFields)assert.match(airflowHTML,new RegExp('data-field="zone0.'+key+'"'));
assert.match(airflowHTML,/value="zone-only"/);
assert.doesNotMatch(airflowHTML,/value="shared-only"/);
const sharedFan=zonePanel.field(localAirflowFields[1],zonePanel.settings,'source');
assert.match(sharedFan,/value="shared-only"/);
assert.doesNotMatch(sharedFan,/value="zone-only"/);
assert.equal(zonePanel.zoneAirflowSettings({...airflowZone,source_type:'fireplace'},0),'');
airflowZone.zone_airflow_override=false;

const settingsPage=previewPanel.settingsView('settings'),roomsPage=previewPanel.settingsView('rooms');
assert.match(settingsPage,/<section class="settings-sources">/);assert.doesNotMatch(settingsPage,/<section class="settings-(?:house|shared|rooms|zones|fireplaces)">/);
assert.equal((settingsPage.match(/class="settings-source-column"/g)||[]).length,2);
for(const group of ['heating_enabled','price_entity','weather_entity','solar_power_entity','away_automatic','manual_notification_target','maintenance']){
 assert.equal((settingsPage.match(new RegExp(`data-setting-group="${group}"`,'g'))||[]).length,1,group);
}
const settingGroupsByColumn=settingsPage.split('class="settings-source-column">').slice(1).map(column=>
 Array.from(column.matchAll(/data-setting-group="([^"]+)"/g),match=>match[1]));
assert.deepEqual(settingGroupsByColumn,[
 ['heating_enabled','price_entity','solar_power_entity'],
 ['away_automatic','weather_entity','manual_notification_target','maintenance'],
]);
const notificationsCard=settingsPage.match(/data-setting-group="manual_notification_target"[^>]*><h3>Notifications<\/h3><div class="grid">([\s\S]*?)<\/div>/)?.[1]||'';
assert.match(notificationsCard,/data-field="source.manual_notification_target"/);
assert.match(notificationsCard,/data-field="source.sensor_warning_hours"/);
assert.match(settingsPage,/data-field="source.minimum_run_minutes"/);
assert.doesNotMatch(settingsPage,/<h3>Heating settings<\/h3>/);
assert.match(roomsPage,/data-field="fireplace0.fireplace_entity"/);
assert.match(roomsPage,/data-entity-list="fireplace1.room_ids"/);
assert.match(roomsPage,/data-field="zone0.fireplace_circulation"/);
assert.match(roomsPage,/data-field="zone0.fireplace_fan"/);
assert.match(roomsPage,/data-field="zone0.fireplace_swing"/);
assert.doesNotMatch(roomsPage,/data-field="zone1.fireplace_circulation"/);
const demoFireplaceZone=previewPanel.settings.heating_zones[0];
assert.equal(previewPanel.zoneFireplaceSettings({...demoFireplaceZone,thermostat:''},0),'');
assert.doesNotMatch(previewPanel.zoneFireplaceSettings({...demoFireplaceZone,heating_enabled:false},0),/fireplace_circulation/);
assert.doesNotMatch(previewPanel.zoneFireplaceSettings({...demoFireplaceZone,fireplace_circulation:false},0),/fireplace_fan|fireplace_swing/);

assert.match(notificationsCard,/id="help-source-sensor_warning_hours"[^>]*role="tooltip"/);
assert.match(settingsPage,/data-setting-group="maintenance">\s*<h3>Maintenance<\/h3>\s*<div class="source-checks"><h4>Source checks<\/h4>[\s\S]*?<div class="backup-controls"><h4>Backup and restore<\/h4>/);
assert.doesNotMatch(roomsPage,/<section class="settings-sources">/);
for(const section of ['house','shared','rooms','zones','fireplaces'])assert.match(roomsPage,new RegExp('<section class="settings-'+section+'">'));
for(const html of [settingsPage,roomsPage])assert.match(html,/type="submit">Save settings/);
const splitPanel=new Component();splitPanel._hass={states:{}};splitPanel.info={settings:{rooms:[],heating_zones:[]},source_fields:[],room_fields:[]};
splitPanel.settings={rooms:[{id:'unsaved',name:'New room',baseline:20}],heating_zones:[]};splitPanel.tab='rooms';let splitLoads=0;
splitPanel.load=()=>splitLoads++;context.confirm=()=>{throw new Error('Editing-tab navigation must preserve changes without asking to discard');};
splitPanel.switchTab('settings');assert.equal(splitPanel.settings.rooms[0].name,'New room');assert.equal(splitLoads,0);
splitPanel.switchTab('rooms');assert.equal(splitLoads,0);
const splitHTML=splitPanel.shadowRoot.innerHTML;
assert.ok(splitHTML.indexOf('id="tab-history"')<splitHTML.indexOf('id="tab-rooms"'));
assert.ok(splitHTML.indexOf('id="tab-rooms"')<splitHTML.indexOf('id="tab-settings"'));
assert.match(splitHTML, /id="tab-rooms"[^>]*>Climate setup<\/button>/);
context.confirm=()=>false;splitPanel.switchTab('history');assert.equal(splitPanel.tab,'rooms');
context.confirm=()=>true;
const cancelPrompt='Discard unsaved changes on both settings tabs?';
splitPanel.info.settings.language='en';
splitPanel.settings.language='fi';
splitPanel.zoneRoomDrafts={'example-zone':['unsaved']};
splitPanel.sourceCheck={prices:{ok:false,error:'No price data'}};
for(const page of ['settings','rooms']){
 assert.match(splitPanel.settingsView(page),/id="settings-cancel" type="button" >Cancel/);
}
let discardConfirmation;
context.confirm=prompt=>{discardConfirmation=prompt;return false;};
splitPanel.settings.language='en';
splitPanel.discardSettingsChanges();
assert.equal(discardConfirmation,cancelPrompt);
assert.equal(splitPanel.settings.rooms[0].id,'unsaved');
splitPanel.settings.language='fi';
context.confirm=()=>true;
splitPanel.discardSettingsChanges();
assert.deepEqual(splitPanel.settings,splitPanel.info.settings);
assert.notEqual(splitPanel.settings,splitPanel.info.settings);
assert.equal(Object.keys(splitPanel.zoneRoomDrafts).length,0);
assert.equal(splitPanel.sourceCheck,null);
assert.equal(splitPanel.tab,'rooms');
assert.equal(splitLoads,0);
for(const page of ['settings','rooms']){
 assert.match(splitPanel.settingsView(page),/id="settings-cancel" type="button" hidden>Cancel/);
}
console.log('Climate setup tab passed: ordered navigation, split sections, save controls, draft preservation and unsaved exit protection.');
(async()=>{
 let WarningPanel,allow=false;const prompts=[],calls=[];
 const warningContext={...context,confirm:text=>{prompts.push(text);return allow;},setTimeout:()=>1,clearTimeout:()=>{},customElements:{get:()=>undefined,define:(_,value)=>WarningPanel=value}};
 vm.createContext(warningContext);vm.runInContext(readFrontendSource(path.join(__dirname,'../custom_components/thermal_pilot/frontend/panel.js')),warningContext);
 const warningPanel=new WarningPanel();warningPanel.tab='rooms';warningPanel._hass={states:{}};warningPanel.settings={rooms:[],heating_zones:[],simulation_enabled:true};
 warningPanel.info={settings:structuredClone(warningPanel.settings),source_fields:[],room_fields:[],zone_fields:[]};
 const handlers={},form={addEventListener:(key,handler)=>handlers[key]=handler,querySelector:()=>null,querySelectorAll:()=>[]};
 warningPanel.shadowRoot.querySelector=selector=>selector==='#settings'?form:null;
 warningPanel.call=async(type,args)=>{calls.push(args);return {saved:true};};
 warningPanel.render();await handlers.submit({preventDefault(){}});
 assert.equal(calls.length,1);assert.equal(warningPanel.saveConfirmation,true);assert.equal(warningPanel.saving,false);
 assert.equal(prompts.length,0);assert.equal(calls[0].confirm_learning_reset,undefined);
 console.log('Settings saves preserve learning without reset prompts or confirmed retry requests.');
})().catch(error=>{console.error(error);process.exitCode=1;});
const zoneChartPanel=new Component(),zoneChartNow=Date.now();
zoneChartPanel.historyHours=24;zoneChartPanel.priceChartWidth=1000;
zoneChartPanel.settings={rooms:[{id:'room-z',name:'Room Z'}],heating_zones:[{id:'z-last',name:'Zulu zone',heating_strategy:'tariff',climate_mode:'heat',main_room_id:'room-z'},{id:'z-first',name:'Alpha zone',heating_strategy:'temperature',climate_mode:'heat'},{id:'z-cool',name:'Cooling zone',heating_strategy:'tariff',climate_mode:'cool'}]};
zoneChartPanel.info={data:{price_chart:[{start:new Date(zoneChartNow-86400000).toISOString(),end:new Date(zoneChartNow+86400000).toISOString(),price:10}],rooms:{'room-z':{plan:{commands:[{time:new Date(zoneChartNow+3600000).toISOString(),action:'raise'},{time:new Date(zoneChartNow+7200000).toISOString(),action:'restore'}]}}}}};
zoneChartPanel.info.data.zones={'z-last':{plan:structuredClone(zoneChartPanel.info.data.rooms['room-z'].plan)}};
zoneChartPanel.history=[];
for(const zone of zoneChartPanel.settings.heating_zones)for(const [minutes,mode] of [[-30,'heat'],[-25,'heat'],[-20,null],[-15,'cool'],[-10,'cool'],[-5,null]])zoneChartPanel.history.push({room_id:'zone:'+zone.id,zone_id:zone.id,time:zoneChartNow/1000+minutes*60,zone_mode:mode,zone_basis:'activity',zone_entity:'climate.'+zone.id});
zoneChartPanel.statusHistory=zoneChartPanel.history;
const zoneHistorySVG=zoneChartPanel.priceChart(true),zonePlanSVG=zoneChartPanel.priceChart(false);
assert.ok(zoneHistorySVG.indexOf('data-zone-timeline="z-first"')<zoneHistorySVG.indexOf('data-zone-timeline="z-cool"'));assert.ok(zoneHistorySVG.indexOf('data-zone-timeline="z-cool"')<zoneHistorySVG.indexOf('data-zone-timeline="z-last"'));
assert.match(zoneHistorySVG,/fill="var\(--tp-zone,#f5f0e8\)"/);assert.match(zoneHistorySVG,/data-zone-period="heat"/);assert.match(zoneHistorySVG,/data-zone-period="cool"/);assert.doesNotMatch(zoneHistorySVG,/data-zone-period="plan"/);
const zoneGroup=(html,id)=>html.match(new RegExp('<g[^>]* data-zone-timeline="'+id+'"[^>]*>[\\s\\S]*?<\\/g>'))[0];
assert.doesNotMatch(zoneGroup(zonePlanSVG,'z-first'),/data-zone-period="plan"/);assert.doesNotMatch(zoneGroup(zonePlanSVG,'z-cool'),/data-zone-period="plan"/);assert.match(zoneGroup(zonePlanSVG,'z-last'),/data-zone-period="plan"/);
assert.doesNotMatch(zoneGroup(zoneHistorySVG,'z-first'),/>Off<|mode Off|data-zone-period="off"/);
zoneChartPanel.info.data.price_chart=[];assert.match(zoneChartPanel.priceChart(false),/data-zone-timeline="z-first"/);
zoneChartPanel.priceChartWidth=320;assert.match(zoneChartPanel.priceChart(true),/data-zone-period="cool"/);
zoneChartPanel.settings.fireplaces=[{id:'fireplace-a',name:'A fireplace'}];
zoneChartPanel.history.push({zone_id:'fireplace-a',time:zoneChartNow/1000-300,zone_mode:'heat'});
for(const history of [false,true]){
 const svg=zoneChartPanel.priceChart(history);
 assert.match(svg,/>Zones<\/text>[\s\S]*data-zone-timeline="z-last"[\s\S]*>Fireplaces<\/text>[\s\S]*data-zone-timeline="fireplace-a"/);
 assert.match(zoneGroup(svg,'fireplace-a'),/data-zone-period="heat"/);
 assert.match(zoneGroup(svg,'fireplace-a'),/fill="var\(--tp-fireplace,#faede7\)"/);
 assert.match(zoneGroup(svg,'z-last'),/fill="var\(--tp-zone,#f5f0e8\)"/);
}

console.log('Zone chart passed: alphabetic rows at bottom, distinct tint, heat/cool only, tariff-only Plan windows, History without plans, no-price and mobile layouts.');
zoneChartPanel.priceChartWidth=1000;
const combinedZoneChart=zoneChartPanel.priceChart(true),combinedZone=zoneGroup(combinedZoneChart,'z-first');
const zoneHeatY=combinedZone.match(/data-zone-period="heat"[^>]* y="([^"]+)"/)[1],zoneCoolY=combinedZone.match(/data-zone-period="cool"[^>]* y="([^"]+)"/)[1];
assert.equal(zoneHeatY,zoneCoolY);
assert.match(combinedZoneChart,/style="font-size:18px;font-weight:600">Rooms<\/text>/);
assert.match(combinedZoneChart,/style="font-size:18px;font-weight:600">Zones<\/text>/);
console.log('Chart section headings and shared heating/cooling zone lane passed.');
const unifiedZone=zoneGroup(zoneChartPanel.priceChart(false),'z-last');
const unifiedHeatY=unifiedZone.match(/data-zone-period="heat"[^>]* y="([^"]+)"/)[1],unifiedPlanY=unifiedZone.match(/data-zone-period="plan"[^>]* y="([^"]+)"/)[1];
assert.equal(unifiedHeatY,unifiedPlanY);
assert.match(unifiedZone,/data-zone-period="plan"[^>]*fill="url\(#suggested-heating-stripes\)"/);
console.log('Recorded heating, cooling and future plans share one zone timeline with distinct colors.');
const coolingRating=vm.runInContext('retentionRating',context);
for(const [hours,expected]of [[.5,'very-fast'],[1,'fast'],[1.99,'fast'],[2,'moderate'],[3.99,'moderate'],[4,'slow'],[7.99,'slow'],[8,'very-slow'],[20,'very-slow']])assert.equal(coolingRating({updated:true,hours_per_degree:hours}).level,expected);
for(const hours of [0,-1,NaN,Infinity])assert.equal(coolingRating({updated:true,hours_per_degree:hours}).level,'learning');
assert.equal(coolingRating({updated:false,hours_per_degree:4.8}).level,'learning');
assert.match(retentionPanel.heatRetentionView(),/data-retention-sort="speed"/);
assert.match(retentionPanel.heatRetentionView(),/data-retention-rating="moderate"/);
assert.match(retentionPanel.heatRetentionView(),/data-retention-rating="learning"/);
console.log('Cooling-speed badges passed: all threshold boundaries, invalid values, neutral initial models and retained numerical values.');
assert.equal(coolingRating({updated:true,hours_per_degree:4.8,reference_hours:2.12}).level,'very-slow');
assert.equal(coolingRating({updated:true,hours_per_degree:4.8,reference_hours:11.31}).level,'very-fast');
for(const [ratio,level]of [[.49,'very-fast'],[.5,'fast'],[.8,'moderate'],[1.25,'slow'],[2,'very-slow']])assert.equal(coolingRating({updated:true,hours_per_degree:ratio*10,reference_hours:10}).level,level);
assert.equal(coolingRating({updated:false,hours_per_degree:4.8,reference_hours:2.12}).level,'learning');
assert.match(previewPanel.settingsView('rooms'),/data-field="source.house_construction"/);
const constructionField=zonePanel.field(['garage_construction','Construction type','select:unknown,timber_frame,masonry,lightweight_metal'],{garage_construction:'timber_frame'},'room0');
assert.match(constructionField,/value="timber_frame">Timber frame/);assert.match(constructionField,/Construction of this garage only/);
console.log('Construction comparisons passed: type-relative bands, unchanged initial Learning, house selector and separate garage selector.');
const garageChartPanel=new Component();garageChartPanel.historyHours=24;garageChartPanel.priceChartWidth=1000;
garageChartPanel.settings={rooms:[{id:'gz',name:'Z garage',is_garage:true},{id:'home',name:'House room'},{id:'ga',name:'A garage',is_garage:true}],heating_zones:[]};
garageChartPanel.info={data:{price_chart:zoneChartPanel.info.data.price_chart,rooms:{}}};garageChartPanel.history=[];
for(const history of [true,false]){
 const html=garageChartPanel.priceChart(history);
 assert.match(html,/font-size:18px;font-weight:600">Garages<\/text>/);
 assert.match(html,/fill="var\(--tp-garage,#f4f0eb\)"/);assert.match(html,/fill="var\(--tp-garage-alt,#eee8e0\)"/);
 const names=[...html.matchAll(/data-user-text title="([^"]+)"/g)].map(match=>match[1]);assert.deepEqual(names,['House room','A garage','Z garage']);
}
garageChartPanel.settings.rooms=garageChartPanel.settings.rooms.filter(room=>room.is_garage);
const onlyGarageChart=garageChartPanel.priceChart(true);assert.doesNotMatch(onlyGarageChart,/font-weight:600">Rooms<\/text>/);assert.match(onlyGarageChart,/font-weight:600">Garages<\/text>/);
console.log('Garage chart section passed: separate heading, distinctive alternating tint, alphabetic garage rows, Plan/History and garage-only layouts.');

const garageCardsPanel=new Component();garageCardsPanel.history=[];
garageCardsPanel.settings={rooms:[{id:'gz',name:'Garage Z',is_garage:true},{id:'r',name:'Regular room'},{id:'ga',name:'Garage A'}]};
garageCardsPanel.info={data:{rooms:{gz:{name:'Garage Z'},r:{name:'Regular room'},ga:{name:'Garage A',is_garage:true}}}};
for(const html of [garageCardsPanel.overview(),garageCardsPanel.historyView()]){
 const cards=html.slice(html.indexOf('<div class="observation-cards">'));
 assert.ok(cards.indexOf('Regular room')<cards.indexOf('Garage A'));
 assert.ok(cards.indexOf('Garage A')<cards.indexOf('Garage Z'));
 assert.equal((cards.match(/class="observation-card garage-observation-card"/g)||[]).length,2);
}
console.log('Plan and History room cards put garages last, alphabetically, with distinct styling.');

const pumpChartPanel=new Component(),pumpNow=Date.now();pumpChartPanel.priceChartWidth=1000;pumpChartPanel.historyHours=24;
pumpChartPanel.settings={rooms:[{id:'garage',name:'Garage',is_garage:true,garage_strategy:'temperature'}],heating_zones:[]};
pumpChartPanel.info={data:{rooms:{garage:{air_control:true,plan:{commands:[{time:new Date(pumpNow+3600000).toISOString(),action:'raise'},{time:new Date(pumpNow+7200000).toISOString(),action:'restore'}]}}}}};
pumpChartPanel.history=[[-30,'heat'],[-25,'heat'],[-20,null],[-15,'cool'],[-10,null]].map(([minutes,mode])=>({room_id:'garage',time:pumpNow/1000+minutes*60,pump_mode:mode,activity:mode===null?1:0}));pumpChartPanel.statusHistory=pumpChartPanel.history;
for(const history of [true,false]){
 const svg=pumpChartPanel.priceChart(history),lane=svg.match(/<g[^>]* data-pump-timeline="garage"[^>]*>[\s\S]*?<\/g>/)[0];
 assert.match(lane,/data-pump-period="heat"/);assert.match(lane,/data-pump-period="cool"/);
 assert.doesNotMatch(lane,/>Suggested<|>Relay<|data-pump-period="plan"/);
 assert.equal((lane.match(/data-pump-period=/g)||[]).length,2);
}
for(const strategy of ['tariff','price_aware_limits']){
 pumpChartPanel.settings.rooms[0].garage_strategy=strategy;
 assert.match(pumpChartPanel.priceChart(false),/data-pump-period="plan"/);
 assert.doesNotMatch(pumpChartPanel.priceChart(true),/data-pump-period="plan"/);
}
pumpChartPanel.history=[{room_id:'garage',time:pumpNow/1000-600,activity:1}];
assert.match(pumpChartPanel.priceChart(true),/data-pump-period="heat"/);
console.log('Air pump room timelines share heat/cool/plan lane, omit standby and gate future plans on tariff strategy.');

const sortPanel=new Component();sortPanel.settings={rooms:[]};
const retentionRoom=(name,hours,updated=true)=>({name,heat_retention:{drop_6h:6/hours,hours_per_degree:hours,updated,heating_hours:0,idle_hours:0}});
sortPanel.info={data:{rooms:{slow:retentionRoom('Slow',9),fast:retentionRoom('Fast',.5),learning:retentionRoom('Learning',4,false),garage:{...retentionRoom('Garage',12),is_garage:true}}}};
sortPanel.render=()=>{};const roomOrder=()=>Array.from(sortPanel.heatRetentionView().matchAll(/<span data-user-text>([^<]+)<\/span>/g),m=>m[1]);
assert.deepEqual(roomOrder(),['Fast','Learning','Slow','Garage']);
sortPanel.sortRetention('drop');assert.deepEqual(roomOrder(),['Slow','Fast','Learning','Garage']);
assert.match(sortPanel.heatRetentionView(),/aria-sort="ascending"/);
sortPanel.sortRetention('hours');assert.deepEqual(roomOrder(),['Fast','Slow','Learning','Garage']);
sortPanel.sortRetention('hours');assert.deepEqual(roomOrder(),['Slow','Fast','Learning','Garage']);
sortPanel.sortRetention('speed');assert.deepEqual(roomOrder(),['Fast','Slow','Learning','Garage']);
sortPanel.sortRetention('speed');assert.deepEqual(roomOrder(),['Slow','Fast','Learning','Garage']);
assert.deepEqual(Object.keys(sortPanel.info.data.rooms),['slow','fast','learning','garage']);
console.log('Retention sorting passed: numeric directions, speed bands, Learning last, garage group retained and source data unchanged.');
const nameWidthPanel=new Component();nameWidthPanel.priceChartWidth=1000;nameWidthPanel.historyHours=24;nameWidthPanel.history=[];nameWidthPanel.statusHistory=[];
nameWidthPanel.settings={rooms:[{id:'g',name:'Garage',is_garage:true}],heating_zones:[{id:'zone',name:'Zone'}]};nameWidthPanel.info={data:{rooms:{}}};
const nameWidth=html=>Number(html.match(/<foreignObject x="20"[^>]*width="([\d.]+)"/)[1]);
const shortNameWidth=nameWidth(nameWidthPanel.priceChart(false));
nameWidthPanel.settings.heating_zones[0].name='Downstairs heat pump (example)';
const longerNames=nameWidthPanel.priceChart(false),longNameWidth=nameWidth(longerNames);
assert.ok(longNameWidth>shortNameWidth);
const allNameWidths=Array.from(longerNames.matchAll(/<foreignObject x="20"[^>]*width="([\d.]+)"/g),m=>Number(m[1]));
assert.ok(allNameWidths.every(width=>width===longNameWidth));
nameWidthPanel.settings.heating_zones[0].name='Very long zone name '.repeat(30);
assert.ok(nameWidth(nameWidthPanel.priceChart(false))<=400);
nameWidthPanel.priceChartWidth=400;assert.equal(nameWidth(nameWidthPanel.priceChart(false)),275);
console.log('Chart name column adapts to longest room or zone name, stays aligned, caps width and preserves compact layout.');
const compactPlanPanel=new Component();compactPlanPanel.settings=structuredClone(previewPanel.settings);compactPlanPanel.info=structuredClone(previewPanel.info);
for(const room of Object.values(compactPlanPanel.info.data.rooms))room.learning_progress={initial_complete:true,percent:100};
const compactRoomCards=compactPlanPanel.overview().split('<div class="observation-cards">')[1];
assert.doesNotMatch(compactRoomCards,/>Actual heating<|>Observed heat mode<|>3-hour forecast error<|class="learning-card"|<th>Planned heating starts<|<th>Planned heating ends<|<th>Starts<|<th>Price \(c\/kWh\)<|<th>Prediction °C</);
assert.match(compactRoomCards,/>Measured<strong>/);assert.match(compactRoomCards,/Suggested thermostat target/);
assert.match(compactRoomCards,/<th>Change target at<\/th>/);assert.match(compactRoomCards,/class="temperature-chart"/);
assert.equal(compactPlanPanel.learningView({model:{heated_hours:12,idle_hours:13}}),'');
assert.match(compactPlanPanel.learningView({model:{heated_hours:6,idle_hours:12},learning_progress:{initial_complete:false,percent:75}}),/class="learning-card"/);
console.log('Compact Plan cards preserve temperatures, commands and forecast chart; hide completed collection and remove duplicate metrics and tables.');

const finnishNotesPanel=new Component();finnishNotesPanel.settings={...structuredClone(zoneChartPanel.settings),language:'fi'};finnishNotesPanel.info=structuredClone(zoneChartPanel.info);finnishNotesPanel.history=zoneChartPanel.history;finnishNotesPanel.statusHistory=zoneChartPanel.statusHistory;
for(const history of [true,false]){
 const notes=finnishNotesPanel.priceChart(history).match(/<small data-chart-notes[^>]*>([\s\S]*?)<\/small>/)[1];
 assert.match(notes,/Kaikkien huoneiden aikajanat/);assert.match(notes,/Vyöhykkeiden riveillä/);assert.match(notes,/Ajat kohdistetaan/);
 assert.doesNotMatch(notes,/All room|Zone rows|Teal shows|Recorded activity|Times align|Hover/);
 if(history)assert.match(notes,/Valittu ajanjakso/);
}
console.log('Plan and History chart explanations are fully Finnish when integration language is Finnish.');

const retentionHelpHTML=retentionPanel.heatRetentionView();
assert.match(retentionHelpHTML,/class="retention-summary"/);
assert.match(retentionHelpHTML,/<details class="retention-help" id="retention-help" ><summary>About these estimates<\/summary>/);
const collapsedHelp=retentionHelpHTML.match(/<details class="retention-help"[\s\S]*?<\/details>/)[0];
assert.match(collapsedHelp,/not measured energy efficiency/);assert.match(collapsedHelp,/Cooling-speed bands are provisional/);
assert.ok(retentionHelpHTML.indexOf('retention-help')>retentionHelpHTML.indexOf('</table>'));
retentionPanel.retentionHelpOpen=true;assert.match(retentionPanel.heatRetentionView(),/id="retention-help" open/);
console.log('Retention explanation is compact by default, with detailed context in expandable help.');

const waterStatusPanel=new Component();waterStatusPanel.info={data:{rooms:{},water:32}};
for(const settings of [
 {house_heat_source:'air_to_water',house_distribution:'water_floor',water_entity:''},
 {house_heat_source:'electric_resistance',house_distribution:'electric_floor',water_entity:'sensor.old_water'},
 {house_heat_source:'air_to_air',house_distribution:'warm_air',water_entity:'sensor.old_water'},
]){waterStatusPanel.settings={rooms:[],...settings};assert.doesNotMatch(waterStatusPanel.overview(),/<dt>Heating water temperature [^]*?<\/dt>/);}
waterStatusPanel.settings={rooms:[],house_distribution:'water_floor',water_entity:'sensor.heating_water'};
assert.match(waterStatusPanel.overview(),/<dt>Heating water temperature [^]*?<\/dt>/);
waterStatusPanel.info.data.water=null;assert.match(waterStatusPanel.overview(),/<dt>Heating water temperature [^]*?<\/dt>/);
console.log('Water status card requires a configured sensor and water circulation; temporary unavailable readings retain the configured card.');

const secondaryRemoval=new Component();secondaryRemoval._hass={states:{}};secondaryRemoval.tab='rooms';
secondaryRemoval.settings={rooms:[{id:'primary',name:'Floor room',thermostat:'climate.floor',activity_entity:'switch.floor',heat_control:'house',heating_zone_id:'zone'}],heating_zones:[{id:'zone',name:'Cooling pump',thermostat:'climate.secondary'}]};
secondaryRemoval.info={room_fields:[['thermostat','Thermostat','climate'],['activity_entity','Thermostat relay (optional)','switch'],['heat_control','Room heating control','select:house,air_to_air']],source_fields:[],zone_fields:[],data:{rooms:{}}};
secondaryRemoval.capture=()=>{};const removeZoneButton={dataset:{removeZone:'0'},addEventListener(type,handler){this.click=handler;}};
secondaryRemoval.shadowRoot.querySelectorAll=selector=>selector==='[data-remove-zone]'?[removeZoneButton]:[];
secondaryRemoval.render();assert.match(secondaryRemoval.shadowRoot.innerHTML,/data-field="room0.thermostat"/);assert.match(secondaryRemoval.shadowRoot.innerHTML,/data-field="room0.activity_entity"/);
context.confirm=()=>true;removeZoneButton.click();
assert.equal(secondaryRemoval.settings.rooms[0].thermostat,'climate.floor');assert.equal(secondaryRemoval.settings.rooms[0].activity_entity,'switch.floor');assert.equal(secondaryRemoval.settings.rooms[0].heat_control,'house');assert.equal(secondaryRemoval.settings.rooms[0].heating_zone_id,'');
zoneChartPanel.info.data.rooms['room-z'].plan.commands=[];
assert.match(zoneGroup(zoneChartPanel.priceChart(false),'z-last'),/data-zone-period="plan"/);
zoneChartPanel.info.data.zones['z-last'].plan.commands=[];
assert.doesNotMatch(zoneGroup(zoneChartPanel.priceChart(false),'z-last'),/data-zone-period="plan"/);
console.log('Secondary zone UI preserves primary thermostat controls and removal settings; chart uses the separate zone plan.');

const localizedBadges=new Component();
localizedBadges.settings={language:'fi',simulation_enabled:true,summer_minimum_temperature:8.5};
localizedBadges.info={data:{source_status:{prices:true,outdoor:true,water:true},fallback_season:{season:'summer'}}};
let localizedBadgeHtml=localizedBadges.controlBadges();
assert.match(localizedBadgeHtml,/Home Assistantin sijainti/);
assert.match(localizedBadgeHtml,/etelässä joulu–helmikuu/);
assert.doesNotMatch(localizedBadgeHtml,/15\.5/);
assert.match(localizedBadgeHtml,/8,5 °C/);
assert.match(localizedBadgeHtml,/talvella huoneiden normaaleja tavoitteita/);
assert.match(localizedBadgeHtml,/Simulointi on käytössä/);
assert.match(localizedBadgeHtml,/Sääennusteen tiedot näytetään/);
assert.doesNotMatch(localizedBadgeHtml,/Summer|winter fallback|available|Simulation is|forecast temperature/);
assert.equal((localizedBadgeHtml.match(/class="status-info"/g)||[]).length,3);
assert.equal((localizedBadgeHtml.match(/aria-describedby="status-help-/g)||[]).length,3);
assert.match(localizedBadgeHtml,/<details class="status-help"><summary/);
localizedBadges.info.data.source_status.water=false;
assert.match(localizedBadges.controlBadges(),/Puuttuu tai ei ole käytettävissä:/);
assert.doesNotMatch(localizedBadges.controlBadges(),/Missing or unusable|Heating water temperature/);
for(const settings of [{simulation_enabled:false},{simulation_enabled:false,live_control_confirmed:true},{simulation_enabled:true,apply_season_setpoints:true}]){
 Object.assign(localizedBadges.settings,{live_control_confirmed:false,apply_season_setpoints:false},settings);
 assert.doesNotMatch(localizedBadges.controlBadges(),/ThermalPilot applies|has not been confirmed|remain simulated/);
}
console.log('Status badge help is fully Finnish, with visible info indicators and native tap/keyboard disclosures.');

const reorderedChart=new Component();reorderedChart.historyHours=24;
reorderedChart.settings={rooms:[{id:'g2',name:'Z garage',is_garage:true},{id:'r',name:'Regular room'},{id:'g1',name:'A garage',is_garage:true}],heating_zones:[{id:'z',name:'Secondary zone',source_type:'air_to_air'}]};
reorderedChart.info={data:{price_chart:zoneChartPanel.info.data.price_chart,rooms:{}}};reorderedChart.history=[];
for(const width of [390,1000])for(const history of [false,true]){
 reorderedChart.priceChartWidth=width;
 const html=reorderedChart.priceChart(history);
 const positions=[...html.matchAll(/<foreignObject x="20" y="([\d.]+)"[^>]*><div[^>]*data-user-text title="([^"]+)"/g)].map(match=>({y:Number(match[1]),name:match[2]}));
 assert.deepEqual(positions.map(row=>row.name),['Regular room','Secondary zone','A garage','Z garage']);
 for(let index=1;index<positions.length;index++)assert.ok(positions[index].y>positions[index-1].y+20,'Chart groups must not overlap');
 const chartHeight=Number(html.match(/<svg data-range-start[^>]*viewBox="0 0 [\d.]+ ([\d.]+)"/)[1]);
 assert.ok(chartHeight>positions.at(-1).y+22,'Final garage must fit within chart');
 assert.ok(html.indexOf('>Zones</text>')<html.indexOf('>Garages</text>'));
}
statusPanel.render();
const settingsStyles=statusPanel.shadowRoot.innerHTML;
assert.match(settingsStyles,/\.settings-source-columns\{display:grid;grid-template-columns:repeat\(auto-fit,minmax\(min\(100%,480px\),1fr\)\)/);
assert.match(settingsStyles,/@media\(max-width:600px\)\{\s*#settings \.settings-source-column>\.settings-group\{[^}]*\}\s*#settings \.settings-source-column \.grid,[^}]*grid-template-columns:minmax\(0,1fr\)\}/);
console.log('Plan/History charts place garages after zones at phone and desktop widths; mobile settings keep a single column.');

statusPanel.render();
assert.match(statusPanel.shadowRoot.innerHTML,/\.status-help\{[^}]*border:0;padding:0;margin:0\}/,'Tooltip disclosures must reset generic details spacing and dividers');
assert.match(statusPanel.shadowRoot.innerHTML,/\.status-help>summary\{[^}]*margin:0;font-weight:normal\}/,'Tooltip badges must reset generic summary spacing and weight');
console.log('Status tooltip badges reset generic disclosure styles to preserve compact layout.');

const platformIndependentBadges=localizedBadges.controlBadges();
assert.equal((platformIndependentBadges.match(/<svg class="status-info" viewBox="0 0 20 20" aria-hidden="true" focusable="false">/g)||[]).length,3);
assert.doesNotMatch(platformIndependentBadges,/ⓘ/);
console.log('Status info icons use fixed SVG geometry instead of platform-dependent font glyphs.');

const operationModes=new Component();operationModes.info={data:{heating_active:true}};
for(const [settings,label] of [
 [{simulation_enabled:true},'Active: Simulation'],
 [{simulation_enabled:false,live_control_confirmed:true},'Active: Live control'],
 [{simulation_enabled:false},'Active: Confirmation required'],
 [{simulation_enabled:true,apply_season_setpoints:true},'Active: Season setpoint control']
]){
 operationModes.settings={rooms:[],...settings};
 assert.ok(operationModes.controlBadges().includes(label));
}
operationModes.settings={language:'fi',simulation_enabled:true,rooms:[]};
assert.match(operationModes.controlBadges(),/Aktiivinen: Simulointi/);
operationModes.info.data.heating_active=false;
assert.match(operationModes.controlBadges(),/Passiivinen: Simulointi/);
operationModes.settings.language='en';
assert.match(operationModes.controlBadges(),/Passive: Simulation/);
assert.doesNotMatch(statusPanel.overview(),/<dd><span class="status-pill active">Active<\/span><\/dd>/);
console.log('Operation status combines activity and translated control mode in one badge.');

for(const room of [{learning_progress:{percent:50}},{learning_progress:{percent:100}},forecastBadgeRoom]){
 const html=initialBadgePanel.learningBadge(room);
 assert.match(html,/<svg class="status-info"/);
 assert.match(html,/tabindex="0"/);
 assert.match(html,/title="/);
}
const helpOverview=statusPanel.overview();
assert.match(helpOverview,/Data coverage: [^<]+<svg class="status-info"/);
assert.match(helpOverview,/<dt>Outdoor temperature <svg class="status-info"/);
assert.match(previewPanel.heatRetentionView(),/data-retention-rating="[^"]+" tabindex="0" title="[^"]*">[^]*?<svg class="status-info"/);
console.log('Forecast, initial-data, coverage, temperature and retention explanations have visible SVG indicators.');

for(const history of [false,true]){
 const html=finnishNotesPanel.priceChart(history);
 assert.match(html,/<details class="retention-help chart-help"><summary>/);
 assert.match(html,/<summary>Tietoa kaaviosta<\/summary><small data-chart-notes/);
 assert.doesNotMatch(html,/<details class="retention-help chart-help"[^>]*open/);
 assert.match(html,/<small data-chart-notes[^>]*>[^]*?<\/small><\/details>/);
}
assert.doesNotMatch(finnishNotesPanel.priceChart(false,true),/chart-help|data-chart-notes/);
console.log('Plan and History chart explanations are collapsed behind a localized accordion matching heat-retention help; dashboard card stays compact.');

const finnishHelpPanel=new Component();finnishHelpPanel.settings={language:'fi',rooms:[]};
finnishHelpPanel.info={data:{rooms:{r:{name:'Room',heat_retention:{drop_6h:1,hours_per_degree:4,heating_hours:0,idle_hours:16.5,updated:false}}}}};
const finnishRetentionHelp=finnishHelpPanel.heatRetentionView();
assert.match(finnishRetentionHelp,/Odotetaan opittuja lämpöhäviöparametreja/);
assert.doesNotMatch(finnishRetentionHelp,/Alkuarvio|Mukautuva|<th>Malli<\/th>/);
assert.doesNotMatch(finnishRetentionHelp,/observed heating hours|idle hours|Enough observations/);
assert.match(finnishHelpPanel.collectionQuality().detail,/Kerättyjen tietojen kattavuus/);
assert.doesNotMatch(finnishHelpPanel.collectionQuality().detail,/Collected-data|Learning continues/);
console.log('Dynamic model and data-coverage tooltips are fully Finnish, including localized decimal hours.');

assert.match(finnishHelpPanel.overview(),/Tietojen kattavuus: Vähäinen/);
assert.doesNotMatch(finnishHelpPanel.overview(),/Data coverage:|kattavuus: Low|Collected-data coverage/);
assert.match(finnishHelpPanel.compactStatusView(), /aria-valuenow="0"/);
for(const [hours,days,label,progress] of [[3,1,'Rajallinen',25],[12,3,'Kehittyvä',50],[48,14,'Hyvä',75],[120,42,'Korkea',100]]){
 finnishHelpPanel.info.data.collection_evidence={rooms:1,heating_hours:hours,idle_hours:hours};
 finnishHelpPanel.info.data.updated='2026-10-16T12:00:00Z';
 finnishHelpPanel.info.data.history_info={started_at:Date.parse('2026-10-16T12:00:00Z')/1000-days*86400};
 assert.ok(finnishHelpPanel.overview().includes('Tietojen kattavuus: '+label));
 const markup = finnishHelpPanel.compactStatusView();
 assert.ok(markup.includes(`aria-valuenow="${progress}"`));
 assert.match(markup, new RegExp(`aria-valuetext="${label} · ${progress}\\s%"`));
}
const collectionData = finnishHelpPanel.info.data;
collectionData.collection_evidence = {rooms:2, heating_hours:12.5, idle_hours:426.9, heating_room:'<Pesuhuone>'};
assert.match(finnishHelpPanel.compactStatusView(), /aria-valuenow="50"/);
assert.match(finnishHelpPanel.compactStatusView(), /Seuraava taso on Hyvä\./);
assert.match(finnishHelpPanel.compactStatusView(), /Tavoite jokaiselle huoneelle on 48 h lämmityshavaintoja\. Pienin kertymä: &lt;Pesuhuone&gt; \(12,5 h\)\./);
collectionData.collection_evidence = {rooms:2, heating_hours:150, idle_hours:60, idle_room:'Keittiö'};
assert.match(finnishHelpPanel.compactStatusView(), /aria-valuenow="79"/);
assert.match(finnishHelpPanel.compactStatusView(), /Seuraava taso on Korkea\./);
assert.match(finnishHelpPanel.compactStatusView(), /120 h lepohavaintoja\. Pienin kertymä: Keittiö \(60 h\)\./);
collectionData.collection_evidence.idle_hours = 150;
collectionData.history_info.started_at += 14*86400;
assert.match(finnishHelpPanel.compactStatusView(), /aria-valuenow="87"/);
assert.match(finnishHelpPanel.compactStatusView(), /tarvitaan vielä 14 vrk keruuaikaa/);
console.log('Every data-coverage badge level is translated as a complete Finnish phrase.');

// Between threshold levels, each room contributes up to 36 heating and idle hours.
const progressPanel = new Component();
progressPanel.settings = {language:'fi'};
function coverageProgress(heating, idle, days = 55) {
 const updated = '2026-12-04T20:42:00Z';
 progressPanel.info = {data:{updated, history_info:{started_at:Date.parse(updated)/1000-days*86400},
  collection_evidence:{rooms:heating.length, heating_hours:Math.min(...heating), idle_hours:Math.min(...idle),
   room_hours:heating.map((hours, index) => ({heating_hours:hours, idle_hours:idle[index]})),
   heating_room:'Pesuhuone', idle_room:'Keittiö'}}};
 return progressPanel.collectionQuality().progress;
}
const eleven = hours => Array(11).fill(hours);
assert.equal(coverageProgress([...eleven(12).slice(1), 27.83], eleven(48)), 50);
assert.equal(coverageProgress([...eleven(12).slice(1), 27.84], eleven(48)), 51);
assert.equal(coverageProgress([...eleven(500).slice(1), 12.5], eleven(48)), 72);
assert.equal(coverageProgress([...eleven(500).slice(1), 34], eleven(48)), 74);
assert.equal(coverageProgress(eleven(48), [...eleven(500).slice(1), 34]), 74);
assert.equal(coverageProgress(eleven(48), eleven(48), 13), 72);
assert.equal(coverageProgress(eleven(48), eleven(48), 14), 75);
assert.equal(coverageProgress([0, ...eleven(150).slice(1)], eleven(48)), 22);
console.log('Coverage advances with all rooms, caps individual contributions, and preserves each threshold.');


finnishHelpPanel.settings.house_distribution='water_floor';finnishHelpPanel.settings.water_entity='sensor.water';
const finnishTemperatureCards=finnishHelpPanel.overview();
assert.equal((finnishTemperatureCards.match(/title="Sähkön hintakaavion ajanjaksolta tallennetut lämpötilat, sovitettuna kortin leveyteen\."/g)||[]).length,2);
assert.doesNotMatch(finnishTemperatureCards,/Recorded temperatures within the electricity price chart period/);
console.log('Outdoor and heating-water temperature tooltips use the complete Finnish catalog message directly.');

const forecastChart=new Component(),forecastNow=Date.now(),forecastHour=3600000;
forecastChart.settings={language:'fi',rooms:[{id:'r',name:'Room'}],heating_zones:[]};
forecastChart.info={data:{rooms:{},price_chart:[{start:new Date(forecastNow-forecastHour).toISOString(),end:new Date(forecastNow+24*forecastHour).toISOString(),price:12}],weather_forecast:Array.from({length:24},(_,hour)=>({datetime:new Date(forecastNow+hour*forecastHour).toISOString(),temperature:12.1-hour*.1,condition:'cloudy'}))}};
forecastChart.statusHistory=[];
for(const width of [390,1200]){
 forecastChart.priceChartWidth=width;forecastChart.weatherHourly=false;
 let html=forecastChart.priceChart(false);
 assert.match(html,/data-weather-timeline="true"/);assert.match(html,/Sääennuste/);assert.match(html,/Pilvistä/);assert.match(html,/12,1 °C/);
 assert.ok(html.indexOf('data-weather-timeline=')<html.indexOf('Electricity price:'));
 const fitted=(html.match(/data-weather-hour=/g)||[]).length;assert.ok(fitted<24);
 const plot=html.match(/<line x1="([\d.]+)" x2="([\d.]+)"/),first=html.match(/data-weather-hour="([\d.]+)"[^]*?<rect x="([\d.]+)"/),range=html.match(/data-range-start="(\d+)" data-range-end="(\d+)"/);
 const expected=Number(plot[1])+(Number(first[1])-Number(range[1]))/(Number(range[2])-Number(range[1]))*(Number(plot[2])-Number(plot[1]));
 assert.ok(Math.abs(Number(first[2])+23-expected)<.001,'Weather uses the price chart time mapping');
 forecastChart.weatherHourly=true;html=forecastChart.priceChart(false);
 assert.equal((html.match(/data-weather-hour=/g)||[]).length,fitted);
 assert.match(html,/width:100%;min-width:0/);
 assert.doesNotMatch(html,/data-weather-density|weather-density/);
 assert.doesNotMatch(forecastChart.priceChart(true),/data-weather-timeline|data-weather-density/);
}
forecastChart.info.data.weather_forecast=[];
assert.doesNotMatch(forecastChart.priceChart(false),/data-weather-timeline|data-weather-density/);
console.log('Plan weather uses real timestamps on the price axis, localized details, responsive fit-width spacing; absent forecasts and History stay unchanged.');

const desktopStatus=new Component();desktopStatus.settings={language:'fi',simulation_enabled:true,rooms:[],house_distribution:'water_floor',water_entity:'sensor.water'};
desktopStatus.info={source_fields:[],room_fields:[],zone_fields:[],data:{rooms:{},outdoor:0,water:33,updated:'2026-10-16T12:00:00Z',source_status:{prices:true,outdoor:true,water:true},fallback_season:{season:'winter'},history_info:{rows:123,bytes:1048576,started_at:0,latest_at:Date.parse('2026-10-16T11:55:00Z')/1000,rooms_observed:10,rooms_total:11,rooms_missing:['<Autotalli>'],retention_days:30},warnings:['Missing essential input.']}};
for(const tab of ['overview','history','rooms','settings']){
 desktopStatus.tab=tab;desktopStatus.render();const html=desktopStatus.shadowRoot.innerHTML;
 const header=html.match(/<header[^>]*>([^]*?)<\/header>/)[1];
 assert.match(header,/<aside class="compact-status"/);
 assert.ok(header.indexOf('compact-status')<header.indexOf('<nav'));
 assert.match(header,/Aktiivinen: Simulointi/);assert.match(header,/Tarkemmat tiedot/);
 assert.match(header,/header-status-help-mode/);
 assert.match(header,/Viimeisin tallennettu havainto/);
 assert.match(header,/<dd>10\/11/);
 assert.match(header,/Havaintoja puuttuu: &lt;Autotalli&gt;/);
 assert.match(header,/Historiaa säilytetään enintään 30 vrk/);
 assert.match(header,/Viimeisin päivitys/);
 assert.match(header,/Keruu alkoi:/);
 assert.doesNotMatch(header,/MiB|123 havaintoa/);
 assert.match(header,/<strong>0<small> °C/,'Zero must remain a valid reading');
 assert.match(header,/>33<small> °C/);
 assert.match(html,/@media\(min-width:1200px\) and \(max-width:1599px\)/);
 assert.match(html,/\.compact-status \.status-pill\{font-size:14px/);
 if(tab==='overview'){
  assert.equal((html.match(/id="header-status-help-mode"/g)||[]).length,1);
  assert.equal((html.match(/id="status-help-mode"/g)||[]).length,1,'Mobile and desktop help need distinct IDs');
  assert.match(header,/id="notification-center"/);
  assert.doesNotMatch(html,/Missing essential input\./,'Active warnings belong in the drawer');
 }
}
desktopStatus.statusDetailsOpen=true;assert.match(desktopStatus.compactStatusView(),/id="status-details" open/);
{
 const panel = new Component();
 const listeners = new Set();
 panel.ownerDocument = {
  addEventListener(type, listener, capture) {
   assert.equal(type, 'click');
   assert.equal(capture, true);
   listeners.add(listener);
  },
  removeEventListener(type, listener, capture) {
   assert.equal(type, 'click');
   assert.equal(capture, true);
   listeners.delete(listener);
  },
 };
 const summary = {}, content = {};
 const details = {open:true};
 panel.statusDetailsOpen = true;
 panel.shadowRoot.querySelector = selector => selector === '#status-details' ? details : null;
 panel.connectedCallback();
 try {
  const click = (...path) => {
   for (const listener of listeners) listener({composedPath: () => path});
  };
  click(content, details, panel);
  click(summary, details, panel);
  assert.equal(details.open, true);
  assert.equal(panel.statusDetailsOpen, true);
  click({});
  assert.equal(details.open, false);
  assert.equal(panel.statusDetailsOpen, false);
 } finally {
  panel.disconnectedCallback();
 }
 assert.equal(listeners.size, 0);
}

desktopStatus.settings.water_entity='';assert.match(desktopStatus.compactStatusView(),/compact-no-water/);assert.doesNotMatch(desktopStatus.compactStatusView(),/Lämmitysveden lämpötila/);
desktopStatus.info.data.outdoor=null;assert.match(desktopStatus.compactStatusView(),/<strong>—<small> °C/);
console.log('Desktop status stays outside every tab, preserves alerts and mobile cards, handles missing water, localizes details and uses separate help IDs.');

for(const history of [false,true]){
 const chart=finnishNotesPanel.priceChart(history);
 assert.equal((chart.match(/data-heating-legend/g)||[]).length,1);
 assert.match(chart,/data-heating-legend><b style="color:#EC7063">■<\/b> Lämmitys<\/span>/);
 assert.doesNotMatch(chart,/Actual thermostat relay|Termostaatin todellinen reletila/);
 const legend=chart.match(/<foreignObject data-timeline-legend[^]*?<\/foreignObject>/)[0];
 assert.doesNotMatch(legend,/Recorded heating|Tallennettu lämmitys/);
}
console.log('Plan and History use one orange Heating legend entry for thermostat and pump activity.');

const shortCoolingLegend=finnishNotesPanel.priceChart(false);
assert.match(shortCoolingLegend,/data-cooling-legend><b style="color:#3498DB">■<\/b> Jäähdytys<\/span>/);
console.log('Cooling legend uses the short localized label.');

for(const history of [false,true]){
 const legendHTML=finnishNotesPanel.priceChart(history).match(/<foreignObject data-timeline-legend[^]*?<\/foreignObject>/)[0];
 assert.ok(legendHTML.indexOf('data-heating-legend')<legendHTML.indexOf('data-cooling-legend'));
 assert.ok(legendHTML.indexOf('data-cooling-legend')<legendHTML.indexOf('Suggested heating window'));
 assert.match(legendHTML,/data-heating-legend><b style="color:#EC7063"/);
 assert.match(legendHTML,/data-cooling-legend><b style="color:#3498DB"/);
 assert.match(legendHTML,/data-suggested-heating-legend/);
    assert.match(legendHTML,/repeating-linear-gradient/);
}
console.log('Heating is red, suggestions dark red and last in the legend; cooling remains blue.');

// Suggestions retain a non-color distinction in the calmer shared chart.
assert.match(finnishNotesPanel.priceChart(false), /<pattern id="suggested-heating-stripes"/);
assert.match(finnishNotesPanel.priceChart(false), /fill="url\(#suggested-heating-stripes\)"/);

{
 const currentChart=new Component();currentChart.settings={language:'fi',house_heat_source:'air_to_water',rooms:[{id:'kitchen',name:'Keittiö'},{id:'bedroom',name:'Makuuhuone'},{id:'garage',name:'Autotalli',is_garage:true}],heating_zones:[{id:'pump',name:'ILP'}]};
 currentChart.chartVisibility=()=>({weather:false,prices:false});
 currentChart.info={data:{rooms:{kitchen:{temperature:99},bedroom:{temperature:99}},chart_temperatures:{rooms:{kitchen:20.7,bedroom:null,garage:7.5},zones:{pump:19.4}}}};
 const chart=currentChart.priceChart(false);
 assert.match(chart,/>20,7 °C<\/text>/);assert.match(chart,/>19,4 °C<\/text>/);assert.match(chart,/>7,5 °C<\/text>/);
 assert.match(chart,/>Keittiö<\/div>/);assert.doesNotMatch(chart,/>Activity<\/text>/);
 const temperatureMarks=[...chart.matchAll(/<text data-current-temperature="[^"]+"[^>]*x="([^"]+)"[^>]*text-anchor="end"/g)];assert.equal(temperatureMarks.length,3);assert.equal(new Set(temperatureMarks.map(mark=>mark[1])).size,1);
 assert.match(chart,/>Makuuhuone<\/div>/);assert.doesNotMatch(chart,/99[,.]0 °C/);
 assert.doesNotMatch(currentChart.priceChart(true),/data-current-temperature/);
 assert.match(currentChart.priceChart(false,true),/>20,7 °C<\/text>/);
 currentChart.info.data.chart_temperatures.targets={rooms:{kitchen:21,garage:7.5},zones:{pump:18}};
 const markColor=id=>currentChart.priceChart(false).match(new RegExp('data-current-temperature="'+id+'"[^>]*fill="([^"]+)"'))[1];
 assert.equal(markColor('kitchen'),'#3498DB');assert.match(currentChart.priceChart(false),/data-current-temperature="kitchen"[^>]*style="fill:#3498DB;/);assert.equal(markColor('pump'),'#88ad91');assert.equal(markColor('garage'),'var(--primary-text-color,#213547)');
 currentChart.info.data.chart_temperatures.targets.rooms.kitchen=20;assert.equal(markColor('kitchen'),'#88ad91');
 currentChart.info.data.chart_temperatures.targets.rooms.kitchen=null;assert.equal(markColor('kitchen'),'var(--primary-text-color,#213547)');
 currentChart.settings.language='en';assert.match(currentChart.priceChart(false),/>20\.7 °C<\/text>/);
 currentChart.priceChartWidth=390;assert.match(currentChart.priceChart(false),/>20\.7 °C<\/text>/);
 currentChart.settings.fireplaces=[{id:'stove',name:'Fireplace'}];
 currentChart.info.data.chart_temperatures.zones.stove=43.2;
 currentChart.info.data.temperature_history_entities={zones:{stove:'sensor.stove_surface'}};
 assert.match(currentChart.priceChart(false),/data-current-temperature="stove" data-temperature-history-entity="sensor.stove_surface"[^>]*>43\.2 °C<\/text>/);
 currentChart.info.data.chart_temperatures.zones.stove=null;
 assert.doesNotMatch(currentChart.priceChart(false),/data-current-temperature="stove"/);
 console.log('Plan labels show localized current room/zone temperatures, hide missing values, and leave History labels unchanged.');
}

{
 const historyPanel=new Component();historyPanel.settings={language:'en',house_heat_source:'air_to_water',rooms:[{id:'room',name:'Room'}],heating_zones:[]};historyPanel.chartVisibility=()=>({weather:false,prices:false});
 historyPanel.info={data:{chart_temperatures:{rooms:{room:20.7}},temperature_history_entities:{rooms:{room:'sensor.actual_room'},zones:{}}}};
 assert.match(historyPanel.priceChart(false),/data-temperature-history-entity="sensor.actual_room" role="button" tabindex="0"/);
 assert.match(historyPanel.priceChart(false),/cursor:pointer/);
 assert.doesNotMatch(historyPanel.priceChart(false),/text-decoration:underline|text-decoration-style:dotted/);
 assert.doesNotMatch(historyPanel.priceChart(true),/data-temperature-history-entity/);
 const handlers={},tip={hidden:true},events=[];const viewport={querySelector:()=>tip,addEventListener:(name,fn)=>{handlers[name]=fn;}};
 context.CustomEvent=class{constructor(type,options){this.type=type;Object.assign(this,options);}};
 historyPanel.dispatchEvent=event=>events.push(event);historyPanel.bindChartDetails(viewport);
 let prevented=0;const event={target:{closest:selector=>selector==='[data-temperature-history-entity]'?{dataset:{temperatureHistoryEntity:'sensor.actual_room'}}:null},preventDefault(){prevented++;},stopPropagation(){}};
 handlers.click(event);handlers.keydown({...event,key:'Enter'});handlers.keydown({...event,key:' '});
 assert.equal(events.length,3);assert.equal(prevented,3);
 for(const fired of events){assert.equal(fired.type,'hass-more-info');assert.equal(fired.detail.entityId,'sensor.actual_room');assert.equal(fired.bubbles,true);assert.equal(fired.composed,true);}
 historyPanel.info.data.temperature_history_entities={rooms:{},zones:{}};assert.doesNotMatch(historyPanel.priceChart(false),/data-temperature-history-entity/);
 console.log('Plan temperature actions open the native HA sensor dialog by click or keyboard and survive delegated SVG sizing.');
}

{
 const days=new Component();days.settings={rooms:[{id:'day-room',name:'Room'}],heating_zones:[],language:'en'};days.priceChartWidth=1200;
 const start=new Date(2026,9,24,12),end=new Date(2026,9,27,12);
 days.info={data:{rooms:{},price_chart:[{start:start.toISOString(),end:end.toISOString(),price:10}],weather_forecast:[]}};
 const output=days.priceChart(false);
 const marks=[...output.matchAll(/data-day-boundary="(\d+)" x1="([\d.]+)" x2="([\d.]+)"[^>]*pointer-events="none"/g)];
 assert.equal(marks.length,3);
 const range=output.match(/data-range-start="(\d+)" data-range-end="(\d+)"/),plot=output.match(/<line x1="([\d.]+)" x2="([\d.]+)"/);
 for(const mark of marks){const time=Number(mark[1]),date=new Date(time);assert.equal(date.getHours(),0);assert.equal(date.getMinutes(),0);assert.equal(mark[2],mark[3]);const expected=Number(plot[1])+(time-Number(range[1]))/(Number(range[2])-Number(range[1]))*(Number(plot[2])-Number(plot[1]));assert.ok(Math.abs(Number(mark[2])-expected)<.001);}
 days.chartVisibility=()=>({weather:false,prices:false});assert.match(days.priceChart(false,true),/data-day-boundary/);
 console.log('Midnight separators share the chart time mapping and remain non-interactive, including charts without prices.');
}

assert.match(forecastChart.priceChart(false),/<text x="[\d.]+" y="12" text-anchor="middle"[^>]*>Now<\/text>/);

assert.doesNotMatch(forecastChart.priceChart(false),/Today and tomorrow · past thermostat activity/);
assert.doesNotMatch(forecastChart.priceChart(true),/Selected period:.*recorded activity, plus today and tomorrow/);

{
 const status=new Component();status.settings={language:'en',outdoor_entity:'sensor.garden',water_entity:'sensor.flow',house_distribution:'water',house_heat_source:'air_to_water',rooms:[]};
 status.info={data:{outdoor:3,water:27}};
 const markup=status.compactStatusView();
 assert.match(markup,/<strong data-temperature-history-entity="sensor.garden" role="button" tabindex="0"[^>]*cursor:pointer/);
 assert.match(markup,/<strong data-temperature-history-entity="sensor.flow" role="button" tabindex="0"/);
 assert.equal(status.statusTemperatureAction(null,'sensor.garden','Outdoor temperature'),'');
 assert.equal(status.statusTemperatureAction(3,'','Outdoor temperature'),'');
 const handlers={},events=[];status.dispatchEvent=event=>events.push(event);
 status.shadowRoot.querySelectorAll=selector=>{assert.match(selector,/compact-status/);assert.match(selector,/status-grid/);return [{addEventListener:(name,fn)=>handlers[name]=fn}];};
 status.bindStatusTemperatures();
 const event={target:{closest:()=>({dataset:{temperatureHistoryEntity:'sensor.flow'}})},preventDefault(){},stopPropagation(){}};
 handlers.click(event);handlers.keydown({...event,key:'Enter'});handlers.keydown({...event,key:' '});handlers.keydown({...event,key:'Tab'});
 assert.equal(events.length,3);
 for(const fired of events){assert.equal(fired.type,'hass-more-info');assert.equal(fired.detail.entityId,'sensor.flow');assert.equal(fired.bubbles,true);assert.equal(fired.composed,true);}
 console.log('Header temperatures open native HA history with pointer and keyboard actions; missing readings stay inactive.');
}

{
 const tooltipPanel=new Component(),style={};
 let trigger={left:460,top:190,bottom:210,width:20};
 const box={style,getBoundingClientRect:()=>({width:Math.min(parseFloat(style.width),parseFloat(style.maxWidth)),height:Math.min(120,parseFloat(style.maxHeight))})};
 const anchor={getBoundingClientRect:()=>trigger,setAttribute(){}};
 const help={querySelector:selector=>selector==='.setting-tooltip'?box:anchor,classList:{add(){},remove(){}},contains:()=>false};
 context.window={innerWidth:487,innerHeight:300};
 tooltipPanel.positionSettingTooltip(help);
 assert.ok(parseFloat(style.left)>=12);assert.ok(parseFloat(style.left)+304<=475);
 assert.equal(style.top,'62px');assert.equal(style.bottom,'auto');
 trigger={left:0,top:2,bottom:22,width:20};tooltipPanel.positionSettingTooltip(help);
 assert.equal(style.left,'12px');assert.equal(style.top,'30px');
 // A small visual viewport (zoom or keyboard) still contains long help text.
 context.window.visualViewport={offsetLeft:30,offsetTop:40,width:220,height:100};
 tooltipPanel.positionSettingTooltip(help);
 assert.equal(style.left,'42px');assert.equal(style.top,'52px');assert.equal(style.maxHeight,'76px');assert.equal(style.width,'196px');
 // Desktop help has room for longer explanations, including at the right edge.
 context.window={innerWidth:1280,innerHeight:800};
 trigger={left:1230,top:400,bottom:420,width:20};
 tooltipPanel.positionSettingTooltip(help);
 assert.equal(style.width,'440px');
 assert.ok(parseFloat(style.left)+440<=1268);
 assert.equal(style.top,'272px');
 // A full browser viewport also contains the HA sidebar. Clamp to the panel.
 context.window={innerWidth:1280,innerHeight:900};
 tooltipPanel.getBoundingClientRect=()=>({left:255,top:56,right:1000,bottom:850});
 trigger={left:347,top:600,bottom:620,width:20};
 tooltipPanel.positionSettingTooltip(help);
 assert.equal(style.left,'267px');assert.equal(style.width,'440px');
 assert.ok(parseFloat(style.left)+440<=988);
 // Narrow docked content shrinks the help instead of letting it under the sidebar.
 tooltipPanel.getBoundingClientRect=()=>({left:255,top:56,right:500,bottom:850});
 tooltipPanel.positionSettingTooltip(help);
 assert.equal(style.width,'221px');assert.equal(style.left,'267px');
 // Zoom/keyboard bounds intersect the panel and retain the top toolbar margin.
 context.window.visualViewport={offsetLeft:300,offsetTop:100,width:180,height:200};
 tooltipPanel.positionSettingTooltip(help);
 assert.equal(style.width,'156px');assert.equal(style.left,'312px');assert.equal(style.maxHeight,'176px');
 assert.ok(parseFloat(style.top)>=112);assert.ok(parseFloat(style.top)+120<=288);
 tooltipPanel.getBoundingClientRect=Element.prototype.getBoundingClientRect;
 const handlers={},listeners=[],removed=[];
 help.addEventListener=(name,fn)=>handlers[name]=fn;help.removeEventListener=()=>{};
 const oldDocument=context.document;context.document={addEventListener(){},removeEventListener(){}};
 context.window={innerWidth:487,innerHeight:300,addEventListener:(...args)=>listeners.push(args),removeEventListener:(...args)=>removed.push(args)};
 tooltipPanel.shadowRoot.querySelectorAll=selector=>selector==='.setting-help'?[help]:[];tooltipPanel.bindSettingTooltips();
 assert.ok(handlers.pointerenter&&handlers.focusin&&handlers.click);
 assert.equal(listeners.length,2);
 tooltipPanel.bindSettingTooltips();assert.equal(removed.length,2);
 tooltipPanel.disconnectedCallback();assert.equal(removed.length,4);context.document=oldDocument;
 console.log('Settings tooltips stay within viewport edges, flip below near the top, constrain long text and clean up resize/scroll listeners.');
}

{
 const priceNow=new Component(),moment=Date.now();
 priceNow.settings={language:'fi',rooms:[{id:'current',name:'Room'}],heating_zones:[]};
 const interval=(a,b,price)=>({start:new Date(moment+a).toISOString(),end:new Date(moment+b).toISOString(),price});
 priceNow.info={data:{rooms:{},price_chart:[interval(-3600000,3600000,15.12)]}};
 priceNow.priceChartWidth=1200;
 const full=priceNow.priceChart(false);
 assert.match(full,/data-current-total-price="15.12"/);assert.match(full,/Kokonaishinta nyt/);
 assert.match(full,/15,12<tspan[^>]*> c\/kWh<\/tspan>/);
 assert.match(full,/Sähkön kokonaishinta ja lämmitys/);
 priceNow.history=[{time:moment/1000-600,price:99}];
 assert.match(priceNow.priceChart(true),/data-current-total-price="15.12"/);
 for(const value of [0,-2.5]){
  priceNow.info.data.price_chart=[interval(-3600000,3600000,value)];
  assert.match(priceNow.priceChart(),new RegExp('data-current-total-price="'+value+'"'));
 }
 priceNow.info.data.price_chart=[interval(-7200000,-3600000,18),interval(-1000,3600000,null),interval(3600000,7200000,25)];
 const missing=priceNow.priceChart();assert.match(missing,/data-current-total-price=""/);assert.match(missing,/>—<tspan/);
 priceNow.info.data.price_chart=[interval(-3600000,3600000,15.12)];
 priceNow.priceChartWidth=280;
 const narrow=priceNow.priceChart();assert.match(narrow,/y="47" style="font-size:22px/);
 assert.match(narrow,/y1="79"/); // Plot starts beneath the two-line caption.
 priceNow.chartVisibility=()=>({prices:false,weather:true});assert.doesNotMatch(priceNow.priceChart(),/data-current-total-price/);
 console.log('Current total price uses the active published interval, localized decimals, valid zero/negative values and no stale fallback; compact layout reserves space and hidden prices omit the caption.');
}

{
 const retained=new Component();retained.settings={rooms:[{id:'room',name:'Kitchen'}]};
 retained.info={data:{rooms:{room:{name:'Kitchen',heat_retention:{drop_6h:1.23,hours_per_degree:4.8,updated:true}}},retention_history_entities:{room:{drop_6h:'sensor.loss_renamed',hours_per_degree:'sensor.hours_renamed'}}}};
 const html=retained.heatRetentionView();
 assert.match(html,/data-temperature-history-entity="sensor.loss_renamed"[^>]*style="cursor:pointer"/);
 assert.match(html,/data-temperature-history-entity="sensor.hours_renamed"/);
 assert.doesNotMatch(html,/text-decoration|color:#3498DB/);
 const listeners={},events=[];retained.dispatchEvent=event=>events.push(event);
 retained.shadowRoot.querySelectorAll=selector=>{assert.match(selector,/retention-card/);return [{addEventListener:(name,fn)=>listeners[name]=fn}];};
 retained.bindStatusTemperatures();
 const event={target:{closest:()=>({dataset:{temperatureHistoryEntity:'sensor.hours_renamed'}})},preventDefault(){},stopPropagation(){}};
 listeners.click(event);listeners.keydown({...event,key:'Enter'});listeners.keydown({...event,key:' '});
 assert.equal(events.length,3);assert(events.every(e=>e.type==='hass-more-info'&&e.detail.entityId==='sensor.hours_renamed'&&e.bubbles&&e.composed));
}

{
 const archives=new Component();archives.settings={language:'en',rooms:[{id:'b',name:'Bedroom'},{id:'a',name:'A <room>'},{id:'g',name:'Garage',is_garage:true}]};
 archives.info={data:{season_summaries:[{season:'2024-2025',room_id:'b',statistics:{samples:1000},model:{loss:.0032,gain:.08}},{season:'2025-2026',room_id:'g',statistics:{samples:2345},model:{loss:.004,gain:.12}},{season:'2025-2026',room_id:'a',statistics:{samples:55000},model:{loss:.0022,gain:.068}}]}};
 const html=archives.seasonArchivesView();assert.match(html,/<table>/);assert.equal((html.match(/scope="col"/g)||[]).length,5);assert.match(html,/55\u00a0000/);assert.match(html,/0.39 °C/);assert.match(html,/15.4 hours/);assert.match(html,/A &lt;room&gt;/);
 assert(html.indexOf('A &lt;room&gt;')<html.indexOf('Garage'));assert.doesNotMatch(html,/2024-2025|Bedroom/);assert.match(html,/<h2>Last heating season<\/h2>/);assert.doesNotMatch(html,/2025-2026/);assert.match(html,/6-hour loss/);assert.match(html,/1°C drop/);assert.doesNotMatch(html,/1\/h|°C\/h/);assert.doesNotMatch(html,/55,000/);
 archives.info.data.season_summaries.push(...Array.from({length:9},(_,i)=>({season:`${2015+i}-${2016+i}`,room_id:'b',statistics:{samples:100},model:{loss:.007,gain:.1}})));
 assert.equal((archives.seasonArchivesView().match(/<tr(?: [^>]*)?>/g)||[]).length,3);
 archives.settings.language='fi';assert.match(archives.seasonArchivesView(),/Lämpötilan lasku 6 tunnissa/);assert.match(archives.seasonArchivesView(),/0,39 °C/);
 archives.info.data.season_summaries=[];assert.doesNotMatch(archives.seasonArchivesView(),/<table>/);
 archives.settings.language='en';assert.match(archives.seasonArchivesView(),/No completed heating season yet/);
}

{
 const archive=new Component();archive.settings={language:'en',rooms:[{id:'a',name:'Alpha'},{id:'b',name:'Beta'},{id:'c',name:'Missing'},{id:'g',name:'Garage',is_garage:true}]};
 archive.info={data:{season_summaries:[{season:'2025-2026',room_id:'a',statistics:{samples:200},model:{loss:.005,gain:.1}},{season:'2025-2026',room_id:'b',statistics:{samples:1000},model:{loss:.002,gain:.2}},{season:'2025-2026',room_id:'c',model:{}},{season:'2025-2026',room_id:'g',statistics:{samples:10},model:{loss:.001,gain:.03}}]}};
 const order=()=>Array.from(archive.seasonArchivesView().matchAll(/<td data-user-text>([^<]+)<\/td>/g),m=>m[1]);
 let focused;archive.render=()=>{};archive.shadowRoot.querySelector=selector=>({focus(){focused=selector;}});
 assert.deepEqual(order(),['Alpha','Beta','Missing','Garage']);
 for(const [key,ascending,descending] of [['observations',['Alpha','Beta','Missing','Garage'],['Beta','Alpha','Missing','Garage']],['drop_6h',['Beta','Alpha','Missing','Garage'],['Alpha','Beta','Missing','Garage']],['hours_per_degree',['Alpha','Beta','Missing','Garage'],['Beta','Alpha','Missing','Garage']]]){
  archive.sortArchives(key);assert.deepEqual(order(),ascending);assert.match(archive.seasonArchivesView(),/aria-sort="ascending"/);
  archive.sortArchives(key);assert.deepEqual(order(),descending);assert.match(archive.seasonArchivesView(),/aria-sort="descending"/);assert.equal(focused,`[data-archive-sort="${key}"]`);
 }
 archive.sortArchives('room');assert.deepEqual(order(),['Alpha','Beta','Missing','Garage']);
 archive.sortArchives('room');assert.deepEqual(order(),['Missing','Beta','Alpha','Garage']);
 assert.equal((archive.seasonArchivesView().match(/data-archive-sort=/g)||[]).length,5);
}

{
 const periods=new Component();periods.settings={language:'en',rooms:[]};periods.info={data:{}};periods.history=[];
 for(const [hours,label] of [[24,'2 days'],[48,'3 days'],[96,'5 days'],[144,'7 days']]){
  periods.historyHours=hours;const html=periods.historyView();
  assert.match(html,new RegExp('<option value="'+hours+'" selected>'+label+'</option>'));
  const options=Array.from(html.match(/<select id="history-hours"[^>]*>([\s\S]*?)<\/select>/)[1].matchAll(/value="(\d+)"/g),m=>Number(m[1]));assert.deepEqual(options,[24,48,96,144,336,720]);
 }
 periods.settings.language='fi';assert.match(periods.historyView(),/>3 päivää<\/option>/);
}

{
 const explanation=new Component();explanation.settings={language:'en',rooms:[]};explanation.info={data:{}};explanation.history=[];
 const html=explanation.historyView();const help=html.match(/<dl class="history-explanation">([\s\S]*?)<\/dl>/)[1];
 assert.equal((help.match(/<dt>/g)||[]).length,3);assert.equal((help.match(/<dd>/g)||[]).length,3);
 assert.match(help,/Recorded data/);assert.match(help,/Forecast accuracy/);assert.match(help,/During simulation/);assert.match(help,/temperature would stay unchanged/);assert.match(help,/existing controls may heat differently/);
 assert.doesNotMatch(html,/Compare recorded temperatures with forecasts saved hours earlier/);
 explanation.settings.language='fi';const finnish=explanation.historyView();assert.match(finnish,/Mitatut tiedot/);assert.match(finnish,/Ennusteen tarkkuus/);assert.match(finnish,/Simuloinnin aikana/);
}

{
 const archived=new Component();archived.settings={language:'en',rooms:[{id:'room',name:'Kitchen'}]};
 archived.info={data:{rooms:{room:{model:{loss:.05},heat_retention:{drop_6h:99,hours_per_degree:99}}},season_summaries:[{season:'2025-2026',room_id:'room',model:{loss:.007,gain:3}}]}};
 const html=archived.seasonArchivesView();assert.match(html,/1.23 °C/);assert.match(html,/4.8 hours/);assert.match(html,/20°C indoors/);assert.match(html,/−10°C outdoors/);assert.doesNotMatch(html,/99|Heating gain|1\/h|°C\/h/);
 archived.info.data.season_summaries[0].model.loss=null;const missing=archived.seasonArchivesView();assert.match(missing,/—/);assert.doesNotMatch(missing,/NaN|Infinity|width:NaN/);
}

{
 const badges=new Component();badges.settings={language:'en',rooms:[]};badges.info={data:{season_summaries:[{season:'2025-2026',room_id:'quick',model:{loss:.04,retention_learned:true}},{season:'2025-2026',room_id:'slow',model:{loss:.002,parameter_updates:2}},{season:'2025-2026',room_id:'initial',model:{loss:.007}}]}};
 badges.render=()=>{};badges.shadowRoot.querySelector=()=>null;
 const html=badges.seasonArchivesView();assert.match(html,/Cooling speed/);assert.match(html,/retention-rating-very-fast/);assert.match(html,/retention-rating-very-slow/);assert.match(html,/retention-rating-learning/);
 badges.sortArchives('speed');const order=()=>Array.from(badges.seasonArchivesView().matchAll(/<td data-user-text>([^<]+)<\/td>/g),m=>m[1]);assert.deepEqual(order(),['quick','slow','initial']);
 badges.sortArchives('speed');assert.deepEqual(order(),['slow','quick','initial']);
}

{
 const history=new Component();history.settings={language:'en',rooms:[],house_heat_source:'air_to_water'};history.info={data:{}};history.history=[];
 const html=history.historyView();assert(html.indexOf('id="price-accordion"')<html.indexOf('class="history-summary"'));assert.match(html,/About this history/);assert.doesNotMatch(html,/Observations and suggestions/);
 assert.equal((html.match(/id="history-hours"/g)||[]).length,1);assert(html.indexOf('id="history-hours"')<html.indexOf('class="history-summary"'));
 assert.doesNotMatch(history.priceChart(false),/id="history-hours"/);
 history.settings.house_heat_source='none';assert.equal((history.historyView().match(/id="history-hours"/g)||[]).length,1);
}


{
 const stored=new Map();context.localStorage={getItem:key=>stored.get(key)||null,setItem:(key,value)=>stored.set(key,value)};
 const makeDetails=(owner,dataset={},id='')=>({dataset,id,open:true,classList:{contains:()=>false},getRootNode:()=>owner.shadowRoot,addEventListener(type,fn){this.toggle=fn;}});
 const first=new Component();first._panel={config:{entry_id:'home'}};first.tab='overview';
 const room=makeDetails(first,{roomAccordion:'kitchen'}),price=makeDetails(first,{},'price-accordion'),retention=makeDetails(first,{},'retention-accordion');
 first.shadowRoot.querySelectorAll=()=>[room,price,retention];first.bindHistorySections();
 for(const d of [room,price,retention]){d.open=false;d.toggle();}
 const reloaded=new Component();reloaded._panel={config:{entry_id:'home'}};reloaded.tab='overview';
 const nextRoom=makeDetails(reloaded,{roomAccordion:'kitchen'}),nextPrice=makeDetails(reloaded,{},'price-accordion'),nextRetention=makeDetails(reloaded,{},'retention-accordion');
 reloaded.shadowRoot.querySelectorAll=()=>[nextRoom,nextPrice,nextRetention];reloaded.bindHistorySections();assert(!nextRoom.open&&!nextPrice.open&&!nextRetention.open);
 reloaded.tab='history';const historyRoom=makeDetails(reloaded,{roomAccordion:'kitchen'}),about=makeDetails(reloaded,{historySection:'about'}),season=makeDetails(reloaded,{historySection:'season'});
 reloaded.shadowRoot.querySelectorAll=()=>[historyRoom,about,season];reloaded.bindHistorySections();assert(historyRoom.open);
 about.open=false;about.toggle();season.open=false;season.toggle();assert.equal(reloaded.historySectionOpen('about'),false);assert.equal(reloaded.historySectionOpen('season'),false);
 const third=new Component();third._panel={config:{entry_id:'home'}};assert.equal(third.historySectionOpen('about'),false);assert.equal(third.historySectionOpen('season'),false);
 third._panel={config:{entry_id:'other'}};assert.equal(third.historySectionOpen('about'),true);
 context.localStorage={getItem(){throw Error('blocked');},setItem(){throw Error('blocked');}};
 const blocked=new Component();assert.equal(blocked.historySectionOpen('about'),true);const detail=makeDetails(blocked,{historySection:'about'});blocked.shadowRoot.querySelectorAll=()=>[detail];blocked.bindHistorySections();detail.open=false;assert.doesNotThrow(()=>detail.toggle());assert.equal(blocked.historySectionOpen('about'),false);
 delete context.localStorage;
}

{
 const stored=new Map();context.localStorage={getItem:key=>stored.get(key)||null,setItem:(key,value)=>stored.set(key,value)};
 const first=new Component();first._panel={config:{entry_id:'home'}};first.loading=true;first.shadowRoot.querySelectorAll=()=>[];
 first.setHistoryPeriod(96,'room-history-hours-kitchen');assert.equal(stored.get('thermal_pilot:home:history-period'),'96');
 const reopened=new Component();reopened._panel={config:{entry_id:'home'}};reopened.restoreHistoryPeriod();assert.equal(reopened.historyHours,96);
 reopened._panel={config:{entry_id:'other'}};reopened.restoreHistoryPeriod();assert.equal(reopened.historyHours,48);
 stored.set('thermal_pilot:bad:history-period','999');reopened._panel={config:{entry_id:'bad'}};reopened.restoreHistoryPeriod();assert.equal(reopened.historyHours,48);
 context.localStorage={getItem(){throw Error('blocked');},setItem(){throw Error('blocked');}};
 const blocked=new Component();blocked.loading=true;blocked.shadowRoot.querySelectorAll=()=>[];assert.doesNotThrow(()=>blocked.restoreHistoryPeriod());assert.equal(blocked.historyHours,48);blocked.setHistoryPeriod(144);assert.equal(blocked.historyHours,144);
 delete context.localStorage;
}

{
 const history=new Component();history.settings={language:'en',rooms:[{id:'one',name:'One'},{id:'two',name:'Two'}]};history.info={data:{}};history.history=[];
 const html=history.historyView();assert.equal((html.match(/data-history-period/g)||[]).length,1);assert.doesNotMatch(html,/room-history-hours-|room-history-toolbar/);
 assert.match(html,/Forecast accuracy/);
}

{
 const originalDate=context.Date,fixed=Date.parse('2026-10-19T08:23:00+03:00');
 context.Date=class extends Date{constructor(...args){super(...(args.length?args:[fixed]));}static now(){return fixed;}};
 try{
  const projected=new Component();projected.settings={language:'en',rooms:[{id:'room',name:'Kitchen'}]};
  const slots=Array.from({length:28},(_,i)=>({start:new Date(fixed-300000+i*900000).toISOString(),end:new Date(fixed-300000+(i+1)*900000).toISOString(),temperature:20+(i+1)*.05}));
  projected.info={data:{rooms:{room:{temperature:20,plan:{slots}}}}};
  const history=[{room_id:'room',time:fixed/1000-3*86400,temperature:19.8,forecast_3h:20.1,forecast_3h_details:{error:.3,persistence_error:.2,heating_match:1}},{room_id:'room',time:fixed/1000,temperature:20,forecast_3h:20.2,forecast_3h_details:{error:.1}}];const unchanged=JSON.stringify(history);
  for(const hours of [1,3,6]){
   projected.forecastHours=hours;const future=projected.currentPlanForecast('room',hours);
   assert.equal(future[0].time,fixed/1000);assert.equal(future.at(-1).time,fixed/1000+hours*3600);assert(future.every(p=>Number.isFinite(p.temperature)));
   const html=projected.forecastHistoryView(history,'room');assert.match(html,/data-current-plan-forecast/);assert.match(html,/data-temperature-now/);assert.match(html,/Current plan forecast/);
   const ticks=Array.from(html.matchAll(/data-temperature-time-tick="([^"]+)"/g),m=>Number(m[1]));assert(ticks.length>=12&&ticks.length<=16);
   for(const tick of ticks){const date=new Date(tick*1000);assert.equal(date.getMinutes(),0);assert.equal(date.getHours()%2,0);}
   assert.doesNotMatch(html,/data-forecast-scroll|min-width:[1-9][0-9]+px/);assert.match(html,/data-responsive-temperature/);
  }
  projected.forecastHours=3;projected.historyHours=168;
  const week=projected.forecastHistoryView(history,'room');
  projected.historyHours=24;assert.equal(projected.forecastHistoryView(history,'room'),week);
  assert.doesNotMatch(week,/forecast-metric-value">0.30 °C/);
  assert.match(week,/forecast-metric-value">0.10 °C/);
  const renderChart=projected.chart;let selectedRows,range;
  projected.chart=(rows,key,alternate,label,options)=>{selectedRows=rows;range=options;return '';};
  projected.forecastHistoryView([...history,{time:fixed/1000-86400,temperature:19},{time:fixed/1000+60,temperature:30}],'room');
  assert.equal(selectedRows.length,2);assert.equal(range.rangeStart,fixed/1000-86400);assert.equal(range.rangeEnd,fixed/1000+3*3600);
  projected.chart=renderChart;projected.clientWidth=375;
  const mobile=projected.forecastHistoryView(history,'room');assert.match(mobile,/viewBox="0 0 247 195"/);assert.doesNotMatch(mobile,/min-width:[1-9][0-9]*px|data-forecast-scroll|preserveAspectRatio="none"/);assert.match(mobile,/data-responsive-temperature/);
  projected.clientWidth=0;
  assert.equal(JSON.stringify(history),unchanged);
  projected.info.data.rooms.room.plan.slots=slots.slice(0,2);assert.equal(projected.currentPlanForecast('room',6).at(-1).time,Date.parse(slots[1].end)/1000);
  projected.info.data.rooms.room.plan.slots=[slots[0],...slots.slice(2)];assert.equal(projected.currentPlanForecast('room',6).at(-1).time,Date.parse(slots[0].end)/1000);
  projected.info.data.rooms.room.plan=null;assert.deepEqual(Array.from(projected.currentPlanForecast('room',3)),[]);assert.doesNotMatch(projected.forecastHistoryView(history,'room'),/data-current-plan-forecast/);
  const dstRows=[{time:Date.parse('2026-10-24T23:15:00+03:00')/1000,temperature:20},{time:Date.parse('2026-10-25T08:00:00+02:00')/1000,temperature:19}];
  const dst=projected.chart(dstRows,'temperature','forecast_3h','Saved forecast',{twoHourTicks:true});
  for(const match of dst.matchAll(/data-temperature-time-tick="([^"]+)"/g)){const date=new Date(Number(match[1])*1000);assert.equal(date.getMinutes(),0);assert.equal(date.getHours()%2,0);}
 }finally{context.Date=originalDate;}
}


// The compact timing table retains the last three planned changes without altering the plan.
{
 const room=Object.values(compactPlanPanel.info.data.rooms).find(room=>room.plan);
 const original=room.plan.commands;
 room.plan.commands=Array.from({length:6},(_,i)=>({time:new Date(Date.now()+i*900000).toISOString(),action:'raise',setpoint:22+i/10}));
 const snapshot=JSON.stringify(room.plan.commands);
 const html=compactPlanPanel.overview();
 const tables=Array.from(html.matchAll(/<div class="scroll timing-table">([\s\S]*?)<\/tbody>/g));
 assert(tables.every(match=>(match[1].match(/<tr>/g)||[]).length<=4));
 assert.match(html,/<th>Planned target change<\/th>/);
 assert.doesNotMatch(html,/<td>22<\/td>|<td>22.1<\/td>|<td>22.2<\/td>/);
 assert.match(html,/<td>22.3<\/td>/);assert.match(html,/<td>22.5<\/td>/);
 assert.equal(JSON.stringify(room.plan.commands),snapshot);room.plan.commands=original;
}

// Resize plot coordinates rather than stretching SVG text and stroke widths.
{
 const responsive=new Component();let width=1600,notify,disconnected=false;
 const element=attributes=>({attributes,getAttribute:name=>attributes[name],hasAttribute:name=>name in attributes,setAttribute:(name,value)=>attributes[name]=value});
 const label=element({x:'780',y:'180'}),line=element({points:'70,150 780,40','stroke-width':'3'});
 const svg=element({viewBox:'0 0 800 195'});svg.getBoundingClientRect=()=>({width});svg.querySelectorAll=()=>[label,line];
 responsive.shadowRoot.querySelectorAll=()=>[svg];
 const previous=context.ResizeObserver;context.ResizeObserver=class{constructor(fn){notify=fn;}observe(){}disconnect(){disconnected=true;}};
 responsive.bindResponsiveTemperatureCharts();
 assert.equal(svg.attributes.viewBox,'0 0 1600 195');assert.equal(label.attributes.x,'1580');assert.equal(label.attributes.y,'180');assert.equal(line.attributes.points,'70,150 1580,40');assert.equal(line.attributes['stroke-width'],'3');
 width=400;notify([{target:svg}]);assert.equal(svg.attributes.viewBox,'0 0 400 195');assert.equal(label.attributes.x,'380');assert.equal(line.attributes.points,'70,150 380,40');
 responsive.shadowRoot.querySelectorAll=()=>[];responsive.bindResponsiveTemperatureCharts();assert.equal(disconnected,true);context.ResizeObserver=previous;
}

// Routine scheduling explanations stay hidden; actionable warnings and errors remain visible.
{
 const room=Object.values(compactPlanPanel.info.data.rooms).find(room=>room.plan);
 const original=room.plan.reason,originalError=room.error;
 for(const reason of ['Heat storage or a bridging run ahead of predicted cooling.','Heating is planned later; no boost is suggested now.']){
  room.plan.reason=reason;assert(!compactPlanPanel.overview().includes(reason));
 }
 room.plan.reason='Temperature limit risk: review model assumptions and heating capacity.';
 assert.match(compactPlanPanel.overview(),/Temperature limit risk:/);
 room.error='Thermostat unavailable';assert.match(compactPlanPanel.overview(),/Thermostat unavailable/);
 room.plan.reason=original;room.error=originalError;
}

// Garage cards use localized pump-status and timing help instead of repeated paragraphs.
{
 const garagePanel=new Component();
 garagePanel.settings={language:'fi',house_heat_source:'air_to_water',rooms:[{id:'garage',garage_minimum:6,garage_maximum:10}]};
 const room={name:'Garage',is_garage:true,air_control:true,temperature:13.6,learning_progress:{percent:100},
  pump_suggestion:{mode:'fan_only',reason:'Garage upper limit reached'},
  plan:{air_control:true,mode:'normal',heat:false,commands:[],slots:[],reason:'Garage temperature cycle: heat below the lower limit; fan-only after the upper limit. Warm weather turns the pump off.'}};
 const html=garagePanel.roomPlanView('garage',room);
 const tooltips=Array.from(html.matchAll(/role="tooltip">([^<]*)<\/span>/g),match=>match[1]).join(' ');
 assert.match(tooltips,/Autotallin yläraja saavutettu/);
 assert.match(tooltips,/Autotallin rajat: 6–10 °C/);
 assert.match(tooltips,/Autotallin lämpötilajakso:/);
 assert.match(tooltips,/Lämmitys tarkoittaa lämmitystilaa/);
 assert.doesNotMatch(html,/Garage upper limit reached|<p>Garage temperature cycle|<p>Heat means heating mode/);
 assert.match(html,/aria-describedby="pump-help-garage"/);
 assert.match(html,/aria-describedby="timing-help-garage"/);
 room.error='Thermostat unavailable';assert.match(garagePanel.roomPlanView('garage',room),/notice-error/);
 garagePanel.settings.language='en';assert.match(garagePanel.roomPlanView('garage',room),/role="tooltip">Garage upper limit reached/);
}

// Current target adjustments use the effective setpoint and remain independent of relay state.
pricePanel.settings.rooms[0].baseline=20;
pricePanel.info.data.rooms.r0.temperature=20.2;
Object.assign(pricePanel.info.data.rooms.r0.plan,{mode:'boost',heat:true,setpoint:21.5});
let adjustmentHTML=pricePanel.priceChart();
assert.match(adjustmentHTML,/data-target-adjustment="boost"/);
assert.match(adjustmentHTML,/Boosted thermostat target: \+1.5 °C \(20 → 21.5 °C\)/);
Object.assign(pricePanel.info.data.rooms.r0.plan,{mode:'reduced',heat:false,setpoint:19});
adjustmentHTML=pricePanel.priceChart();
assert.match(adjustmentHTML,/data-target-adjustment="reduced"/);
assert.match(adjustmentHTML,/Reduced thermostat target temperature: −1 °C \(20 → 19 °C\)/);
assert.doesNotMatch(pricePanel.priceChart(true),/data-target-adjustment/);
Object.assign(pricePanel.info.data.rooms.r0.plan,{mode:'normal',heat:false,setpoint:20});
assert.doesNotMatch(pricePanel.priceChart(),/data-target-adjustment/);
assert.match(adjustmentHTML,/chart-timeline-row/);
console.log('Timeline row highlighting and current target adjustment tests passed.');

pricePanel.settings.language='fi';
Object.assign(pricePanel.info.data.rooms.r0.plan,{mode:'boost',heat:true,setpoint:21.5});
const finnishAdjustment=pricePanel.priceChart();
assert.match(finnishAdjustment,/Korotettu asetuslämpötila: \+1,5 °C \(20 → 21,5 °C\)/);

// Room-name sorting toggles direction while keeping garages after ordinary rooms.
const nameSortPanel=new Component();
nameSortPanel.settings={language:'fi',rooms:[{id:'garageA',is_garage:true}]};
nameSortPanel.info=structuredClone(retentionPanel.info);
let nameSortRenderCount=0,focusedNameSort='';
nameSortPanel.render=()=>nameSortRenderCount++;
nameSortPanel.shadowRoot.querySelector=selector=>({focus:()=>{focusedNameSort=selector;}});
let nameSortHTML=nameSortPanel.heatRetentionView();
assert.match(nameSortHTML,/aria-sort="ascending"><button[^>]*data-retention-sort="room"/);
assert.ok(nameSortHTML.indexOf('Fast cooling')<nameSortHTML.indexOf('Slow &lt;cooling&gt;'));
assert.ok(nameSortHTML.indexOf('Slow &lt;cooling&gt;')<nameSortHTML.indexOf('Garage A'));
assert.ok(nameSortHTML.indexOf('Garage A')<nameSortHTML.indexOf('Garage Z'));
assert.match(nameSortHTML,/<span>Huone<\/span>/);
nameSortPanel.sortRetention('room');
assert.equal(focusedNameSort,'[data-retention-sort="room"]');
nameSortHTML=nameSortPanel.heatRetentionView();
assert.match(nameSortHTML,/aria-sort="descending"><button[^>]*data-retention-sort="room"/);
assert.ok(nameSortHTML.indexOf('Slow &lt;cooling&gt;')<nameSortHTML.indexOf('Fast cooling'));
assert.ok(nameSortHTML.indexOf('Fast cooling')<nameSortHTML.indexOf('Garage Z'));
assert.ok(nameSortHTML.indexOf('Garage Z')<nameSortHTML.indexOf('Garage A'));
assert.equal(nameSortRenderCount,1);
console.log('Integration heat-retention room-name sorting passed in both directions.');

const alphabetPanel=new Component();
alphabetPanel.settings={language:'fi',rooms:[]};
alphabetPanel.info={data:{rooms:Object.fromEntries(['Öljyhuone','Äidin huone','Zebra','Åke','Aula'].map(name=>[name,retentionRoom(name,4)]))}};
const alphabeticalNames=Array.from(alphabetPanel.heatRetentionView().matchAll(/<span data-user-text>([^<]+)<\/span>/g),m=>m[1]);
assert.deepEqual(alphabeticalNames,['Aula','Zebra','Åke','Äidin huone','Öljyhuone']);
console.log('Default room-name sorting follows Finnish A–Ö collation.');

const staticPricePanel=new Component();
staticPricePanel._hass={states:{'sensor.price':{entity_id:'sensor.price',state:'10',attributes:{friendly_name:'Market price',today:[10]}}}};
staticPricePanel.settings={rooms:[],price_entity:'static',static_price:12.5,house_heat_source:'electric_resistance'};
staticPricePanel.info={source_fields:[['price_entity','Price sensor','sensor'],['static_price','Static price (c/kWh)','number',-1000,10000,.01],['price_forecast_entity','Price forecast (optional)','sensor'],['price_unit','Source price unit','select:c/kWh,€/kWh']]};
let staticPriceHTML=staticPricePanel.settingsGroups([['Electricity price settings',['price_entity','static_price','price_forecast_entity','price_unit']]]);
assert.match(staticPriceHTML,/<option value="static" selected>Static price<\/option>/);
assert.match(staticPriceHTML,/data-field="source.static_price" value="12.5"/);
assert.doesNotMatch(staticPriceHTML,/data-field="source.price_unit"|data-field="source.price_forecast_entity"|static.*\(unavailable\)/);
staticPricePanel.settings.price_entity='sensor.price';
staticPriceHTML=staticPricePanel.settingsGroups([['Electricity price settings',['price_entity','static_price','price_forecast_entity','price_unit']]]);
assert.doesNotMatch(staticPriceHTML,/data-field="source.static_price"/);
assert.match(staticPriceHTML,/data-field="source.price_unit"/);
console.log('Static price selector and conditional tariff fields passed.');

staticPricePanel.settings.price_entity='';
const unconfiguredPriceHTML=staticPricePanel.settingsGroups([['Electricity price settings',['price_entity','static_price','price_unit']]]);
assert.match(unconfiguredPriceHTML,/<option value="" selected>Not configured<\/option>/);
assert.doesNotMatch(unconfiguredPriceHTML,/<option value="static" selected/);
assert.doesNotMatch(unconfiguredPriceHTML,/data-field="source.static_price"/);
console.log('Price setup defaults to Not configured without selecting an assumed static tariff.');

const transferPanel=new Component();transferPanel._hass={states:{}};
transferPanel.settings={rooms:[],house_heat_source:'electric_resistance',price_entity:'static',static_price:8,transfer_tariff:'day_night',transfer_day_start:'07:00',transfer_day_price:7.45,transfer_night_start:'22:00',transfer_night_price:5.68};
transferPanel.info={source_fields:[...staticPricePanel.info.source_fields,['transfer_tariff','Transfer tariff','select:included,fixed,day_night'],['transfer_fixed_price','Transfer price (c/kWh)','number',0,10000,.01],['transfer_day_start','Day starts','time'],['transfer_day_price','Day transfer price (c/kWh)','number',0,10000,.01],['transfer_night_start','Night starts','time'],['transfer_night_price','Night transfer price (c/kWh)','number',0,10000,.01]]};
const transferGroup=[['Electricity price settings',transferPanel.info.source_fields.map(field=>field[0])]];
let transferHTML=transferPanel.settingsGroups(transferGroup);
assert.match(transferHTML,/type="time" step="60" data-field="source.transfer_day_start" value="07:00"/);
assert.match(transferHTML,/data-field="source.transfer_night_price" value="5.68"/);
assert.match(transferHTML,/Enter the price before transfer charges/);
assert.doesNotMatch(transferHTML,/data-field="source.transfer_fixed_price"/);
transferPanel.settings.transfer_tariff='fixed';transferHTML=transferPanel.settingsGroups(transferGroup);
assert.match(transferHTML,/data-field="source.transfer_fixed_price"/);
assert.doesNotMatch(transferHTML,/data-field="source.transfer_day_start"/);
transferPanel.settings.transfer_tariff='included';transferHTML=transferPanel.settingsGroups(transferGroup);
assert.doesNotMatch(transferHTML,/data-field="source.transfer_fixed_price"|data-field="source.transfer_day_start"/);
console.log('Transfer tariff UI shows only relevant fields and warns against double counting.');

transferPanel.settings.transfer_tariff='day_night';
const groupedTariffHTML=transferPanel.settingsGroups(transferGroup);
const tariffRows=Array.from(groupedTariffHTML.matchAll(/class="grid price-fields">([\s\S]*?)<\/div>/g),match=>match[1]);
assert.ok(tariffRows.some(row=>row.includes('source.transfer_day_start')&&row.includes('source.transfer_day_price')&&!row.includes('source.transfer_night_start')));
assert.ok(tariffRows.some(row=>row.includes('source.transfer_night_start')&&row.includes('source.transfer_night_price')&&!row.includes('source.transfer_day_start')));
assert.ok(tariffRows.some(row=>row.includes('source.price_entity')&&row.includes('source.static_price')&&!row.includes('source.transfer_tariff')));
console.log('Tariff settings keep source inputs and each time/rate pair in explicit separate rows.');

transferPanel.info.source_fields.push(['pricing_mode','Scheduling mode','select:hourly,quarterly,flexible']);
const schedulingHTML=transferPanel.settingsGroups([['Electricity price settings',transferPanel.info.source_fields.map(field=>field[0])]]);
const schedulingRows=Array.from(schedulingHTML.matchAll(/class="grid price-fields">([\s\S]*?)<\/div>/g),match=>match[1]);
assert.ok(schedulingRows.some(row=>{
 const tariffIndex=row.indexOf('source.transfer_tariff');
 return tariffIndex>=0&&row.indexOf('source.pricing_mode')>tariffIndex;
}));
console.log('Scheduling mode appears beside the transfer tariff.');


const learningTableHTML=retentionPanel.heatRetentionView();
const initialRoomRow=learningTableHTML.match(/<tr[^>]*><td><span data-user-text>Slow &lt;cooling&gt;<\/span>[\s\S]*?<\/tr>/)[0];
assert.match(initialRoomRow,/<td class="retention-numeric"><\/td><td class="retention-numeric"><\/td>/);
assert.doesNotMatch(initialRoomRow,/class="retention-bar"|class="retention-value"/);
assert.match(initialRoomRow,/data-retention-rating="learning"/);
assert.equal((learningTableHTML.split('</table>')[0].match(/<th(?: |>|\n)/g)||[]).length,4);
console.log('Learning rooms have blank retention metrics and no Model column.');
const coolingScale=learningTableHTML.match(/<table class="retention-scale"[\s\S]*?<\/table>/)[0];
assert.equal((coolingScale.match(/<th scope="row">/g)||[]).length,6);
for(const level of ['very-fast','fast','moderate','slow','very-slow','learning'])assert.match(coolingScale,new RegExp('retention-rating-'+level));
assert.match(coolingScale,/0.5–&lt; 0.8×/);
assert.match(coolingScale,/4–&lt; 8 h/);
assert.match(coolingScale,/colspan="2"/);
assert.ok(learningTableHTML.indexOf(coolingScale)>learningTableHTML.indexOf('id="retention-help"'));
assert.doesNotMatch(coolingScale,/data-retention-sort|data-retention-history/);
console.log('The estimates accordion explains all six cooling labels and both rating scales.');

const targetBadgePanel=new Component();
targetBadgePanel.settings={language:'fi',rooms:[{id:'kitchen',thermostat:'climate.kitchen',activity_entity:'switch.kitchen'}]};
targetBadgePanel._hass={states:{'switch.kitchen':{state:'off'},'climate.kitchen':{state:'heat',attributes:{temperature:21.5}}}};
let targetBadgeHTML=targetBadgePanel.roomHeatingBadge({actual_activity:0,plan:{heat:true,setpoint:24}},'kitchen');
assert.match(targetBadgeHTML,/Termostaatin nykyinen asetuslämpötila: 21,5 °C/);
assert.doesNotMatch(targetBadgeHTML,/24 °C/);
assert.match(targetBadgeHTML,/room-heating idle/);
targetBadgePanel._hass.states['climate.kitchen'].state='unavailable';
targetBadgeHTML=targetBadgePanel.roomHeatingBadge({plan:{setpoint:24}},'kitchen');
assert.match(targetBadgeHTML,/Termostaatin nykyinen asetuslämpötila: Ei saatavilla/);
assert.doesNotMatch(targetBadgeHTML,/21,5 °C|24 °C/);
delete targetBadgePanel._hass.states['climate.kitchen'];
targetBadgePanel.info={data:{chart_temperatures:{targets:{rooms:{kitchen:19}}}}};
assert.match(targetBadgePanel.roomHeatingBadge({},'kitchen'),/nykyinen asetuslämpötila: 19 °C/);
console.log('Room heading tooltips show actual device targets independently of relay state and simulated plans.');

// Manual controls share the existing flame and reserve both icon columns.
const manualPanel=new Component();
manualPanel.settings={language:'en',rooms:[{id:'floor',name:'Floor room'},{id:'garage',name:'Garage',is_garage:true}],heating_zones:[]};
manualPanel.info={manual_controls:{
 floor:{name:'Floor room',modes:['heat'],enabled:true},
 garage:{name:'Garage',modes:['heat','cool'],enabled:true,session:{mode:'heat',target:18,ends:Date.now()/1000+3600}},
},data:{price_chart:[],rooms:{}}};
const floorManual=manualPanel.manualChartName('Floor <room>','floor',false,'#213547');
assert.match(floorManual,/data-manual-mode="heat"/);
assert.doesNotMatch(floorManual,/data-manual-mode="cool"/);
assert.match(floorManual,/class="manual-slot" aria-hidden="true"/);
assert.match(floorManual,/Floor &lt;room&gt;/);
assert(floorManual.indexOf('data-manual-id')<floorManual.indexOf('class="manual-label"'));
assert.match(floorManual,/M13 2c1 5-3 6-3 10/);
const garageManual=manualPanel.manualChartName('Garage','garage',false,'#213547');
assert.match(garageManual,/data-manual-mode="cool"/);
assert.match(garageManual,/class="manual-icon manual-session"/);
assert.doesNotMatch(garageManual,/class="manual-icon active/);
assert.match(garageManual,/Manual heating · 18 °C · Ends at/);
assert.match(garageManual,/aria-pressed="true"/);
assert.doesNotMatch(manualPanel.manualChartName('Garage','garage',true,'#213547'),/data-manual-id/);
manualPanel.info.manual_controls.floor.enabled=false;
assert.match(manualPanel.manualChartName('Floor room','floor',false,'#213547'),/disabled/);
const manualChart=manualPanel.priceChart();
assert.match(manualChart,/<text x="76"[^>]+>Rooms<\/text>/);
assert.match(manualChart,/<text x="76"[^>]+>Garages<\/text>/);
assert.match(manualChart,/role="group" aria-label="Electricity prices/);
console.log('Manual controls passed: fixed icon/name columns, shared flame, heating-only rooms, cooling capability, active sessions, disabled live controls and read-only History.');
// Real demand colours the icon independently of automatic/manual ownership.
manualPanel.info.manual_controls.floor.enabled=true;
manualPanel.settings.rooms[0].activity_entity='switch.floor';
manualPanel.settings.rooms[0].thermostat='climate.floor';
manualPanel.info.manual_controls.floor.entity='climate.floor';
manualPanel.info.data.rooms.floor={actual_activity:1,plan:{heat:true}};
manualPanel._hass={states:{'switch.floor':{state:'on'},'climate.floor':{state:'heat',attributes:{hvac_action:'idle'}}}};
let actualIcon=manualPanel.manualChartName('Floor room','floor',false,'#213547');
assert.match(actualIcon,/class="manual-icon active"/);assert.match(actualIcon,/Heating · Automatic control/);
assert.match(actualIcon,/aria-pressed="false"/);assert.doesNotMatch(actualIcon,/disabled|manual-session/);
manualPanel._hass.states['switch.floor'].state='off';
assert.equal(manualPanel.manualControlStatus('floor').mode,null);
manualPanel._hass.states['switch.floor'].state='unavailable';
assert.match(manualPanel.manualControlStatus('floor').text,/Unavailable/);
assert.equal(manualPanel.manualControlStatus('floor').mode,null); // Stale actual_activity=1 must not win.
manualPanel.info.manual_controls.garage.entity='climate.garage';
manualPanel._hass.states['climate.garage']={state:'heat',attributes:{hvac_action:'idle'}};
manualPanel.info.data.rooms.garage={air_control:true,pump_suggestion:{reason:'Garage door open: heating paused'}};
actualIcon=manualPanel.manualChartName('Garage','garage',false,'#213547');
assert.match(actualIcon,/class="manual-icon manual-session"/);assert.match(actualIcon,/Garage door open: heating paused/);
assert.doesNotMatch(actualIcon,/class="manual-icon active/);
manualPanel._hass.states['climate.garage'].attributes.hvac_action='heating';
assert.match(manualPanel.manualChartName('Garage','garage',false,'#213547'),/class="manual-icon active manual-session"/);
manualPanel.info.manual_controls['zone:pump']={entity:'climate.zone',modes:['heat','cool'],enabled:true};
manualPanel._hass.states['climate.zone']={state:'cool',attributes:{hvac_action:'cooling'}};
actualIcon=manualPanel.manualChartName('Zone','zone:pump',false,'#213547');
assert.match(actualIcon,/class="manual-icon active" data-manual-id="zone:pump" data-manual-mode="cool"/);
assert.match(actualIcon,/Cooling · Automatic control/);assert.doesNotMatch(actualIcon,/manual-session/);
manualPanel._hass.states['climate.zone'].attributes.hvac_action='idle';
assert.equal(manualPanel.manualControlStatus('zone:pump').mode,null);
delete manualPanel._hass.states['climate.zone'].attributes.hvac_action;
assert.match(manualPanel.manualControlStatus('zone:pump').text,/Operating mode: Cooling/);
manualPanel.info.manual_controls.garage.session.ends=Date.now()/1000-1;
assert.doesNotMatch(manualPanel.manualChartName('Garage','garage',false,'#213547'),/manual-session/);
console.log('Timeline icons distinguish live demand, selected pump modes, manual ownership, door pauses and unavailable devices.');


const notifyPanel=new Component();
notifyPanel.settings={language:'fi',manual_notification_target:''};
notifyPanel.info={notification_targets:['notify.mobile_app_my_phone','notify.phone_entity']};
const notificationField=['manual_notification_target','Push notification device (optional)','notification'];
let notificationInput=notifyPanel.field(notificationField,notifyPanel.settings,'source');
assert.match(notificationInput,/value="notify.mobile_app_my_phone"/);
assert.match(notificationInput,/value="notify.phone_entity"/);
assert.doesNotMatch(notificationInput,/value="notify.mobile_app_my_phone" selected/);
notifyPanel.settings.manual_notification_target='notify.mobile_app_missing_phone';
notificationInput=notifyPanel.field(notificationField,notifyPanel.settings,'source');
assert.match(notificationInput,/value="notify.mobile_app_missing_phone" selected/);
assert.match(notificationInput,/missing phone/);
console.log('Companion recipient selector passed: explicit selection, legacy actions, notify entities and retained unavailable devices.');

{
 const outdoorPanel=new Component();outdoorPanel.settings={language:'fi',rooms:[],heating_zones:[]};
 const start=Date.now()-7200000,end=start+14400000,now=start+7200000;
 const row=(minutes,outdoor)=>({time:(start+minutes*60000)/1000,outdoor});
 const rows=[row(0,-5),row(15,0),row(15,0),row(75,3),row(90,null),row(135,9),row(-15,4),row(30,'bad')];
 const render=left=>outdoorPanel.outdoorHistoryTimeline({rows,start,end,left,width:600,now,detailAttributes:text=>`data-chart-detail="${text}"`});
 const outdoor=render(300);
 assert.match(outdoor.svg,/Ulkolämpötila/);assert.match(outdoor.svg,/−5 °C/);assert.match(outdoor.svg,/0 °C/);
 assert.equal((outdoor.svg.match(/data-outdoor-time=/g)||[]).length,3); // Duplicates, null, invalid, future and out-of-range data omitted.
 assert.doesNotMatch(outdoor.svg,/data-outdoor-line/);
 assert.match(outdoor.svg,/data-outdoor-value="-5"[^>]*x="300"/);
 assert.match(outdoor.svg,/data-outdoor-value="0"[^>]*x="337.5"/);
 assert.match(outdoor.svg,/data-outdoor-value="3"[^>]*x="487.5"/);
 assert.match(outdoor.svg,/data-outdoor-zero/);
 assert.equal(outdoor.height,156);assert.equal(render(88).height,178);
 for(const values of [[-30,-10],[5,20],[-5,10],[0,0]]){
  const plot=outdoorPanel.outdoorHistoryTimeline({rows:values.map((value,index)=>row(index*15,value)),start,end,left:300,width:600,now,detailAttributes:()=>''});
  assert.match(plot.svg,/>0 °C<\/text>/);assert.match(plot.svg,/data-outdoor-zero/);
 }
 for(const [value,color] of [[-30,'#315572'],[-20,'#527fa0'],[-10,'#8eb3ca'],[0,'#d7ead2'],[5,'#bddbb8'],[10,'#94be91'],[15,'#6d9f73'],[20,'#578a66'],[23,'#4c7e5e'],[24,'#a58e70'],[25,'#c69570'],[26.5,'#cf8c66'],[28,'#cc8568'],[30,'#c9796b'],[35,'#ac605c']]){
  assert.equal(vm.runInContext(`outdoorBarColor(${value})`,context),color);
 }
 assert.notEqual(vm.runInContext('outdoorBarColor(-.1)',context),vm.runInContext('outdoorBarColor(.1)',context));
 assert.equal(vm.runInContext('outdoorBarColor(24.5)',context),'#b69270');
 assert.notEqual(vm.runInContext('outdoorBarColor(25)',context),vm.runInContext('outdoorBarColor(26)',context));
 const empty=outdoorPanel.outdoorHistoryTimeline({rows:[row(0,null)],start,end,left:300,width:600,now,detailAttributes:()=>''});
 assert.equal(empty.height,0);assert.equal(empty.svg,'');
 const constant=outdoorPanel.outdoorHistoryTimeline({rows:[row(0,0),row(15,0)],start,end,left:300,width:600,now,detailAttributes:()=>''});
 assert.doesNotMatch(constant.svg,/NaN|Infinity/);
 outdoorPanel.info={data:{price_chart:[]}};outdoorPanel.history=[row(0,-5),row(15,0)];outdoorPanel.priceChartWidth=1100;
 assert.match(outdoorPanel.priceChart(true),/data-outdoor-history="true"/);
 assert.match(outdoorPanel.priceChart(true),/>0 c\/kWh<\/text>/);
 assert.doesNotMatch(outdoorPanel.priceChart(false),/data-outdoor-history/);
 outdoorPanel.history=[];assert.doesNotMatch(outdoorPanel.priceChart(true),/data-outdoor-history/);
 console.log('History outdoor temperature shares the price timeline, localizes readings, keeps zero/negative values, deduplicates and preserves gaps without future data.');
}

{
 const panel=new Component();panel.settings={language:'fi'};
 const now=Date.now(),start=now-3600000,end=now+6*3600000;
 const predicted=(minutes,temperature)=>({datetime:new Date(now+minutes*60000).toISOString(),temperature});
 const render=(forecast,rows=[])=>panel.outdoorHistoryTimeline({rows,forecast,start,end,left:300,width:700,now,detailAttributes:text=>`data-chart-detail="${text}"`});
 const forecast=[predicted(240,30),predicted(-30,2),predicted(30,4),predicted(60,5),predicted(60,5),predicted(90,null),predicted(600,99)];
 const result=render(forecast,[{time:(now-1800000)/1000,outdoor:-5}]);
 assert.match(result.svg,/data-outdoor-forecast/);assert.match(result.svg,/stroke="#88939b"[^>]*stroke-dasharray="5 4"/);
 assert.match(result.svg,/Sääennuste/);assert.match(result.svg,/31 °C/);assert.match(result.svg,/−6 °C/);assert.match(result.svg,/>0 °C<\/text>/);
 const future=Array.from(result.svg.matchAll(/data-outdoor-forecast-time="([^"]+)"/g),match=>Number(match[1]));
 assert.equal(future.length,4);assert.equal(future[0],now);assert.ok(future.every(time=>time>=now&&time<=end));
 assert.equal((result.svg.match(/data-outdoor-time=/g)||[]).length,1);
 const forecastPath=result.svg.match(/data-outdoor-forecast><path d="([^"]+)"/)[1];
 assert.equal((forecastPath.match(/M/g)||[]).length,2); // Missing hours are not bridged.
 assert.match(result.svg,/Ulkolämpötila: 3 °C/); // Forecast-only interpolation at Now.
 assert.doesNotMatch(render([predicted(-240,8)]).svg,/data-outdoor-history/);
 assert.match(render([predicted(30,4)]).svg,/data-outdoor-forecast/); // Forecast-only chart is useful before history exists.
 assert.doesNotMatch(render([],[{time:(now-1800000)/1000,outdoor:0}]).svg,/data-outdoor-forecast/);
 assert.doesNotMatch(render([predicted(-240,8),predicted(30,4)]).svg,new RegExp('data-outdoor-forecast-time="'+now+'"')); // No interpolation across stale forecast gaps.
 console.log('Outdoor forecasts stay separate from measured bars, share the scale, interpolate only near Now, localize details and preserve gaps.');
}

{
 const panel=new Component(),now=Date.now(),hour=3600000;
 panel.settings={language:'fi',rooms:[],heating_zones:[]};panel.priceChartWidth=1200;
 const savedTime=new Date(now-3*hour).toISOString();
 panel.info={data:{price_chart:[{start:new Date(now-6*hour).toISOString(),end:new Date(now+12*hour).toISOString(),price:10}],rooms:{},
  weather_forecast:[{datetime:savedTime,temperature:999,condition:'sunny'},{datetime:new Date(now+hour).toISOString(),temperature:4,condition:'rainy'}],
  weather_forecast_history:[{datetime:savedTime,temperature:-2,condition:'snowy',issued:(now-4*hour)/1000},{datetime:new Date(now+2*hour).toISOString(),temperature:99,condition:'sunny'}]}};
 panel.statusHistory=[];
 const html=panel.priceChart(false);
 assert.match(html,/data-saved-weather="true" opacity=".6"/);
 assert.match(html,/Tallennettu ennuste/);assert.match(html,/Lumisadetta|Lunta/);
 assert.doesNotMatch(html,/999 °C|99 °C/);
 assert.match(html,new RegExp('data-weather-hour="'+(now-3*hour)+'"'));
 assert.match(html,new RegExp('data-weather-hour="'+(now+hour)+'"'));
 panel.info.data.weather_forecast=[];
 assert.match(panel.priceChart(false),/data-saved-weather/); // Outage does not hide saved forecasts.
 panel.history=[];assert.doesNotMatch(panel.priceChart(true),/data-saved-weather/);
 console.log('Plan weather shows frozen past icons with faded styling and localized saved labels, keeps future forecasts separate and survives forecast outages.');
}

{
 const panel=new Component(),now=Date.now(),minute=60000;
 panel.settings={language:'en',rooms:[{id:'r',name:'Room'}],heating_zones:[]};panel.priceChartWidth=1200;
 const time=offset=>new Date(now+offset*minute).toISOString();
 const commands=[{time:time(-15),action:'raise'},{time:time(30),action:'restore'},{time:time(60),action:'raise'},{time:time(120),action:'restore'}];
 panel.info={data:{rooms:{r:{plan:{commands}}},price_chart:[{start:time(-120),end:time(240),price:10}]}};
 panel.statusHistory=[[-120,1],[-90,0],[-60,1],[-60,1],[-45,0],[-30,null],[-15,0]].map(([offset,activity])=>({room_id:'r',time:(now+offset*minute)/1000,activity,suggested_heat:true}));
 let html=panel.priceChart(false);
 assert.match(html,/Actual heating in displayed period: 45 min/);
 assert.match(html,/Upcoming plan in displayed period: 1 h 30 min/);
 assert.ok((html.match(/Actual heating in displayed period: 45 min/g)||[]).length>=2);
 assert.match(html,/gaps are not filled\.\n\nActual heating/);
 panel.settings.language='fi';assert.match(panel.priceChart(false),/Toteutunut lämmitys näytetyllä ajanjaksolla/);
 panel.settings.language='en';
 panel.settings.rooms[0]={id:'r',name:'Garage',is_garage:true,garage_strategy:'tariff'};
 panel.info.data.rooms.r.air_control=true;
 panel.statusHistory=[[-60,'heat'],[-55,null],[-45,'cool'],[-40,null]].map(([offset,pump_mode])=>({room_id:'r',time:(now+offset*minute)/1000,pump_mode,pump_basis:'activity'}));
 html=panel.priceChart(false);
 assert.match(html,/Actual heating in displayed period: 5 min/);
 assert.match(html,/Upcoming plan in displayed period: 1 h 30 min/);
 assert.doesNotMatch(html,/Actual heating in displayed period: 10 min/);
 panel.settings.heating_zones=[{id:'z',name:'Zone',source_type:'air_to_air',heating_strategy:'tariff'}];
 panel.info.data.zones={z:{plan:{commands,slots:[{end:time(240)}]}}};
 panel.statusHistory.push(...[[-60,'heat'],[-55,null],[-45,'cool'],[-40,null]].map(([offset,zone_mode])=>({zone_id:'z',time:(now+offset*minute)/1000,zone_mode,zone_basis:'activity'})));
 html=panel.priceChart(false);
 assert.ok((html.match(/Actual heating in displayed period: 5 min/g)||[]).length>=2);
 assert.ok((html.match(/Upcoming plan in displayed period: 1 h 30 min/g)||[]).length>=4);
 console.log('Heating tooltip totals count only displayed actual heat and future plans, deduplicate observations, preserve paragraph breaks, localize labels and exclude pump/zone cooling.');
}

{
 const noticePanel=new Component();noticePanel.settings={language:'en',rooms:[],heating_zones:[]};
 noticePanel.info={data:{rooms:{},warnings:[],price_chart:[]}};
 for(const reserve_hours of [6,12]){
  noticePanel.info.data.price_outlook={enabled:true,available:true,reserve_hours};
  assert.doesNotMatch(noticePanel.overview(),/Price forecast available|No extra heat storage|Extra heat storage considered/);
 }
 noticePanel.info.data.price_outlook={enabled:true,available:false,reason:'Forecast source unavailable'};
 assert.doesNotMatch(noticePanel.overview(),/Price forecast: Forecast source unavailable/);
 const activeNotices=vm.runInContext('activeNotifications',context);
 assert.equal(activeNotices(noticePanel.info.data)[0].level,'warning');
 assert.equal(activeNotices(noticePanel.info.data)[0].text,'Price forecast: Forecast source unavailable');
 noticePanel.info.data.price_outlook={enabled:true,available:false};
 assert.equal(activeNotices(noticePanel.info.data).length,0,'missing confirmed prices have their own notification');
 noticePanel.info.data.price_outlook={enabled:false,available:false,reason:'Forecast source unavailable'};
 assert.equal(activeNotices(noticePanel.info.data).length,0);
 console.log('Unavailable forecasts appear in the notification drawer rather than above the chart.');
}

{
 const storage=new Map();context.localStorage={getItem:key=>storage.get(key)||null,setItem:(key,value)=>storage.set(key,value)};
 const panel=new Component();panel._panel={config:{entry_id:'room-group-example'}};
 panel.settings={language:'fi',rooms:[{id:'one',name:'Room'}],heating_zones:[]};
 panel.info={data:{rooms:{one:{name:'Room',temperature:20,model:{}}},price_chart:[]}};panel.history=[];
 const group=html=>html.match(/<details class="observation-accordion" id="room-cards-accordion"[^>]*>/)[0];
 assert.doesNotMatch(group(panel.overview()),/\bopen\b/);
 assert.doesNotMatch(group(panel.historyView()),/\bopen\b/);
 assert.match(panel.overview(),/<summary><h2>Huoneet<\/h2><\/summary>/);
 const details={dataset:{},id:'room-cards-accordion',open:false,classList:{contains:()=>false},getRootNode:()=>panel.shadowRoot,addEventListener(type,fn){this.toggle=fn;}};
 panel.shadowRoot.querySelectorAll=()=>[details];panel.bindHistorySections();details.open=true;details.toggle();
 const reloaded=new Component();reloaded._panel=panel._panel;reloaded.settings=panel.settings;reloaded.info=panel.info;reloaded.history=[];
 assert.match(group(reloaded.overview()),/\bopen\b/);
 assert.doesNotMatch(group(reloaded.historyView()),/\bopen\b/);
 panel.tab='history';details.open=false;panel.bindHistorySections();details.open=true;details.toggle();
 const historyReload=new Component();historyReload._panel=panel._panel;historyReload.settings=panel.settings;historyReload.info=panel.info;historyReload.history=[];
 assert.match(group(historyReload.historyView()),/\bopen\b/);
 panel.tab='overview';panel.bindHistorySections();details.open=false;details.toggle();
 const again=new Component();again._panel=panel._panel;
 assert.equal(again.historySectionOpen('overview:room-cards-accordion',false),false);
 assert.equal(again.historySectionOpen('history:room-cards-accordion',false),true);
 delete context.localStorage;
 console.log('Room-card groups start closed, keep independent Plan/History choices across reloads and use the existing accordion persistence.');
}


{
 const panel=new Component();panel.settings={language:'en',rooms:[{id:'r',name:'Room'}],heating_zones:[]};
 const now=Date.now();panel.info={data:{rooms:{},price_chart:[{start:new Date(now-3600000).toISOString(),end:new Date(now+3600000).toISOString(),price:10}],weather_forecast:[{datetime:new Date(now+1800000).toISOString(),temperature:2,condition:'cloudy'}]}};
 panel.history=[{room_id:'r',time:(now-1800000)/1000,outdoor:1}];panel.statusHistory=panel.history;
 for(const width of [320,1200])for(const history of [true,false]){
  panel.priceChartWidth=width;const html=panel.priceChart(history);
  const legend=html.match(/<foreignObject data-timeline-legend[^]*?<\/foreignObject>/)[0];
  assert.match(legend,/data-heating-legend/);assert.match(legend,/data-suggested-heating-legend/);
  assert.doesNotMatch(legend,/c\/kWh|Outdoor temperature/);
  assert(html.indexOf('Electricity price:')<html.indexOf(legend));
  assert(html.indexOf(legend)<html.indexOf('class="chart-timeline-row"'));
  assert.doesNotMatch(html,/background:linear-gradient\(to right,#88ad91/);
 }
 console.log('Heating keys sit between price bars and timelines, with no combined price key or temperature legend.');
}

// Follow Home Assistant's effective mode even when it differs from the OS.
const themedPanel=new Component(),themeProperties=new Map();
themedPanel.style={setProperty:(name,value)=>themeProperties.set(name,value)};
themedPanel.hass={themes:{darkMode:true},states:{}};
assert.equal(themeProperties.get('color-scheme'),'dark');
themedPanel.hass={themes:{darkMode:false},states:{}};
assert.equal(themeProperties.get('color-scheme'),'light');
console.log('Theme mode follows Home Assistant and updates without reloading.');

// Empty-name headings are UI placeholders; typed names remain user content.
const localizedDraft=new Component();localizedDraft._hass={states:{}};
localizedDraft.settings={language:'fi',rooms:[{id:'room',name:''}],heating_zones:[{id:'zone',name:'',source_type:'fireplace'}]};
localizedDraft.info={source_fields:[],room_fields:[],zone_fields:[],settings:structuredClone(localizedDraft.settings)};
let draftHTML=localizedDraft.settingsView('rooms');
assert.match(draftHTML,/<span data-user-text>Uusi huone<\/span>/);
assert.match(draftHTML,/<span data-user-text>Uusi vyöhyke<\/span>/);
assert.equal(localizedDraft.settings.rooms[0].name,'');
assert.equal(localizedDraft.settings.heating_zones[0].name,'');
localizedDraft.settings.language='en';draftHTML=localizedDraft.settingsView('rooms');
assert.match(draftHTML,/<span data-user-text>New room<\/span>/);
assert.match(draftHTML,/<span data-user-text>New zone<\/span>/);
localizedDraft.settings.language='fi';
localizedDraft.settings.rooms[0].name='New room';localizedDraft.settings.heating_zones[0].name='New zone';
draftHTML=localizedDraft.settingsView('rooms');
assert.match(draftHTML,/<span data-user-text>New room<\/span>/);
assert.match(draftHTML,/<span data-user-text>New zone<\/span>/);
console.log('New room and zone headings follow the selected language without translating user-entered names.');

{
 const panel=new Component();
 panel.tab='history';
 panel.history=[
  {room_id:'shared',time:10},
  {room_id:'shared',zone_id:'shared',time:20},
  {room_id:'shared',time:5},
  {room_id:'other',time:25},
 ];
 const grouped=panel.groupedHistory();
 assert.deepEqual(Array.from(grouped.rooms.get('shared'),row=>row.time),[5,10]);
 assert.deepEqual(Array.from(grouped.zones.get('shared'),row=>row.time),[20]);
 assert.equal(panel.groupedHistory(),grouped);
 const drawn=[];
 panel.forecastHistoryView=(rows,id)=>{drawn.push([id,Array.from(rows,row=>row.time)]);return '<svg/>';};
 panel.bindResponsiveTemperatureCharts=()=>{};
 panel.bindSettingTooltips=()=>{};
 const details=(open,id)=>({
  open,dataset:{roomAccordion:id},getRootNode:()=>panel.shadowRoot,
  addEventListener(type,callback){this.toggle=callback;},
 });
 const makeRoom=(open,id)=>{
  const content={set innerHTML(value){this.firstElementChild=value;}};
  const room=details(open,id);
  room.querySelector=()=>content;
  return room;
 };
 const room=makeRoom(true,'shared'),other=makeRoom(false,'other'),group=details(false);
 group.querySelectorAll=()=>[room,other];
 panel.shadowRoot.querySelector=()=>group;
 panel.bindHistoryRoomCharts();
 assert.deepEqual(drawn,[]);
 group.open=true;group.toggle();
 assert.deepEqual(drawn,[['shared',[5,10]]]);
 other.open=true;other.toggle();other.toggle();group.toggle();
 assert.deepEqual(drawn,[['shared',[5,10]],['other',[25]]]);
 panel.history=[{room_id:'shared',time:50}];
 assert.notEqual(panel.groupedHistory(),grouped);
 assert.deepEqual(Array.from(panel.groupedHistory().rooms.get('shared'),row=>row.time),[50]);
}

(async ()=>{
 const panel=new Component(),requests=[];
 panel._panel={config:{entry_id:'test'}};
 panel.tab='history';
 panel.call=(type,args)=>new Promise((resolve,reject)=>requests.push({type,args,resolve,reject}));
 let html='';
 panel.render=()=>{html=panel.info?panel.historyView():'';};
 const settings={language:'en',rooms:[],house_heat_source:'air_to_water'};
 const status=panel.load();
 requests[0].resolve({settings,data:{}});
 await status;
 assert.equal(requests[1].args.hours,48);
 assert.match(html,/Loading history…/);
 assert.doesNotMatch(html,/id="price-accordion"/);
 const newer=panel.setHistoryPeriod(96);
 assert.equal(requests[2].args.hours,96);
 assert.match(html,/value="96" selected/);
 requests[2].resolve([{room_id:'newer',time:10}]);
 await newer;
 requests[1].resolve([{room_id:'older',time:10}]);
 await Promise.resolve();
 assert.equal(panel.history[0].room_id,'newer');
 assert.match(html,/id="price-accordion"/);

 const failed=panel.setHistoryPeriod(144);
 requests[3].reject(Error('Connection closed'));
 await failed;
 assert.match(html,/Unable to load history\./);
 assert.doesNotMatch(html,/id="price-accordion"/);
 const later=panel.loadHistory();
 const leave=panel.switchTab('settings');
 requests[5].resolve({settings,data:{}});
 await leave;
 requests[4].resolve([]);
 await later;
 assert.equal(panel.tab,'settings');
 assert.equal(panel.historyLoadedHours,96);

 panel.tab='history';
 panel.historyHours=96;
 const stale=panel.loadHistory();
 requests[6].reject(Error('Connection closed'));
 await stale;
 assert.match(html,/Showing previously loaded data/);
 assert.match(html,/id="price-accordion"/);
 const firstEntry=panel.loadHistory();
 panel.panel={config:{entry_id:'new-entry'}};
 requests[7].resolve([{room_id:'old-entry',time:99}]);
 await firstEntry;
 assert.equal(panel.history,null);
 console.log('History paints before chart data, ignores stale responses, and distinguishes load errors from empty history.');
})().catch(error=>{console.error(error);process.exitCode=1;});

(async ()=>{
 const history=new Component(),calls=[];
 history.tab='history';
 history._panel={config:{entry_id:'hourly'}};
 history.settings={language:'fi',house_heat_source:'electric_resistance',rooms:[{id:'r',name:'Study'}]};
 const hour=Math.floor(Date.now()/3600000)*3600-7200;
 history.info={data:{price_chart:[10,20,30,40].map((price,index)=>({
  start:new Date((hour+3600+index*900)*1000).toISOString(),
  end:new Date((hour+4500+index*900)*1000).toISOString(),price,
 }))}};
 const summary={
  rows:[{room_id:'r',time:hour,temperature:20,temperature_min:19,temperature_max:21,
         heat_seconds:1200,cool_seconds:600,suggested_seconds:1800}],
  prices:[{time:hour,price:30,price_min:10,price_max:50}],
  outdoor:[{time:hour,outdoor:-5,outdoor_min:-7,outdoor_max:-3}],
 };
 history.render=()=>{};
 history.call=async(type,args)=>{calls.push([type,args]);return args.resolution?summary:[];};
 for(const hours of [336,720]){
  await history.setHistoryPeriod(hours);
  assert.equal(calls.at(-1)[1].resolution,'hourly');
  assert.equal(calls.at(-1)[1].hours,hours);
  assert.match(history.historyPeriodSelector(),new RegExp(`value="${hours}" selected`));
  const chart=history.priceChart(true);
  assert.equal((chart.match(/data-hourly-price=/g)||[]).length,2);
  assert.doesNotMatch(chart,/Tunneittain/);
  assert.match(chart,/25\.00 c\/kWh \(10\.00–40\.00 c\/kWh\)/);
  assert.match(chart,/30\.00 c\/kWh \(10\.00–50\.00 c\/kWh\)/);
  assert.match(chart,/data-hourly-activity=/);
  assert.match(chart,/20 min/);
  assert.match(chart,/10 min/);
  const roomChart=history.historyRoomChart('r');
  assert.match(roomChart,/min–max/);
  assert.doesNotMatch(roomChart,/Tunneittain/);
  assert.equal((roomChart.match(/<polyline /g)||[]).length,3);
 }
 await history.setHistoryPeriod(144);
 assert.equal(calls.at(-1)[1].resolution,undefined);
 assert.equal(history.hourlyHistory,null);
 assert.doesNotMatch(history.priceChart(true),/data-hourly-price=/);
 console.log('Long History uses hourly price, temperature and activity summaries.');
})().catch(error=>{console.error(error);process.exitCode=1;});
