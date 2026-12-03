await import(new URL(`./panel.js${new URL(import.meta.url).search}`, import.meta.url));
const {cardHeaderStyle} = await import(new URL(`./card-header.js${new URL(import.meta.url).search}`, import.meta.url));

const cardType = 'thermal-pilot-history-card';
const Panel = customElements.get('thermal-pilot-panel');
const localization = globalThis.__thermalPilotLocalization;
const escapeText = value => String(value).replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[char]));
const toggles = {show_outdoor: 'Outdoor temperature', show_prices: 'Show electricity prices'};

function validateConfig(config) {
  if (config.title !== undefined && typeof config.title !== 'string') throw Error('title must be text.');
  if (config.entry_id !== undefined && typeof config.entry_id !== 'string') throw Error('entry_id must be text.');
  for (const key of Object.keys(toggles)) {
    if (config[key] !== undefined && typeof config[key] !== 'boolean') throw Error(key + ' must be a boolean.');
  }
  localization.validateCardLanguage(config.language);
  return {...config};
}

const style = `
  :host{display:block;align-self:start;min-width:0;overflow-anchor:none;color:var(--primary-text-color,#213547);font-size:14px}
  *{box-sizing:border-box}
  ha-card{display:block;min-height:var(--history-loading-height,0px)}
  ${cardHeaderStyle}
  .price-card,.message{font-family:system-ui}
  .price-card{padding:4px 8px 12px;margin:0!important;border-radius:inherit}
  .price-chart-viewport svg text{font-family:system-ui}
  .history-card-header{display:flex;align-items:center;flex-wrap:wrap;gap:8px 20px;padding:16px 16px 4px}
  .history-card-header .card-header{flex:1 1 12rem;min-width:0;padding:0}
  .history-card-header .chart-toolbar{display:flex;align-items:center;justify-content:flex-end;flex-wrap:wrap;
    gap:8px 20px;margin:0;margin-inline-start:auto;max-width:100%;font-family:system-ui}
  .history-period,.history-plan-toggle{display:inline-flex;align-items:center;gap:8px}
  .history-period select{
    appearance:none;-webkit-appearance:none;min-width:125px;margin:0;padding:8px 36px 8px 12px;
    border:1px solid var(--divider-color,#a1b9c6);border-radius:6px;
    background-color:var(--card-background-color,#fff);color:inherit;font:inherit;
    background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 12 12'%3E%3Cpath d='m2 4 4 4 4-4' fill='none' stroke='%23808b93' stroke-width='1.6' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
    background-repeat:no-repeat;background-position:right 12px center;background-size:12px 12px
  }
  @media(forced-colors:active){.history-period select{appearance:auto;background-image:none;padding-right:12px}}
  .history-plan-toggle{cursor:pointer}
  .setting-toggle{appearance:none;-webkit-appearance:none;flex:none;width:44px;height:26px;padding:2px;
    margin:0;border:0;border-radius:13px;background:var(--disabled-color,#87949b);cursor:pointer}
  .setting-toggle::before{content:"";display:block;width:22px;height:22px;border-radius:50%;background:#fff;box-shadow:0 1px 3px #0003}
  .setting-toggle:checked{background:var(--primary-color,#087c85)}
  .setting-toggle:checked::before{transform:translateX(18px)}
  :is(.setting-toggle,select):focus-visible{outline:2px solid var(--primary-color,#087c85);outline-offset:3px}
  .chart-tooltip{position:fixed;z-index:10000;pointer-events:none;max-width:min(340px,calc(100vw - 16px));
    padding:12px 14px;border-radius:8px;background:var(--primary-text-color,#213547);color:var(--card-background-color,#fff);
    white-space:pre-line;line-height:1.5;box-shadow:0 4px 16px #0003}
  .chart-tooltip[hidden]{display:none}
  .message{padding:0 12px 12px;color:var(--secondary-text-color,#526b75)}
`;

class HistoryChartCard extends Panel {
  constructor() {
    super();
    this.tab = 'history';
    this.config = {};
    this.settings = {language: 'en'};
    this.shadowRoot.innerHTML = `<style>${style}</style><ha-card>
      <header class="history-card-header"></header>
      <div class="history-card-content"></div>
    </ha-card>`;
    this.header = this.shadowRoot.querySelector('.history-card-header');
    this.content = this.shadowRoot.querySelector('.history-card-content');
    this.header.addEventListener('change', event => {
      if (event.target.matches('[data-history-plan-toggle]')) {
        this.setPastHeatingSuggestions(!event.target.checked);
      } else if (event.target.matches('[data-history-period]')) {
        this.setHistoryPeriod(event.target.value);
      }
    });
  }

  static getStubConfig() { return {}; }
  static getConfigElement() { return document.createElement(cardType + '-editor'); }

