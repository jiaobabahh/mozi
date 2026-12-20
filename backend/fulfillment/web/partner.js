import {button,el,time,pager,etaText,waitTime} from './workspace-ui.js?v=3';
import {carrierTickets} from './fleet-state.js';
import {queueGuide,orderStep,deviceGuide} from './partner-flow.js';

const $ = id => document.getElementById(id);
const titles = {merchant:'门店接单',station:'站点交接',carrier:'配送任务'};
const paths = {
  pending:'M6 4h12v17l-3-2-3 2-3-2-3 2zM9 9h6m-6 4h4',
  preparing:'M2 17h20M4 17a8 8 0 0 1 16 0M12 9V6m-1 0h2M4 20h16',
  queued:'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5m-9 5v10M8 5l9 5',
  out:'M3 10l18-7-7 18-3-8zM11 13 21 3',
  reserved:'M4 5h16v16H4zM4 10h16M8 3v4m8-4v4m-8 8h3',
  finished:'M3 5v5h5m-5 0a9 9 0 1 1 2 8M12 7v5l4 2',
  arrived:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  ready:'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h2v2h4v4m-6 0h1',
  incoming:'M12 22s8-7 8-12a8 8 0 1 0-16 0c0 5 8 12 8 12Zm-3-12a3 3 0 1 0 6 0 3 3 0 1 0-6 0',
  all:'M6 6h12v15H6zM9 6V3h6v3M9 13l2 2 4-5',
  refresh:'M21 4v6h-6M3 20v-6h6m12-4A9 9 0 0 0 4 8m-1 6a9 9 0 0 0 17 2',
  empty:'M3 13l4-8h10l4 8v6H3zM3 13h6l1 2h4l1-2h6'
};
function icon(name){
  const ns='http://www.w3.org/2000/svg';
  const svg=document.createElementNS(ns,'svg'),path=document.createElementNS(ns,'path');
  svg.setAttribute('viewBox','0 0 24 24');
  svg.setAttribute('aria-hidden','true');
  svg.setAttribute('class','desktop icon');
  path.setAttribute('d',paths[name]);
  svg.append(path);
  return svg;
}

function orderRow(order, role, act, labels) {
  const row = el('article',null,'ticket');
  row.classList.toggle('attention',!!(order.hint || order.secondHint));
  const clock = el('div',null,'wait');
  clock.append(el('strong',order.label),el('time',null,'elapsed'));
  const details = el('div',null,'details');
  const route=order.store+' → '+order.station;
  details.append(el('h3',order.item),el('p',route,'compact'),
    el('small',order.id+'　'+(order.device || '')));
  const delivery=el('div',null,'desktop delivery');
  delivery.append(el('p',route));
  if (order.scheduled) details.append(el('p','预约 '+time(order.scheduled)));
  if(order.companion){
    details.append(el('p','同趟合送　'+(order.secondItem||'另一份餐品')),el('small',order.companion.id));
  }
  details.append(el('p',null,'compact forecast'));
  delivery.append(el('small',null,'forecast'));
  const actions = el('div',null,'actions');
  for (const key of order.actions) {
    const both=order.companion && ['load','arrive'].includes(key);
    actions.append(button(labels[key]+(both?'（2 单）':''),()=>act(order,key),key!=='reject'));
  }
  const step=orderStep(order,role);
  if(step) actions.append(el('small',step,'desktop'));
  row.append(clock,details,delivery,actions);
  for(const note of new Set([order.hint,order.secondHint,order.reason])){
    if(note)row.append(el('p',note,'warn issue'));
  }
  return row;
}

function deviceRow(d, report, labels) {
  const row = el('div',null,'device'), info = el('div'), actions=el('div',null,'actions');
  const title=el('h3',d.id+' · '+d.carrier+' · '+(d.online?'在线':'离线'));
  title.append(el('span',deviceGuide(d),'desktop '+(d.online && d.telemetry_fresh && !d.blocked?'':'warn')));
  info.append(title,el('small','心跳 '+time(d.heartbeat)+'　位置 '+time(d.position_at)));
  if (d.order_id) info.append(el('p','当前订单 '+d.order_ids.join('、')));
  if (d.charge_station) info.append(el('p',d.charge_station+' · '+d.blocked+' · 充电结束后请上报最新状态','compact'));
  if (d.battery!=null){
    info.append(el('p','电量 '+d.battery+'% · 最大载荷 '+d.max_payload_g+' g · '+(d.charging?'充电中':'未充电')),
      el('small','状态 '+time(d.telemetry_at)+(d.telemetry_fresh||d.manually_offline?'':' · 请重新上报')));
  }else if(!d.manually_offline)info.append(el('p','上报完整状态后，设备可参与智能推荐。','muted'));
  const choices=d.online ? ['telemetry','heartbeat','position','offline'] : d.manually_offline ? ['online'] : ['online','telemetry','position'];
  for (const key of choices) {
    const label=key==='position'&&!d.order_id?'更新位置时间':labels[key];
    actions.append(button(label,()=>report(d,key),key==='online'||(key==='telemetry'&&d.online)));
  }
  row.append(info,actions);
  return row;
}

