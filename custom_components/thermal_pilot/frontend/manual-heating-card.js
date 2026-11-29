await import(new URL(`./panel.js${new URL(import.meta.url).search}`, import.meta.url));

const cardType = 'thermal-pilot-manual-heating-card';
const endpoint = 'thermal_pilot/manual_heating_card';
const Panel = customElements.get('thermal-pilot-panel');
const localization = globalThis.__thermalPilotLocalization;
const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[char]));

function cardConfig(config) {
  if (config.title !== undefined && typeof config.title !== 'string') {
    throw Error('title must be text.');
  }
  if (config.rooms !== undefined &&
      (!Array.isArray(config.rooms) || config.rooms.some(room => typeof room !== 'string' || !room))) {
    throw Error('rooms must be a list of room IDs.');
  }
  localization.validateCardLanguage(config.language);
  return { ...config, rooms: [...new Set(config.rooms ?? [])] };
}

function cardRooms(entries, language) {
  const collator = new Intl.Collator(language, { sensitivity: 'base', numeric: true });
  const rooms = entries.flatMap(entry => (entry.rooms ?? entry.settings.rooms).map(room => ({
    ref: entry.entry_id + '/' + room.id,
    room,
    entry,
    label: entries.length > 1 ? room.name + ' · ' + entry.title : room.name
  })));
  return new Map(rooms
    .sort((a, b) => collator.compare(a.label, b.label) || a.ref.localeCompare(b.ref))
    .map(room => [room.ref, room]));
}

function orderedRooms(config, rooms) {
  if (config.custom_order === true) return config.rooms;
  const selected = new Set(config.rooms);
  return [...[...rooms.keys()].filter(ref => selected.has(ref)),
    ...config.rooms.filter(ref => !rooms.has(ref))];
}

const cardStyle = `
  :host{display:block;color:var(--primary-text-color,#213547);font-size:14px}
  .card-header{
    color:var(--ha-card-header-color,var(--primary-text-color,#213547));
    text-align:var(--ha-stack-title-text-align,start);
    font-family:var(--ha-card-header-font-family,inherit);
    font-size:var(--ha-card-header-font-size,var(--ha-font-size-2xl,24px));
    font-weight:var(--ha-font-weight-normal,400);
    letter-spacing:-.012em;
    line-height:var(--ha-line-height-condensed,1.2);
    margin:0;
    padding:24px 16px 16px;
    overflow-wrap:anywhere;
  }
  .buttons{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,max(160px,calc(50% - 6px))),1fr));gap:12px}
  .room-tile:only-child{max-inline-size:264px}
  .room-tile{position:relative;min-width:0}
  .room-button{box-sizing:border-box;width:100%;height:100%;min-height:60px;display:flex;align-items:center;gap:12px;padding:12px 16px;border:1px solid var(--divider-color,#bccbd0);border-radius:12px;background:var(--ha-card-background,var(--card-background-color,#fff));color:inherit;text-align:start;cursor:pointer;font:600 15px system-ui}
  .room-button:hover:not(:disabled){border-color:var(--primary-color,#007f8b)}
  .room-button:focus-visible{outline:2px solid var(--primary-color,#007f8b);outline-offset:3px}
  .room-button:disabled{cursor:default;opacity:.6}
  .example .room-button:disabled{opacity:1}
  .heat-icon{display:grid;place-items:center;flex:none;width:28px;height:28px;border-radius:50%;color:var(--secondary-text-color,#53666d)}
  .heat-icon svg{width:19px;height:19px;fill:none;stroke:currentColor;stroke-width:1.2;stroke-linecap:round;stroke-linejoin:round}
  .heat-icon.active{color:light-dark(#c74235,#ff8176);background:light-dark(#ffe1dc,#572b29)}
  .heat-icon.active svg{fill:currentColor}
  .heat-icon.pending-schedule{color:var(--primary-color,#007f8b);background:#1689cc18}
  .name,.message{min-width:0;overflow-wrap:anywhere}
  .message{padding:12px 0;color:var(--secondary-text-color,#526b75)}
  .schedule-tooltip{display:none;position:absolute;z-index:2;inset-inline-start:0;top:calc(100% + 5px);box-sizing:border-box;min-width:min(220px,100%);max-width:100%;padding:8px 10px;border-radius:8px;background:var(--tooltip-background-color,#213547);color:var(--tooltip-text-color,#fff);white-space:pre-line;pointer-events:none;overflow-wrap:anywhere}
  .room-tile:focus-within .schedule-tooltip,.room-tile:hover .schedule-tooltip{display:block}
`;

