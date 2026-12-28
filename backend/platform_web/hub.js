import {api, locate, ready} from './shell.js';
import {renderScene, resetScene} from './scene.js';
import {clock, deliveriesFor, poolLabel, tripFor} from './timeline.js';
import {dispatchPanel} from './decision.js';

const $=id=>document.getElementById(id);
const stage={
  pending:'待接单',preparing:'备餐中',queued:'待分配',assigned:'待接货',transit:'配送中',
  arrived:'待交接',ready:'待取餐',collected:'已取餐',rejected:'已拒单',cancelled:'已取消'
};
const method={shortest:'最短航程',nearest:'就近分配',distance_eta:'里程与时效'};
const dispatchMethod={shortest:'总里程最短',nearest:'就近取货',distance_eta:'尽早送达'};
const states={READY:'待启动',RUNNING:'运行中',PAUSED:'已暂停',STOPPED:'已结束'};
const choices=new Map();
const trials=new Map();
let focus=sessionStorage.getItem('mozi.platform.focus');
sessionStorage.removeItem('mozi.platform.focus');
let data=null, source=null, strategy='distance_eta', preview=null, lastSelection=null;
let loading=false, online=false, saving=false, timer=null, controller=null, serial=0, key=null;
let historySignature='', ordersSignature='';
let waypointSignature='';
const handoff=sessionStorage.getItem('mozi.platform.route');
sessionStorage.removeItem('mozi.platform.route');
let proposed=null;
try { proposed=JSON.parse(sessionStorage.getItem('mozi.platform.proposal')); } catch { /* discard a malformed draft */ }
sessionStorage.removeItem('mozi.platform.proposal');
const frozen=()=>data?.dispatch_snapshots&&(source==='orders'?$('mode').value==='snapshot':source==='route');
const continuous=()=>data?.continuous_dispatch&&source!=='route'&&$('mode').value==='continuous';
const businessFleet=()=>frozen()||(source==='orders'&&continuous());
const modes={sample:'sandbox',orders:'snapshot'};
const demoDefaults={fleet_size:1,speed_mps:14,deadline_minutes:45,initial_battery:43,release_interval:90};
const coordination={sample:false,orders:false};
const coordinated=()=>continuous()&&data.coordinated_dispatch&&coordination[source];
const groupDefaults={...demoDefaults,coordinated:true,fleet_size:2,initial_battery:80,release_interval:0};
const cityModes={sample:false,orders:false};
const cityMode=()=>coordinated()&&data.city_network&&cityModes[source];
const cityDefaults={...groupDefaults,city_network:true,fleet_size:3,initial_battery:85};
const fields={fleet_size:'fleet-size',speed_mps:'speed',deadline_minutes:'deadline',
  initial_battery:'initial-battery',release_interval:'release-interval'};
// Preserve the operator's normal inputs and the sample's longer deadline separately.
const presets={standard:{},sample:{...demoDefaults}};
let preset='standard';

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
  const items=source==='orders'?[...choices].map(([id,version])=>{
    const item={id,version};
    if(businessFleet()&&proposed?.id===id&&proposed.version===version)
      item.proposal={goal:proposed.goal,closed:proposed.closed};
    if(frozen()&&trials.get(id)?.version===version)item.trial_device=trials.get(id).device;
    return item;
  }):[];
  const route=source==='route'?{pickup:$('pickup').value,dropoff:$('dropoff').value,grams:$('grams').valueAsNumber}:undefined;
  const input={source,items,route,deadline_minutes:$('deadline').valueAsNumber};
  if(continuous())input.mode='continuous';
  else if(data.dispatch_snapshots)input.mode=frozen()?'snapshot':'sandbox';
  if(coordinated())input.coordinated=true;
  if(cityMode())input.city_network=true;
  if(!businessFleet())Object.assign(input,{fleet_size:Number($('fleet-size').value),speed_mps:$('speed').valueAsNumber});
  else if(route)input.corridor={goal:$('goal').value,closed:$('closed').value,battery:$('battery').valueAsNumber};
  if(continuous()&&source==='sample')Object.assign(input,{
    initial_battery:$('initial-battery').valueAsNumber,release_interval:$('release-interval').valueAsNumber
  });
  return input;
}

function currentPlan() {
  return preview?.plans.find(item=>item.method===strategy);
}

