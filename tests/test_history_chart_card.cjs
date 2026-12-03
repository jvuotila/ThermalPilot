const assert = require('node:assert/strict');
const path = require('node:path');
const vm = require('node:vm');
const {readFrontendSource} = require('./frontend_source.cjs');

const elements = new Map(), preferences = new Map();
const now = Date.now();
class ChartDate extends Date { static now() { return now; } }
class Element {
  style = new Map();
  constructor() {
    this.style.setProperty = this.style.set.bind(this.style);
    this.style.getPropertyValue = this.style.get.bind(this.style);
    this.style.removeProperty = this.style.delete.bind(this.style);
  }
  getBoundingClientRect() { return {height: 1167.5}; }
  getRootNode() { return {}; }
  attachShadow() {
    const form = {addEventListener(type, handler) { this[type] = handler; }};
    const header = {
      innerHTML: '',
      get firstElementChild() { return this.innerHTML ? {} : null; },
      addEventListener() {},
    };
    const content = {innerHTML: ''};
    const nodes = {'ha-form': form, '.history-card-header': header, '.history-card-content': content};
    let markup = '';
    this.shadowRoot = {
      get innerHTML() {
        return markup.replace('></header>', '>' + header.innerHTML + '</header>')
          .replace('class="history-card-content"></div>', 'class="history-card-content">' + content.innerHTML + '</div>');
      },
      set innerHTML(value) { markup = value; },
      querySelector: selector => nodes[selector] || null,
      querySelectorAll: () => [],
    };
  }
  dispatchEvent(event) { this.onConfig?.(event.detail.config); }
}
const context = vm.createContext({
  HTMLElement: Element, console, Date: ChartDate,
  CustomEvent: class { constructor(type, options) { Object.assign(this, options); }},
  customElements: {get: tag => elements.get(tag), define: (tag, ctor) => elements.set(tag, ctor)},
  localStorage: {getItem: key => preferences.get(key), setItem: (key, value) => preferences.set(key, value)},
  setInterval: () => 42, clearInterval() {},
});
const base = path.join(__dirname, '../custom_components/thermal_pilot/frontend');
for (const file of ['panel.js','history-chart-card.js']) {
  vm.runInContext(readFrontendSource(path.join(base, file)), context);
}
const Card = elements.get('thermal-pilot-history-card');
const Editor = elements.get('thermal-pilot-history-card-editor');
const Panel = elements.get('thermal-pilot-panel');
const iso = value => new Date(value).toISOString();
const futureStart = Math.floor(now/900000)*900000 + 900000;
const past = Math.floor(now/3600000)*3600 - 3600;
const entries = [{entry_id: 'home', title: 'Home', language: 'en'}];
const response = {
  entry_id: 'home', entries,
  settings: {
    language: 'en',
    rooms: [{id: 'room', name: 'Kitchen'}, {id: 'garage', name: 'Garage', is_garage: true}],
    heating_zones: [{id: 'pump', name: 'Air pump', source_type: 'air_to_air'}],
    fireplaces: [{id: 'stove', name: 'Living room stove'}],
  },
  data: {
    price_chart: [{start: iso(futureStart), end: iso(futureStart + 3600000), price: 15}],
    rooms: {room: {plan: {commands: [{time: iso(futureStart), action: 'raise'}]}}},
    weather_forecast: [{datetime: iso(futureStart), temperature: -2}],
  },
  history: [
    {room_id: 'room', time: past, price: 12, outdoor: -4, activity: 1, suggested_heat: true},
    {room_id: 'room', time: past + 300, outdoor: -3, activity: 0, suggested_heat: false},
    {zone_id: 'stove', time: past, zone_mode: 'heat'},
    {zone_id: 'pump', time: past, zone_mode: 'cool'},
  ],
};
const hourly = {
  ...response,
  history: [{room_id: 'room', time: past, heat_seconds: 600, suggested_seconds: 1200}],
  hourly_history: {
    outdoor: [{time: past, outdoor: -3, outdoor_min: -4, outdoor_max: -2}],
    prices: [{time: past, price: 14, price_min: 12, price_max: 16}],
  },
};
const turn = () => new Promise(setImmediate);