class ManualHeatingCard extends Panel {
  constructor() {
    super();
    this.config = cardConfig({});
    this.entries = [];
    this.loaded = true;
    this.shadowRoot.addEventListener('click', event => {
      const button = event.target.closest?.('[data-room-ref]');
      if (!button || button.disabled || !this._hass?.user?.is_admin) return;
      event.stopPropagation();
      const item = this.rooms.get(button.dataset.roomRef);
      this.info = item.entry;
      const settings = item.entry.settings;
      this.settings = {...settings, language: localization.resolveCardLanguage(
        this.config.language, settings.language, this._hass?.language)};
      this.openManualSession(item.room.id, 'heat', button);
    });
  }

  static getStubConfig() { return { rooms: [] }; }
  static getConfigElement() { return document.createElement(cardType + '-editor'); }

  setConfig(config) {
    const next = cardConfig(config);
    const previousRooms = new Set(this.config.rooms);
    const roomsChanged = next.rooms.length !== previousRooms.size ||
      next.rooms.some(room => !previousRooms.has(room));
    if (roomsChanged || (next.language ?? 'auto') !== (this.config.language ?? 'auto')) {
      this.manualDialog?.close();
    }
    this.config = next;
    if (roomsChanged) {
      this.request = null;
      this.refresh();
    }
    this.render();
  }

  set hass(value) {
    const previous = this._hass;
    const changed = previous?.connection !== value?.connection ||
      this._hass?.user?.is_admin !== value?.user?.is_admin;
    this._hass = value;
    this.style.setProperty('color-scheme', value?.themes?.darkMode ? 'dark' : 'light');
    if (changed) {
      this.manualDialog?.close();
      this.request = null;
      this.entries = [];
      this.error = false;
      this.refresh();
    }
    const stateChanged = [...this.rooms?.values() ?? []].some(({room, entry}) => {
      const entity = room.activity_entity || entry.manual_controls[room.id]?.entity || room.thermostat;
      return previous?.states?.[entity] !== value?.states?.[entity];
    });
    if (changed || stateChanged || previous?.language !== value?.language) this.render();
  }

  connectedCallback() {
    this.connected = true;
    this.refresh();
    this.timer = setInterval(() => this.refresh(), 60000);
    this.render();
  }

  disconnectedCallback() {
    this.connected = false;
    this.request = null;
    clearInterval(this.timer);
    clearTimeout(this.indicatorTimer);
    this.manualDialog?.close();
  }

  get entry() { return this.info?.entry_id; }
  getCardSize() { return Math.max(1, this.config.rooms.length + Number(Boolean(this.config.title?.trim()))); }
  getGridOptions() { return { columns: 12, min_columns: 3, rows: 'auto' }; }

  async call(type, extra) {
    const info = this.info;
    const connection = this._hass.connection;
    const result = await super.call(type, extra);
    if (this.connected && this._hass.connection === connection && this._hass.user?.is_admin) {
      // A read already in flight may have taken its snapshot before this change.
      this.request = null;
      const entry = this.entries.find(entry => entry.entry_id === info.entry_id);
      if (entry) {
        entry.manual_controls = Object.fromEntries(entry.settings.rooms
          .filter(room => Object.hasOwn(result.manual_controls, room.id))
          .map(room => [room.id, result.manual_controls[room.id]]));
      }
      this.render();
    }
    return result;
  }

  async load() {
    this.request = null;
    await this.refresh();
  }

