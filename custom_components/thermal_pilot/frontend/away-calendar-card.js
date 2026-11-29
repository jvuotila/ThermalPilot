await import(new URL(`./panel.js${new URL(import.meta.url).search}`, import.meta.url));

const cardType = 'thermal-pilot-away-calendar-card';
const Panel = customElements.get('thermal-pilot-panel');
const localization = globalThis.__thermalPilotLocalization;
const pageSize = 5;
const escapeText = value => String(value).replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[char]));

function validateConfig(config) {
  if (config.title !== undefined && typeof config.title !== 'string') throw Error('title must be text.');
  localization.validateCardLanguage(config.language);
  return { ...config };
}

// Align with the picker heading even when neighboring previews are taller.
const styles = `
  :host{display:block;align-self:start;min-width:0;color:var(--primary-text-color,#212121);font-size:14px}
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
  ha-card{display:block}
  .list-header{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:14px 16px 12px}
  .list-header h2{font-size:16px;font-weight:600;margin:0;line-height:1.35}
  .header-icon-button{position:relative;display:inline-grid;place-items:center;flex:none;width:40px;height:40px;padding:8px;border-radius:10px;
    border:1px solid var(--divider-color,#dedede);background:transparent;color:var(--secondary-text-color,#606060);cursor:pointer}
  .header-icon-button.active,.header-icon-button.scheduled{color:var(--primary-color,#0097bd);border-color:var(--primary-color,#0097bd)}
  .header-icon-button.active,.header-icon-button:hover:not(:disabled){background:color-mix(in srgb,var(--primary-color,#0097bd) 10%,transparent)}
  .header-icon-button.scheduled{border-style:dashed}
  .header-icon-button:disabled{opacity:.5;cursor:default}
  .header-icon-button svg{width:23px;height:23px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
  .header-count{position:absolute;inset-block-start:-6px;inset-inline-end:-5px;min-width:18px;padding:0 4px;border-radius:10px;background:var(--primary-color,#0097bd);
    color:var(--text-primary-color,#fff);font:bold 11px/18px system-ui}
  ol{list-style:none;margin:0;padding:0 16px}
  li{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px 10px;padding:13px 0;border-top:1px solid var(--divider-color,#dedede)}
  .time-range{line-height:1.5;font-variant-numeric:tabular-nums}
  .time-range time{white-space:nowrap}
  .active-label{font-size:12px;font-weight:500;padding:3px 8px;border-radius:8px;background:color-mix(in srgb,var(--primary-color,#0097bd) 14%,transparent)}
  .pages{display:flex;align-items:center;justify-content:flex-end;gap:10px;padding:9px 16px;border-top:1px solid var(--divider-color,#dedede)}
  .pages button{display:grid;place-items:center;width:32px;height:32px;padding:0;border:none;border-radius:8px;background:transparent;color:inherit;cursor:pointer}
  .pages button:disabled{opacity:.35;cursor:default}
  .pages button:hover:not(:disabled){background:color-mix(in srgb,currentColor 8%,transparent)}
  .pages svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
  .pages span{min-width:40px;text-align:center;color:var(--secondary-text-color,#606060);font-size:13px}
  button:focus-visible{outline:2px solid var(--primary-color,#0097bd);outline-offset:2px}
  .empty{padding:0 16px 16px;margin:0;color:var(--secondary-text-color,#606060)}
`;

class AwayCalendarCard extends Panel {
  constructor() {
    super();
    this.config = {};
    this.settings = {};
    this.page = 0;
    this.shadowRoot.addEventListener('click', event => {
      if (event.target.closest('[data-away-calendar]') && this.info?.entry_id && this._hass?.user?.is_admin) {
        this.openAwayCalendar();
        return;
      }
      const button = event.target.closest('[data-page]');
      if (!button || button.disabled) return;
      this.page += Number(button.dataset.page);
      this.render();
      const nextButton = this.shadowRoot.querySelector(`[data-page="${button.dataset.page}"]:enabled`) ||
        this.shadowRoot.querySelector('[data-page]:enabled');
      nextButton?.focus({ preventScroll: true });
    });
  }

  static getStubConfig() { return {}; }
  static getConfigElement() { return document.createElement(cardType + '-editor'); }

  setConfig(config) {
    const next = validateConfig(config);
    if ((next.language ?? 'auto') !== (this.config.language ?? 'auto')) this.awayDialog?.close();
    this.config = next;
    this.render();
  }

  set hass(value) {
    const previous = this._hass;
    this._hass = value;
    if (previous?.connection !== value?.connection || previous?.user?.is_admin !== value?.user?.is_admin) {
      this.awayDialog?.close();
      this.request = null;
      this.info = null;
      this.settings = {};
      this.error = false;
      this.page = 0;
      this.refresh();
      this.render();
    } else if (!this.info?.settings && previous?.language !== value?.language) {
      this.render();
    }
  }

  connectedCallback() {
    this.connected = true;
    this.refresh();
    this.timer = setInterval(() => this.refresh(), 60000);
  }

  disconnectedCallback() {
    this.connected = false;
    this.request = null;
    clearInterval(this.timer);
    this.awayDialog?.close();
  }

