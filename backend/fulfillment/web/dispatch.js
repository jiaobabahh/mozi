import {button, el, time, pager, etaText, waitTime} from './workspace-ui.js?v=3';
import {renderEnergy} from './energy.js';
import {createNetwork, executing} from './dispatch-network.js?v=3';
import {createMapPanel} from './dispatch-map.js?v=3';
import {createTrend} from './trend.js?v=2';
import {symbol} from './dispatch-icons.js';
import {displayPolicy} from './dispatch-controls.js';
import {renderBatch} from './coordination.js?v=2';
import {createOperations} from './operations.js';
import {createAdvisor} from './advisor.js?v=2';
import {createFleet} from './fleet.js?v=2';
import {createDispatchNavigation} from './dispatch-navigation.js';

const $ = id => document.getElementById(id);
const views = new Map([
  ['overview', '低空配送调度台'], ['coordination', '协同调度'], ['tasks', '任务调度'],['fleet','全局运力调度'],
  ['resources', '运力与站点'], ['incidents', '异常处置'], ['operations','运营分析与调度仿真'],['advisor','调度决策助手']
]);
const stages = {
  reserved: '已预约', pending: '待商家接单', preparing: '备餐中', queued: '待分配',
  assigned: '配送方待接货', transit: '配送中', arrived: '到站待交接',
  ready: '已交接 · 待取餐', collected: '已取餐', rejected: '已拒单', cancelled: '顾客已取消'
};
const priorities = ['普通', '优先', '紧急'];
function tag(label, tone = '') {
  return el('span', label, 'tag ' + tone);
}

function capacity(station) {
  const bar = el('div', null, 'capacity' + (station.load >= station.capacity ? ' full' : ''));
  bar.setAttribute('aria-hidden', 'true');
  const fill = el('i');
  fill.style.width = Math.min(100, 100 * station.load / Math.max(1, station.capacity)) + '%';
  bar.append(fill);
  return bar;
}

function deviceState(device) {
  if (!device.online) return tag('离线', 'danger');
  if (device.charging) return tag('充电中','warn');
  if (device.charge_station) return tag(device.blocked,'warn');
  if (device.blocked) return tag('电量低','danger');
  if (device.available&&!device.telemetry_fresh) return tag('待核实','warn');
  return device.available ? tag('可用', 'good') : tag('占用中', 'moving');
}

function stageTag(order) {
  if (order.stage==='ready' && order.pickup_reported) return tag('已反馈领取 · 待核验','warn');
  let tone = '';
  if (order.stage === 'queued' || order.stage === 'arrived') tone = 'warn';
  else if (executing(order)) tone = 'moving';
  else if (order.stage === 'ready') tone = 'good';
  return tag(stages[order.stage] || order.label, tone);
}

function issueTitle(issue) {
  if (issue.status === '等待分配' && issue.kind === 'fleet') return '运力已恢复，等待分配';
  if (issue.status === '等待分配' && issue.kind === 'capacity') return '站点已有余位，等待分配';
  return issue.label;
}

function empty(title, hint) {
  const block = el('div', null, 'empty');
  block.append(el('strong', title), el('p', hint));
  return block;
}

function cell(main, sub = '') {
  const td = el('td');
  td.append(typeof main === 'string' ? el('span', main, 'cell-main') : main);
  if (sub) td.append(el('span', sub, 'cell-sub'));
  return td;
}

function table(label, headings, rows) {
  const scroll = el('div', null, 'table-wrap');
  const grid = el('table');
  grid.setAttribute('aria-label', label);
  const head = grid.createTHead().insertRow();
  for (const title of headings) {
    const th = el('th', title);
    th.scope = 'col';
    head.append(th);
  }
  grid.createTBody().append(...rows);
  scroll.append(grid);
  return scroll;
}

function link(text, handler) {
  const node = button(text, handler);
  node.className = 'text-button';
  return node;
}

