/* Exercise the production catalog loader with mocked HTTP, without inline fixture catalogs. */
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.join(__dirname,'../custom_components/thermal_pilot/frontend');
const catalogs=Object.fromEntries(fs.readdirSync(path.join(root,'languages')).filter(name=>name.endsWith('.json')).map(name=>[name.slice(0,-5),JSON.parse(fs.readFileSync(path.join(root,'languages',name),'utf8'))]));
function runtime(fetch){
 const context={URL,fetch,console:{warn:()=>{}}};vm.createContext(context);
 const source=fs.readFileSync(path.join(root,'localization.js'),'utf8').replace(/^const catalogBaseURL=.*$/m,"const catalogBaseURL=new URL('https://ha.example/thermal_pilot/languages/?v=test-version');").replace(/^export .*$/m,'');
 vm.runInContext(source,context);return context.__thermalPilotLocalization;
}
(async()=>{
 const requests=[];
 const i18n=runtime(async (url,options)=>{assert.equal(options.cache,'no-cache');requests.push(String(url));const code=new URL(url).pathname.split('/').at(-1).replace('.json','');return {ok:true,json:async()=>catalogs[code]};});
 assert.equal(Object.keys(i18n.languageNames).length,25);
 assert.equal(i18n.translateText('History','fi'),'History','Unloaded languages use intact English fallback');
 await Promise.all([i18n.load('fi'),i18n.load('fi')]);
 assert.deepEqual(requests,['https://ha.example/thermal_pilot/languages/fi.json?v=test-version']);
 assert.equal(i18n.translateText('History','fi'),'Historia');
 assert.equal(i18n.translateText('Climate setup', 'fi'), 'Lämmitys ja jäähdytys');
 assert.equal(i18n.translateText('Fireplaces', 'fi'), 'Tulisijat');
 assert.equal(i18n.cardText('Room','fi'),'Huone');
 assert.equal(i18n.cardText('Close to reference','fi'),'Lähellä vertailuarvoa');
 assert.equal(i18n.cardText('Use integration language','fi'),'Käytä integraation kieltä');
 assert.equal(i18n.message('Forecast: {assessment} · {error}',{assessment:'Hyvä',error:'0,21 °C'},'fi'),'Ennuste: Hyvä · 0,21 °C');
 assert.equal(i18n.message('About {setting}',{setting:'My room: History'},'fi'),'Tietoa asetuksesta: My room: History','Inserted user text is preserved');
 assert.equal(i18n.translateText('Unlisted complete sentence.','fi'),'Unlisted complete sentence.');
 for(const error of ['Add the rooms using this heat pump to the zone’s Rooms list, then save settings again.','A heat pump can have only one controller or zone.','Each zone needs a unique identifier, name and selected heat source.','Room identifier or thermostat is already in use.']){
  assert.equal(i18n.translateText('Settings were not saved: '+error,'fi'),'Asetuksia ei tallennettu: '+catalogs.fi.messages[error],'Translate the complete server error after its save prefix');
  assert.equal(i18n.translateText('Settings were not saved: '+error,'en'),'Settings were not saved: '+error);
 }
 assert.equal(i18n.translateText('Settings were not saved: Unlisted complete sentence.','fi'),'Asetuksia ei tallennettu: Unlisted complete sentence.','Unknown errors remain readable');

 await i18n.load('fi');assert.equal(requests.length,1,'Loaded JSON is cached across the panel and cards');
 await i18n.load('de');assert.equal(i18n.translateText('Settings','de'),'Einstellungen');
 assert.equal(requests.length,2,'Only requested languages are fetched');
 for(const [code,catalog] of Object.entries(catalogs)){
  assert.equal(catalog.language,code);assert.ok(i18n.languageNames[code]);
  for(const section of ['messages','legacy','cardMessages']){
   assert.ok(catalog[section]);assert.ok(Object.values(catalog[section]).every(value=>typeof value==='string'));
  }
 }
 for(const code of Object.keys(catalogs)){
  await i18n.load(code);
  const climateSetupLabel = catalogs[code].messages['Climate setup'];
  assert.ok(climateSetupLabel, `${code} has a Climate setup tab label`);
  assert.equal(i18n.translateText('Climate setup', code), climateSetupLabel);
  if (code !== 'en') assert.notEqual(climateSetupLabel, 'Climate setup');
  const coverageStrings = [
   'Data coverage', 'High coverage', 'Next level: {level}. Still needed: {requirements}.',
   'High coverage thresholds reached.', 'Next level: {level}.', '{target} per room.',
   'Lowest: {room} ({current} h).', '{amount} h of heating observations',
   '{amount} h of idle observations', '{amount} days of data collection', 'Waiting for observations.',
  ];
  for (const key of coverageStrings) {
   const translated = catalogs[code].messages[key];
   assert.ok(translated, code + ': ' + key);
   if (code !== 'en') assert.notEqual(translated, key, code + ': ' + key);
   assert.deepEqual(translated.match(/\{\w+\}/g), key.match(/\{\w+\}/g), code + ': ' + key);
  }
  const remaining = i18n.message('{amount} h of heating observations', {amount:'35,5'}, code);
  const nextLevel = i18n.message('Next level: {level}. Still needed: {requirements}.', {
   level: i18n.translateText('Good', code), requirements: remaining,
  }, code);
  assert.ok(nextLevel.includes(remaining));
  assert.doesNotMatch(nextLevel, /\{\w+\}/);

  for(const key of ['Saved forecast','Close to reference','Assuming no temperature change performed equally well or better, so the rating is not green.','The benchmark is unavailable, so the rating is not green.']){
   assert.equal(i18n.translateText(key,code),catalogs[code].messages[key],code+' forecast rating explanation');
   if(code!=='en')assert.notEqual(i18n.translateText(key,code),key);
  }
 }
 const zoneWords={en:'Zones',fi:'Vyöhykkeet',sv:'Zoner',nb:'Soner',da:'Zoner',de:'Zonen',pt:'Zonas',es:'Zonas',fr:'Zones',et:'Tsoonid',lv:'Zonas',lt:'Zonos',pl:'Strefy',it:'Zone',nl:'Zones',is:'Svæði',ro:'Zone',cs:'Zóny',sk:'Zóny',bg:'Зони',sr:'Зоне',hr:'Zone',el:'Ζώνες',sq:'Zonat',hu:'Zónák'};
 const device='History: Garage';
 const zoneWarning=`Thermostat control: ${device}: zone temperature unavailable; using fan-only standby.`;
 const fallbackWarning=`Thermostat control: Winter fallback targets are being used because required data or a current heating plan is unavailable: ${device}, Kitchen.`;
 const opaqueProviderError='RuntimeError: No weather forecast: Café & Heating.';
 const weatherWarning='No weather forecast: current outdoor temperature is held constant.';
 assert.equal(i18n.translateNotification(zoneWarning,'en'),zoneWarning);
 assert.equal(i18n.translateNotification(zoneWarning,'fi'),
  'Termostaatin ohjaus: History: Garage: Vyöhykkeen lämpötila ei ole saatavilla. Valmiustila: Vain puhallus.');
 assert.equal(i18n.translateNotification(
  'Thermostat control: Could not save the end of a manual session; will retry.','fi'),
  'Termostaatin ohjaus: Käsiohjauksen päättymistä ei voitu tallentaa. Tallennusta yritetään uudelleen.');
 for(const code of Object.keys(catalogs).filter(code=>code!=='en')){
  const zoneNotice=i18n.translateNotification(zoneWarning,code);
  assert.ok(zoneNotice.includes(device),code+' preserves the device name');
  assert.doesNotMatch(zoneNotice,/Thermostat control|zone temperature unavailable|fan-only standby/);
  const fallbackNotice=i18n.translateNotification(fallbackWarning,code);
  assert.ok(fallbackNotice.includes(device+', Kitchen'),code+' preserves the room list');
  assert.doesNotMatch(fallbackNotice,/Winter fallback|targets are being used/);
  const weather=i18n.translateNotification(
   `${weatherWarning} weather.home: hourly: ${opaqueProviderError}; daily: no usable timestamped temperature rows returned; Forecast request timed out.`,code);
  assert.ok(weather.includes('weather.home: hourly: '+opaqueProviderError),code+' keeps the provider detail intact');
  assert.doesNotMatch(weather,/no usable timestamped temperature rows returned|Forecast request timed out\./);
  assert.equal(i18n.translateNotification('Price forecast: '+opaqueProviderError,code).split(': ').slice(1).join(': '),opaqueProviderError);
  assert.equal(i18n.translateNotification(`Thermostat control: ${device}: ${opaqueProviderError}`,code).split(': ').slice(1).join(': '),device+': '+opaqueProviderError);
  const bounds=i18n.translateNotification(`Thermostat control: ${device}: temperature setpoint outside device limits (5–32 °C); using off standby.`,code);
  assert.ok(bounds.includes('5–32 °C'));
  assert.doesNotMatch(bounds,/outside device limits|using off standby/);
 }
 const zoneRuntime=runtime(async url=>{const code=new URL(url).pathname.split('/').at(-1).replace('.json','');return {ok:true,json:async()=>catalogs[code]};});
 for(const [code,word] of Object.entries(zoneWords)){
  await zoneRuntime.load(code);assert.equal(zoneRuntime.translateText('Zones',code),word);assert.equal(zoneRuntime.cardText('Zones',code),word);
  assert.equal(catalogs[code].messages['Heating zones'],word);
  for(const key of ['Zone (optional)','Zone temperature','New zone','Add zone','Remove zone','Shared zone','Zone source','Zone name','Zone heat pump','No rooms linked. Zone control is inactive.'])assert.ok(catalogs[code].messages[key],code+': '+key);
 }
 const broken=runtime(async()=>({ok:false,status:404}));
 await broken.load('fi');assert.equal(broken.ready('fi'),true);assert.equal(broken.translateText('History','fi'),'History');
 assert.equal(broken.cardText('Room','fi'),'Room','Missing catalog falls back without blocking the card');
 await broken.load('de');assert.equal(broken.translateText('About a setting','de'),'About a setting');
 const invalid=runtime(async()=>({ok:true,json:async()=>({...catalogs.fi,language:'de'})}));
 await invalid.load('fi');assert.equal(invalid.translateText('History','fi'),'History','Mismatched catalog cannot replace another language');
 let rerenders=0;const delayed=runtime(async()=>({ok:true,json:async()=>catalogs.fi})),owner={render(){rerenders++;}};
 delayed.watch(owner,'fi');delayed.watch(owner,'fi');await delayed.load('fi');await Promise.resolve();
 assert.equal(rerenders,1,'Catalog completion rerenders a waiting view once');
 for(const name of ['panel.js','heat-retention-card.js']){
  const source=fs.readFileSync(path.join(root,name),'utf8');
  assert.match(source,/await import\(new URL\(`\.\/localization\.js\$\{new URL\(import\.meta\.url\)\.search\}`/);
  assert.doesNotMatch(source,/const (?:finnishText|heatingFinnishText|translations)=\{/,'Translations belong in JSON catalogs');
 }
 console.log('Localization passed: 25 JSON catalogs, lazy versioned requests, shared cache, placeholders, language switching and English fallback.');
})().catch(error=>{console.error(error);process.exitCode=1;});
