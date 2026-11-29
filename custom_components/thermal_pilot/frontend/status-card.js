await import(new URL(`./panel.js${new URL(import.meta.url).search}`, import.meta.url));

const cardType = 'thermal-pilot-status-card';
const Panel = customElements.get('thermal-pilot-panel');
const localization = globalThis.__thermalPilotLocalization;
const escapeText = value => String(value).replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[char]));

const icons = {
  info: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="8"/><path d="M10 9v5"/><circle class="info-dot" cx="10" cy="6" r="1"/></svg>',
  error: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="8"/><path d="m7.5 7.5 5 5m0-5-5 5"/></svg>',
};
const modeHelp = {
  'Comfort planning': 'Observation and learning only; no thermostat control.',
  'Live control': 'ThermalPilot controls thermostat targets.',
  'Live control paused': 'Seasonal fallback temperatures are used.',
  'Confirmation required': 'Live control awaits confirmation. Enable simulation, save, then disable it and confirm to activate thermostat control.',
  'Season setpoint control': 'Scheduled targets remain simulated; season transitions can change thermostat targets.',
  'Simulation': 'Simulation is active. ThermalPilot does not control heating.',
};

function validateConfig(config) {
  if (config.title !== undefined && typeof config.title !== 'string') throw Error('title must be text.');
  localization.validateCardLanguage(config.language);
  return { ...config };
}

const styles = `
  :host{display:block;min-width:0;container-type:inline-size;color:var(--primary-text-color,#212121);font-size:14px}
  *{box-sizing:border-box}
  .card-header{
    color:var(--ha-card-header-color,var(--primary-text-color,#212121));
    text-align:var(--ha-stack-title-text-align,start);
    font-family:var(--ha-card-header-font-family,inherit);
    font-size:var(--ha-card-header-font-size,var(--ha-font-size-2xl,24px));
    font-weight:var(--ha-font-weight-normal,400);
    letter-spacing:-.012em;line-height:var(--ha-line-height-condensed,1.2);
    margin:0;padding:24px 16px 16px;overflow-wrap:anywhere;
  }
  ha-card{display:block;padding:16px}
  .badges{display:flex;flex-wrap:wrap;gap:8px;align-items:flex-start}
  .setting-help{min-width:0;max-width:100%}
  .badge{
    display:inline-flex;align-items:center;gap:6px;max-width:100%;min-height:28px;
    border:0;border-inline-start:3px solid var(--accent);border-radius:7px;padding:5px 9px;
    color:inherit;background:color-mix(in srgb,var(--accent) 14%,var(--card-background-color,#fff));
    cursor:help;font:inherit;line-height:1.3;text-align:start;overflow-wrap:anywhere;
  }
  .badge:hover{background:color-mix(in srgb,var(--accent) 22%,var(--card-background-color,#fff))}
  .badge[data-tone="active"]{--accent:light-dark(#229954,#54c983)}
  .badge[data-tone="winter"]{--accent:light-dark(#238bd0,#61b4ef);color:light-dark(#21516e,#badaf1)}
  .badge[data-tone="summer"]{--accent:light-dark(#278b53,#65cb9c);color:light-dark(#20563a,#c6ecd5)}
  .badge[data-tone="info"]{--accent:light-dark(#268ba8,#60c5de)}
  .badge[data-tone="paused"]{--accent:light-dark(#b77918,#f2b455)}
  .badge[data-tone="error"]{--accent:light-dark(#d64545,#ff7777);color:light-dark(#7e2828,#ffd3d3)}
  .badge svg{width:14px;height:14px;flex:0 0 14px;fill:none;stroke:currentColor;stroke-width:1.55;stroke-linecap:round;opacity:.85}
  .badge .info-dot{fill:currentColor;stroke:none}
  .badge:focus-visible{outline:2px solid var(--primary-color,#0086a9);outline-offset:2px}
  .setting-tooltip{
    display:none;position:fixed;z-index:10000;padding:10px 12px;border-radius:8px;
    background:var(--primary-text-color,#212121);color:var(--card-background-color,#fff);
    box-shadow:0 3px 12px #0003;font-size:13px;line-height:1.5;
    white-space:pre-line;overflow:auto;overflow-wrap:anywhere;
  }
  .tooltip-open>.setting-tooltip{display:block}
  .message{margin:0;color:var(--secondary-text-color,#606060)}
  @container (max-width:340px){ha-card{padding:12px}}
`;

class StatusCard extends Panel {
  constructor() {
    super();
    this.config = {};
  }

  static getStubConfig() { return {}; }
  static getConfigElement() { return document.createElement(cardType + '-editor'); }

  setConfig(config) {
    this.config = validateConfig(config);
    this.render();
  }

