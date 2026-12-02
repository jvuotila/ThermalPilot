const assert = require('node:assert/strict');
const path = require('node:path');
const vm = require('node:vm');
const { readFrontendSource } = require('./frontend_source.cjs');

const definitions = new Map();
class Element {
  attachShadow() {
    const form = { addEventListener(type, handler) { this[type] = handler; } };
    this.shadowRoot = {
      handlers: {},
      addEventListener(type, handler) { this.handlers[type] = handler; },
      querySelector: selector => selector === 'ha-form' ? form : null,
    };
  }
  dispatchEvent(event) { this.onConfig?.(event.detail.config); }
}
const context = vm.createContext({
  HTMLElement: Element, console,
  CustomEvent: class { constructor(type, options) { Object.assign(this, options); } },
  customElements: { get: tag => definitions.get(tag), define: (tag, ctor) => definitions.set(tag, ctor) },
  setInterval: () => 42, clearInterval() {},
});
const frontend = path.join(__dirname, '../custom_components/thermal_pilot/frontend');
for (const file of ['panel.js', 'away-calendar-card.js']) {
  vm.runInContext(readFrontendSource(path.join(frontend, file)), context);
}
const Card = definitions.get('thermal-pilot-away-calendar-card');
const Editor = definitions.get('thermal-pilot-away-calendar-card-editor');
const now = Date.now() / 1000;
const active = {start: now - 120, end: now + 450, active: true};
const upcoming = Array.from({length: 11}, (_, index) => ({
  start: now + 3600 * (index + 1), end: now + 3600 * (index + 3), active: false,
}));
const expired = {start: now - 1800, end: now - 360, active: false};
const snapshot = {
  entry_id: 'home', settings: {language: 'fi', away_temperature: 19, away_cooling_temperature: 25},
  data: {away: {occurrences: [expired, ...upcoming.slice().reverse(), active], time_zone: 'Europe/Helsinki'}},
};
const turn = () => new Promise(setImmediate);

(async () => {
  const card = new Card();
  const calls = [];
  const hass = {connection: {}, user: {is_admin: true}, language: 'en',
    callWS: async request => { calls.push(request); return structuredClone(snapshot); }};
  card.setConfig({title: 'Matkat <tänä vuonna>'});
  card.hass = hass;
  card.connectedCallback();
  await turn();
  const html = () => card.shadowRoot.innerHTML;
  assert.match(html(), /:host\{display:block;align-self:start;/);
  const count = () => [...html().matchAll(/<li>/g)].length;
  assert.equal(calls[0].type, 'thermal_pilot/away_calendar_card');
  assert.deepEqual({...card.getGridOptions()}, {columns: 12, min_columns: 3, rows: 'auto'});
  assert.match(html(), /<h1 class="card-header">Matkat &lt;tänä vuonna&gt;<\/h1>/);
  assert.match(html(), /id="list-heading">Poissaolot/);
  assert.equal(count(), 5);
  assert.match(html(), /<\/time><\/span>\s*<span class="active-label">Aktiivinen/);
  assert.equal(card.occurrences()[0].start, active.start);
  assert.deepEqual(Array.from(card.occurrences().slice(1), period => period.start), upcoming.map(period => period.start));
  const click = (selector, button) => card.shadowRoot.handlers.click({
    target: {closest: requested => requested === selector ? button : null},
  });
  click('[data-page]', {dataset: {page: '1'}});
  assert.equal(count(), 5);
  assert.match(html(), />2 \/ 3</);
  click('[data-page]', {dataset: {page: '1'}});
  assert.equal(count(), 2);
  assert.match(html(), />3 \/ 3</);
  let opened = false;
  card.openAwayCalendar = () => { opened = true; };
  click('[data-away-calendar]', {});
  assert.equal(opened, true);
  card.setConfig({title: 'Matkat <tänä vuonna>', language: 'en'});
  assert.match(html(), /id="list-heading">Absences/);
  card.openAwayCalendar = () => assert.equal(card.settings.language, 'en');
  click('[data-away-calendar]', {});
  assert.equal(snapshot.settings.language, 'fi');
  card.setConfig({language: 'auto'});
  assert.match(html(), /id="list-heading">Poissaolot/);
  assert.throws(() => card.setConfig({language: 'bad'}), /Invalid card language/);

  let endRead;
  const olderRead = new Promise(resolve => { endRead = resolve; });
  hass.callWS = async request => {
    calls.push(request);
    if (request.type === 'thermal_pilot/away_calendar_card') return olderRead;
    return {data: {away: {occurrences: []}}};
  };
  const runningRead = card.refresh();
  const updated = await card.call('away', {action: 'cancel', booking_id: 'one'});
  card.info.data = updated.data;
  card.render();
  endRead(snapshot);
  await runningRead;
  assert.equal(calls.at(-1).type, 'thermal_pilot/away');
  assert.equal(calls.at(-1).entry_id, 'home');
  assert.equal(calls.at(-1).summary_only, true);
  assert.equal(count(), 0);
  assert.equal(card.page, 0);
  assert.match(html(), /Ei kalenteripoissaoloa/);
  card.hass = {...hass, user: {is_admin: false}};
  assert.doesNotMatch(html(), /<button[^>]*data-away-calendar/);
  assert.match(html(), /requires a Home Assistant administrator/);
  card.disconnectedCallback();

  const editor = new Editor();
  editor.hass = {...hass, language: 'fi'};
  editor.setConfig({});
  editor.onConfig = config => {
    assert.equal(config.title, 'Matkat');
    editor.setConfig(config);
  };
  assert.equal(editor.form.computeLabel({name: 'title'}), 'Otsikko (valinnainen)');
  editor.form['value-changed']({stopPropagation() {}, detail: {value: {title: 'Matkat'}}});
  assert.equal(editor.form.data.title, 'Matkat');
  const languageField = editor.form.schema.find(field => field.name === 'language');
  assert.equal(languageField.selector.select.options.length, 26);
  editor.form['value-changed']({stopPropagation() {}, detail: {value: {title: 'Matkat', language: 'en'}}});
  assert.equal(editor.form.data.language, 'en');
  assert.equal(editor.form.computeLabel(languageField), 'Language');
  assert.throws(() => card.setConfig({title: false}), /title must be text/);
  console.log('Away calendar card passed: active-first sorting, five-item pagination, shared dialog, permissions and native title editor.');
})().catch(error => { console.error(error); process.exitCode = 1; });