  async refresh() {
    if (!this.connected || !this._hass?.user?.is_admin || !this._hass.callWS || !this.config.rooms.length || this.request) return;
    const request = this._hass.callWS({ type: endpoint, rooms: this.config.rooms });
    this.request = request;
    try {
      const { entries } = await request;
      if (this.request !== request) return;
      this.entries = entries;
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

  render() {
    const language = localization.resolveCardLanguage(this.config.language, this.entries[0]?.language, this._hass?.language);
    localization.watch(this, language);
    const t = key => localization.cardText(key, language);
    const roomDataChanged = this.roomEntries !== this.entries || this.roomLanguage !== language;
    if (roomDataChanged) {
      this.rooms = cardRooms(this.entries, language);
      this.roomEntries = this.entries;
      this.roomLanguage = language;
    }
    const title = this.config.title?.trim();
    const heading = title ? `<h1 class="card-header">${esc(title)}</h1>` : '';
    let message = '';
    if (!this._hass) message = t('Loading…');
    else if (!this._hass.user?.is_admin) message = t('Manual heating requires a Home Assistant administrator.');
    else if (!this.config.rooms.length) message = t('Select rooms in the card settings.');
    else if (this.error) message = t('Unable to load ThermalPilot data.');
    else if (this.request && !this.rooms.size) message = t('Loading…');

    const expirations = [];
    const usedLanguages = new Set([language]);
    const buttons = message ? '' : orderedRooms(this.config, this.rooms).map((ref, index) => {
      const item = this.rooms.get(ref);
      if (!item) {
        return `<div class="message">${esc(t('Room unavailable'))}</div>`;
      }
      const { room, entry } = item;
      const control = entry.manual_controls[room.id];
      const settings = {...entry.settings, language: localization.resolveCardLanguage(
        this.config.language, entry.settings.language, this._hass?.language)};
      usedLanguages.add(settings.language);
      const status = this.manualControlStatus(room.id, entry, settings);
      const indicator = this.manualIndicator(item.label, 'heat', control, status, settings);
      expirations.push(control?.session?.ends, control?.schedule?.deadline);
      const tooltip = indicator.pending
        ? `<span class="schedule-tooltip" role="tooltip" id="heating-schedule-${index}">${esc(indicator.detail)}</span>` : '';
      const description = indicator.pending
        ? `aria-describedby="heating-schedule-${index}"` : `title="${esc(indicator.detail)}"`;
      const available = control?.modes.includes('heat') && !indicator.disabled;
      return `<div class="room-tile">
        <button class="room-button" type="button" data-room-ref="${esc(ref)}"
          data-manual-id="${esc(room.id)}" data-manual-mode="heat"
          ${description} ${available ? '' : 'disabled'}>
          <span class="heat-icon${indicator.className}" aria-hidden="true">${indicator.icon}</span>
          <span class="name">${esc(item.label)}</span>
        </button>${tooltip}
      </div>`;
    }).join('');

    // Automatic language may differ across integrations.
    for (const code of usedLanguages) {
      if (code !== language && !localization.ready(code) && !this.languageRequests?.has(code)) {
        this.languageRequests ??= new Set();
        this.languageRequests.add(code);
        localization.load(code).then(() => {
          this.languageRequests.delete(code);
          if (this.connected) this.render();
        });
      }
    }
    if (this.connected) {
      clearTimeout(this.indicatorTimer);
      const now = Date.now();
      const delay = Math.min(...expirations.map(time => time * 1000 - now).filter(delay => delay > 0));
      if (delay < 60000) this.indicatorTimer = setTimeout(() => this.render(), delay + 10);
    }
    let example = '';
    if (!this.config.rooms.length) {
      const { icon } = this.manualIndicator('', 'heat', null, {}, { language });
      // The picker centers previews beside taller cards. Let the empty card
      // fill that space so the example stays visible near the picker heading.
      example = `<style>:host{align-self:stretch}</style><div class="buttons example">
        <div class="room-tile">
          <button class="room-button" type="button" disabled>
            <span class="heat-icon" aria-hidden="true">${icon}</span>
            <span class="name">${esc(t('Room'))}</span>
          </button>
        </div>
      </div>`;
    }
    const html = `<style>${cardStyle}</style>${heading}${example}${message
      ? `<div class="message" role="status">${esc(message)}</div>`
      : `<div class="buttons">${buttons}</div>`}`;
    if (html === this.rendered) return;
    const focusedRef = this.shadowRoot.activeElement?.dataset.roomRef;
    this.shadowRoot.innerHTML = this.rendered = html;
    if (focusedRef) {
      [...this.shadowRoot.querySelectorAll('[data-room-ref]')]
        .find(button => button.dataset.roomRef === focusedRef)?.focus({ preventScroll: true });
    }
  }
}

const editorStyle = `
  :host{position:relative;display:block;padding-block-end:8px;color:var(--primary-text-color,#213547);font:14px system-ui}
  p{margin:0 0 12px;line-height:1.5;color:var(--secondary-text-color,#526b75)}
  label{display:grid;gap:8px;margin:14px 0 0}
  ha-form{display:block}
  select{box-sizing:border-box;width:100%;min-height:42px;font:inherit;color:inherit;background:var(--card-background-color,#fff);border:1px solid var(--divider-color,#bccbd0);border-radius:6px;padding:8px 12px}
  .room-select{position:relative}
  .room-select select{appearance:none;padding-inline:12px 36px}
  .room-select svg{position:absolute;inset-inline-end:13px;top:50%;transform:translateY(-50%);width:14px;height:14px;pointer-events:none}
  :focus-visible{outline:2px solid var(--primary-color,#007f8b);outline-offset:2px}
  ol{list-style:none;display:grid;gap:6px;padding:0;margin:12px 0 0}
  li{display:grid;grid-template-columns:36px minmax(0,1fr) 36px;align-items:center;gap:4px;min-height:42px;border:1px solid var(--divider-color,#bccbd0);border-radius:7px;background:var(--card-background-color,#fff);transition:transform 160ms ease}
  li:only-child{grid-template-columns:minmax(0,1fr) 36px;padding-inline-start:12px}
  li span{overflow-wrap:anywhere}
  li button,.drag-handle{width:32px;height:34px;display:grid;place-items:center;border:0;border-radius:5px;background:transparent;color:inherit;font:20px system-ui}
  li button{cursor:pointer}
  li button:hover{background:color-mix(in srgb,currentColor 9%,transparent)}
  .drag-handle{cursor:grab;touch-action:none}
  .drag-handle[hidden]{display:none}
  .drag-handle:active{cursor:grabbing}
  .drag-handle svg{width:17px;height:17px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;pointer-events:none}
  li.dragging{background:color-mix(in srgb,var(--primary-color,#007f8b) 10%,var(--card-background-color,#fff));border:1px dashed var(--primary-color,#007f8b)}
  li.dragging>*{visibility:hidden}
  .drag-preview{position:absolute;z-index:100;box-sizing:border-box;top:0;left:0;pointer-events:none;box-shadow:0 6px 18px #0003;border-color:var(--primary-color,#007f8b);transition:none}
  .sort-hint{font-size:13px;margin:8px 0 0}
  @media(prefers-reduced-motion:reduce){li{transition:none}}
`;

class ManualHeatingEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this.entries = [];
    this.shadowRoot.addEventListener('change', event => {
      const ref = event.target.value;
      if (event.target.name !== 'room' || !this.rooms.has(ref) || this.config.rooms.includes(ref)) return;
      const config = { ...this.config, rooms: [...this.config.rooms, ref] };
      this.update({ rooms: orderedRooms(config, this.rooms) });
      this.render();
    });
    this.shadowRoot.addEventListener('click', event => {
      const button = event.target.closest?.('[data-remove-room]');
      if (!button) return;
      const ref = button.closest('[data-room-row]').dataset.roomRow;
      this.update({ rooms: this.config.rooms.filter(room => room !== ref) });
      this.render();
      this.shadowRoot.querySelector('select')?.focus();
    });
    this.shadowRoot.addEventListener('pointerdown', event => this.startDrag(event));
    this.shadowRoot.addEventListener('pointermove', event => this.moveDrag(event));
    this.shadowRoot.addEventListener('pointerup', event => this.finishDrag(event, true));
    this.shadowRoot.addEventListener('pointercancel', event => this.finishDrag(event, false));
    this.shadowRoot.addEventListener('lostpointercapture', event => this.finishDrag(event, false));
  }

