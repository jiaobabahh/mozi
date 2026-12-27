import {api, locate, ready} from './shell.js';
import {renderScene, resetScene} from './scene.js';
import {clock} from './timeline.js';

const $=id=>document.getElementById(id);
const stage={
  pending:'待接单',preparing:'备餐中',queued:'待分配',assigned:'待接货',transit:'配送中',
  arrived:'待交接',ready:'待取餐',collected:'已取餐',rejected:'已拒单',cancelled:'已取消'
};
const method={shortest:'最短航程',nearest:'就近分配',distance_eta:'里程与时效'};
const states={READY:'待启动',RUNNING:'运行中',PAUSED:'已暂停',STOPPED:'已结束'};
const choices=new Map();
let focus=sessionStorage.getItem('mozi.platform.focus');
sessionStorage.removeItem('mozi.platform.focus');
let data=null, source=null, strategy='distance_eta', preview=null, lastSelection=null;
let loading=false, online=false, saving=false, timer=null, controller=null, serial=0, key=null;
let historySignature='', ordersSignature='';
let waypointSignature='';
const handoff=sessionStorage.getItem('mozi.platform.route');
sessionStorage.removeItem('mozi.platform.route');

function el(tag, text, cls='') {
  const node=document.createElement(tag);
  node.textContent=text;
  node.className=cls;
  return node;
}

function action(text, handler, cls='') {
  const button=el('button',text,cls);
  button.onclick=handler;
  return button;
}

function message(text='', warning=false, retry=null) {
  const note=$('plan-note');
  note.textContent=text;
  note.classList.toggle('warning',warning);
  if (retry) note.append(action('重新计算',retry,'link'));
}

function validateSelection() {
  if (!data || source!=='orders') return true;
  return [...choices].every(([id,version])=>
    data.orders.some(o=>o.id===id && o.version===version && !o.problem));
}

function selection() {
  const items=source==='orders'?[...choices].map(([id,version])=>({id,version})):[];
  const route=source==='route'?{pickup:$('pickup').value,dropoff:$('dropoff').value,grams:$('grams').valueAsNumber}:undefined;
  return {source,items,route,fleet_size:Number($('fleet-size').value),
    speed_mps:$('speed').valueAsNumber,deadline_minutes:$('deadline').valueAsNumber};
}

function currentPlan() {
  return preview?.plans.find(item=>item.method===strategy);
}

function updateSave() {
  const canSave=data?.role==='dispatch';
  $('save').hidden=!!data&&!canSave;
  $('save').disabled=!canSave||!online||!currentPlan()?.jobs.length||saving||!validateSelection();
  $('boundary').textContent=!data||canSave?'仅写入仿真库，业务订单和设备状态保持不变':
    '观察员可调整参数与预览，保存推演需调度员身份';
}

function renderMetrics() {
  window.dispatchEvent(new CustomEvent('mozi:view',{detail:{incidents:data.incidents,role:data.role}}));
  for (const [id,value] of Object.entries({
    backlog:data.backlog,queued:'待分配 '+data.queued,
    flight:data.in_flight+data.handover,handover:'待交接 '+data.handover,
    available:data.available,devices:'/ '+data.devices+' 架',incidents:data.incidents,
    used:data.stations.reduce((sum,s)=>sum+s.load,0),
    capacity:'/ '+data.stations.reduce((sum,s)=>sum+s.capacity,0)+' 位'
  })) $(id).textContent=value;
  $('incidents').parentElement.parentElement.classList.toggle('attention',data.incidents>0);
  $('order-count').textContent=data.active;
  $('orders').disabled=$('sample').disabled=false;
  $('sync').textContent='履约数据 · '+new Date(data.as_of*1000).toLocaleTimeString('zh-CN',{hour12:false});
}

function renderWaypoints(first) {
  const signature=JSON.stringify(data.waypoints);
  if (signature===waypointSignature||!data.waypoints) return false;
  const desired=first&&handoff?new URLSearchParams(handoff):null;
  for (const [id,points,label] of [['pickup',data.waypoints.stores,'禾田厨房'],['dropoff',data.waypoints.stations,'海棠站']]) {
    const control=$(id);
    const previous=control.value;
    const name=desired?.get(id)||label;
    control.replaceChildren();
    for(const item of points) control.add(new Option(item.name,item.ref));
    if(previous) control.value=previous;
    else if(desired) control.value=points.find(p=>p.name===name)?.ref||'';
    else control.value=(points.find(p=>p.name===name)||points[0])?.ref||'';
  }
  $('route').hidden=false;
  waypointSignature=signature;
  return true;
}