// Keep filters, pagination, graph selection and form drafts across snapshot polling.
export function createDispatchDesk({act, history, issueHistory, note, refresh, scheduleSearch, track, plan, charge, review, rules, api,openPanel}) {
  let model = null, previousData = '';
  let scenario='live';
  const initial = location.hash.slice(1);
  const nav = createDispatchNavigation({
    screen: views.has(initial) ? initial : 'overview', control: $, history: window.history
  });
  const integrated = document.documentElement?.dataset?.platform === 'dispatch';
  // Only the public dashboard filter travels in the URL. Keep order ids
  // tab-local and consume the filter before navigating to other sections.
  const show = integrated ? new URLSearchParams(location.search).get('show') : null;
  if (show) window.history.replaceState(window.history.state,'',location.pathname+location.hash);
  let pendingTarget = null;
  let platformReview = null;
  if (integrated && nav.screen === 'tasks') {
    const id = sessionStorage.getItem('mozi.platform.locate');
    const run = sessionStorage.getItem('mozi.platform.review');
    sessionStorage.removeItem('mozi.platform.locate');
    sessionStorage.removeItem('mozi.platform.review');
    if (['backlog','active'].includes(show)) nav.open('tasks',{selection:{filter:show}});
    else if (id) nav.open('tasks',{selection:{filter:'all',scope:{field:'id',value:id}}});
    if (!show && id && run && /^[a-f0-9]{32}$/.test(run)) {
      import('/platform-assets/review.js').then(({createReview})=>{
        platformReview=createReview($('orders-table'),id,run,api);
        platformReview(nav.screen,nav.scope,model);
      }).catch(()=>note('无法加载推演摘要，可从运行中心重新查看。'));
    }
  } else if (nav.screen==='resources' && ['available','stations'].includes(show)) {
    nav.open('resources',{selection:{filter:show==='available'?'available':'all'}});
    pendingTarget={panel:show};
  }

  function simulate(order) {
    return link('三维推演', () => {
      sessionStorage.setItem('mozi.platform.focus',order.id);
      location.assign('/');
    });
  }
  const network = createNetwork((scope, phase = 'all') => openOrders(phase, scope));
  const atlas = createMapPanel({openOrders,track,network,plan,openFleet,api});
  const trend = createTrend();
  const analytics=createOperations({refresh,track,api});
  const assistant=createAdvisor({refresh,api,openPanel,openIssues,openOrders,openFleet,issueHistory,
    returnToIssues:()=>nav.returnScreen==='incidents' ? goBack() : openIssues()});
  const fleet=createFleet({refresh,api,openPanel,openOrders,openFleet});
  function openWave(){
    fleet.reset(nav.screen==='coordination'?scenario:'live');
    navigate('fleet');
  }
  function consult(id=0){
    assistant.reset(id);
    navigate('advisor', {remember:true});
  }

  function query() {
    const view = nav.screen, params = nav.query();
    if(view==='operations')analytics.query(params);
    if(view==='advisor')assistant.query(params);
    if(view==='fleet')fleet.query(params);
    if(view==='coordination')params.set('scenario',scenario);
    return params;
  }

  function rowFocus(){
    const element=document.activeElement, row=element.closest('[data-entity]');
    if(!row)return null;
    return {key:row.dataset.entity,action:element.matches('button')?element.textContent:null,
      index:[...row.parentElement.children].indexOf(row)};
  }

  function restoreFocus(mark,returning=false){
    if (!mark) return;
    const rows=[...document.querySelectorAll('[data-screen="'+nav.screen+'"] [data-entity]')];
    const row=rows.find(r=>r.dataset.entity===mark.key);
    if(row){
      const button=[...row.querySelectorAll('button')].find(b=>b.textContent===mark.action);
      (button||row).focus({preventScroll:true});
      if(returning)row.scrollIntoView({block:'nearest'});
    }else if(returning){
      $('view-loading').hidden=false;
      $('view-loading').replaceChildren('原记录已变化，不在当前列表中。',link('知道了',()=>{$('view-loading').hidden=true;}));
      (rows[Math.min(mark.index,rows.length-1)]||$('main')).focus({preventScroll:true});
    }
  }

  function navigate(next, {remember=false, target=null, selection}={}) {
    const position = remember ? {scroll:window.scrollY, focus:rowFocus(), scenario} : null;
    nav.open(next, {position, selection});
    if(next!=='coordination')scenario='live';
    showScreen(target);
  }

  function showScreen(target) {
    pendingTarget = target;
    $('desk-return').hidden=!nav.returnScreen;
    $('desk-return').textContent=nav.returnScreen?'← 返回'+views.get(nav.returnScreen):'';
    $('workspace').hidden=true;
    $('view-loading').hidden=false;
    $('view-loading').textContent='正在读取'+views.get(nav.screen)+'…';
    previousData='';
    renderView(false);
    refresh();
    window.scrollTo(0, 0);
  }

  function goBack() {
    const position = nav.back();
    if (!position) return;
    scenario = position.scenario;
    showScreen(position);
  }

  function locate(orderId,device) {
    const trip = {orderId,device};
    if (nav.screen !== 'overview') navigate('overview',{remember:true,target:{trip}});
    else {
      pendingTarget = {trip};
      revealTarget();
    }
  }

  function revealTarget() {
    const target = pendingTarget;
    if (!target) return;
    pendingTarget = null;
    if (target.trip) {
      if (!atlas.focusTrip(target.trip)) {
        $('view-loading').hidden=false;
        $('view-loading').replaceChildren('该任务已结束或设备绑定已变化，未能定位。 ',
          link('查看任务',()=>openOrders('all',{field:'id',value:target.trip.orderId})));
        $('view-loading').scrollIntoView({block:'nearest'});
        return;
      }
      $('view-loading').hidden=true;
      $('delivery-map').scrollIntoView({block:'nearest'});
    } else if (target.panel) {
      const focus=target.panel==='available'?$('fleet-filter'):$('stations').closest('section').querySelector('h2');
      if (target.panel==='stations') focus.tabIndex=-1;
      focus.scrollIntoView({block:'center'});
      focus.focus({preventScroll:true});
    } else if (target.device) {
      const row=$('devices-table').querySelector('tbody tr')||$('device-scope');
      row.scrollIntoView({block:'center'});
      row.focus({preventScroll:true});
    } else if (target.scroll != null) {
      window.scrollTo(0,target.scroll);
      restoreFocus(target.focus,true);
    }
  }

  function openOrders(filter = 'all', scope = null) {
    navigate('tasks',{remember:scope?.field==='id',selection:{filter,scope}});
  }

  function openFleet(filter = 'all', id = null) {
    navigate('resources',{remember:!!id,selection:{filter,scope:id},target:id?{device:id}:null});
  }

  function openIssues(term = '',status='open') {
    navigate('incidents',{selection:{filter:status,term}});
  }

  function metric(icon, label, value, info, handler, attention = false) {
    const node = button('', handler);
    node.className = 'metric' + (attention ? ' needs-attention' : '');
    node.append(symbol(icon), el('span', label, 'metric-label'), el('strong', value, 'metric-value'),
      el('small', info, 'summary-note'));
    return node;
  }

  function watchResources() {
    const stations = el('div', null, 'watch-block');
    stations.append(el('h3', '站点占用'));
    for (const s of model.stations.slice(0, 3)) {
      const row = button('', () => openOrders('all', {field: 'station', value: s.id}));
      row.className = 'watch-row station-row';
      row.append(el('strong', s.id), el('small', s.load + ' / ' + s.capacity + ' 位'), capacity(s));
      stations.append(row);
    }
    if (!model.stations.length) stations.append(el('span', '尚未登记取餐站', 'muted'));
    const devices = el('div', null, 'watch-block');
    devices.append(el('h3', '设备状态'));
    for (const d of model.devices.slice(0, 3)) {
      const row = button('', () => openFleet('all', d.id));
      row.className = 'watch-row';
      const battery=d.online&&d.telemetry_fresh&&d.battery!=null?' · '+d.battery+'%':'';
      row.append(el('strong',d.id+battery),deviceState(d));
      devices.append(row);
    }
    if (!model.devices.length) devices.append(el('span', '尚未登记配送设备', 'muted'));
    $('resource-watch').replaceChildren(stations, devices);
  }

  function assignmentButton(order,compact=false) {
    const full=!order.device && model.stations.some(s=>s.id===order.station && s.load>=s.capacity);
    const unavailable=!model.devices.some(d=>d.available && d.id!==order.device);
    // Candidate checks (payload, battery, route and concurrent changes) remain server-side.
    const blocked=full||unavailable;
    const label=blocked?'查看限制':order.device?'改派任务':
      compact && model.policy.mode!=='manual'?'对比运力':'分配运力';
    const control = button(label,()=>act(order,'assign'),!blocked);
    if (blocked) control.title=full?'目标站点已满，查看最新候选':'暂无空闲运力，查看最新候选';
    return control;
  }

  function queuedPreview(o) {
    const row=el('div',null,'inbox-row'), labels=el('div');
    row.append(labels,o.actions.includes('assign')?assignmentButton(o,true):link('查看订单',()=>history(o)));
    labels.append(el('strong',o.store+' → '+o.station),el('small',o.id+' · '+priorities[o.priority]));
    const detail=o.manual_hold?'人工接管':o.dispatch_note||o.hint;
    if(detail)labels.append(el('small',detail,'queue-note'));
    if(integrated && !o.sample)labels.append(simulate(o));
    return row;
  }

  function issuePreview(issue, active) {
    const row=el('article',null,'incident-brief'), head=el('div',null,'brief-head');
    const tone={'紧急':'danger','重要':'warn','一般':'moving'}[issue.severity];
    const support=['refund','complaint'].includes(issue.kind);
    const inspect=link(issueTitle(issue),()=>issueHistory(issue));
    head.append(tag(issue.severity,tone),inspect,el('small',issue.status));
    const subject=el('div',null,'brief-subject'), actions=el('div',null,'brief-actions');
    const order=active.find(o=>issue.order_id===o.id&&(!issue.device||o.device===issue.device));
    const device=issue.device||order?.device;
    if(device)subject.append(link(device,()=>openFleet('all',device)));
    if(issue.order_id)subject.append(link(issue.order_id,()=>openOrders('all',{field:'id',value:issue.order_id})));
    if(!subject.childElementCount)subject.append(el('span',issue.owner));
    if(order){
      const pin=link('地图定位',()=>locate(order.id,order.device));
      pin.prepend(symbol('locate'));
      actions.append(pin);
    }
    if(!support){
      const consultButton=link('查看研判',()=>consult(issue.id));
      consultButton.prepend(symbol('review'));
      actions.append(consultButton);
    }
    const reply=support && model.role==='dispatch';
    actions.append(link(reply?'查看并答复':'处理记录',()=>issueHistory(issue)));
    row.append(head,subject);
    if(order?.eta) row.append(el('p',etaText(order.eta),'brief-eta'));
    row.append(actions);
    row.dataset.entity='issue-'+issue.id;
    row.tabIndex=-1;
    return row;
  }

  function overview() {
    const queued = model.orders.filter(o => o.stage === 'queued');
    const active = model.orders.filter(executing);
    const open = model.incidents.filter(i => !i.closed);
    const available = model.devices.filter(d => d.available).length;
    const online = model.devices.filter(d => d.online).length;
    trend(model.daily);
    $('metrics').replaceChildren(
      metric('tasks','订单积压', model.backlog, '待分配 ' + model.queued_count + ' 单', () => openOrders('backlog')),
      metric('flight','执行中任务', active.length, '到站待交接 ' + active.filter(o => o.stage === 'arrived').length + ' 单', () => openOrders('active')),
      metric('drone','可用运力', available, '在线 ' + online + ' / ' + model.devices.length + ' 台', () => openFleet('available')),
      metric('incidents','未结异常', model.open_count, '待受理 ' + model.unhandled_count + ' 项', () => openIssues(), model.open_count > 0)
    );
    atlas.render(model);
    watchResources();
    $('queue-count').textContent = model.queued_count;
    $('open-count').textContent = model.open_count;
    $('open-count').toggleAttribute('data-empty',!model.open_count);
    const queueRows = queued.slice(0, 3).map(queuedPreview);
    const issues = open.slice(0, 3).map(i=>issuePreview(i,active));
    $('all-queued').textContent=model.queued_count>queueRows.length?'查看全部 '+model.queued_count+' 单':'查看队列';
    $('all-open').textContent=model.open_count>issues.length?'查看全部 '+model.open_count+' 项':'查看异常';
    const delayed = active.filter(o=>o.eta?.state==='delayed' && !open.some(i=>i.order_id===o.id && (!i.device||i.device===o.device)));
    $('late-trips').hidden=!delayed.length;
    $('late-trips').replaceChildren(...delayed.map(o=>button(o.device+' · '+o.station+' · '+etaText(o.eta),()=>locate(o.id,o.device))));
    $('queue-preview').replaceChildren(...(queueRows.length ? queueRows : [empty('暂无待派订单', '商家确认备餐后，订单将按优先级进入队列。')]));
    $('issue-preview').replaceChildren(...(issues.length ? issues : [empty('当前没有未结异常', '已关闭事件可在异常处置中查询。')]));
  }

  function orderRow(o) {
    const tr = el('tr'), actions = el('div', null, 'actions');
    tr.dataset.entity='order-'+o.id;
    tr.tabIndex=-1;
    const inspect = link(o.id, () => history(o));
    inspect.classList.add('order-id');
    if (o.actions.includes('assign')) {
      actions.append(assignmentButton(o));
    }
    if (o.actions.includes('priority')) actions.append(button('调整优先级', () => act(o, 'priority')));
    if (integrated && !o.sample && ['pending','preparing','queued','assigned','transit'].includes(o.stage)) {
      actions.append(simulate(o));
    }
    if (['queued','assigned','transit'].includes(o.stage)) actions.append(link('比较航线',()=>plan(o)));
    if (executing(o) && o.device) actions.append(link('地图定位',()=>locate(o.id,o.device)));
    if (o.actions.includes('takeover')) actions.append(link('人工接管',()=>act(o,'takeover')));
    if (o.actions.includes('resume')) actions.append(link('恢复调度',()=>act(o,'resume')));
    if (o.actions.includes('record_load')) actions.append(button('补录接货', () => act(o, 'record_load')));
    if (o.actions.includes('resolve_pickup')) actions.append(button('复核已取餐', () => act(o, 'resolve_pickup'), true));
    actions.append(link('操作记录', () => history(o)));
    const status = cell(stageTag(o));
    if (o.eta) status.append(el('span',etaText(o.eta),'cell-sub'+(o.eta.state==='on_time'?'':' attention')));
    const energy=o.flight?.energy;
    if (energy) status.append(el('span','预计到站余电 '+energy.arrival_pct+'%'+(energy.risk?' · 余电预警':''),'cell-sub'+(energy.risk?' attention':'')));
    if (o.manual_hold) status.append(el('span','人工接管中','cell-sub attention'));
    if (o.companion) status.append(link('合送单 '+o.companion.id,()=>openOrders('all',{field:'id',value:o.companion.id})));
    if (['pending','queued','assigned','arrived','ready'].includes(o.stage)) {
      const age = el('span','','cell-sub age');
      age.dataset.since=o.changed;
      status.append(age);
    }
    if (o.pickup_reported) status.append(el('span','顾客已反馈领取','cell-sub'));
    if (o.dispatch_note || o.hint || o.reason) status.append(el('span', o.dispatch_note || o.hint || o.reason, 'cell-sub attention'));
    const priority = tag(priorities[o.priority], ['','warn','danger'][o.priority]);
    tr.append(cell(inspect, o.item), cell(o.store + ' → ' + o.station, '当前 ' + o.owner + ' / 下一步 ' + o.successor),
      status, cell(priority, o.device || '尚未绑定设备'), cell(actions));
    return tr;
  }

  function tasks() {
    const orderScope = nav.scope;
    const filtered = orderScope || $('order-query').value.trim() || $('order-filter').value!=='all';
    $('order-scope').hidden = !orderScope;
    if (orderScope) {
      const prefix = orderScope.fromStore ? orderScope.fromStore + ' → ' : '';
      $('order-scope').textContent = (orderScope.field==='id'?'只看此单 · ':prefix) + orderScope.value + ' × 取消定位';
    }
    $('order-count').textContent = '共 ' + model.total + ' 单';
    pager($('order-pages'),model.total,model.page,model.page_size,changePage);
    $('orders-table').replaceChildren(model.orders.length
      ? table('配送任务', ['订单与餐品','配送与交接','当前进度','优先级 / 设备','调度操作'], model.orders.map(orderRow))
      : empty(filtered ? '没有匹配的订单' : '暂无配送订单',
        filtered ? '可调整阶段、搜索条件或取消节点定位。' : '客户下单后，可在这里查看履约进度。'));
    if (!model.orders.length && orderScope) {
      const phase=$('order-filter').value;
      $('orders-table').firstChild.append(link('查看'+(phase==='all'?'全部订单':'全部'+$('order-filter').selectedOptions[0].text),()=>openOrders(phase)));
    }
  }

  function stationTile(s) {
    const tile = el('article', null, 'station-tile'), head = el('div', null, 'resource-label');
    head.append(el('h3', s.id), tag(s.load >= s.capacity ? '已满' : '有余位', s.load >= s.capacity ? 'warn' : 'good'));
    const detail = el('div', null, 'resource-label');
    detail.append(el('span', s.load + ' / ' + s.capacity + ' 位 · 空余 ' + Math.max(0, s.capacity - s.load), 'resource-sub'),
      link('关联订单', () => openOrders('all', {field: 'station', value: s.id})));
    tile.append(head, capacity(s), detail);
    return tile;
  }

  function deviceRow(d) {
    const tr = el('tr');
    tr.dataset.entity='device-'+d.id;
    tr.tabIndex=-1;
    const orders = model.orders.filter(o => d.order_ids?.includes(o.id));
    const task = el('div', null, 'actions');
    for (const order of orders) {
      const orderLink=link(order.id, () => history(order));
      orderLink.classList.add('order-id');
      task.append(orderLink,link('上报轨迹',()=>track(order)));
      if (executing(order)) task.append(link('地图定位',()=>locate(order.id,d.id)));
    }
    if (!orders.length) task.append(el('span', d.order_id || d.charge_station || '暂无任务', 'muted'));
    if (!d.order_id&&!d.charge_station&&model.role==='dispatch') task.append(link('安排充电',()=>charge('enqueue',d.id)));
    const alerts = model.incidents.filter(i => !i.closed && i.device === d.id).length;
    const power=d.battery==null?'未报状态':d.battery+'% · '+d.max_payload_g+' g';
    const updated=d.telemetry_at?((d.telemetry_fresh?'':'已过期 · ')+time(d.telemetry_at)):'等待上报';
    const battery=cell(power,updated);
    if (d.range_km!=null) battery.append(el('span','模拟续航 '+d.range_km+' km','cell-sub'));
    tr.append(cell(d.id, d.carrier), cell(deviceState(d)),battery, cell(task),
      cell(time(d.heartbeat)), cell(time(d.position_at)), cell(alerts ? link(alerts + ' 项未结', () => openIssues(d.id)) : '—'));
    return tr;
  }

  function resources() {
    const deviceScope = nav.scope;
    renderEnergy(model,charge);
    $('stations').replaceChildren(...(model.stations.length ? model.stations.map(stationTile)
      : [empty('暂无取餐站', '登记后可在这里查询容量。')]));
    $('device-scope').hidden = !deviceScope;
    if (deviceScope) $('device-scope').textContent = deviceScope + ' × 取消定位';
    const filter = $('fleet-filter').value;
    const devices = model.devices.filter(d => (!deviceScope || d.id === deviceScope)
      && (filter === 'all' || (filter === 'available' && d.available)
        || (filter === 'busy' && d.order_id) || (filter === 'offline' && !d.online)));
    $('devices-table').replaceChildren(devices.length
      ? table('配送机队', ['设备 / 配送方','状态','电量 / 最大载荷','关联订单','最近心跳','最近位置更新','异常'], devices.map(deviceRow))
      : empty('暂无符合条件的设备', '可切换设备状态或取消设备定位。'));
  }

  function issueRow(issue) {
    const tr = el('tr'), related = el('div', null, 'actions'), actions = el('div', null, 'actions');
    tr.dataset.entity='issue-'+issue.id;
    tr.tabIndex=-1;
    if (issue.order_id) related.append(link(issue.order_id, () => openOrders('all', {field:'id', value:issue.order_id})));
    if (issue.device) related.append(link(issue.device, () => openFleet('all', issue.device)));
    const reply=!issue.closed && model.role==='dispatch' && ['refund','complaint'].includes(issue.kind);
    actions.append(reply ? button('查看并答复',()=>issueHistory(issue),true) : link('处理记录', () => issueHistory(issue)));
    if (!issue.closed && model.role === 'dispatch') actions.append(button('受理并记录', () => note(issue), true));
    const title=cell(issueTitle(issue),time(issue.opened));
    if(!issue.closed){
      const severity=tag(issue.severity,{'紧急':'danger','重要':'warn','一般':'moving'}[issue.severity]);
      title.prepend(severity);
      title.append(el('span',issue.advice,'cell-sub risk-advice'));
      if(!['refund','complaint'].includes(issue.kind))actions.append(link('查看研判',()=>consult(issue.id)));
      if (issue.order_id && issue.device && model.devices.some(d=>d.id===issue.device && d.order_ids?.includes(issue.order_id)))
        actions.append(link('地图定位',()=>locate(issue.order_id,issue.device)));
      if(['fleet','capacity','queue_time'].includes(issue.kind))actions.append(link('协同调度',()=>navigate('coordination')));
    }
    tr.append(title, cell(related), cell(issue.owner),
      cell(tag(issue.status, issue.closed ? '' : issue.status === '待处理' ? 'warn' : 'moving')), cell(actions));
    return tr;
  }

  function incidents() {
    $('issue-results').textContent = '共 ' + model.incident_total + ' 项';
    pager($('issue-pages'),model.incident_total,model.incident_page,model.page_size,changePage);
    $('issues-table').replaceChildren(model.incidents.length
      ? table('异常事件', ['异常 / 发现时间','关联订单或设备','负责人','处理进度','处理操作'], model.incidents.map(issueRow))
      : empty('没有匹配的异常', '可调整处理进度或搜索其他订单和设备。'));
  }

  function coordination(){
    renderBatch(model,{openOrders,openFleet,review,showExample:()=>switchScenario('peak')});
  }

  function switchScenario(next){
    scenario=next;
    previousData='';
    $('review-batch').disabled=true;
    refresh();
  }

  function renderView(ready=true) {
    const view = nav.screen;
    $('view-title').textContent = integrated && view==='overview' ? '运行总览' : views.get(view);
    if (integrated) window.dispatchEvent(new CustomEvent('mozi:view',{detail:{incidents:model?.open_count,role:model?.role}}));
    if(view!=='overview')atlas.hide();
    $('policy-strip').hidden=['operations','advisor'].includes(view)||(view==='coordination'&&model?.batch?.scenario==='peak')
        ||(view==='fleet'&&model?.fleet?.scenario==='peak');
    $('fleet-shortcut').hidden=view!=='overview';
    if(view!=='operations')analytics.hide();
    $('simulate-route').hidden=view!=='overview';
    for (const node of document.querySelectorAll('nav [data-view]')) {
      if (node.dataset.view === (view==='advisor'?'incidents':view==='fleet'?'coordination':view)) node.setAttribute('aria-current', 'page');
      else node.removeAttribute('aria-current');
    }
    for (const panel of document.querySelectorAll('[data-screen]')) panel.hidden = panel.dataset.screen !== view;
    if (ready && model?.screen===view) ({overview, coordination, fleet:()=>fleet.render(model), operations:()=>analytics.render(model.operations),
      advisor:()=>assistant.render(model),tasks, resources, incidents})[view]();
    else $('workspace').hidden=true;
  }

  for (const control of document.querySelectorAll('nav [data-view]')) {
    control.querySelector('.icon').replaceWith(symbol(control.dataset.view));
    control.onclick = () => navigate(control.dataset.view);
  }
  $('refresh').replaceChildren(symbol('refresh'),'刷新');
  document.querySelector('.skip-link').onclick = event => {
    event.preventDefault();
    $('main').focus();
  };
  function onHashChange() {
    const next = location.hash.slice(1);
    navigate(views.has(next) ? next : 'overview');
  }
  window.addEventListener('hashchange', onHashChange);
  $('desk-return').onclick=goBack;
  $('refresh').onclick = refresh;
  $('advisor-open').onclick=()=>consult();
  $('fleet-shortcut').onclick=$('open-fleet').onclick=openWave;
  $('wave-return').onclick=()=>{scenario=model.fleet.scenario;navigate('coordination')};
  $('live-batch').onclick=()=>switchScenario('live');
  $('peak-batch').onclick=()=>switchScenario('peak');
  $('batch-rules').onclick=rules;
  $('simulate-route').onclick = () => plan(null);
  $('all-queued').onclick = () => openOrders('queued');
  $('all-resources').onclick = () => openFleet();
  $('all-open').onclick = () => openIssues();
  $('support-queue').onclick = () => openIssues('', 'support');
  function changePage(page) {
    nav.setPage(page);
    refresh();
  }
  function bindSearch(input, table){
    const run=immediate=>{
      nav.setPage(1);
      table.inert=true;
      table.setAttribute('aria-busy','true');
      if(immediate)refresh();
      else scheduleSearch();
    };
    input.oninput=event=>{if(!event.isComposing)run(!input.value);};
    input.oncompositionend=()=>run(false);
    input.onkeydown=event=>{if(event.key==='Enter'&&!event.isComposing)run(true);};
  }
  bindSearch($('order-query'),$('orders-table'));
  bindSearch($('issue-query'),$('issues-table'));
  $('order-filter').onchange = () => changePage(1);
  $('order-scope').onclick = () => {nav.clearScope(); changePage(1);};
  $('device-scope').onclick = () => {nav.clearScope(); resources();};
  $('fleet-filter').onchange = () => {resources(); nav.remember(model);};
  $('issue-filter').onchange = $('issue-level').onchange = () => {
    $('issue-level').disabled=$('issue-filter').value==='closed';
    if($('issue-level').disabled)$('issue-level').value='';
    changePage(1);
  };

  function render(next) {
    const view = nav.screen;
    if ($('workspace').hidden) $('view-loading').hidden=true;
    $('workspace').inert=false;
    for(const host of [$('orders-table'),$('issues-table')]){
      host.inert=false;
      host.removeAttribute('aria-busy');
    }
    model = next;
    platformReview?.(view,nav.scope,model);
    displayPolicy(next);
    const date = new Date(next.as_of * 1000);
    $('work-date').textContent = date.toLocaleDateString('zh-CN', {month:'long', day:'numeric', weekday:'long',timeZone:'Asia/Shanghai'})+' · 北京时间';
    $('sync-state').dataset.state = 'ok';
    $('sync-state').textContent = '同步于 ' + date.toLocaleTimeString('zh-CN', {hour12:false,timeZone:'Asia/Shanghai'});
    $('identity').textContent = next.name;
    $('role').textContent = next.role === 'observer' ? '运维 · 只读' : next.role_label;
    const count = next.open_count;
    $('issue-count').textContent = count;
    $('issue-count').hidden = !count;
    $('workspace').hidden = false;
    const signature = JSON.stringify({...next, as_of:0, scanner:null, tracks:null, query:String(query())});
    if (signature !== previousData || (view==='fleet'&&fleet.pending())) {
      const mark=rowFocus();
      renderView();
      nav.remember(model);
      restoreFocus(mark);
      previousData = signature;
    }else if(view==='overview')atlas.render(next);
    if (view==='overview') atlas.tick(next.as_of);
    revealTarget();
    if (view==='tasks') {
      for (const age of document.querySelectorAll('#orders-table .age')) {
        const since=Number(age.dataset.since);
        const wait=waitTime(next.as_of,since);
        age.textContent=wait==='刚刚'?'刚刚更新':'已等 '+wait;
        age.title='最近更新 '+time(since);
      }
    }
  }

  function stale() {
    const view = nav.screen;
    $('workspace').inert=true;
    if ($('workspace').hidden) {
      $('view-loading').hidden=false;
      $('view-loading').replaceChildren('暂时无法读取'+views.get(view)+'。',button('重新加载',refresh));
      if (model && view!==model.screen && !nav.returnScreen)
        $('view-loading').append(link('返回'+views.get(model.screen),()=>navigate(model.screen)));
    }
    atlas.stale();
    if(view==='advisor')assistant.stale();
    if(view==='fleet')fleet.stale();
    $('review-batch').disabled=true;
    previousData='';
    const status = $('sync-state');
    status.dataset.state = 'stale';
    status.textContent = model ? '上次同步 ' + new Date(model.as_of * 1000).toLocaleTimeString('zh-CN', {hour12:false,timeZone:'Asia/Shanghai'}) : '尚未同步';
  }
  function dispose() {
    window.removeEventListener('hashchange', onHashChange);
    atlas.dispose();
    analytics.hide();
  }
  return {render, query, stale, dispose, focusOrder:id => openOrders('all', {field:'id', value:id}), focusDevice:id => openFleet('all', id)};
}