(async () => {
  const requests = [];
  const card = new Card();
  card.setConfig({title: 'Heating <history>'});
  const reservedHeight = () => card.style.getPropertyValue('--history-loading-height');
  let pending;
  const hass = {user: {is_admin: true}, connection: {}, callWS: async request => {
    requests.push(request);
    if (request.metadata_only) return {entries};
    if (pending) return pending(request);
    return request.history_hours >= 336 ? hourly : response;
  }};
  card.hass = hass;
  card.connectedCallback();
  const html = () => card.shadowRoot.innerHTML;
  const header = () => html().match(/<header class="history-card-header">([\s\S]*?)<\/header>/)[1];
  assert.match(header(), /<h1[^>]*>Heating &lt;history&gt;<\/h1>[\s\S]*data-history-plan-toggle[\s\S]*data-history-period/);
  assert.equal(reservedHeight(), undefined);
  await turn();
  assert.equal(requests[0].history_hours, 48);
  assert.match(header(), /<h1 class="card-header" data-user-text>Heating &lt;history&gt;<\/h1>[\s\S]*data-history-plan-toggle[\s\S]*data-history-period/);
  assert.equal((html().match(/data-history-plan-toggle/g) || []).length, 1);
  assert.equal((html().match(/data-history-period/g) || []).length, 1);
  assert.match(html(), /class="chart-toolbar"[\s\S]*data-history-plan-toggle[\s\S]*data-history-period[\s\S]*data-outdoor-history/);
  assert.match(html(), /data-current-total-price/);
  for (const name of ['Kitchen','Air pump','Living room stove','Garage']) assert.ok(html().includes(name));
  assert.doesNotMatch(html(), /class="retention-help chart-help"/);
  assert.match(html(), /\.price-card\{--tp-chart-card:transparent;--tp-chart-surface:transparent;/);
  assert.match(html(), /class="price-chart-viewport" style="[^"]*padding:12px 0px"/);
  assert.match(html(), /data-zone-period="heat"/);
  assert.match(html(), /data-zone-period="cool"/);
  assert.doesNotMatch(html(), /data-manual-id/);
  const panel = new Panel();
  panel.info = response;
  panel.settings = response.settings;
  panel.history = response.history;
  panel.historyHours = card.historyHours;
  assert.match(panel.priceChart(true), /class="retention-help chart-help"/);
  assert.match(panel.priceChart(true), /class="price-chart-viewport" style="[^"]*padding:12px 12px"/);
  assert.equal(html().split('<svg data-range-start')[1].split('</svg>')[0],
    panel.priceChart(true).split('<svg data-range-start')[1].split('</svg>')[0]);

  card.setConfig({show_outdoor: false});
  assert.doesNotMatch(html(), /data-outdoor-history/);
  assert.match(html(), /data-current-total-price/);
  card.setConfig({show_prices: false});
  assert.match(html(), /data-outdoor-history/);
  assert.doesNotMatch(html(), /data-current-total-price/);
  card.setConfig({show_outdoor: false, show_prices: false, language: 'fi'});
  assert.doesNotMatch(html(), /data-outdoor-history|data-current-total-price|No electricity prices are available for this period/);
  assert.match(html(), /Piilota aiemmat suunnitelmat/);
  assert.match(html(), /Ajanjakso/);
  for (const name of ['Kitchen','Air pump','Living room stove','Garage']) assert.ok(html().includes(name));
  card.setPastHeatingSuggestions(false);
  card.render();
  assert.match(html(), /data-history-plan-toggle checked/);
  assert.match(html(), /fill="url\(#suggested-heating-stripes\)"/);
  const planMarks = markup => [...markup.matchAll(/fill="url\(#suggested-heating-stripes\)"/g)].length;
  const futurePlanMarks = planMarks(html());
  card.setPastHeatingSuggestions(true);
  card.render();
  assert.ok(planMarks(html()) > futurePlanMarks);
  card.setPastHeatingSuggestions(false);
  card.render();
  const restored = new Card();
  restored.setConfig({});
  assert.doesNotMatch(restored.shadowRoot.innerHTML, /<h1/);
  assert.match(restored.shadowRoot.innerHTML, /data-history-plan-toggle checked/);

  let finishOld;
  const older = new Promise(resolve => { finishOld = resolve; });
  pending = request => request.history_hours === 336 ? older : hourly;
  const chartRange = () => html().match(/<svg data-range-start="([^"]+)"/)?.[1];
  const previousRange = chartRange();
  assert.ok(previousRange);
  const staleLoad = card.setHistoryPeriod(336);
  assert.equal(reservedHeight(), '1167.5px');
  assert.equal(chartRange(), previousRange);
  card.render();
  assert.equal(reservedHeight(), '1167.5px');
  assert.equal(chartRange(), previousRange);
  assert.match(html(), /data-zone-period="heat"/);
  assert.doesNotMatch(html(), /Loading history/);
  const toolbarMarkup = header();
  pending = request => {
    assert.equal(request.history_hours, 720);
    assert.equal(reservedHeight(), '1167.5px');
    return hourly;
  };
  await card.setHistoryPeriod(720);
  assert.equal(reservedHeight(), undefined);
  assert.equal(header(), toolbarMarkup);
  finishOld(response);
  await staleLoad;
  assert.equal(card.historyLoadedHours, 720);
  assert.deepEqual(requests.slice(-2).map(req => req.history_hours), [336, 720]);
  assert.match(html(), /data-hourly-activity/);
  const restoredPeriod = new Card();
  restoredPeriod.setConfig({});
  assert.equal(restoredPeriod.historyHours, 720);

  // Simulate the browser anchoring a redraw to the top of a timeline row.
  const dashboard = {
    scrollTop: 1400,
    scrollTo({top, behavior}) {
      assert.equal(behavior, 'instant');
      this.scrollTop = top;
    },
  };
  const slot = {getRootNode: () => ({host: dashboard})};
  card.assignedSlot = slot;
  dashboard.getRootNode = () => ({});
  let finishRefresh;
  pending = () => new Promise(resolve => { finishRefresh = resolve; });
  const refresh = card.setHistoryPeriod(336);
  dashboard.scrollTop = 1575;
  const render = card.render;
  card.render = function (...args) {
    render.apply(this, args);
    dashboard.scrollTop = 930;
  };
  finishRefresh(hourly);
  await refresh;
  card.render = render;
  assert.equal(dashboard.scrollTop, 1575);
  assert.equal(reservedHeight(), undefined);

  const hourlyRange = chartRange();
  assert.ok(hourlyRange);
  assert.notEqual(hourlyRange, previousRange);
  card.setConfig({language: 'en'});
  pending = async () => { throw Error('Temporary request failure'); };
  await card.setHistoryPeriod(48);
  assert.equal(reservedHeight(), undefined);
  assert.equal(chartRange(), hourlyRange);
  assert.match(html(), /data-hourly-activity/);
  assert.match(html(), /Showing previously loaded data/);
  pending = null;
  await card.loadHistory();
  assert.equal(card.historyLoadedHours, 48);
  assert.match(html(), /data-zone-period="heat"/);
  assert.doesNotMatch(html(), /Showing previously loaded data/);
  assert.throws(() => card.setConfig({show_prices: 'no'}), /must be a boolean/);
  assert.throws(() => card.setConfig({language: 'wrong'}), /Invalid card language/);

  card.setConfig({language: 'en'});
  const requestCount = requests.length;
  card.hass = {...hass, user: {is_admin: false}, language: 'en'};
  await card.loadHistory();
  assert.equal(requests.length, requestCount);
  assert.match(html(), /requires a Home Assistant administrator/);
  assert.match(html(), /data-history-plan-toggle[\s\S]*data-history-period/);
  assert.doesNotMatch(html(), /data-zone-period/);
  card.disconnectedCallback();

  const editor = new Editor();
  editor.setConfig({});
  editor.hass = hass;
  await turn();
  const fields = editor.form.schema;
  assert.deepEqual(Array.from(fields, field => field.name), ['title','language','show_outdoor','show_prices']);
  assert.ok(fields.find(field => field.name === 'show_outdoor').selector.boolean);
  assert.ok(fields.find(field => field.name === 'show_prices').selector.boolean);
  assert.equal(fields.find(field => field.name === 'language').selector.select.options.length, 26);
  editor.onConfig = config => editor.setConfig(config);
  editor.form['value-changed']({stopPropagation() {}, detail: {
    value: {title: 'History', language: 'fi', show_outdoor: false, show_prices: false},
  }});
  assert.equal(editor.form.data.show_outdoor, false);
  assert.equal(editor.form.data.show_prices, false);
  assert.equal(editor.form.computeLabel({name: 'show_outdoor'}), 'Ulkolämpötila');
  console.log('History card passed: identical timeline, switches, toolbar, hourly periods, scroll preservation, stale requests, permissions and editor.');
})().catch(error => { console.error(error); process.exitCode = 1; });