  set hass(value) {
    const previous = this._hass;
    this._hass = value;
    this.style.setProperty('color-scheme', value?.themes?.darkMode ? 'dark' : 'light');
    if (previous?.connection !== value?.connection || previous?.user?.is_admin !== value?.user?.is_admin) {
      this.request = null;
      this.status = undefined;
      this.error = false;
      this.refresh();
      this.render();
    } else if (!this.status && previous?.language !== value?.language) {
      this.render();
    }
  }

  connectedCallback() {
    this.connected = true;
    this.refresh();
    this.timer = setInterval(() => this.refresh(), 30000);
  }

  disconnectedCallback() {
    this.connected = false;
    this.request = null;
    clearInterval(this.timer);
    this.settingTooltipCleanup?.();
    // Rebind help if Home Assistant moves this element without changing its data.
    this.rendered = null;
  }

  getGridOptions() { return { columns: 12, min_columns: 3, rows: 'auto' }; }
  getCardSize() { return this.config.title?.trim() ? 2 : 1; }

  tooltipBounds() {
    const viewport = window.visualViewport;
    return {left: viewport?.offsetLeft || 0, top: viewport?.offsetTop || 0,
      width: viewport?.width || window.innerWidth, height: viewport?.height || window.innerHeight};
  }

  async refresh() {
    if (!this.connected || !this._hass?.user?.is_admin || !this._hass.callWS || this.request) return;
    const request = this._hass.callWS({ type: 'thermal_pilot/status_card' });
    this.request = request;
    try {
      const { status } = await request;
      if (this.request !== request) return;
      this.status = status;
      this.error = false;
    } catch {
      if (this.request !== request) return;
      this.error = true;
    } finally {
      if (this.request === request) {
        this.request = null;
        this.render();
      }
    }
  }

  badgeData(status, language) {
    const t = key => localization.cardText(key, language);
    const date = new Intl.DateTimeFormat(language, {
      timeZone: status.time_zone, dateStyle: 'short', timeStyle: 'short',
    });
    const list = new Intl.ListFormat(language, {style: 'short', type: 'conjunction'});
    const temperature = new Intl.NumberFormat(language, {maximumFractionDigits: 2});
    const text = (key, values) => localization.message(key, values, language);
    const mode = status.mode;
    let tone = status.active ? 'info' : 'paused';
    if (mode === 'Live control') tone = 'active';
    if (mode === 'Confirmation required') tone = 'paused';
    const operation = `${t(status.active ? 'Active' : 'Passive')}: ${t(mode)}`;
    const operationHelp = [t(modeHelp[mode]), status.active ? '' : t('Observation and learning are stopped.')].filter(Boolean).join(' ');
    const badges = [{id: 'operation', tone, label: operation, detail: operationHelp}];
    const add = (id, tone, label, detail) => badges.push({id, tone, label: t(label), detail});

    if (status.away) {
      const label = `${t('Active')}: ${t('Away')}`;
      const source = t(status.away.source === 'calendar' ? 'Calendar absence active' : 'Automatic absence active');
      const end = status.away.ends ? `\n${t('Ends at')} ${date.format(status.away.ends * 1000)}` : '';
      badges.push({id: 'away', tone: 'active', label, detail: source + end});
    }
    if (status.fallback) {
      const {season, rooms} = status.fallback;
      const label = season === 'summer' ? 'Summer fallback' : 'Winter fallback';
      const detail = status.active
        ? text('{season} targets are being used because required data or a current heating plan is unavailable: {rooms}.',
          {season: t(label), rooms: list.format(rooms)})
        : `${t('Seasonal fallback temperatures are used.')}\n${list.format(rooms)}`;
      add('fallback', season, label, detail);
    }
    if (status.missing.length) {
      add('sources', 'error', 'Sources missing', `${t('Missing or unusable:')} ${list.format(status.missing.map(t))}.`);
    }
    for (const [group, label] of [['thermostat', 'Thermostat control error'], ['pump', 'Heat pump control error']]) {
      if (status.errors[group].length) {
        const prefix = t('Thermostat control:') + ' ';
        const detail = status.errors[group].map(message => {
          const translated = localization.translateNotification(message, language);
          return translated.startsWith(prefix) ? translated.slice(prefix.length) : translated;
        }).join('\n');
        add(group, 'error', label, detail);
      }
    }
    const manual = status.manual.filter(session => !session.scheduled);
    const scheduled = status.manual.filter(session => session.scheduled);
    if (manual.length) {
      const heating = manual.some(session => session.mode === 'heat');
      const cooling = manual.some(session => session.mode === 'cool');
      const label = heating && cooling ? 'Manual heating and cooling in progress'
        : heating ? 'Manual heating in progress' : 'Manual cooling in progress';
      add('manual', 'info', label, this.sessionDetails(manual, t, date, temperature));
    }
    if (scheduled.length) add('scheduled', 'info', 'Scheduled heating in progress', this.sessionDetails(scheduled, t, date, temperature));
    if (status.solar.length) add('solar', 'active', 'Solar electricity heating', `${t('Solar heating session')}\n${list.format(status.solar)}`);
    const doorDetails = garages => garages.map(garage => `${garage.name} · ${list.format(garage.doors)}`).join('\n');
    if (status.garage_open.length) {
      const doorCount = status.garage_open.reduce((count, garage) => count + garage.doors.length, 0);
      add('garage-open', 'error', doorCount > 1 ? 'Garage doors left open' : 'Garage door left open', doorDetails(status.garage_open));
    }
    if (status.garage_paused.length) add('garage-paused', 'error', 'Garage door open: heating paused', doorDetails(status.garage_paused));
    return badges;
  }

