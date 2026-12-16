import {button, el, time, pager, etaText} from './workspace-ui.js?v=2';
import {renderEnergy} from './energy.js';
import {createNetwork, executing} from './dispatch-network.js?v=3';
import {createMapPanel} from './dispatch-map.js?v=2';
import {createTrend} from './trend.js';
import {displayPolicy} from './dispatch-controls.js';
import {renderBatch} from './coordination.js';
import {createOperations} from './operations.js';
import {createAdvisor} from './advisor.js';
import {createFleet} from './fleet.js';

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
export function createDispatchDesk({act, history, issueHistory, note, refresh, track, plan, charge, review, rules, api,openPanel}) {
  let model = null, previousData = '';
  let scenario='live';
  let view = location.hash.slice(1);
  if (!views.has(view)) view = 'overview';
  let orderScope = null, deviceScope = null, orderPage = 1, issuePage = 1;
  const network = createNetwork((scope, phase = 'all') => openOrders(phase, scope));
  const atlas = createMapPanel({openOrders,track,network,plan,openFleet,api});
  const trend = createTrend();
  const analytics=createOperations({refresh,track,api});
  const assistant=createAdvisor({refresh,api,openPanel,openIssues,openOrders,openFleet,issueHistory});
  const fleet=createFleet({refresh,api,openPanel,openOrders,openFleet});
  function openWave(){
    fleet.reset(view==='coordination'?scenario:'live');
    navigate('fleet');
  }
  function consult(id=0){
    assistant.reset(id);
    navigate('advisor');
  }

  function query() {
    const params = new URLSearchParams({screen:view,compact:true});
    if(view==='operations')analytics.query(params);
    if(view==='advisor')assistant.query(params);
    if(view==='fleet')fleet.query(params);
    if(view==='coordination')params.set('scenario',scenario);
    if (view==='tasks') {
      params.set('phase',$('order-filter').value);
      params.set('page',String(orderPage));
      params.set('q',$('order-query').value.trim());
      if (orderScope) params.set(orderScope.field==='id'?'oid':orderScope.field,orderScope.value);
      if (orderScope?.fromStore) params.set('store',orderScope.fromStore);
    } else if (view==='incidents') {
      params.set('status',$('issue-filter').value);
      params.set('level',$('issue-level').value);
      params.set('page',String(issuePage));
      params.set('q',$('issue-query').value.trim());
    }
    return params;
  }

  function navigate(next) {
    if(next!=='coordination')scenario='live';
    view = next;
    window.history.replaceState(null, '', '#' + next);
    renderView();
    refresh();
    window.scrollTo(0, 0);
  }

  function openOrders(filter = 'all', scope = null) {
    orderScope = scope;
    orderPage = 1;
    $('order-query').value = '';
    $('order-filter').value = filter;
    navigate('tasks');
  }

  function openFleet(filter = 'all', id = null) {
    deviceScope = id;
    $('fleet-filter').value = filter;
    navigate('resources');
    if (id) $('devices-table').scrollIntoView({block: 'nearest'});
  }

  function openIssues(term = '',status='open') {
    issuePage = 1;
    $('issue-filter').value = status;
    $('issue-level').value='';
    $('issue-level').disabled=false;
    $('issue-query').value = term;
    navigate('incidents');
  }

  function metric(label, value, info, handler, attention = false) {
    const node = button('', handler);
    node.className = 'metric' + (attention ? ' needs-attention' : '');
    node.append(el('span', label, 'metric-label'), el('strong', value, 'metric-value'),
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

  function preview(title, detail, action) {
    const row = el('div', null, 'inbox-row'), labels = el('div');
    labels.append(el('strong', title), el('small', detail));
    row.append(labels, action);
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
      metric('订单积压', model.backlog, '其中待分配 ' + model.queued_count + ' 单', () => openOrders('backlog')),
      metric('执行中任务', active.length, '到站待交接 ' + active.filter(o => o.stage === 'arrived').length + ' 单', () => openOrders('active')),
      metric('可用运力', available, '在线 ' + online + ' / ' + model.devices.length + ' 台', () => openFleet('available')),
      metric('未结异常', model.open_count, '待受理 ' + model.unhandled_count + ' 项', () => openIssues(), model.open_count > 0)
    );
    atlas.render(model);
    watchResources();
    $('queue-count').textContent = model.queued_count;
    $('open-count').textContent = model.open_count;
    const queueRows = queued.slice(0, 3).map(o => preview(o.store + ' → ' + o.station,
      [o.id,priorities[o.priority],o.manual_hold?'人工接管':o.dispatch_note||o.hint].filter(Boolean).join(' · '),
      o.actions.includes('assign') ? button(model.policy.mode==='manual'?'分配运力':'对比运力', () => act(o, 'assign'), true) : link('查看订单', () => history(o))));
    const issues = open.slice(0, 3).map(i => preview(i.severity+' · '+issueTitle(i),
      [i.order_id, i.device, i.owner, i.status].filter(Boolean).join(' · '),
      link('查看异常', () => issueHistory(i))));
    $('queue-preview').replaceChildren(...(queueRows.length ? queueRows : [empty('暂无待派订单', '商家确认备餐后，订单将按优先级进入队列。')]));
    $('issue-preview').replaceChildren(...(issues.length ? issues : [empty('当前没有未结异常', '已关闭事件可在异常处置中查询。')]));
  }

  function orderRow(o) {
    const tr = el('tr'), actions = el('div', null, 'actions');
    const inspect = link(o.id, () => history(o));
    inspect.classList.add('order-id');
    if (o.actions.includes('assign')) {
      actions.append(button(o.device ? '改派任务' : '分配运力', () => act(o, 'assign'), true));
    }
    if (o.actions.includes('priority')) actions.append(button('调整优先级', () => act(o, 'priority')));
    if (['queued','assigned','transit'].includes(o.stage)) actions.append(link('比较航线',()=>plan(o)));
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
    const filtered = orderScope || $('order-query').value.trim() || $('order-filter').value!=='all';
    $('order-scope').hidden = !orderScope;
    if (orderScope) {
      const prefix = orderScope.fromStore ? orderScope.fromStore + ' → ' : '';
      $('order-scope').textContent = prefix + orderScope.value + ' × 取消定位';
    }
    $('order-count').textContent = '共 ' + model.total + ' 单';
    orderPage=model.page;
    pager($('order-pages'),model.total,orderPage,model.page_size,page=>{orderPage=page;refresh()});
    $('orders-table').replaceChildren(model.orders.length
      ? table('配送任务', ['订单与餐品','配送与交接','当前进度','优先级 / 设备','调度操作'], model.orders.map(orderRow))
      : empty(filtered ? '没有匹配的订单' : '暂无配送订单',
        filtered ? '可调整阶段、搜索条件或取消节点定位。' : '客户下单后，可在这里查看履约进度。'));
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
    const orders = model.orders.filter(o => d.order_ids?.includes(o.id));
    const task = el('div', null, 'actions');
    for (const order of orders) {
      const orderLink=link(order.id, () => history(order));
      orderLink.classList.add('order-id');
      task.append(orderLink,link('上报轨迹',()=>track(order)));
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
      if(['fleet','capacity','queue_time'].includes(issue.kind))actions.append(link('协同调度',()=>navigate('coordination')));
    }
    tr.append(title, cell(related), cell(issue.owner),
      cell(tag(issue.status, issue.closed ? '' : issue.status === '待处理' ? 'warn' : 'moving')), cell(actions));
    return tr;
  }

  function incidents() {
    $('issue-results').textContent = '共 ' + model.incident_total + ' 项';
    issuePage=model.incident_page;
    pager($('issue-pages'),model.incident_total,issuePage,model.page_size,page=>{issuePage=page;refresh()});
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

  function renderView() {
    $('view-title').textContent = views.get(view);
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
    if (model?.screen===view) ({overview, coordination, fleet:()=>fleet.render(model), operations:()=>analytics.render(model.operations),
      advisor:()=>assistant.render(model),tasks, resources, incidents})[view]();
    else $('workspace').hidden=true;
  }

  for (const control of document.querySelectorAll('nav [data-view]')) {
    control.onclick = () => navigate(control.dataset.view);
  }
  document.querySelector('.skip-link').onclick = event => {
    event.preventDefault();
    $('main').focus();
  };
  window.addEventListener('hashchange', () => {
    const next = location.hash.slice(1);
    view = views.has(next) ? next : 'overview';
    if(view!=='coordination')scenario='live';
    renderView();
    refresh();
  });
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
  $('order-query').oninput = $('order-filter').onchange = () => {orderPage = 1; refresh();};
  $('order-scope').onclick = () => {orderScope = null; orderPage = 1; refresh();};
  $('device-scope').onclick = () => {deviceScope = null; resources();};
  $('fleet-filter').onchange = resources;
  $('issue-query').oninput = $('issue-filter').onchange = $('issue-level').onchange = () => {
    $('issue-level').disabled=$('issue-filter').value==='closed';
    if($('issue-level').disabled)$('issue-level').value='';
    issuePage=1;
    refresh();
  };

  function render(next) {
    model = next;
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
      renderView();
      previousData = signature;
    }else if(view==='overview')atlas.render(next);
    if (view==='overview') atlas.tick(next.as_of);
    if (view==='tasks') {
      for (const age of document.querySelectorAll('#orders-table .age')) {
        const minutes=Math.max(0,Math.floor((next.as_of-Number(age.dataset.since))/60));
        age.textContent=minutes?'已等 '+minutes+' 分钟':'刚刚更新';
      }
    }
  }

  function stale() {
    atlas.stale();
    if(view==='advisor')assistant.stale();
    if(view==='fleet')fleet.stale();
    $('review-batch').disabled=true;
    previousData='';
    const status = $('sync-state');
    status.dataset.state = 'stale';
    status.textContent = model ? '上次同步 ' + new Date(model.as_of * 1000).toLocaleTimeString('zh-CN', {hour12:false,timeZone:'Asia/Shanghai'}) : '尚未同步';
  }
  return {render, query, stale, dispose(){atlas.dispose();analytics.hide()}, focusOrder:id => openOrders('all', {field:'id', value:id}), focusDevice:id => openFleet('all', id)};
}
