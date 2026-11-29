const assert = require('node:assert/strict');
const path = require('node:path');
const vm = require('node:vm');
const { readFrontendSource } = require('./frontend_source.cjs');

const elements = new Map();
class Element {
  style = { setProperty() {} };
  getBoundingClientRect() { return { left: 0, top: 0 }; }
  attachShadow() {
    const form = { addEventListener(type, callback) { this[type] = callback; } };
    const description = {};
    const roomFields = {};
    this.shadowRoot = {
      handlers: {},
      addEventListener(type, handler) { this.handlers[type] = handler; },
      querySelector(selector) {
        if (selector === 'ha-form' && this.innerHTML?.includes('<ha-form>')) return form;
        if (selector === '.description') return description;
        if (selector === '.room-fields') return roomFields;
        return null;
      },
      querySelectorAll: () => [],
      append(node) { this.ghost = node; },
    };
  }
  dispatchEvent(event) { this.onConfig?.(event.detail.config); }
}
const context = vm.createContext({
  HTMLElement: Element,
  CustomEvent: class { constructor(type, options) { Object.assign(this, options); } },
  customElements: { get: name => elements.get(name), define: (name, element) => elements.set(name, element) },
  setInterval: () => 1, clearInterval() {}, setTimeout: () => 2, clearTimeout() {}, console,
});
const frontend = path.join(__dirname, '../custom_components/thermal_pilot/frontend');
vm.runInContext(readFrontendSource(path.join(frontend, 'panel.js')), context);
vm.runInContext(readFrontendSource(path.join(frontend, 'manual-heating-card.js')).replace(/^await import.*$/m, ''), context);
const Card = elements.get('thermal-pilot-manual-heating-card');
const Editor = elements.get('thermal-pilot-manual-heating-card-editor');
const rooms = [
  {id: 'kitchen', name: 'Kitchen'},
  {id: 'bath', name: 'Bathroom', activity_entity: 'binary_sensor.bath'},
  {id: 'attic', name: 'Attic'},
];
const controls = Object.fromEntries(rooms.map(room => [room.id, { modes: ['heat'], enabled: true }]));
const schedule = { deadline: Date.now() / 1000 + 3600, target: 21.5 };
const entry = {
  entry_id: 'home', title: 'Home', language: 'fi', settings: { language: 'fi', rooms },
  data: { rooms: {} },
};
const turn = () => new Promise(setImmediate);
const refs = html => [...html.matchAll(/data-room-ref="([^"]+)"/g)].map(match => match[1]);

