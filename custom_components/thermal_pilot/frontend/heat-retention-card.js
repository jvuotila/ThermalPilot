await import(new URL(`./localization.js${new URL(import.meta.url).search}`, import.meta.url));
const {cardHeaderStyle} = await import(new URL(`./card-header.js${new URL(import.meta.url).search}`, import.meta.url));
/* Read-only ThermalPilot dashboard card. No thermostat or settings commands. */
(() => {
const tooltipInfoIcon='<svg class="status-info" viewBox="0 0 20 20" aria-hidden="true" focusable="false"><circle cx="10" cy="10" r="8"/><path d="M10 9v5"/><circle class="status-info-dot" cx="10" cy="6" r="1"/></svg>';
const optionalColumns=['loss_6h','drop_1c','cooling_speed'];
const labels={room:'Room',loss_6h:'6-hour loss',drop_1c:'1°C drop',cooling_speed:'Cooling speed'};
const constructionLabels={wooden_detached:'Wooden detached house',masonry_detached:'Masonry detached house',concrete_apartment:'Concrete-element apartment building',heavy_masonry_apartment:'Heavy masonry apartment building'};
const tpI18n=globalThis.__thermalPilotLocalization;
const cardLanguages=tpI18n.languageNames;
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function rating(value){
 if(!value?.updated||!Number.isFinite(value.hours_per_degree)||value.hours_per_degree<=0)return {level:'learning',label:'Learning',rank:null};
 const relative=Number.isFinite(value.reference_hours)&&value.reference_hours>0;
 const amount=relative?value.hours_per_degree/value.reference_hours:value.hours_per_degree;
 const rank=(relative?[.5,.8,1.25,2,Infinity]:[1,2,4,8,Infinity]).findIndex(limit=>amount<limit);
 const labels=['Very fast cooling','Fast cooling','Moderate cooling','Slow cooling','Very slow cooling'];
 // Only the relative scale describes proximity to a building-type reference.
 // Garages and rooms without that reference retain the absolute cooling label.
 if(relative)labels[2]='Close to reference';
 return {level:['very-fast','fast','moderate','slow','very-slow'][rank],label:labels[rank],rank};
}
function config(value){
 if(value.language!==undefined&&value.language!=='auto'&&!Object.hasOwn(cardLanguages,value.language))throw Error('Invalid card language.');
 if(value.title!==undefined&&typeof value.title!=='string')throw Error('title must be text.');
 if(value.columns!==undefined&&(!Array.isArray(value.columns)||value.columns.some(key=>!['room','model',...optionalColumns].includes(key))))throw Error('Invalid columns. Use loss_6h, drop_1c and cooling_speed.');
 if(value.sort_by!==undefined&&!['room',...optionalColumns].includes(value.sort_by))throw Error('Invalid sort_by.');
 if(value.sort_direction!==undefined&&!['asc','desc'].includes(value.sort_direction))throw Error('sort_direction must be asc or desc.');
 // Ignore the removed Model column in saved cards so existing dashboards still load.
 return {...value,columns:['room',...new Set((value.columns??optionalColumns).filter(key=>key!=='room'&&key!=='model'))]};
}
// Align the preview under its heading when the card picker centers shorter cards.
const styles=`[data-column="loss_6h"],[data-column="drop_1c"]{text-align:right;font-variant-numeric:tabular-nums}th[data-column="loss_6h"] button,th[data-column="drop_1c"] button{justify-content:flex-end;text-align:right;width:100%}th,td{vertical-align:middle}.status-info{display:inline-block;vertical-align:middle;width:14px;height:14px;margin-left:6px;fill:none;stroke:currentColor;stroke-width:1.5;stroke-linecap:round}.status-info-dot{fill:currentColor;stroke:none}.rating:focus-visible{outline:2px solid var(--primary-color,#087c85);outline-offset:2px}:host{display:block;align-self:start;min-width:0;container-type:inline-size;color:var(--primary-text-color,#213547)}ha-card{display:block;overflow:hidden;background:var(--ha-card-background,var(--card-background-color,#f5f9f8));border-radius:var(--ha-card-border-radius,12px);border:1px solid var(--ha-card-border-color,var(--divider-color,#d6dfe2));box-shadow:var(--ha-card-box-shadow,0 2px 5px #0000000a)}${cardHeaderStyle}.scroll,.empty{font:var(--paper-font-body1_-_font-size,14px) var(--paper-font-body1_-_font-family,system-ui)}.scroll{overflow-x:auto;padding:12px}table{width:100%;border-collapse:collapse;font:inherit;color:inherit}th,td{padding:10px 9px;text-align:left;border-bottom:1px solid var(--divider-color,#d6dfe2);white-space:nowrap}th{background:linear-gradient(#00857714,#00857714),var(--card-background-color,#f5f9f8);font-weight:600}tbody tr:nth-child(even){background:#0085770a}tbody tr.garage{background:linear-gradient(#91785e38,#91785e38),var(--card-background-color,#f5f9f8)}tbody tr:last-child td{border-bottom:0}button{font:inherit;color:inherit;font-weight:inherit;background:none;border:0;padding:0;cursor:pointer;display:inline-flex;gap:6px;align-items:center;text-align:left}button:focus-visible{outline:2px solid var(--primary-color,#087c85);outline-offset:4px}.rating{font-size:12px;font-weight:600;display:inline-block;padding:6px 18px 6px 9px;clip-path:polygon(0 0,calc(100% - 10px) 0,100% 50%,calc(100% - 10px) 100%,0 100%)}.very-fast{background:#f7d5da;color:#922030}.fast{background:#ffdfb0;color:#78410d}.moderate{background:#fff2ac;color:#685614}.slow{background:#dcedc6;color:#375421}.very-slow{background:#bce8cc;color:#1b5935}.learning{background:#e6ecee;color:#526b75;clip-path:none;border-radius:4px;padding-right:9px}.loss{display:inline-block;min-width:0;text-align:right}.bar{display:inline-block;width:60px;height:6px;background:#829aa320;border-radius:6px;margin-right:10px;vertical-align:middle;overflow:hidden}.bar i{display:block;height:100%;background:#438fa5;border-radius:6px}.empty{text-align:center;color:var(--secondary-text-color,#60737b);white-space:normal;padding:20px}`;
// HA's editor preview can be narrow even on a wide desktop screen. Base the
// compact table on the card width so selected columns remain visible there too.
const compactStyles=`@container(max-width:650px){
 ha-card{--compact-table-padding:8px;--compact-cell-padding:5px}
 .card-header{padding-inline-start:calc(var(--compact-table-padding) + var(--compact-cell-padding));text-align:start}
 .scroll{padding:var(--compact-table-padding)}
 table{table-layout:fixed;font-size:12px}
 th,td{padding:9px var(--compact-cell-padding);white-space:normal;overflow-wrap:anywhere}
 th button{width:100%;gap:3px;align-items:flex-start}
 th button span:first-child{min-width:0}
 th button span[aria-hidden]{flex-shrink:0}
 .bar{display:none}
 .rating{box-sizing:border-box;max-width:100%;padding:5px 6px;white-space:normal}
 .rating{clip-path:none;border-radius:4px}
 .status-info{margin-left:3px;width:12px;height:12px}
}`;
class RetentionCard extends HTMLElement{
 constructor(){super();this.attachShadow({mode:'open'});this._config=config({});this._sort={key:'room',direction:1};this._request=0;this._connected=false;}
 static getConfigElement(){return document.createElement('thermal-pilot-heat-retention-card-editor');}
 static getStubConfig(){return {columns:[...optionalColumns]};}
 setConfig(value){this._config=config(value);this._sort={key:value.sort_by||'room',direction:value.sort_direction==='desc'?-1:1};this._data=null;this._error=null;this._request++;this.render();this.refresh();}
 set hass(value){const changed=this._hass?.connection!==value?.connection,languageChanged=this._hass?.language!==value?.language;this._hass=value;if(changed||!this._data)this.refresh();else if(languageChanged)this.render();}
 connectedCallback(){this._connected=true;this.refresh();clearInterval(this._timer);this._timer=setInterval(()=>this.refresh(),60000);}
 disconnectedCallback(){this._connected=false;clearInterval(this._timer);this._request++;this._loading=false;}
 getCardSize(){return Math.max(2,Math.ceil(((this._data?.rooms?.length||1)*43+65+(this._config.title?.trim()?48:0))/50));}
 getGridOptions(){return {columns:12,min_columns:6};}
 t(text){const language=this._config.language&&this._config.language!=='auto'?this._config.language:this._data?.language||this._hass?.language||'en';return tpI18n.cardText(text,language);}
 async refresh(){
  if(!this._connected||!this._hass?.callWS||this._loading)return;
  this._loading=true;const request=++this._request;
  try{const data=await this._hass.callWS({type:'thermal_pilot/retention',...(this._config.entry_id?{entry_id:this._config.entry_id}:{})});if(request!==this._request)return;this._data=data;this._error=null;}
  catch(error){if(request!==this._request)return;this._error='Unable to load ThermalPilot data.';}
  finally{if(request===this._request){this._loading=false;this.render();}else if(this._connected){this._loading=false;this.refresh();}}
 }
 sortedRooms(){
  const language=this._config.language&&this._config.language!=='auto'?this._config.language:this._data?.language||this._hass?.language||'en';
  const names=(a,b)=>String(a.name||'').trim().localeCompare(String(b.name||'').trim(),language,{sensitivity:'base',numeric:true});
  const value=room=>{const v=room.heat_retention||{};if(!v.updated)return null;return this._sort.key==='loss_6h'?v.drop_6h:this._sort.key==='drop_1c'?v.hours_per_degree:rating(v).rank;};
  return [...(this._data?.rooms||[])].sort((a,b)=>{
   const group=Number(Boolean(a.is_garage))-Number(Boolean(b.is_garage));
   if(group)return group;
   if(this._sort.key==='room')return this._sort.direction*names(a,b);
   const av=value(a),bv=value(b);
   const validA=Number.isFinite(av),validB=Number.isFinite(bv);
   return Number(!validA)-Number(!validB)||(validA&&validB?this._sort.direction*(av-bv):0)||names(a,b);
  });
 }
 historyValue(room,metric,value){
  const entity=room.history_entities?.[metric];
  return entity?`<span data-retention-history="${esc(entity)}" role="button" tabindex="0" aria-label="${esc(room.name+': '+value)}" style="cursor:pointer;color:inherit">${value}</span>`:value;
 }
 cell(key,room,max){
  const v=room.heat_retention||{},badge=rating(v),number=value=>Number.isFinite(value)?value.toFixed(key==='loss_6h'?2:1):'—';
  if(key==='room')return esc(room.name);
  if((key==='loss_6h'||key==='drop_1c')&&badge.level==='learning')return '';
  if(key==='loss_6h')return `<span class="bar" aria-hidden="true"><i style="width:${Number.isFinite(v.drop_6h)?Math.max(0,Math.min(100,100*v.drop_6h/max)):0}%"></i></span><span class="loss">${this.historyValue(room,'drop_6h',number(v.drop_6h))}${Number.isFinite(v.drop_6h)?' °C':''}</span>`;
  if(key==='drop_1c')return `${this.historyValue(room,'hours_per_degree',number(v.hours_per_degree))}${Number.isFinite(v.hours_per_degree)?' '+esc(this.t('hours')):''}`;
  if(key==='cooling_speed'){
   let detail;
   if(badge.level==='learning'){
    detail=this.t('Waiting for learned heat-loss parameters.');
   }else if(Number.isFinite(v.reference_hours)&&v.reference_hours>0){
    const construction=this.t(constructionLabels[v.reference_type]||v.reference_type);
    const ratio=v.hours_per_degree/v.reference_hours;
    detail=this.t('Relative to construction reference:')+' '+construction+' · '+v.reference_hours.toFixed(1)+' h · '+ratio.toFixed(2)+'× '+this.t('reference cooling time')+'. '+this.t('Not an energy-efficiency or insulation class.');
   }else{
    detail=this.t('Provisional cooling-speed band for the reference test; not an energy-efficiency or insulation class.');
   }
   return `<span class="rating ${badge.level}" tabindex="0" title="${esc(detail)}">${esc(this.t(badge.label))}${tooltipInfoIcon}</span>`;
  }
  return '';
 }
 render(){
  tpI18n.watch(this,this._config.language&&this._config.language!=='auto'?this._config.language:this._data?.language||this._hass?.language||'en');
  if(!this.shadowRoot)return;
  // Home Assistant also uses the picker stub as the initial saved configuration.
  const inPicker=this.getRootNode().host?.localName==='hui-card-picker';
  const columns=inPicker?this._config.columns.filter(key=>key==='room'||key==='cooling_speed'):this._config.columns;
  const rooms=this.sortedRooms();
  const max=Math.max(.01,...rooms.map(room=>room.heat_retention?.updated&&Number.isFinite(room.heat_retention?.drop_6h)?room.heat_retention.drop_6h:0));
  const message=this._error||(this._data?.requires_selection?'Choose a ThermalPilot integration in the card settings.':!this._data?'Loading…':!this._data.entries?.length?'ThermalPilot is not loaded.':'No room estimates yet.');
  this.shadowRoot.innerHTML=`<style>${styles}${compactStyles}</style><ha-card>${this._config.title?.trim()?`<h1 class="card-header">${esc(this._config.title)}</h1>`:''}<div class="scroll"><table><thead><tr>${columns.map(key=>`<th scope="col" data-column="${key}" aria-sort="${this._sort.key===key?(this._sort.direction===1?'ascending':'descending'):'none'}"><button data-sort="${key}"><span>${esc(this.t(labels[key]))}</span><span aria-hidden="true">${this._sort.key===key?(this._sort.direction===1?'↑':'↓'):'↕'}</span></button></th>`).join('')}</tr></thead><tbody>${!this._error&&rooms.length?rooms.map(room=>`<tr class="${room.is_garage?'garage':''}">${columns.map(key=>`<td data-column="${key}">${this.cell(key,room,max)}</td>`).join('')}</tr>`).join(''):`<tr><td class="empty" colspan="${columns.length}">${esc(this.t(message))}</td></tr>`}</tbody></table></div></ha-card>`;
  this.shadowRoot.querySelectorAll('[data-retention-history]').forEach(value=>{
   const open=event=>{event.preventDefault();event.stopPropagation();this.dispatchEvent(new CustomEvent('hass-more-info',{detail:{entityId:value.dataset.retentionHistory},bubbles:true,composed:true}));};
   value.addEventListener('click',open);value.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' ')open(event);});
  });
  this.shadowRoot.querySelectorAll('[data-sort]').forEach(button=>button.addEventListener('click',()=>{const key=button.dataset.sort;this._sort={key,direction:this._sort.key===key?-this._sort.direction:1};this.render();this.shadowRoot.querySelector(`[data-sort="${key}"]`)?.focus({preventScroll:true});}));
 }
}
class RetentionEditor extends HTMLElement{
 constructor(){super();this.attachShadow({mode:'open'});this._entries=[];}
 setConfig(value){
  const next=config(value),previous=this._config;
  this._config=next;
  // Home Assistant echoes config-changed after each keystroke. Keep the live input.
  if(previous&&previous.title===next.title&&previous.entry_id===next.entry_id&&(previous.language||'auto')===(next.language||'auto')&&JSON.stringify(previous.columns)===JSON.stringify(next.columns))return;
  this.render();
 }
 set hass(value){this._hass=value;const form=this.shadowRoot.querySelector('ha-form');if(form)form.hass=value;if(!this._asked&&value?.callWS){this._asked=true;value.callWS({type:'thermal_pilot/retention'}).then(data=>{this._entries=data.entries||[];this._integrationLanguage=data.language;this.render();}).catch(()=>{});}}
 update(patch){this._config={...this._config,...patch};this.dispatchEvent(new CustomEvent('config-changed',{detail:{config:{...this._config,columns:this._config.columns.filter(key=>optionalColumns.includes(key))}},bubbles:true,composed:true}));}
 render(){
  if(!this._config)return;
  const language=this._config.language&&this._config.language!=='auto'?this._config.language:this._integrationLanguage||this._hass?.language||'en';
  const t=text=>tpI18n.cardText(text,language);
  tpI18n.watch(this,language);
  const schema=[
   {name:'title',selector:{text:{}}},
   ...(this._entries.length>1?[{name:'entry_id',selector:{select:{mode:'dropdown',options:[
    {value:'',label:t('Automatic (single integration)')},
    ...this._entries.map(entry=>({value:entry.entry_id,label:entry.title}))
   ]}}}]:[]),
   {name:'language',selector:{select:{mode:'dropdown',options:[
    {value:'auto',label:t('Use integration language')},
    ...Object.entries(cardLanguages).sort((a,b)=>a[1].localeCompare(b[1],'en')).map(([value,label])=>({value,label}))
   ]}}},
   {name:'columns',selector:{select:{multiple:true,mode:'list',options:
    optionalColumns.map(value=>({value,label:t(labels[value])}))
   }}}
  ];
  const fieldLabels={title:'Title (optional)',entry_id:'Integration',language:'Language',columns:'Visible columns'};
  const data={title:this._config.title||'',entry_id:this._config.entry_id||'',language:this._config.language||'auto',columns:this._config.columns.filter(key=>key!=='room')};
  // Keep the HA form mounted: rebuilding it during config echoes or a late
  // integration-list response would interrupt typing and close open menus.
  let form=this.shadowRoot.querySelector('ha-form');
  if(!form){
   this.shadowRoot.innerHTML='<style>:host{display:block;color:var(--primary-text-color)}ha-form{display:block}</style><ha-form></ha-form>';
   form=this.shadowRoot.querySelector('ha-form');
   form.addEventListener('value-changed',event=>{
    event.stopPropagation();
    const languageChanged=event.detail.value.language!==this._config.language;
    form.data=event.detail.value;
    this.update(event.detail.value);
    if(languageChanged)this.render();
   });
  }
  form.hass=this._hass;
  form.schema=schema;
  form.data=data;
  form.computeLabel=field=>t(fieldLabels[field.name]||field.name);
  form.computeHelper=field=>field.name==='columns'?`${t('Room')} (${t('required')})`:'';
 }
}
if(!customElements.get('thermal-pilot-heat-retention-card'))customElements.define('thermal-pilot-heat-retention-card',RetentionCard);
if(!customElements.get('thermal-pilot-heat-retention-card-editor'))customElements.define('thermal-pilot-heat-retention-card-editor',RetentionEditor);
globalThis.customCards=globalThis.customCards||[];
if(!globalThis.customCards.some(card=>card.type==='thermal-pilot-heat-retention-card'))globalThis.customCards.push({type:'thermal-pilot-heat-retention-card',name:'ThermalPilot heat retention',description:'Room heat-retention table with configurable columns.',preview:true});
})();