  setConfig(config) {
    const next = validateConfig(config);
    const entryChanged = next.entry_id !== this.config.entry_id;
    this.config = next;
    if (entryChanged) {
      this.clearHistory();
      this.restoreHistoryPeriod();
      this.loadHistory();
    }
    this.render();
  }

  set hass(value) {
    const previous = this._hass;
    this._hass = value;
    this.style.setProperty('color-scheme', value?.themes?.darkMode ? 'dark' : 'light');
    if (previous?.connection !== value?.connection || previous?.user?.is_admin !== value?.user?.is_admin) {
      this.clearHistory();
      this.loadHistory();
      this.render();
    } else if (previous?.language !== value?.language && !this.info?.settings) {
      this.render();
    }
  }

  connectedCallback() {
    this.connected = true;
    this.restoreHistoryPeriod();
    this.loadHistory();
    this.timer = setInterval(() => this.loadHistory(), 60000);
  }

  disconnectedCallback() {
    this.connected = false;
    this.request = null;
    this.style.removeProperty('--history-loading-height');
    clearInterval(this.timer);
    this.priceResizeObserver?.disconnect();
  }

  clearHistory() {
    this.request = null;
    this.style.removeProperty('--history-loading-height');
    this.info = null;
    this.history = null;
    this.hourlyHistory = null;
    this.historyLoadedHours = null;
    this.historyError = false;
  }

  getCardSize() { return Math.max(4, Math.ceil((this._chartHeight || 400) / 50)); }
  getGridOptions() { return {columns: 12, min_columns: 6, rows: 'auto'}; }
  get entry() { return this.info?.entry_id; }

  historyPreferenceScope() {
    return `thermal_pilot:history-card:${this.config.entry_id || 'default'}`;
  }

  chartVisibility() {
    return {outdoor: this.config.show_outdoor !== false, prices: this.config.show_prices !== false};
  }

  priceChart() {
    return super.priceChart(true, true, this.historyLoadedHours ?? this.historyHours);
  }

  dashboardScrollPositions() {
    const positions = [];
    let element = this;
    // Lovelace can scroll inside a shadow root or a slot, as well as on the document itself.
    while (true) {
      element = element.assignedSlot || element.parentElement || element.getRootNode().host;
      if (!element) return positions;
      if (element.scrollTop || element.scrollHeight > element.clientHeight) {
        positions.push({element, top: element.scrollTop});
      }
    }
  }

  async loadHistory() {
    if (!this.connected || !this._hass?.user?.is_admin || !this._hass.callWS) return;
    const hours = this.historyHours;
    if (this.request?.hours === hours) return;
    const request = {hours};
    this.request = request;
    const hadHistory = Array.isArray(this.history);
    if (hadHistory && hours !== this.historyLoadedHours &&
        !this.style.getPropertyValue('--history-loading-height')) {
      // Keep the dashboard's scrollable height stable until the new chart is laid out.
      this.style.setProperty('--history-loading-height', `${this.getBoundingClientRect().height}px`);
    }
    this.historyError = false;
    if (!hadHistory) this.render(true);
    else this.shadowRoot.querySelector('.price-chart-viewport')?.setAttribute('aria-busy', 'true');
    try {
      const result = await this._hass.callWS({
        type: 'thermal_pilot/plan_chart', history_hours: hours,
        ...(this.config.entry_id ? {entry_id: this.config.entry_id} : {}),
      });
      if (this.request !== request) return;
      this.info = result;
      this.history = result.history ?? null;
      this.hourlyHistory = result.hourly_history ?? null;
      this.historyLoadedHours = hours;
    } catch {
      if (this.request === request) this.historyError = true;
    } finally {
      if (this.request === request) {
        // Measure immediately before the redraw so scrolling during the request is preserved.
        const scrollPositions = hadHistory ? this.dashboardScrollPositions() : [];
        this.request = null;
        try {
          this.render(true);
        } finally {
          this.style.removeProperty('--history-loading-height');
          for (const {element, top} of scrollPositions) {
            if (element.scrollTop !== top) element.scrollTo({top, behavior: 'instant'});
          }
        }
      }
    }
  }

