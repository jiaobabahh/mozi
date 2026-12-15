import {button,el,time,pager,etaText} from './workspace-ui.js?v=2';
import {carrierTickets} from './fleet-state.js';

const $ = id => document.getElementById(id);
const titles = {merchant:'门店接单',station:'站点交接',carrier:'配送任务'};

function orderRow(order, act, labels) {
  const row = el('article',null,'ticket');
  const clock = el('div',null,'wait');
  clock.append(el('strong',order.label),el('time',null,'elapsed'));
  const details = el('div',null,'details');
  details.append(el('h3',order.item),el('p',order.store+' → '+order.station),
    el('small',order.id+'　'+(order.device || '')));
  if (order.scheduled) details.append(el('p','预约 '+time(order.scheduled)));
  if(order.companion){
    details.append(el('p','同趟合送　'+(order.secondItem||'另一份餐品')),el('small',order.companion.id));
    if(order.secondHint&&order.secondHint!==order.hint)details.append(el('p',order.secondHint,'warn'));
  }
  if (order.eta) details.append(el('p',etaText(order.eta)+' · 模拟预估',order.eta.state==='on_time'?'':'warn'));
  if (order.hint || order.reason) details.append(el('p',order.hint || order.reason,'warn'));
  const actions = el('div',null,'actions');
  for (const key of order.actions) {
    actions.append(button(labels[key]+(order.companion?'（2 单）':''),()=>act(order,key),key!=='reject'));
  }
  row.append(clock,details,actions);
  return row;
}

function deviceRow(d, report, labels) {
  const row = el('div',null,'device'), info = el('div'), actions=el('div',null,'actions');
  info.append(el('h3',d.id+' · '+d.carrier+' · '+(d.online?'在线':'离线')),
    el('small','心跳 '+time(d.heartbeat)+'　位置 '+time(d.position_at)));
  if (d.order_id) info.append(el('p','当前订单 '+d.order_ids.join('、')));
  if (d.charge_station) info.append(el('p',d.charge_station+' · '+d.blocked+' · 充电结束后请上报最新状态'));
  if (d.battery!=null){
    info.append(el('p','电量 '+d.battery+'% · 最大载荷 '+d.max_payload_g+' g · '+(d.charging?'充电中':'未充电')),
      el('small','状态 '+time(d.telemetry_at)+(d.telemetry_fresh?'':' · 请重新上报')));
  }else if(!d.manually_offline)info.append(el('p','上报完整状态后，设备可参与智能推荐。','muted'));
  const choices=d.online ? ['telemetry','heartbeat','position','offline'] : d.manually_offline ? ['online'] : ['online','telemetry','position'];
  for (const key of choices) {
    actions.append(button(labels[key],()=>report(d,key),key==='online'||(key==='telemetry'&&d.online)));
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
    const signature=JSON.stringify(item);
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
  let selected='current', page=1, lastPage='', jump=false;
  const groups=new Map();
  const tabs=$('tabs'), list=$('tickets');
  const query=()=>new URLSearchParams({screen:'tasks',phase:selected,page});
  function choose(key, next=1) {
    selected=key;
    page=next;
    jump=true;
    list.setAttribute('aria-busy','true');
    refresh();
  }
  function render(model) {
    list.removeAttribute('aria-busy');
    $('workspace').hidden=false;
    $('heading').textContent=titles[model.role];
    $('identity').textContent=model.name+' · '+model.role_label;
    $('as-of').textContent='同步于 '+new Date(model.as_of*1000).toLocaleTimeString('zh-CN',{hour12:false});
    if (model.devices) {
      $('devices').hidden=false;
      reconcile($('devices'),model.devices,d=>deviceRow(d,report,labels));
    }
    for (const tab of model.tabs) {
      if (!groups.has(tab.id)) {
        const node=button('',()=>choose(tab.id)), count=el('span');
        node.append(document.createTextNode(tab.title),count);
        tabs.append(node);
        groups.set(tab.id,{node,count});
      }
      const {node,count}=groups.get(tab.id);
      node.setAttribute('aria-pressed',String(model.tab===tab.id));
      count.textContent=tab.count;
    }
    const active=model.tabs.find(t=>t.id===model.tab);
    const archive=active.id==='finished';
    const rows=model.role==='carrier'?carrierTickets(model.orders):model.orders;
    reconcile(list,rows,o=>orderRow(o,act,labels),(node,o)=>{
      const minutes=Math.max(0,Math.floor((model.as_of-o.changed)/60));
      const age=node.querySelector('.elapsed');
      age.textContent=archive||o.stage==='reserved'?time(o.changed):minutes?minutes+' 分钟':'刚刚';
      age.classList.toggle('late',!!o.hint);
    });
    $('empty').hidden=rows.length>0;
    $('empty').textContent=archive?'暂无历史订单':'暂无'+active.title+(active.id==='all'?'':'订单');
    const signature=[active.id,model.page,model.total].join('/');
    page=model.page;
    if (signature!==lastPage) {
      lastPage=signature;
      pager($('pages'),model.total,page,model.page_size,n=>choose(active.id,n));
    }
    if (jump) {
      jump=false;
      if (tabs.getBoundingClientRect().top<0) tabs.scrollIntoView({block:'start'});
    }
  }
  return {render,query};
}
