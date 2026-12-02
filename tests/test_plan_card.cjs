const {readFrontendSource}=require('./frontend_source.cjs');
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict'),path=require('path');
const definitions=new Map(),timers=new Set();let timer=0;
class Element{attachShadow(){this.form={addEventListener(type,handler){this[type]=handler;}};this.shadowRoot={innerHTML:'',querySelector:selector=>selector==='ha-form'&&this.shadowRoot.innerHTML.includes('<ha-form>')?this.form:null,querySelectorAll:()=>[]};}dispatchEvent(event){this.event=event;}}
const context={HTMLElement:Element,customElements:{get:name=>definitions.get(name),define:(name,value)=>definitions.set(name,value)},setInterval:()=>{timers.add(++timer);return timer;},clearInterval:id=>timers.delete(id),console,CustomEvent:class{constructor(type,options){this.type=type;Object.assign(this,options);}},Date,structuredClone};vm.createContext(context);
const base=path.join(__dirname,'../custom_components/thermal_pilot/frontend/');vm.runInContext(readFrontendSource(base+'panel.js'),context);vm.runInContext(readFrontendSource(base+'plan-chart-card.js').replace(/^await import\(.*$/m,''),context);
const Card=definitions.get('thermal-pilot-plan-chart-card'),Editor=definitions.get('thermal-pilot-plan-chart-card-editor'),now=Date.now();
const response={entries:[{entry_id:'home',title:'Home'}],settings:{language:'en',rooms:[{id:'room',name:'Kitchen'},{id:'garage',name:'Garage',is_garage:true,garage_strategy:'temperature'}],heating_zones:[{id:'zone',name:'Zone',heating_strategy:'tariff',main_room_id:'room'}]},data:{price_chart:[{start:new Date(now-3600000).toISOString(),end:new Date(now+86400000).toISOString(),price:10}],rooms:{room:{plan:{commands:[{action:'raise',time:new Date(now+3600000).toISOString()},{action:'restore',time:new Date(now+7200000).toISOString()}]}}}},history:[{room_id:'garage',time:now/1000-600,pump_mode:'heat'},{room_id:'zone:zone',zone_id:'zone',time:now/1000-600,zone_mode:'cool',zone_basis:'activity'}]};
response.data.zones={zone:{plan:structuredClone(response.data.rooms.room.plan)}};
(async()=>{
 const card=new Card(),calls=[];card.setConfig({});card.hass={language:'fi',connection:{},callWS:async request=>{calls.push(request);return structuredClone(response);}};
 card.connectedCallback();await new Promise(setImmediate);
 assert.equal(calls[0].type,'thermal_pilot/plan_chart');assert.equal(calls.length,1);
 let html=card.shadowRoot.innerHTML;
 assert.match(html,/\.price-card\{--tp-chart-card:transparent;--tp-chart-surface:transparent;/);
 assert.match(html,/class="price-chart-viewport" style="[^"]*padding:12px 0px"/);
 assert.match(html,/Total price now/);assert.match(html,/data-pump-timeline="garage"/);assert.match(html,/data-zone-period="cool"/);assert.match(html,/data-zone-period="plan"/);
 assert.doesNotMatch(html,/<summary|<details|data-chart-notes|Today and tomorrow|All room timelines|<h2/);
 card.setConfig({title:'My <heating> & cooling',entry_id:'home'});await new Promise(setImmediate);html=card.shadowRoot.innerHTML;assert.match(html,/<h1 class="card-header" data-user-text>My &lt;heating&gt; &amp; cooling<\/h1>/);assert.equal(calls.at(-1).entry_id,'home');
 assert.match(card.priceChart(),/data-zone-period="plan"/); // Resize renderer keeps the dashboard variant.
 assert.doesNotMatch(card.priceChart(),/data-chart-notes|<summary/);
 card.priceChartWidth=400;assert.match(card.priceChart(),/viewBox="0 0 400 /);
 card.priceChartWidth=1200;assert.match(card.priceChart(),/viewBox="0 0 1200 /);
 assert.throws(()=>card.setConfig({title:123}),/title must be text/);
 card._hass.callWS=async()=>{throw Error('secret');};await card.refresh();assert.match(card.shadowRoot.innerHTML,/Unable to load/);assert.doesNotMatch(card.shadowRoot.innerHTML,/secret/);
 let disconnected=false;const cardTimer=card._timer;card.priceResizeObserver={disconnect(){disconnected=true;}};card.disconnectedCallback();assert.equal(disconnected,true);assert.ok(!timers.has(cardTimer));
 const editor=new Editor();let renders=0;const render=editor.render.bind(editor);editor.render=()=>{renders++;render();};editor.setConfig({});editor.dispatchEvent=event=>editor.setConfig(event.detail.config);for(const title of ['H','He','Heat'])editor.update({title});assert.equal(renders,1);
 // Use the exact same integration language renderer, never the viewer's HA language.
 assert.equal(card.t('Rooms'),'Rooms');card.settings.language='fi';assert.equal(card.t('Rooms'),'Huoneet');
 const languageCard=new Card();languageCard._integrationLanguage='fi';languageCard.info=structuredClone(response);languageCard.settings=structuredClone(response.settings);languageCard._config={language:'en'};languageCard.render();assert.equal(languageCard.t('Rooms'),'Rooms');
 languageCard._config.language='auto';languageCard.render();assert.equal(languageCard.t('Rooms'),'Huoneet');
 languageCard._config.language='de';languageCard.render();assert.notEqual(languageCard.t('Rooms'),'Rooms');
 assert.equal(response.settings.language,'en');assert.throws(()=>languageCard.setConfig({language:'invalid'}),/Invalid card language/);
 // Hide the integration choice until there is a real choice; retain saved selection.
 const integrationEditor=new Editor();integrationEditor.setConfig({entry_id:'home'});
 for(const entries of [[],[{entry_id:'home',title:'Home'}]]){
  integrationEditor._entries=entries;integrationEditor.render();
  assert.ok(!integrationEditor.form.schema.some(field=>field.name==='entry_id'));
  assert.equal(integrationEditor.form.data.entry_id,'home');
 }
 integrationEditor._entries=[{entry_id:'home',title:'Home'},{entry_id:'second',title:'Second'}];integrationEditor.render();
 assert.ok(integrationEditor.form.schema.some(field=>field.name==='entry_id'));
 const languageEditor=new Editor();languageEditor.setConfig({language:'fi'});
 assert.equal(languageEditor.form.data.language,'fi');assert.equal(languageEditor.form.computeLabel({name:'language'}),'Kieli');
 const options=languageEditor.form.schema.find(field=>field.name==='language').selector.select.options;
 assert.ok(options.some(option=>option.value==='auto'));assert.ok(options.some(option=>option.value==='hu'));
 assert.ok(languageEditor.form.schema.find(field=>field.name==='show_prices').selector.boolean);
 languageEditor.form['value-changed']({stopPropagation(){},detail:{value:{title:'Plan',show_weather:false,show_prices:true,language:'fi',entry_id:'home'}}});
 assert.equal(languageEditor.event.detail.config.show_weather,false);assert.equal(languageEditor.event.detail.config.entry_id,'home');

 console.log('Plan dashboard card passed: shared renderer, compact content, title, timelines and plans, resizing, language, read-only refresh, cleanup and stable editor.');
})().catch(error=>{console.error(error);process.exitCode=1;});

// A cached unversioned panel must not register before the sidebar's current module.
const moduleSource=fs.readFileSync(base+'plan-chart-card.js','utf8');
const dependency=moduleSource.split('\n').find(line=>line.startsWith('await import('));
assert.ok(dependency,'Plan card must await its panel dependency before registering');
for(const [cardUrl,panelUrl] of [
 ['https://ha.example/thermal_pilot/plan-chart-card.js?v=0.9.24','https://ha.example/thermal_pilot/panel.js?v=0.9.24'],
 ['https://ha.example/thermal_pilot/plan-chart-card.js','https://ha.example/thermal_pilot/panel.js']
]){
 const expression=dependency.slice('await import('.length,-2).replaceAll('import.meta.url',JSON.stringify(cardUrl));
 assert.equal(vm.runInNewContext(expression,{URL}).href,panelUrl);
}
assert.doesNotMatch(moduleSource,/import '\.\/panel\.js';/);
console.log('Dashboard and sidebar share the same versioned panel dependency, preventing cached first-registration conflicts.');

const weatherCard=new Card();weatherCard.info=structuredClone(response);weatherCard.settings=structuredClone(response.settings);
weatherCard.info.data.weather_forecast=Array.from({length:12},(_,hour)=>({datetime:new Date(now+hour*3600000).toISOString(),temperature:12.1,condition:'cloudy'}));
for(const weather of [false,true])for(const prices of [false,true]){
 weatherCard._config={show_weather:weather,show_prices:prices};
 const html=weatherCard.priceChart();
 assert.equal(html.includes('data-weather-timeline='),weather);
 assert.equal(html.includes('data-chart-detail="Electricity price:'),prices);
 assert.ok(html.includes('Kitchen'),'Heating timeline remains visible in every combination');
}
for(const key of ['show_weather','show_prices','show_manual_controls','show_cop'])assert.throws(()=>weatherCard.setConfig({[key]:'false'}),/must be a boolean/);
const weatherEditor=new Editor();weatherEditor.setConfig({show_weather:false,show_prices:true});
assert.equal(weatherEditor.form.data.show_weather,false);assert.equal(weatherEditor.form.data.show_prices,true);
weatherEditor.setConfig({show_weather:true,show_prices:false});assert.equal(weatherEditor.form.data.show_weather,true);
assert.equal(weatherEditor.form.data.show_prices,false);
console.log('Plan card independently configures weather and electricity prices; all four combinations preserve heating timelines and editor state.');

(async()=>{
 const controls={room:{name:'Kitchen',entity:'climate.kitchen',modes:['heat'],enabled:true},
  garage:{name:'Garage',modes:['heat','cool'],enabled:true}};
 const snapshot=structuredClone(response);
 snapshot.entry_id='home';
 snapshot.cop_available=true;
 snapshot.manual_controls=controls;
 snapshot.settings.rooms[0].baseline=20;
 Object.assign(snapshot.data.rooms.room.plan,{mode:'boost',heat:true,setpoint:21.5});
 snapshot.data.chart_temperatures={rooms:{room:20.1}};
 snapshot.data.heat_pump_cop={
  observed:[{time:now/1000-1500,cop:2.8,outdoor:0}],
  forecast:[{time:now/1000+3600,cop:3.4,outdoor:3}]
 };
 const card=new Card(),requests=[];
 const hass={connection:{},user:{is_admin:true},callWS:async request=>{
  requests.push(request);
  return structuredClone(snapshot);
 }};
 card.setConfig({});
 card.hass=hass;
 card.connectedCallback();
 await new Promise(setImmediate);
 assert.match(card.priceChart(),/data-cop-timeline/);
 assert.match(card.priceChart(),/data-target-adjustment="boost"[^>]+\+1\.5 °C/);
 assert.doesNotMatch(card.priceChart(),/data-manual-id=/);
 card.setConfig({show_manual_controls:true,show_cop:false});
 await new Promise(setImmediate);
 assert.equal(requests.at(-1).include_manual_controls,true);
 for(const width of [400,1200]){
  card.priceChartWidth=width;
  assert.match(card.priceChart(),/data-manual-id="room" data-manual-mode="heat"/);
  assert.match(card.priceChart(),/data-manual-id="garage" data-manual-mode="cool"/);
  assert.doesNotMatch(card.priceChart(),/data-cop-timeline/);
  assert.match(card.priceChart(),/data-target-adjustment="boost"/);
 }
 await card.call('manual',{room_id:'garage',mode:'cool',minutes:60,target:22});
 assert.equal(requests.at(-1).entry_id,'home');
 assert.equal(requests.at(-1).type,'thermal_pilot/manual');
 const reduction={mode:'reduced',heat:false,setpoint:19};
 Object.assign(card.info.data.rooms.room.plan,reduction);
 Object.assign(snapshot.data.rooms.room.plan,reduction);
 assert.match(card.priceChart(),/data-target-adjustment="reduced"[^>]+−1 °C/);
 card.hass={...hass,user:{is_admin:false}};
 await new Promise(setImmediate);
 assert.equal(requests.at(-1).include_manual_controls,undefined);
 assert.doesNotMatch(card.priceChart(),/data-manual-id=/);
 assert.match(card.priceChart(),/data-target-adjustment="reduced"/);
 card.setConfig({show_cop:true});
 card.info.cop_available=false;
 assert.doesNotMatch(card.priceChart(),/data-cop-timeline/);
 card.disconnectedCallback();

 const editor=new Editor();
 const editorEntries=[
  {entry_id:'home',title:'Home',language:'fi',cop_available:true},
  {entry_id:'other',title:'Other',language:'en',cop_available:false}
 ];
 editor.setConfig({entry_id:'home'});
 editor.hass={...hass,callWS:async request=>{
  assert.equal(request.metadata_only,true);
  return {entries:editorEntries};
 }};
 await new Promise(setImmediate);
 assert.ok(editor.form.schema.some(field=>field.name==='show_cop'));
 assert.ok(editor.form.schema.some(field=>field.name==='show_manual_controls'));
 assert.equal(editor.form.data.show_cop,true);
 assert.equal(editor.form.data.show_manual_controls,false);
 assert.equal(editor.form.computeLabel({name:'show_cop'}),'Näytä lämpöpumpun COP-kaavio');
 editor.form['value-changed']({stopPropagation(){},detail:{value:{...editor.form.data,entry_id:'other',show_cop:false}}});
 assert.ok(!editor.form.schema.some(field=>field.name==='show_cop'));
 assert.equal(editor.event.detail.config.show_cop,false);
 editor.setConfig({entry_id:'home',show_cop:false});
 assert.ok(editor.form.schema.some(field=>field.name==='show_cop'));
 assert.equal(editor.form.data.show_cop,false);
 editor.hass={...editor._hass,user:{is_admin:false}};
 assert.ok(!editor.form.schema.some(field=>field.name==='show_manual_controls'));
 console.log('Plan dashboard card COP, manual controls and thermostat adjustment indicators passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