function updateSave() {
  const canSave=data?.role==='dispatch';
  $('save').hidden=!!data&&!canSave;
  $('save').disabled=!canSave||!online||!currentPlan()?.jobs.length||saving||!validateSelection();
  $('boundary').textContent=data&&!canSave?'观察员可调整参数与预览，保存推演需调度员身份':
    continuous()?'可在 SkyMind 追加仿真订单，不改变业务派单':
    frozen()?'只保存推演，不执行派单、改派或取消':'仅写入仿真库，业务订单和设备状态保持不变';
  if(data&&!data.dispatch_snapshots&&source!=='sample')
    $('boundary').textContent='当前服务仅支持虚拟试算。重新启动新版 MOZI 后可按调度快照推演。';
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
  if(desired?.has('goal')){
    for (const key of ['goal','closed','battery']) $(key).value=desired.get(key);
  }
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
  const initial=entry.sources.filter(s=>!s.synced);
  const items=initial.map(s=>data.orders.find(o=>o.id===s.id && !o.problem));
  const issues=entry.source==='orders' && (items.length!==entry.planned||items.some(o=>!o));
  if (issues) {
    $('connection-alert').textContent='部分原单已结束、缺少坐标或不在当前队列，无法整组复用。可从任务调度选择仍可推演的订单。';
    $('connection-alert').hidden=false;
    $('connection-alert').scrollIntoView({block:'center'});
    return;
  }
  if (entry.source==='orders') {
    proposed=null;
    trials.clear();
    for(const item of initial)if(!item.changed){
      if(item.proposal)proposed={id:item.id,version:item.version,...item.proposal};
      if(item.trial_device)trials.set(item.id,{device:item.trial_device,version:item.version});
    }
    focus=null;
    choices.clear();
    for (const item of items) choices.set(item.id,item.version);
  } else if (entry.route) {
    $('pickup').value=entry.route.pickup;
    $('dropoff').value=entry.route.dropoff;
    $('grams').value=entry.route.grams;
    for(const [key,val] of Object.entries(entry.corridor||{goal:'time',closed:'',battery:86})) $(key).value=val;
  }
  strategy=entry.method;
  setSource(entry.source,entry.mode||'sandbox',entry);
  $('planning').scrollIntoView({block:'center'});
  $(businessFleet()?'deadline':'fleet-size').focus({preventScroll:true});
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
    const rolling=entry.mode==='continuous';
    title.append(el('b',rolling?(entry.city_network?'城市航网':entry.coordinated?'协同调度':'连续调度')+(entry.source==='sample'?' · 示例':' · 订单'):
      entry.source==='sample'?'示例推演':entry.route?'自选航线':entry.mode==='snapshot'?'调度快照':'订单虚拟试算'),
      el('small',date.toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})));
    const config=el('div','');
    const stats=entry.coordination;
    config.append(el('span',entry.corridor?'单程通道':(entry.mode==='snapshot'?dispatchMethod:method)[entry.method]||entry.method),
      el('small',entry.fleet_size+' 架 · '+entry.planned+' 笔'+(rolling?'初始任务':'任务')));
    if(stats?.trips)config.append(el('small',stats.trips+' 趟 · 合送 '+stats.pooled_trips+' 趟 · 错峰 '+stats.staggered_trips+' 趟'));
    if(entry.optimization?.waves)config.append(el('small',entry.optimization.waves+' 轮 · 评估 '+
      entry.optimization.evaluated+' 个组合'+(entry.optimization.limited?' · 搜索受限':'')));
    if(stats?.manual||stats?.unresolved)config.append(el('small',[
      stats.manual?stats.manual+' 单转人工':'',stats.unresolved?stats.unresolved+' 趟需复核':''
    ].filter(Boolean).join(' · '),'warning'));
    const progress=el('div','');
    const state=entry.end_reason==='COMPLETED'?'自然完成':entry.end_reason==='MANUAL'?'手动结束':states[entry.state];
    progress.append(el('span',state||entry.state,entry.state.toLowerCase()),
      el('small',clock(entry.time)+' · 已送达 '+entry.delivered+'/'+(rolling?Math.max(entry.planned,entry.order_count):entry.order_count)+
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
        for (const o of entry.sources) select.add(new Option(o.id+' · '+stage[o.stage]+(o.synced?' · 运行中同步':''),o.id));
        select.onchange=()=>{ if(select.value) locate(select.value,entry.id); };
        originals.append(select);
      }
    }
    const open=el('a',entry.state==='STOPPED'?'查看结果 →':'打开推演 →');
    open.href='/sky#run='+entry.id;
    const actions=el('div','','record-actions');
    const again=action(entry.sources.some(o=>!o.synced&&o.changed)?'按最新订单重算':'复用条件',()=>reuse(entry),'link');
    again.title=rolling?'按初始任务重算，不含运行中追加或同步的订单':'按当前订单和坐标重算，不改变本次记录';
    if(entry.city_network)again.title+='，不复用临时封闭的航段';
    actions.append(again,open);
    row.append(title,config,progress,originals,actions);
    box.append(row);
  }
}