  sessionDetails(sessions, t, date, temperature) {
    return sessions.map(session => [
      session.name,
      t(session.scheduled ? 'Scheduled heating' : session.mode === 'heat' ? 'Manual heating' : 'Manual cooling'),
      `${t('Ends at')} ${date.format(session.ends * 1000)}`,
      Number.isFinite(session.target) ? `${t('Target temperature')} ${temperature.format(session.target)} °C` : '',
    ].filter(Boolean).join(' · ')).join('\n');
  }

  render() {
    const language = localization.resolveCardLanguage(
      this.config.language, this.status?.language, this._hass?.language);
    localization.watch(this, language);
    const t = key => escapeText(localization.cardText(key, language));
    const title = this.config.title?.trim();
    let message = '';
    if (this._hass && !this._hass.user?.is_admin) message = t('The status card requires a Home Assistant administrator.');
    else if (this.error) message = t('Unable to load ThermalPilot data.');
    else if (this.status === undefined) message = t('Loading…');
    else if (this.status === null) message = t('Unable to load ThermalPilot data.');
    const badges = message ? '' : this.badgeData(this.status, language).map(({id, tone, label, detail}) => `
      <div class="setting-help">
        <button class="badge" type="button" data-tone="${tone}" data-tooltip-trigger="${id}" aria-describedby="status-${id}">
          <span>${escapeText(label)}</span>${tone === 'error' ? icons.error : icons.info}
        </button>
        <span class="setting-tooltip" role="tooltip" id="status-${id}">${escapeText(detail)}</span>
      </div>`).join('');
    const html = `<style>${styles}</style>${title ? `<h1 class="card-header">${escapeText(title)}</h1>` : ''}
      <ha-card>${message ? `<p class="message" role="status">${message}</p>` : `<div class="badges">${badges}</div>`}</ha-card>`;
    if (html === this.rendered) return;
    const focused = this.shadowRoot.activeElement?.dataset.tooltipTrigger;
    this.settingTooltipCleanup?.();
    this.shadowRoot.innerHTML = this.rendered = html;
    this.bindSettingTooltips();
    if (focused) this.shadowRoot.querySelector(`[data-tooltip-trigger="${focused}"]`)?.focus({preventScroll: true});
  }
}

class StatusCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'});
    this.shadowRoot.innerHTML = '<style>:host,ha-form{display:block}:host{padding-block-end:8px}</style><ha-form></ha-form>';
    this.form = this.shadowRoot.querySelector('ha-form');
    this.form.addEventListener('value-changed', event => {
      event.stopPropagation();
      const title = event.detail.value.title ?? '';
      const language = event.detail.value.language || 'auto';
      if (title === (this.config?.title ?? '') && language === (this.config?.language ?? 'auto')) return;
      this.config = {...this.config, title, language};
      this.form.data = {title, language};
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
    this.form.hass = value;
    if (this.language !== value?.language) {
      this.language = value?.language;
      this.render();
    }
  }

  render() {
    if (!this.config) return;
    const language = localization.resolveCardLanguage(this.config.language, undefined, this.language);
    localization.watch(this, language);
    localization.configureCardAppearance(this.form, this.config, language);
  }
}

if (!customElements.get(cardType)) customElements.define(cardType, StatusCard);
if (!customElements.get(cardType + '-editor')) customElements.define(cardType + '-editor', StatusCardEditor);
globalThis.customCards ??= [];
if (!globalThis.customCards.some(card => card.type === cardType)) {
  globalThis.customCards.push({
    type: cardType,
    name: 'ThermalPilot status',
    description: 'Current operating mode, heating activity and faults.',
    preview: true,
  });
}