function reuse(entry) {
  if (saving || !online) return;
  const items=entry.sources.map(s=>data.orders.find(o=>o.id===s.id && !o.problem));
  const issues=entry.source==='orders' && (items.length!==entry.planned||items.some(o=>!o));
  if (issues) {
    $('connection-alert').textContent='部分原单已结束、缺少坐标或不在当前队列，无法整组复用。可从任务调度选择仍可推演的订单。';
    $('connection-alert').hidden=false;
    $('connection-alert').scrollIntoView({block:'center'});
    return;
  }
  if (entry.source==='orders') {
    focus=null;
    choices.clear();
    for (const item of items) choices.set(item.id,item.version);
  } else if (entry.route) {
    $('pickup').value=entry.route.pickup;
    $('dropoff').value=entry.route.dropoff;
    $('grams').value=entry.route.grams;
  }
  $('fleet-size').value=entry.fleet_size;
  $('speed').value=entry.speed_mps;
  $('deadline').value=entry.deadline_minutes;
  strategy=entry.method;
  setSource(entry.source);
  $('planning').scrollIntoView({block:'center'});
  $('fleet-size').focus({preventScroll:true});
}

function renderHistory(rows) {
  const signature=JSON.stringify(rows);
  if (historySignature===signature) return;
  historySignature=signature;
  const box=$('history');
  box.replaceChildren();
  if (!rows.length) {
    const empty=el('p','还没有联动记录。将方案在 SkyMind 中打开后，可以从这里继续运行或回看结果。');
    box.append(empty);
    return;
  }
  for (const entry of rows) {
    const row=el('article','','record');
    const date=new Date(entry.saved_at);
    const title=el('div','');
    title.append(el('b',entry.source==='sample'?'示例推演':entry.route?'自选航线':'订单快照'),
      el('small',date.toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})));
    const config=el('div','');
    config.append(el('span',method[entry.method]||entry.method),
      el('small',entry.fleet_size+' 架 · '+entry.planned+' 笔任务'));
    const progress=el('div','');
    const state=entry.end_reason==='COMPLETED'?'自然完成':entry.end_reason==='MANUAL'?'手动结束':states[entry.state];
    progress.append(el('span',state||entry.state,entry.state.toLowerCase()),
      el('small',clock(entry.time)+' · 已送达 '+entry.delivered+'/'+entry.order_count+
        (entry.failed?' · 失败 '+entry.failed:'')+(entry.late_delivered?' · 超时 '+entry.late_delivered:'')));
    const originals=el('div','','originals');
    if (entry.source==='sample') originals.textContent='独立示例';
    else if(entry.route) originals.textContent=entry.labels.length
      ? entry.labels[0].store+' → '+entry.labels[0].station+' · '+entry.route.grams+' g':'点位已变更';
    else if (!entry.sources.length) originals.textContent='原单不可用';
    else {
      const changed=entry.sources.filter(s=>s.changed).length;
      originals.append(el('span',changed?changed+' 笔原单已变更':'原单版本一致',changed?'warning':''));
      if (entry.sources.length===1) {
        const order=entry.sources[0];
        originals.append(action('定位原单 · '+stage[order.stage],()=>locate(order.id,entry.id),'link'));
      } else {
        const select=el('select','');
        select.setAttribute('aria-label','定位原单');
        select.add(new Option('选择原单',''));
        for (const o of entry.sources) select.add(new Option(o.id+' · '+stage[o.stage],o.id));
        select.onchange=()=>{ if(select.value) locate(select.value,entry.id); };
        originals.append(select);
      }
    }
    const open=el('a',entry.state==='STOPPED'?'查看结果 →':'打开推演 →');
    open.href='/sky#run='+entry.id;
    const actions=el('div','','record-actions');
    const again=action(entry.sources.some(o=>o.changed)?'按最新订单重算':'复用条件',()=>reuse(entry),'link');
    again.title='按当前订单和坐标重算，不改变本次记录';
    actions.append(again,open);
    row.append(title,config,progress,originals,actions);
    box.append(row);
  }
}