function renderChoices() {
  const fixed=!!businessFleet(), rolling=!!continuous(), demo=source==='sample'&&rolling;
  $('continuous-demo').hidden=!data.continuous_dispatch;
  $('coordinated-demo').hidden=!data.coordinated_dispatch;
  $('city-demo').hidden=!data.city_network;
  const activeDemo=demo&&(cityMode()?'city-demo':coordinated()?'coordinated-demo':'continuous-demo');
  for(const button of document.querySelectorAll('.demo-actions button')) {
    button.setAttribute('aria-pressed',String(button.id===activeDemo));
    button.title=button.id===activeDemo?'重置示例参数':button.id==='city-demo'?'3 架设备 · 6 笔订单 · 联合优化':button.textContent;
  }
  $('coord-toggle').hidden=!(rolling&&data.coordinated_dispatch);
  $('coordinated').checked=!!coordinated();
  $('city-toggle').hidden=!(rolling&&data.coordinated_dispatch&&data.city_network);
  $('city-network').checked=!!cityMode();
  $('mode-note').hidden=!$('coord-toggle').hidden;
  $('mode-row').hidden=source==='route'||(source==='sample'?!data.continuous_dispatch:!data.dispatch_snapshots);
  for(const option of $('mode').options) {
    option.hidden=option.disabled=(option.value==='snapshot'&&source!=='orders')||
      (option.value==='continuous'&&!data.continuous_dispatch);
  }
  $('mode-note').textContent=demo?'分批来单 · 返航后按需充电':rolling?'按上报状态接续，返航后再派单':
    fixed?'按设备上报、当前站位和原单期限':'独立机队 · 不参考业务余电和占用';
  $('corridor').hidden=!fixed||source!=='route';
  $('cycle-parameters').hidden=!demo;
  $('parameters').classList.toggle('fixed',fixed);
  for(const id of ['speed','fleet-size'])$(id).closest('label').hidden=fixed;
  $('parameters').dataset.hint=source==='orders'?'仅在原单无到站期限时使用，从下单或预约时刻起算。':'按所选通道测算飞行时间与耗电。';
  $('deadline').closest('label').firstChild.textContent=fixed&&source==='orders'?'备用时限':'送达时限';
  $('eta-label').textContent=rolling?'平均用时':fixed?'派出均时':'平均送达';
  document.querySelector('.comparison').hidden=fixed&&source==='route';
  $('sample').setAttribute('aria-pressed',String(source==='sample'));
  $('route').setAttribute('aria-pressed',String(source==='route'));
  $('orders').setAttribute('aria-pressed',String(source==='orders'));
  const box=$('choices');
  const citySample=source==='sample'&&!!preview?.continuous?.city_network;
  box.classList.toggle('city-manifest',citySample);
  const note=$('selection-note');
  const items=source==='orders'?data.orders:preview?.routes||[];
  box.replaceChildren();
  box.hidden=source==='route';
  $('route-fields').hidden=source!=='route';
  note.textContent='';
  if(source==='route') {
    const job=currentPlan()?.jobs[0];
    note.textContent=fixed?'':job?job.drone_id+' · 预计送达 '+clock(job.delivered_at)+' · 虚拟载重上限 3 kg':'只试算取送点与重量，虚拟载重上限 3 kg';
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
  const cycle=preview?.continuous;
  if(cycle) {
    note.textContent=[note.textContent,cycle.fleet_size+' 架',cycle.charging_slots+' 个充电位','右列为送达时刻'].filter(Boolean).join(' · ');
    if(preview.routes.some(r=>r.proposal)) {
      note.append(' · ',action('恢复原单通道',()=>{proposed=null;recalculate()},'link'));
    }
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
        else { choices.delete(item.id); trials.delete(item.id); }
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
    const selected=preview?.routes.find(r=>r.id===item.id);
    const label=selected?.task||'任务-'+String(n+1).padStart(2,'0');
    const job=tripFor(current,label);
    const delivery=job&&deliveriesFor(job).find(d=>d.id===label);
    const rejected=current?.rejected.find(j=>j.id===label);
    const device=cycle?.devices.find(d=>d.alias===job?.drone_id)?.device||
      preview?.decision?.matches[strategy].find(m=>m.task===label)?.device||job?.drone_id;
    if(cycle&&n>=0) {
      const release=cycle.releases.find(r=>r.task===label);
      const timing=[];
      if(sample&&release&&(!cycle.coordinated||cycle.release_interval>0))timing.push(clock(release.at)+' 来单');
      if(job)timing.push('第 '+job.round+' 趟');
      if(job?.separation_seconds>0)timing.push('错峰 '+Math.ceil(job.separation_seconds)+' 秒');
      else if(job)timing.push(clock(job.return_at)+' 返站');
      if(timing.length) {
        const detail=el('small',citySample?item.grams+' g':timing.join(' · '));
        if(citySample) detail.title=timing.join(' · ');
        if(job?.manifest?.length>1) {
          const partner=job.manifest.find(d=>d!==delivery);
          row.classList.add('pooled');
          const badge=el('span',poolLabel(job,label),'pool-tag');
          badge.title='与'+partner.id+' 同趟配送，共 '+job.payload_kg.toFixed(2)+' kg';
          detail.prepend(badge,' ');
        }
        desc.append(detail);
      }
      if(rejected)desc.append(el('small',rejected.reason,'warning'));
      if(job?.review_reason)desc.append(el('small',job.review_reason,'warning'));
      if(selected?.proposal)desc.append(el('small','含本次通道调整'));
    }
    const info=el('span',delivery?device+' · '+clock(delivery.delivered_at):rejected?'未派出':item.grams?item.grams+' g':'—',
      rejected?'warning':'eta');
    info.title=job?'预计送达时刻（分:秒）':rejected?.reason||'包裹重量';
    row.append(name,info);
    if (!sample) row.append(action('原单',()=>locate(item.id),'link'));
    box.append(row);
  }
}

function coordinationStats(stats) {
  const box=$('coord-summary');
  box.replaceChildren();
  box.hidden=!stats;
  if(!stats)return;
  const distance=stats.saved_m<1000?Math.round(stats.saved_m)+' m':(stats.saved_m/1000).toFixed(2)+' km';
  box.append(el('strong',stats.trips+' 趟 · 合送 '+stats.pooled_orders+' 单'),
    el('span',stats.pooled_trips?'比单送节省 '+distance:'暂无可合送任务'),
    el('span',stats.staggered_trips?'错峰 '+stats.staggered_trips+' 趟 · '+Math.ceil(stats.delay_seconds)+' 秒':
      stats.unresolved?'未错峰':'无需错峰'));
  if(stats.unresolved)box.append(el('span',stats.unresolved+' 趟在途任务需人工复核','warning'));
}

function networkStats(network,optimization) {
  const box=$('network-summary');
  box.replaceChildren();
  box.hidden=!network;
  if(!network)return;
  const header=el('div','','network-top');
  const count=el('strong',network.nodes.length+' 个节点 · '+network.edges.length+' 条航段');
  header.append(count,el('span','高度层 '+network.layers.join(' / ')+' m'));
  if(network.closed.length)header.append(el('span','封闭 '+network.closed.length+' 段','warning'));
  box.append(header);
  if(!optimization?.waves)return;
  const compare=el('div','','network-compare');
  const metric=(name,assigned,meters)=>el('span',name+' '+assigned+' 单 · '+(meters/1000).toFixed(2)+' km');
  compare.append(metric('全局优化',optimization.assigned,optimization.distance_m),
    metric('同轮贪心',optimization.greedy_assigned,optimization.greedy_distance_m));
  const search=el('div',optimization.waves+' 轮 · 评估 '+optimization.evaluated+' 个组合 · '+
    (optimization.limited?'搜索受限，未穷举':'未达搜索上限'),optimization.limited?'warning':'');
  search.title='每轮在相同可用机队和待派订单上比较，再汇总派单量与计划里程';
  box.append(compare,search);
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
    choice.append(el('span',(frozen()?dispatchMethod:method)[p.method]),el('span',(p.completed_count??p.jobs.length)+'/'+preview.routes.length),
      el('span',p.jobs.length?(p.total_distance_m/1000).toFixed(2)+' km':'—'),
      el('span',p.jobs.length?(p.average_delivery_seconds/60).toFixed(1)+' 分':'—'));
    panel.append(choice);
  }
  coordinationStats(plan.coordination);
  networkStats(preview.network,plan.optimization);
  renderScene(preview,plan);
  renderChoices();
  dispatchPanel(preview,strategy,()=>sync(true),()=>{proposed=null;recalculate()},(id,device)=>{
    if(device)trials.set(id,{device,version:choices.get(id)});
    else trials.delete(id);
    recalculate();
  });
  const identical=preview.decision&&preview.plans.every(p=>JSON.stringify(p.jobs)===JSON.stringify(plan.jobs));
  document.querySelector('.comparison').hidden=!!identical;
  if(preview.decision) {
    const late=preview.decision.matches[strategy].filter(row=>row.late_by>0).length;
    const note=[plan.rejected.length?plan.rejected.length+' 笔未派出':'',late?late+' 笔预计超时':''].filter(Boolean);
    const hint=source==='route'?'':identical?'三种策略结果一致，已合并展示。':'先保在途和已分配任务，再按优先级、下单时间分配。';
    message(note.join(' · ')||hint,!!note.length);
  } else if(preview.continuous) {
    const notes=[];
    const late=plan.jobs.flatMap(deliveriesFor).filter(j=>j.delivered_at>j.deadline_at).length;
    if(plan.jobs.length)notes.push('预计全部返站 '+clock(plan.makespan_seconds),'含充电 '+plan.jobs.filter(j=>j.charge_seconds>0).length+' 次');
    if(late)notes.push(late+' 笔预计超时');
    if(plan.rejected.length)notes.push(plan.rejected.length+' 笔未派出，请查看任务原因');
    message(notes.join(' · '),!!(late||plan.rejected.length));
  } else if (plan.rejected.length) {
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
  dispatchPanel(null);
  coordinationStats(null);
  networkStats(null);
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
  if (frozen()&&source==='route'&&!$('battery').checkValidity()){
    resetScene('请核对起始电量');
    message('模拟起始电量为 0–100 的整数。',true);
    return;
  }
  if (continuous()&&source==='sample'&&(!$('initial-battery').checkValidity()||!$('release-interval').checkValidity())) {
    resetScene('请核对电量和来单间隔');
    message('初始电量为 0–100%，来单间隔为 0–3600 秒，均需填整数。',true);
    return;
  }
  if ((!businessFleet()&&!$('speed').checkValidity())||!$('deadline').checkValidity()) {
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

function setSource(next,mode=modes[next],settings=null) {
  if (!data||saving) return;
  source=next;
  if(next!=='route') {
    modes[next]=mode;
    $('mode').value=mode;
    if(settings&&mode==='continuous') {
      coordination[next]=!!settings.coordinated;
      cityModes[next]=!!settings.city_network;
    }
  }
  const wanted=continuous()&&next==='sample'?'sample':'standard';
  if(wanted!==preset) {
    for(const [key,id] of Object.entries(fields))presets[preset][key]=$(id).value;
    preset=wanted;
    for(const [key,value] of Object.entries(presets[preset]))$(fields[key]).value=value;
  }
  if(settings)for(const [key,id] of Object.entries(fields)) {
    if(settings[key]==null||businessFleet()&&key!=='deadline_minutes')continue;
    $(id).value=settings[key];
  }
  if(frozen()&&source==='route')strategy='distance_eta';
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
    } else if (force||!validateSelection()||(source==='route'&&waypointsChanged)||
      (businessFleet()&&source==='orders'&&preview&&(changed||data.as_of-preview.as_of>=60))) {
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
  if(preview.decision||continuous()&&source==='orders')body.as_of=preview.as_of;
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
$('continuous-demo').onclick=()=>setSource('sample','continuous',demoDefaults);
$('coordinated-demo').onclick=()=>setSource('sample','continuous',groupDefaults);
$('city-demo').onclick=()=>setSource('sample','continuous',cityDefaults);
$('coordinated').onchange=()=>{
  coordination[source]=$('coordinated').checked;
  if(!coordination[source])cityModes[source]=false;
  recalculate();
};
$('city-network').onchange=()=>{
  cityModes[source]=$('city-network').checked;
  if(cityModes[source])coordination[source]=true;
  recalculate();
};
$('mode').onchange=()=>setSource(source,$('mode').value);
$('save').onclick=save;
$('fleet-size').onchange=()=>recalculate();
for (const id of ['speed','deadline','grams','battery','initial-battery','release-interval']) $(id).oninput=()=>recalculate(260);
for (const id of ['pickup','dropoff','goal','closed']) $(id).onchange=()=>recalculate();
$('sync-button').onclick=()=>sync(!preview||businessFleet());
if (await ready) {
  await sync();
  setInterval(()=>{ if(!document.hidden) sync(); },8000);
  document.addEventListener('visibilitychange',()=>{ if(!document.hidden) sync(); });
}