async function testCard() {
  const card = new Card();
  assert.deepEqual({...card.getGridOptions()}, {columns: 12, min_columns: 3, rows: 'auto'});
  const calls = [];
  let respondToRead;
  const hass = {
    user: { is_admin: true }, connection: {}, states: {},
    callWS: async command => {
      calls.push(command);
      if (command.type === 'thermal_pilot/manual') {
        return {manual_controls: {...controls, kitchen: {...controls.kitchen, schedule: command.mode === 'schedule_heat' ? schedule : null}}};
      }
      if (respondToRead) return respondToRead;
      return {entries: [{...entry, manual_controls: structuredClone(controls)}]};
    },
  };
  const stub = Card.getStubConfig();
  assert.equal(stub.rooms.length, 0);
  card.setConfig(stub);
  card.hass = {...hass, language: 'fi'};
  card.connectedCallback();
  const preview = card.shadowRoot.innerHTML;
  assert.match(preview, /class="buttons example"[\s\S]*<button class="room-button" type="button" disabled>/);
  assert.match(preview, /<span class="name">Huone<\/span>/);
  assert.deepEqual(refs(preview), []);
  assert.equal(calls.length, 0);

  card.setConfig({rooms: ['home/kitchen', 'home/bath'], title: 'Heating <now>'});
  await turn();
  const html = () => card.shadowRoot.innerHTML;
  assert.deepEqual(refs(html()), ['home/bath', 'home/kitchen']);
  assert.match(html(), /grid-template-columns:repeat\(auto-fit,minmax\(min\(100%,max\(160px,calc\(50% - 6px\)\)\),1fr\)\)/);
  assert.match(html(), /\.name,\.message\{min-width:0;overflow-wrap:anywhere\}/);
  assert.match(html(), /<h1 class="card-header">Heating &lt;now&gt;<\/h1>/);
  assert.doesNotMatch(html(), /class="buttons example"/);
  assert.equal(calls[0].type, 'thermal_pilot/manual_heating_card');
  assert.deepEqual(Array.from(calls[0].rooms), ['home/kitchen', 'home/bath']);

  card.hass = {...hass, states: {'binary_sensor.bath': {state: 'on'}}};
  assert.match(html(), /data-room-ref="home\/bath"[\s\S]*?class="heat-icon active"/);
  card.openManualSession = (id, mode) => {
    assert.equal(id, 'kitchen');
    assert.equal(mode, 'heat');
    assert.equal(card.entry, 'home');
  };
  const button = {dataset: {roomRef: 'home/kitchen'}};
  card.shadowRoot.handlers.click({target: {closest: () => button}, stopPropagation() {}});
  let releaseRead;
  respondToRead = new Promise(resolve => { releaseRead = resolve; });
  const staleRead = card.refresh();
  await card.call('manual', {room_id: 'kitchen', mode: 'schedule_heat'});
  assert.equal(calls.at(-1).entry_id, 'home');
  assert.match(html(), /class="heat-icon pending-schedule"/);
  assert.match(html(), /Tavoiteaika[\s\S]*Tavoitelämpötila: 21,5 °C/);
  const selectedRooms = {rooms: ['home/kitchen', 'home/bath'], title: 'Heating <now>'};
  card.setConfig({...selectedRooms, language: 'en'});
  assert.match(html(), /Target temperature: 21.5 °C/);
  card.openManualSession = () => assert.equal(card.settings.language, 'en');
  card.shadowRoot.handlers.click({target: {closest: () => button}, stopPropagation() {}});
  assert.equal(entry.settings.language, 'fi');
  card.setConfig({...selectedRooms, language: 'auto'});
  assert.match(html(), /Tavoitelämpötila: 21,5 °C/);
  assert.throws(() => card.setConfig({...selectedRooms, language: 'bad'}), /Invalid card language/);
  releaseRead({entries: [{...entry, manual_controls: controls}]});
  await staleRead;
  assert.match(html(), /class="heat-icon pending-schedule"/);
  await card.call('manual', {room_id: 'kitchen', mode: 'cancel_schedule'});
  assert.doesNotMatch(html(), /class="heat-icon pending-schedule"/);

  card.setConfig({rooms: ['home/kitchen', 'home/bath'], custom_order: true});
  assert.deepEqual(refs(html()), ['home/kitchen', 'home/bath']);
  assert.doesNotMatch(html(), /<h1 class="card-header"/);
  const previousCalls = calls.length;
  card.hass = {...hass, user: {is_admin: false}, language: 'en'};
  await card.refresh();
  assert.equal(calls.length, previousCalls);
  assert.match(html(), /requires a Home Assistant administrator/);
  assert.deepEqual(refs(html()), []);
  card.disconnectedCallback();
}