// Keep unchanged controls attached to the DOM, including focus and keyboard position.
function reconcile(host, items, make, update) {
  const old = new Map(Array.from(host.children, node=>[node.dataset.key,node]));
  const keep = new Set(items.map(item=>item.id));
  for (const [id,node] of old) if (!keep.has(id)) node.remove();
  items.forEach((item,index)=>{
    let node = old.get(item.id);
    // ETA can move on every poll. It is rendered in place and never sent with an action.
    const signature=JSON.stringify(item,(key,value)=>key==='eta'?undefined:value);
    if (!node || node.dataset.signature!==signature) {
      const next=make(item);
      next.dataset.key=item.id;
      next.dataset.signature=signature;
      if (node) node.replaceWith(next);
      node=next;
    }
    if (host.children[index]!==node) host.insertBefore(node,host.children[index] || null);
    update?.(node,item);
  });
}

export function createPartnerDesk({act,report,labels,refresh}) {
  let selected='current', page=1, lastPage='', jump=false, stamp='';
  const groups=new Map();
  const tabs=$('tabs'), list=$('tickets'), reload=$('refresh'), desk=$('workspace');
  const nextTask=$('next-task'), empty=$('empty').querySelector('p');
  empty.before(icon('empty'));
  reload.prepend(icon('refresh'));
  reload.onclick=()=>request();
  const query=()=>new URLSearchParams({screen:'tasks',phase:selected,page});
  function sync(state) {
    const busy=state==='loading', failed=state==='stale';
    document.body.dataset.sync=state;
    desk.setAttribute('aria-busy',String(busy));
    reload.disabled=busy;
    reload.lastChild.textContent=busy?'刷新中':failed?'重试':'刷新';
    $('as-of').textContent=failed?(stamp?'上次同步 '+stamp:'同步中断'):busy?'正在同步':'同步于 '+stamp;
    // Preserve disabled pagination boundaries across retries and replaced rows.
    if(state==='live'){
      for(const node of desk.querySelectorAll('[data-paused]')){
        node.disabled=false;
        delete node.dataset.paused;
      }
    }else{
      for(const node of desk.querySelectorAll('button:enabled')){
        node.disabled=true;
        node.dataset.paused='';
      }
    }
  }
  function request(){
    sync('loading');
    refresh();
  }
  function choose(key, next=1) {
    selected=key;
    page=next;
    jump=true;
    request();
  }
  function render(model) {
    desk.hidden=false;
    document.body.dataset.role=model.role;
    $('heading').textContent=titles[model.role];
    $('scope').textContent=model.scope||model.role_label;
    $('identity').textContent=model.name+' · '+model.role_label;
    stamp=new Date(model.as_of*1000).toLocaleTimeString('zh-CN',{hour12:false});
    if (model.devices) {
      $('devices').hidden=false;
      reconcile($('devices'),model.devices,d=>deviceRow(d,report,labels));
    }
    for (const tab of model.tabs) {
      if (!groups.has(tab.id)) {
        const node=button('',()=>choose(tab.id)), count=el('span');
        node.append(icon(tab.id),document.createTextNode(tab.title),count);
        tabs.append(node);
        groups.set(tab.id,{node,count});
      }
      const {node,count}=groups.get(tab.id);
      node.setAttribute('aria-pressed',String(model.tab===tab.id));
      count.textContent=tab.count;
    }
    const {active,next,tip}=queueGuide(model);
    $('queue-title').textContent=active.title;
    $('queue-total').textContent=active.count+' 单';
    $('instructions').textContent=tip;
    const archive=active.id==='finished';
    const rows=model.role==='carrier'?carrierTickets(model.orders):model.orders;
    reconcile(list,rows,o=>orderRow(o,model.role,act,labels),(node,o)=>{
      const age=node.querySelector('.elapsed');
      age.textContent=archive||o.stage==='reserved'?time(o.changed):waitTime(model.as_of,o.changed);
      age.title='最近更新 '+time(o.changed);
      age.classList.toggle('late',!!o.hint);
      const forecast=o.eta?etaText(o.eta)+' · 模拟预估':'';
      for(const line of node.querySelectorAll('.forecast')){
        line.hidden=!forecast;
        line.textContent=forecast;
        line.classList.toggle('warn',o.eta?.state!=='on_time');
      }
    });
    $('columns').hidden=rows.length===0;
    $('empty').hidden=rows.length>0;
    empty.textContent=archive?'暂无历史订单':active.id==='all'?'暂无配送任务':'暂无'+active.title+'订单';
    nextTask.hidden=!next;
    if(next){
      nextTask.textContent='查看'+next.title+'（'+next.count+' 单）';
      nextTask.onclick=()=>choose(next.id);
    }
    const signature=[active.id,model.page,model.total].join('/');
    page=model.page;
    if (signature!==lastPage) {
      lastPage=signature;
      pager($('pages'),model.total,page,model.page_size,n=>choose(active.id,n));
    }
    sync('live');
    if (jump) {
      jump=false;
      const start=matchMedia('(min-width:761px)').matches?desk:tabs;
      if (start.getBoundingClientRect().top<(start===desk?80:0)) start.scrollIntoView({block:'start'});
    }
  }
  function dispose(){
    reload.hidden=true;
    $('scope').textContent=$('as-of').textContent='';
    $('heading').textContent='协作工作台';
  }
  return {render,query,stale:()=>sync('stale'),dispose};
}