  setConfig(config) {
    this.config = cardConfig(config);
    this.render();
  }

  set hass(value) {
    const languageChanged = this._hass?.language !== value?.language;
    const changed = this.hassConnection !== value?.connection ||
      this.isAdmin !== value?.user?.is_admin;
    this._hass = value;
    const form = this.shadowRoot.querySelector('ha-form');
    if (form) form.hass = value;
    if (changed) {
      this.hassConnection = value?.connection;
      this.isAdmin = value?.user?.is_admin;
      this.entries = [];
      this.request = null;
      this.error = false;
      this.loadRooms();
    }
    if (changed || languageChanged) this.render();
  }

  async loadRooms() {
    if (!this.isAdmin || !this._hass?.callWS) return;
    const request = this._hass.callWS({ type: endpoint });
    this.request = request;
    try {
      const { entries } = await request;
      if (this.request === request) this.entries = entries;
    } catch {
      if (this.request === request) this.error = true;
    } finally {
      if (this.request === request) {
        this.request = null;
        this.render();
      }
    }
  }

  update(patch) {
    this.config = { ...this.config, ...patch };
    this.dispatchEvent(new CustomEvent('config-changed', {
      detail: { config: this.config }, bubbles: true, composed: true
    }));
  }

  render() {
    if (!this.config || this.drag) return;
    const language = localization.resolveCardLanguage(this.config.language, this.entries[0]?.language, this._hass?.language);
    localization.watch(this, language);
    const t = key => esc(localization.cardText(key, language));
    this.rooms = cardRooms(this.entries, language);
    const selected = orderedRooms(this.config, this.rooms);
    const unselected = [...this.rooms.values()].filter(item => !selected.includes(item.ref));
    const error = this.error ? t('Unable to load ThermalPilot data.')
      : this._hass && !this.isAdmin ? t('Manual heating requires a Home Assistant administrator.') : '';
    const rows = selected.map(ref => {
      const name = this.rooms.get(ref)?.label;
      const label = name ? esc(name) : t('Room unavailable');
      return `<li data-room-row="${esc(ref)}">
        <span class="drag-handle" aria-hidden="true" ${selected.length < 2 ? 'hidden' : ''}>
          <svg viewBox="0 0 20 20"><path d="M4 7h12M4 13h12"/></svg>
        </span>
        <span>${label}</span>
        <button type="button" data-remove-room aria-label="${t('Remove room')} · ${label}">×</button>
      </li>`;
    }).join('');
    let form = this.shadowRoot.querySelector('ha-form');
    if (!form) {
      this.shadowRoot.innerHTML = `<style>${editorStyle}</style><p class="description"></p><ha-form></ha-form><div class="room-fields"></div>`;
      form = this.shadowRoot.querySelector('ha-form');
      form.addEventListener('value-changed', event => {
        event.stopPropagation();
        const title = event.detail.value.title ?? '';
        const language = event.detail.value.language || 'auto';
        if (title === (this.config.title ?? '') && language === (this.config.language ?? 'auto')) return;
        form.data = {title, language};
        this.update({title, language});
        this.render();
      });
    }
    form.hass = this._hass;
    localization.configureCardAppearance(form, this.config, language);
    this.shadowRoot.querySelector('.description').textContent = localization.cardText(
      'Open manual heating for each selected room to start heating now or schedule it for later.', language);
    const html = `
      <ol aria-label="${t('Selected rooms')}">${rows}</ol>
      ${selected.length > 1 ? `<p class="sort-hint">${t('Drag the handles to reorder rooms.')}</p>` : ''}
      <label>${t('Add room')}<span class="room-select">
        <select name="room" ${unselected.length ? '' : 'disabled'}>
          <option value="">${t('Select room')}</option>
          ${unselected.map(({ ref, label }) => `<option value="${esc(ref)}">${esc(label)}</option>`).join('')}
        </select>
        <svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="m4 6 4 4 4-4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>
      </span></label>${error ? `<p role="status">${error}</p>` : ''}`;
    if (html !== this.rendered) {
      this.shadowRoot.querySelector('.room-fields').innerHTML = this.rendered = html;
    }
  }

