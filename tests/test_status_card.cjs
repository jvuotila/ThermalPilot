const assert = require('node:assert/strict');
const path = require('node:path');
const vm = require('node:vm');
const {readFrontendSource} = require('./frontend_source.cjs');

const elements = new Map();
class Element {
  style = {setProperty() {}};
  attachShadow() {
    const form = {addEventListener(type, handler) { this[type] = handler; }};
    this.shadowRoot = {
      querySelector: selector => selector === 'ha-form' ? form : null,
      querySelectorAll: () => [],
    };
  }
  dispatchEvent(event) { this.onConfig?.(event.detail.config); }
}
const context = vm.createContext({
  HTMLElement: Element, console,
  CustomEvent: class { constructor(type, options) { Object.assign(this, options); }},
  customElements: {get: tag => elements.get(tag), define: (tag, ctor) => elements.set(tag, ctor)},
  setInterval: () => 42, clearInterval() {},
});
const frontend = path.join(__dirname, '../custom_components/thermal_pilot/frontend');
for (const file of ['panel.js', 'status-card.js']) {
  vm.runInContext(readFrontendSource(path.join(frontend, file)), context);
}
const Card = elements.get('thermal-pilot-status-card');
const Editor = elements.get('thermal-pilot-status-card-editor');
const normal = {
  mode: 'Live control', active: true, language: 'fi', time_zone: 'Europe/Helsinki',
  away: null, fallback: null, missing: [], errors: {thermostat: [], pump: []},
  manual: [], solar: [], garage_open: [], garage_paused: [],
};
const ends = Date.now() / 1000 + 3600;
const incidents = {
  ...normal,
  away: {source: 'calendar', ends},
  fallback: {season: 'winter', rooms: ['Pukuhuone']},
  missing: ['Outdoor temperature', 'Electricity prices from now'],
  errors: {thermostat: ['Thermostat control: Pesuhuone: thermostat unavailable; target will be retried.'],
           pump: ['Thermostat control: Pumppu: heat pump unavailable.']},
  manual: [
    {name: 'Keittiö', target: 21.5, mode: 'heat', ends},
    {name: 'Eteinen', target: 22, mode: 'cool', ends},
    {name: 'Pukuhuone', target: 23, mode: 'heat', ends, scheduled: true},
  ],
  solar: ['Keittiö'],
  garage_open: [{name: 'Autotalli', doors: ['<Nosto-ovi>']}],
  garage_paused: [{name: 'Pihatalli', doors: ['Ovi']}],
};
const turn = () => new Promise(setImmediate);
(async () => {
  let status = incidents;
  const card = new Card();
  let requests = 0;
  card.setConfig({title: 'ThermalPilot <tila>'});
  card.hass = {connection: {}, user: {is_admin: true}, callWS: async request => {
    assert.equal(request.type, 'thermal_pilot/status_card');
    requests++;
    return {status};
  }};
  card.connectedCallback();
  await turn();
  const html = () => card.shadowRoot.innerHTML;
  assert.equal(requests, 1);
  assert.match(html(), /<h1 class="card-header">ThermalPilot &lt;tila&gt;<\/h1>/);
  assert.match(html(), /Aktiivinen: Poissaolo/);
  card.setConfig({title: 'ThermalPilot <tila>', language: 'en'});
  assert.match(html(), /Active: Away/);
  assert.match(html(), /Winter fallback/);
  assert.equal(incidents.language, 'fi');
  card.setConfig({language: 'auto'});
  assert.match(html(), /Aktiivinen: Poissaolo/);
  assert.throws(() => card.setConfig({language: 'bad'}), /Invalid card language/);
  assert.match(html(), /Talven varalämpötila/);
  assert.match(html(), /Voimassa oleva sähkön hintatieto/);
  assert.match(html(), /Termostaatti ei ole saatavilla/);
  assert.match(html(), /Manuaalinen lämmitys ja jäähdytys käynnissä/);
  assert.match(html(), /Ajastettu lämmitys käynnissä/);
  assert.match(html(), /Aurinkosähköllä lämmitys/);
  assert.match(html(), /&lt;Nosto-ovi&gt;/);
  for (const badge of ['sources', 'thermostat', 'pump', 'garage-open', 'garage-paused']) {
    assert.match(html(), new RegExp('data-tone="error" data-tooltip-trigger="'+badge+'"'));
  }
  const tooltips = [...html().matchAll(/role="tooltip" id="([^"]+)"/g)].map(match => match[1]);
  assert.equal(new Set(tooltips).size, tooltips.length);
  for (const id of tooltips) assert.match(html(), new RegExp('aria-describedby="'+id+'"'));

  status = normal;
  await card.refresh();
  assert.match(html(), /Aktiivinen: Lämmityksen ohjaus/);
  assert.equal([...html().matchAll(/role="tooltip"/g)].length, 1);
  card.hass = {connection: {}, user: {is_admin: false}, language: 'fi'};
  assert.equal(requests, 2);
  assert.match(html(), /Tilakortti edellyttää/);
  assert.doesNotMatch(html(), /data-tooltip-trigger="operation"/);
  card.disconnectedCallback();

  const editor = new Editor();
  editor.hass = {language: 'fi'};
  editor.setConfig({});
  assert.equal(editor.form.computeLabel({name: 'title'}), 'Otsikko (valinnainen)');
  editor.onConfig = config => editor.setConfig(config);
  editor.form['value-changed']({stopPropagation() {}, detail: {value: {title: 'Tila'}}});
  assert.equal(editor.form.data.title, 'Tila');
  const languageField = editor.form.schema.find(field => field.name === 'language');
  assert.equal(languageField.selector.select.options.length, 26);
  editor.form['value-changed']({stopPropagation() {}, detail: {value: {title: 'Tila', language: 'en'}}});
  assert.equal(editor.form.data.language, 'en');
  assert.equal(editor.form.computeLabel(languageField), 'Language');
  assert.throws(() => card.setConfig({title: true}), /title must be text/);
  console.log('Status card passed: relevant badges, severity colors, associated tooltips, admin access and native title.');
})().catch(error => {console.error(error); process.exitCode = 1;});