  render(keepToolbar = false) {
    this.priceResizeObserver?.disconnect();
    this.restoreHistoryPeriod();
    const language = localization.resolveCardLanguage(this.config.language, this.info?.settings?.language, this._hass?.language);
    const languageChanged = language !== this.settings.language;
    this.settings = {...this.info?.settings, language};
    localization.watch(this, language);
    const t = key => escapeText(localization.cardText(key, language));
    const title = this.config.title?.trim();
    const ready = Array.isArray(this.history);
    let message = '';
    if (this._hass && !this._hass.user?.is_admin) message = t('The history card requires a Home Assistant administrator.');
    else if (this.historyError) message = t(ready ? 'Could not refresh history. Showing previously loaded data.' : 'Unable to load history.');
    else if (this.info?.requires_selection) message = t('Choose a ThermalPilot integration in the card settings.');
    else if (this.info && !this.info.entries?.length) message = t('ThermalPilot is not loaded.');
    else if (!ready) message = t('Loading history…');
    if (!keepToolbar || languageChanged || !this.header.firstElementChild) {
      const focused = this.shadowRoot.activeElement;
      const focusSelector = focused?.matches('[data-history-plan-toggle]') ? '[data-history-plan-toggle]'
        : focused?.matches('[data-history-period]') ? '[data-history-period]' : null;
      this.header.innerHTML = `
        ${title ? `<h1 class="card-header" data-user-text>${escapeText(title)}</h1>` : ''}
        ${this.historyChartToolbar()}`;
      if (focusSelector) this.header.querySelector(focusSelector)?.focus({preventScroll: true});
    }
    this.content.innerHTML = `
      ${ready ? this.priceChart() : ''}
      ${message ? `<div class="message" role="status" data-user-text>${message}</div>` : ''}`;
    if (ready) {
      this.translateRoot(this.content);
      this.mountPriceChartSizing();
      if (this.request) this.shadowRoot.querySelector('.price-chart-viewport')?.setAttribute('aria-busy', 'true');
      const svg = this.shadowRoot.querySelector('svg[data-range-start]');
      this._chartHeight = svg?.getBoundingClientRect?.().height || 400;
    }
  }
}

class HistoryChartEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'});
    this.entries = [];
    this.shadowRoot.innerHTML = '<style>:host,ha-form{display:block}:host{padding-block-end:8px}</style><ha-form></ha-form>';
    this.form = this.shadowRoot.querySelector('ha-form');
    this.form.addEventListener('value-changed', event => {
      event.stopPropagation();
      const value = event.detail.value;
      this.config = {...this.config, ...value, language: value.language || 'auto', entry_id: value.entry_id || ''};
      this.form.data = this.formData();
      this.dispatchEvent(new CustomEvent('config-changed', {
        detail: {config: this.config}, bubbles: true, composed: true,
      }));
      this.render();
    });
  }

  setConfig(config) {
    this.config = validateConfig(config);
    this.render();
  }

  set hass(value) {
    const previous = this.ha;
    this.ha = value;
    this.form.hass = value;
    if (previous?.language !== value?.language) this.render();
    if (!value?.callWS || (this.metadataRequest && previous?.connection === value.connection)) return;
    const request = value.callWS({type: 'thermal_pilot/plan_chart', metadata_only: true});
    this.metadataRequest = request;
    request.then(result => {
      if (this.metadataRequest !== request) return;
      this.entries = result.entries || [];
      this.render();
    }).catch(() => {
      if (this.metadataRequest === request) this.metadataRequest = null;
    });
  }

  formData() {
    return {title: this.config.title || '', language: this.config.language || 'auto',
      entry_id: this.config.entry_id || '', show_outdoor: this.config.show_outdoor !== false,
      show_prices: this.config.show_prices !== false};
  }

  render() {
    if (!this.config) return;
    const entry = this.entries.find(item => item.entry_id === this.config.entry_id) ||
      (this.entries.length === 1 ? this.entries[0] : null);
    const language = localization.resolveCardLanguage(this.config.language, entry?.language, this.ha?.language);
    localization.watch(this, language);
    const t = key => localization.cardText(key, language);
    const data = this.formData();
    if (Object.keys(data).some(key => this.form.data?.[key] !== data[key])) this.form.data = data;
    const schemaState = JSON.stringify([language, localization.ready(language), this.entries]);
    if (this.schemaState === schemaState) return;
    this.schemaState = schemaState;
    const options = Object.entries(localization.languageNames).sort((a, b) => a[1].localeCompare(b[1], 'en'))
      .map(([value, label]) => ({value, label}));
    this.form.schema = [
      {name: 'title', selector: {text: {}}},
      ...(this.entries.length > 1 ? [{name: 'entry_id', selector: {select: {mode: 'dropdown', options: [
        {value: '', label: t('Automatic (single integration)')},
        ...this.entries.map(item => ({value: item.entry_id, label: item.title})),
      ]}}}] : []),
      {name: 'language', selector: {select: {mode: 'dropdown', options: [
        {value: 'auto', label: t('Use integration language')}, ...options,
      ]}}},
      ...Object.keys(toggles).map(name => ({name, selector: {boolean: {}}})),
    ];
    const labels = {title: 'Title (optional)', entry_id: 'Integration', language: 'Language', ...toggles};
    this.form.computeLabel = field => t(labels[field.name]);
  }
}

if (!customElements.get(cardType)) customElements.define(cardType, HistoryChartCard);
if (!customElements.get(cardType + '-editor')) customElements.define(cardType + '-editor', HistoryChartEditor);
globalThis.customCards ??= [];
if (!globalThis.customCards.some(card => card.type === cardType)) {
  globalThis.customCards.push({
    type: cardType, name: 'ThermalPilot history',
    description: 'Heating and cooling history, outdoor temperature, and electricity prices.',
    preview: true,
  });
}