function renderChoices() {
  $('sample').setAttribute('aria-pressed',String(source==='sample'));
  $('route').setAttribute('aria-pressed',String(source==='route'));
  $('orders').setAttribute('aria-pressed',String(source==='orders'));
  const box=$('choices');
  const note=$('selection-note');
  const items=source==='orders'?data.orders:preview?.routes||[];
  box.replaceChildren();
  box.hidden=source==='route';
  $('route-fields').hidden=source!=='route';
  note.textContent='';
  if(source==='route') {
    const job=currentPlan()?.jobs[0];
    note.textContent=job?job.drone_id+' · 预计送达 '+clock(job.delivered_at)+' · 虚拟载重上限 3 kg':'只试算取送点与重量，虚拟载重上限 3 kg';
    return;
  }
  if (!items.length) {
    box.append(el('p',source==='orders'?'当前没有可推演的订单，可先使用示例任务。':'正在准备示例任务…'));
    return;
  }
  if (source==='orders') {
    note.textContent='已选 '+choices.size+' / 8 笔'+(data.active>items.length?' · 优先显示 '+items.length+' 笔':'');
    if (focus&&!items.some(o=>o.id===focus)) note.textContent='原单已离开可推演阶段，请选择其他订单。';
  }
  const current=currentPlan();
  const orderIds=[...choices.keys()];
  for (const [index,item] of items.entries()) {
    const sample=source==='sample';
    const row=el('div','','route-choice');
    const name=el(sample?'div':'label','');
    if (sample) name.append(el('small',String(index+1).padStart(2,'0'),'seq'));
    else {
      const check=el('input','');
      check.type='checkbox';
      check.value=item.id;
      check.checked=choices.has(item.id);
      check.disabled=!!item.problem||(!check.checked&&choices.size>=8);
      check.setAttribute('aria-label','选择订单 '+item.id);
      check.onchange=()=>{
        if (check.checked) choices.set(item.id,item.version);
        else choices.delete(item.id);
        recalculate();
        const next=[...box.querySelectorAll('input')].find(n=>n.value===item.id);
        next?.focus({preventScroll:true});
      };
      name.append(check);
    }
    const desc=el('span','');
    desc.append(el('b',item.store+' → '+item.station));
    if(!sample) {
      desc.append(el('small',item.id+' · '+stage[item.stage]+(item.priority?' · '+['','优先','紧急'][item.priority]:'')));
      desc.append(el('small',item.problem||item.readiness,item.problem?'warning':''));
    }
    name.append(desc);
    const n=sample?index:orderIds.indexOf(item.id);
    const label='任务-'+String(n+1).padStart(2,'0');
    const job=current?.jobs.find(j=>j.id===label);
    const rejected=current?.rejected.find(j=>j.id===label);
    const info=el('span',job?job.drone_id+' · '+clock(job.delivered_at):rejected?'未派出':item.grams?item.grams+' g':'—',
      rejected?'warning':'eta');
    info.title=job?'预计送达时间，分:秒':rejected?.reason||'包裹重量';
    row.append(name,info);
    if (!sample) row.append(action('原单',()=>locate(item.id),'link'));
    box.append(row);
  }
}

function renderPlans() {
  const plan=currentPlan();
  const panel=$('plans');
  panel.replaceChildren();
  for (const p of preview.plans) {
    const choice=action('',()=>{
      if(strategy===p.method) return;
      strategy=p.method;
      key=null;
      renderPlans();
      panel.querySelector('[aria-pressed="true"]')?.focus({preventScroll:true});
    },'columns');
    choice.setAttribute('aria-pressed',String(strategy===p.method));
    choice.append(el('span',method[p.method]),el('span',p.jobs.length+'/'+preview.routes.length),
      el('span',p.jobs.length?(p.total_distance_m/1000).toFixed(2)+' km':'—'),
      el('span',p.jobs.length?(p.average_delivery_seconds/60).toFixed(1)+' 分':'—'));
    panel.append(choice);
  }
  renderScene(preview,plan);
  renderChoices();
  if (plan.rejected.length) {
    const reasons=[...new Set(plan.rejected.map(r=>r.reason))].join('，');
    message(plan.rejected.length+' 笔'+reasons,true);
  } else {
    message('预计全部返航 '+clock(plan.makespan_seconds)+' · 任务行显示预计送达时间（分:秒）');
  }
  updateSave();
}
function clearPreview(text) {
  clearTimeout(timer);
  serial++;
  controller?.abort();
  preview=lastSelection=key=null;
  $('plans').replaceChildren();
  resetScene(text);
  message();
  updateSave();
}

function refreshVersions() {
  for (const id of choices.keys()) {
    const order=data.orders.find(o=>o.id===id);
    if (order&&!order.problem) choices.set(id,order.version);
    else choices.delete(id);
  }
  recalculate();
}