async function testEditor() {
  const editor = new Editor();
  const configEvents = [];
  editor.onConfig = config => {
    configEvents.push(structuredClone(config));
    editor.setConfig(config); // Home Assistant echoes the configuration back to the editor.
  };
  editor.setConfig({rooms: ['home/kitchen', 'home/bath']});
  editor.hass = {user: {is_admin: true}, connection: {}, callWS: async () => ({
    entries: [{entry_id: 'home', language: 'fi', rooms}],
  })};
  await turn();
  const html = () => editor.shadowRoot.innerHTML + editor.shadowRoot.querySelector('.room-fields').innerHTML;
  const order = () => [...html().matchAll(/data-room-row="([^"]+)"/g)].map(match => match[1]);
  assert.deepEqual(order(), ['home/bath', 'home/kitchen']);
  assert.match(html(), /:host\{[^}]*padding-block-end:8px/);
  assert.match(html(), /Muuta järjestystä vetämällä kahvasta\./);
  assert.doesNotMatch(html(), /nuolinäppäimi/);
  assert.equal(editor.shadowRoot.handlers.keydown, undefined);

  const list = {getBoundingClientRect: () => ({top: 200})};
  const classList = {add() {}, remove() {}};
  const ghost = {style: {}, setAttribute() {}, removeAttribute() {}, remove() { this.removed = true; }};
  const makeRow = (ref, top) => ({
    dataset: {roomRow: ref}, parentElement: list, classList, style: {},
    getBoundingClientRect: () => ({top, height: 42, width: 300, left: 20}),
    cloneNode: () => ghost,
  });
  list.children = [makeRow('home/bath', 200), makeRow('home/kitchen', 248)];
  const handle = {closest: () => list.children[0], setPointerCapture() {}};
  editor.startDrag({target: {closest: () => handle}, pointerId: 1, button: 0, clientY: 220});
  editor.moveDrag({pointerId: 1, clientY: 295});
  assert.equal(editor.shadowRoot.ghost, ghost);
  assert.equal(list.children[1].style.transform, 'translateY(-48px)');
  assert.deepEqual(order(), ['home/bath', 'home/kitchen']);
  editor.finishDrag({pointerId: 1}, true);
  assert.equal(ghost.removed, true);
  assert.deepEqual(configEvents.at(-1).rooms, ['home/kitchen', 'home/bath']);
  assert.equal(configEvents.at(-1).custom_order, true);

  editor.shadowRoot.handlers.change({target: {name: 'room', value: 'home/attic'}});
  assert.deepEqual(order(), ['home/kitchen', 'home/bath', 'home/attic']);
  const form = editor.shadowRoot.querySelector('ha-form');
  assert.equal(form.schema[0].name, 'title');
  assert.equal(form.computeLabel(form.schema[0]), 'Otsikko (valinnainen)');
  form['value-changed']({stopPropagation() {}, detail: {value: {title: 'Heating'}}});
  assert.equal(configEvents.at(-1).title, 'Heating');
  assert.equal(editor.shadowRoot.querySelector('ha-form'), form);
  assert.equal(form.data.title, 'Heating');
  const lang = form.schema.find(field => field.name === 'language');
  assert.equal(form.computeLabel(lang), 'Kieli');
  assert.equal(lang.selector.select.options.length, 26);
  assert.equal(lang.selector.select.options[0].label, 'Käytä integraation kieltä');
  form['value-changed']({stopPropagation() {}, detail: {value: {title: 'Heating', language: 'en'}}});
  assert.equal(configEvents.at(-1).language, 'en');
  assert.match(html(), /Add room/);
  form['value-changed']({stopPropagation() {}, detail: {value: {title: 'Heating', language: ''}}});
  assert.equal(configEvents.at(-1).language, 'auto');
  assert.match(html(), /Lisää huone/);
  editor.setConfig({rooms: ['home/kitchen']});
  assert.match(html(), /li:only-child\{grid-template-columns:minmax\(0,1fr\) 36px;/);
  assert.match(html(), /class="drag-handle" aria-hidden="true" hidden/);
  assert.doesNotMatch(html(), /<p class="sort-hint">/);
  editor.shadowRoot.handlers.change({target: {name: 'room', value: 'home/bath'}});
  assert.deepEqual(configEvents.at(-1).rooms, ['home/bath', 'home/kitchen']);
  assert.doesNotMatch(html(), /class="drag-handle" aria-hidden="true" hidden/);

  const removeButton = {closest: () => ({dataset: {roomRow: 'home/bath'}})};
  editor.shadowRoot.handlers.click({target: {closest: () => removeButton}});
  assert.deepEqual(order(), ['home/kitchen']);
  assert.match(html(), /class="drag-handle" aria-hidden="true" hidden/);
}

Promise.all([testCard(), testEditor()]).then(() => {
  console.log('Manual heating dashboard card passed: status, scheduling, stale reads, permissions, drag feedback and saved room order.');
}).catch(error => { console.error(error); process.exitCode = 1; });