  get entry() { return this.info?.entry_id; }
  getGridOptions() { return { columns: 12, min_columns: 3, rows: 'auto' }; }
  getCardSize() { return 2 + this.occurrences().slice(0, pageSize).length + Number(Boolean(this.config.title?.trim())); }

  async refresh() {
    if (!this.connected || !this._hass?.user?.is_admin || !this._hass.callWS || this.request) return;
    const request = this._hass.callWS({ type: 'thermal_pilot/away_calendar_card' });
    this.request = request;
    try {
      const info = await request;
      if (this.request !== request) return;
      this.info = info;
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

  async call(type, extra) {
    const connection = this._hass.connection;
    const entry = this.entry;
    const result = await super.call(type, { ...extra, summary_only: true });
    if (this._hass.connection === connection && this.entry === entry) {
      // Ignore a read that started before the dialog saved the change.
      this.request = null;
      this.error = false;
    }
    return result;
  }

  occurrences() {
    const away = this.info?.data?.away;
    if (!away) return [];
    const now = Date.now() / 1000;
    return (away.occurrences ?? away.schedules ?? (away.schedule ? [away.schedule] : []))
      .filter(period => period.end > now)
      .sort((a, b) => Number(Boolean(b.active)) - Number(Boolean(a.active)) || a.start - b.start || a.end - b.end);
  }

  render() {
    const language = localization.resolveCardLanguage(
      this.config.language, this.info?.settings?.language, this._hass?.language);
    this.settings = {...this.info?.settings, language};
    localization.watch(this, language);
    const t = key => escapeText(localization.cardText(key, language));
    const title = this.config.title?.trim();
    const periods = this.occurrences();
    const pageCount = Math.max(1, Math.ceil(periods.length / pageSize));
    this.page = Math.min(Math.max(this.page, 0), pageCount - 1);
    const dates = new Intl.DateTimeFormat(language, {
      timeZone: this.info?.data?.away?.time_zone || this._hass?.config?.time_zone,
      dateStyle: 'short', timeStyle: 'short',
    });
    const time = timestamp => `<time datetime="${new Date(timestamp * 1000).toISOString()}">${escapeText(dates.format(timestamp * 1000))}</time>`;
    const rows = periods.slice(this.page * pageSize, (this.page + 1) * pageSize).map(period =>
      `<li><span class="time-range">${time(period.start)} – ${time(period.end)}</span>
        ${period.active ? `<span class="active-label">${t('Active')}</span>` : ''}</li>`).join('');
    const arrow = (direction, label, disabled) =>
      `<button type="button" data-page="${direction}" aria-label="${t(label)}" ${disabled ? 'disabled' : ''}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="${direction < 0 ? 'm14 6-6 6 6 6' : 'm10 6 6 6-6 6'}"/></svg>
      </button>`;
    const pages = pageCount > 1 ? `<footer class="pages">${arrow(-1, 'Previous page', this.page === 0)}
      <span aria-live="polite">${this.page + 1} / ${pageCount}</span>${arrow(1, 'Next page', this.page === pageCount - 1)}</footer>` : '';
    let message = '';
    if (this._hass && !this._hass.user?.is_admin) message = t('The away calendar requires a Home Assistant administrator.');
    else if (this.error) message = t('Unable to load ThermalPilot data.');
    else if (!this.info) message = t('Loading…');
    else if (!this.entry) message = t('ThermalPilot is not loaded.');
    else if (!rows) message = t('No calendar absence');
    const html = `<style>${styles}</style>
      ${title ? `<h1 class="card-header">${escapeText(title)}</h1>` : ''}
      <ha-card role="region" aria-labelledby="list-heading">
        <header class="list-header"><h2 id="list-heading">${t('Absences')}</h2>${this.entry ? this.awayCalendarButton() : ''}</header>
        ${message ? `<p class="empty" role="status">${message}</p>` : `<ol start="${this.page * pageSize + 1}">${rows}</ol>${pages}`}
      </ha-card>`;
    if (html === this.rendered) return;
    const active = this.shadowRoot.activeElement;
    this.shadowRoot.innerHTML = this.rendered = html;
    if (active?.hasAttribute('data-away-calendar')) {
      this.shadowRoot.querySelector('[data-away-calendar]')?.focus({ preventScroll: true });
    } else if (active?.dataset.page) {
      const pageButton = this.shadowRoot.querySelector(`[data-page="${active.dataset.page}"]:enabled`) ||
        this.shadowRoot.querySelector('[data-page]:enabled');
      pageButton?.focus({ preventScroll: true });
    }
  }
}

class AwayCalendarEditor extends HTMLElement {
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

if (!customElements.get(cardType)) customElements.define(cardType, AwayCalendarCard);
if (!customElements.get(cardType + '-editor')) customElements.define(cardType + '-editor', AwayCalendarEditor);
globalThis.customCards ??= [];
if (!globalThis.customCards.some(card => card.type === cardType)) {
  globalThis.customCards.push({
    type: cardType,
    name: 'ThermalPilot away calendar',
    description: 'View and manage scheduled absences.',
    preview: true,
  });
}