  startDrag(event) {
    const handle = event.target.closest?.('.drag-handle');
    if (!handle || event.button !== 0 || this.drag || this.config.rooms.length < 2) return;
    const row = handle.closest('li');
    const list = row.parentElement;
    const rows = [...list.children];
    const listTop = list.getBoundingClientRect().top;
    const rects = rows.map(element => {
      const { top, height, width, left } = element.getBoundingClientRect();
      return { top: top - listTop, height, width, left };
    });
    const from = rows.indexOf(row);
    this.drag = {
      row, list, rows, rects, from, index: from, pointer: event.pointerId,
      startY: event.clientY, offset: event.clientY - listTop - rects[from].top,
      gap: rects[1].top - rects[0].height
    };
    handle.setPointerCapture(event.pointerId);
  }

  moveDrag(event) {
    const drag = this.drag;
    if (event.pointerId !== drag?.pointer) return;
    const dragged = drag.rects[drag.from];
    if (!drag.ghost) {
      if (Math.abs(event.clientY - drag.startY) < 4) return;
      drag.ghost = drag.row.cloneNode(true);
      drag.ghost.removeAttribute('data-room-row');
      drag.ghost.className = 'drag-preview';
      drag.ghost.inert = true;
      drag.ghost.setAttribute('aria-hidden', 'true');
      drag.ghost.style.width = `${dragged.width}px`;
      drag.ghost.style.height = `${dragged.height}px`;
      this.shadowRoot.append(drag.ghost);
      drag.row.classList.add('dragging');
    }
    const top = event.clientY - drag.offset;
    const editor = this.getBoundingClientRect();
    drag.ghost.style.transform = `translate(${dragged.left - editor.left}px,${top - editor.top}px)`;
    const center = top - drag.list.getBoundingClientRect().top + dragged.height / 2;
    const midpoint = index => drag.rects[index].top + drag.rects[index].height / 2;
    let index = drag.from;
    while (index > 0 && center < midpoint(index - 1)) index--;
    while (index < drag.rows.length - 1 && center > midpoint(index + 1)) index++;
    if (index === drag.index) return;
    drag.index = index;
    // Keep the real handle mounted so it retains pointer capture until drop.
    const order = drag.rows.map((_, position) => position);
    order.splice(drag.from, 1);
    order.splice(index, 0, drag.from);
    let rowTop = 0;
    for (const position of order) {
      const rect = drag.rects[position];
      drag.rows[position].style.transform = `translateY(${rowTop - rect.top}px)`;
      rowTop += rect.height + drag.gap;
    }
  }

  finishDrag(event, commit) {
    const drag = this.drag;
    if (event.pointerId !== drag?.pointer) return;
    this.drag = null;
    drag.ghost?.remove();
    for (const row of drag.rows) {
      row.classList.remove('dragging');
      row.style.transform = '';
    }
    if (commit && drag.ghost && drag.index !== drag.from) {
      const rooms = drag.rows.map(row => row.dataset.roomRow);
      rooms.splice(drag.from, 1);
      rooms.splice(drag.index, 0, drag.row.dataset.roomRow);
      this.update({ rooms, custom_order: true });
    }
    this.render();
  }
}

if (!customElements.get(cardType)) customElements.define(cardType, ManualHeatingCard);
if (!customElements.get(cardType + '-editor')) customElements.define(cardType + '-editor', ManualHeatingEditor);
globalThis.customCards ??= [];
if (!globalThis.customCards.some(card => card.type === cardType)) {
  globalThis.customCards.push({
    type: cardType,
    name: 'ThermalPilot manual heating',
    description: 'Start or schedule manual heating for selected ThermalPilot rooms.',
    preview: true
  });
}