function recalculate(delay=0) {
  clearPreview('正在计算三种策略…');
  if (!data) return;
  renderChoices();
  if (!validateSelection()) {
    resetScene('所选订单已变化，旧方案已停用');
    message('订单已变更，重新计算将移除失效订单。',true,refreshVersions);
    return;
  }
  if (source==='orders'&&!choices.size) {
    resetScene(data.orders.length?'勾选订单，查看三维航线':'暂无业务订单，切换到示例任务即可预演');
    return;
  }
  if(source==='route'&&(!$('grams').checkValidity()||!$('pickup').value||!$('dropoff').value)) {
    resetScene('请完善自选航线');
    message('请选择有效的门店和取餐站，重量为 1–100000 克的整数。',true);
    return;
  }
  if (!$('speed').checkValidity()||!$('deadline').checkValidity()) {
    resetScene('请完善推演参数');
    message('速度为 5–25 m/s，时限为 1–180 分钟，均需填整数。',true);
    return;
  }
  const token=serial;
  const input=selection();
  timer=setTimeout(async()=>{
    controller=new AbortController();
    try {
      const result=await api('preview',input,controller.signal);
      if (token!==serial) return;
      preview=result;
      lastSelection=input;
      renderPlans();
    } catch(error) {
      if(token!==serial) return;
      clearPreview('推演暂不可用');
      message(error.message,true,()=>sync(true));
    }
  },delay);
}

function setSource(next) {
  if (!data||saving) return;
  source=next;
  recalculate();
}

async function sync(force=false) {
  if (loading||saving) return;
  loading=true;
  $('sync-button').disabled=true;
  try {
    const first=!data;
    const current=await api('snapshot'+(focus?'?focus='+encodeURIComponent(focus):''));
    const signature=JSON.stringify(current.orders);
    const changed=signature!==ordersSignature;
    data=current;
    online=true;
    $('sync').classList.remove('offline');
    $('connection-alert').hidden=true;
    renderMetrics();
    const waypointsChanged=renderWaypoints(first);
    renderHistory(current.history);
    if (first) {
      const usable=data.orders.filter(o=>!o.problem);
      if(focus) {
        const item=usable.find(o=>o.id===focus);
        if(item) choices.set(item.id,item.version);
      } else {
        for (const item of usable.slice(0,3)) choices.set(item.id,item.version);
      }
      setSource(handoff&&data.waypoints?'route':focus||choices.size?'orders':'sample');
    } else if (force||!validateSelection()||(source==='route'&&waypointsChanged)) {
      recalculate();
    } else if (source==='orders'&&changed) renderChoices();
    ordersSignature=signature;
    updateSave();
  } catch(error) {
    online=false;
    $('sync').textContent='同步中断';
    $('sync').classList.add('offline');
    $('connection-alert').hidden=false;
    $('connection-alert').textContent=(error.status===403?'当前身份无法访问运行中心':error.message)+
      (data?' · 当前显示上次快照，已暂停保存。':' · 请刷新重试。');
    updateSave();
  } finally {
    loading=false;
    $('sync-button').disabled=false;
  }
}

async function save() {
  if ($('save').disabled||saving||!lastSelection) return;
  if (JSON.stringify(selection())!==JSON.stringify(lastSelection)) return recalculate();
  saving=true;
  key??=crypto.randomUUID();
  const body={...lastSelection,request_id:key,strategy,revision:preview.revision};
  const planner=document.querySelector('.planner');
  planner.inert=true;
  $('save').textContent='正在保存推演…';
  updateSave();
  try {
    const result=await api('runs',body);
    location.assign('/sky#run='+result.id);
  } catch(error) {
    saving=false;
    planner.inert=false;
    $('save').textContent='在 SkyMind 中打开 →';
    if (error.status===409||error.status===422) {
      clearPreview('当前条件已变化');
      message(error.message,true,()=>sync(true));
      await sync();
    } else {
      message(error.message+' · 可用同一方案重试，或查看近期推演。',true);
      updateSave();
    }
  }
}

$('orders').onclick=()=>setSource('orders');
$('route').onclick=()=>setSource('route');
$('sample').onclick=()=>setSource('sample');
$('save').onclick=save;
$('fleet-size').onchange=()=>recalculate();
for (const id of ['speed','deadline','grams']) $(id).oninput=()=>recalculate(260);
for (const id of ['pickup','dropoff']) $(id).onchange=()=>recalculate();
$('sync-button').onclick=()=>sync(!preview);
if (await ready) {
  await sync();
  setInterval(()=>{ if(!document.hidden) sync(); },8000);
  document.addEventListener('visibilitychange',()=>{ if(!document.hidden) sync(); });
}
