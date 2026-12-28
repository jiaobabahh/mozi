import {forget, remember, requestJson, sessionRequest, sessionToken} from '/assets/session.js?v=4';

import {installFrame} from './frame.js';
import {installMapControls} from './map-controls.js';

const view = document.documentElement.dataset.platform;
const bar = installFrame(view);
installMapControls(view);

export function locate(id,runId=null) {
  sessionStorage.setItem('mozi.platform.locate',id);
  if (runId) sessionStorage.setItem('mozi.platform.review',runId);
  else sessionStorage.removeItem('mozi.platform.review');
  location.assign('/dispatch#tasks');
}

export async function api(path, data, signal) {
  const token = sessionToken();
  try {
    return await requestJson('/api/platform/'+path,{
      method:data?'POST':'GET', signal,
      headers:{Authorization:'Bearer '+token, 'Content-Type':'application/json'},
      body:data ? JSON.stringify(data) : undefined
    }, 25000);
  } catch(error) {
    if (error.status === 401 && token === sessionToken()) {
      forget();
      location.replace('/?roles');
    }
    throw error;
  }
}

async function authenticate() {
  let token = sessionToken();
  let account;
  try {
    if (!token) {
      account = await requestJson('/api/local/session',{
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name:'调度员'})
      });
      remember(account.session,true);
      // The two existing applications read their session synchronously on load.
      if (view !== 'hub') { location.reload(); return; }
    } else {
      account = await sessionRequest('GET',token);
    }
  } catch(error) {
    if ([401,403].includes(error.status)) {
      forget();
      location.replace('/?roles');
      return;
    }
    throw error;
  }
  if (account.portal!=='dispatch') {
    location.replace(account.portal === 'partner' ? '/partner' : '/?roles');
    return;
  }
  return account;
}

let signature='';
let sourceListener;
function syncSource({detail:linked}) {
  const panel = bar.querySelector('.mozi-context');
  const current = JSON.stringify([linked?.id,linked?.sources]);
  if (signature === current) return;
  signature=current;
  sourceListener?.abort();
  panel.replaceChildren();
  if (!linked) return;
  if (linked.source === 'sample'||linked.source==='route') {
    panel.textContent = linked.source==='route'?'自选航线':linked.city_network?'城市航网 · 示例':linked.coordinated?'协同调度 · 示例':
      linked.mode==='continuous'?'连续调度 · 示例':'示例推演';
    return;
  }
  if (!linked.sources.length) {
    panel.textContent = '原单已不可用';
    return;
  }
  const button = document.createElement('button');
  button.textContent = linked.sources.some(o=>o.changed) ? '原单已变更 · 查看' : '返回原单';
  if (linked.sources.length === 1) {
    button.onclick = () => locate(linked.sources[0].id,linked.id);
    panel.append(button);
  } else {
    const select = document.createElement('select');
    select.setAttribute('aria-label','选择要定位的原单');
    for (const item of linked.sources) select.add(new Option(item.id+(item.changed?' · 已变更':''),item.id));
    // The header may load before the simulation frame. Wait for SkyMind's
    // selected task and match by task ID, including duplicate routes.
    select.disabled = button.disabled = true;
    sourceListener = new AbortController();
    window.addEventListener('mozi:task',({detail})=>{
      if (detail?.runId !== linked.id) return;
      const item = linked.sources.find(source=>source.task===detail.task);
      select.value = item?.id || '';
      select.disabled = false;
      button.disabled = !item;
    }, {signal:sourceListener.signal});
    select.onchange = () => {
      const item = linked.sources.find(source=>source.id===select.value);
      if (item) window.dispatchEvent(new CustomEvent('mozi:select',{detail:{runId:linked.id,task:item.task}}));
    };
    button.onclick = () => locate(select.value,linked.id);
    panel.append(select,button);
  }
}

// Do not restore a previous identity or a frozen snapshot from the back/forward cache.
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
export const ready = authenticate().catch(error => {
  const panel = bar.querySelector('.mozi-context');
  const retry = document.createElement('button');
  retry.textContent='连接失败 · 重试';
  retry.title=error.message;
  retry.onclick=()=>location.reload();
  panel.replaceChildren(retry);
  return null;
});
// SkyMind has no fulfillment subscription. The current server returns the
// count with identity. Older live processes still serve the incident panel
// with its open_count. That panel excludes orders. Retain only the total.
async function incidentCount(signal) {
  const {incidents,role}=await api('session',null,signal);
  if (!signal.aborted && role) window.dispatchEvent(new CustomEvent('mozi:view',{detail:{role}}));
  if (Number.isInteger(incidents)) return incidents;
  if (incidents!==undefined || signal.aborted) return null;
  const panel=await requestJson('/api/workspace/dispatch?screen=incidents&compact=true&status=open',{
    signal,cache:'no-store',headers:{Authorization:'Bearer '+sessionToken()}
  });
  return Number.isInteger(panel.open_count)?panel.open_count:null;
}

function monitorIncidents() {
  let timer, request;
  function stop() {
    clearTimeout(timer);
    request?.abort();
  }
  async function update() {
    stop();
    if (document.hidden) return;
    request=new AbortController();
    const {signal}=request;
    let incidents=null;
    try { incidents=await incidentCount(signal); }
    catch { /* Navigation remains usable when the counter is offline. */ }
    if (signal.aborted) return;
    window.dispatchEvent(new CustomEvent('mozi:view',{detail:{incidents}}));
    timer=setTimeout(update,30000);
  }
  document.addEventListener('visibilitychange',update);
  window.addEventListener('pagehide',stop);
  update();
}
if (view === 'sky') {
  window.addEventListener('mozi:source',syncSource);
  ready.then(account=>{ if (account) monitorIncidents(); });
}
