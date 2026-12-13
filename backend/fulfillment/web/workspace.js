import {forget, offlineExit, requestJson, sessionToken, signOut} from './session.js?v=3';
import {button, el, time} from './workspace-ui.js?v=2';

const $ = id => document.getElementById(id);
const portal = document.body.dataset.portal;
const dialog = document.querySelector('dialog');
const labels = {
  accept:'接单', reject:'拒单', ready:'确认备餐完成', assign:'分配运力', priority:'调整优先级',
  load:'确认接货', arrive:'确认到站', handover:'确认交接', online:'设备上线', offline:'设备下线',
  verify_pickup:'核验取餐码', record_load:'补录接货', resolve_pickup:'复核已取餐',
  heartbeat:'上报心跳', position:'上报位置'
};
let key = sessionToken(), epoch = 0, sequence = 0, latest = null, timer = null, desk = null;
let submit = null, syncDialog = null, dialogTicket = 0, saving = false, feedbackTimer = null;
let playback = null;
function closePlayer(){
  playback?.dispose();
  playback=null;
  dialog.classList.remove('playback');
}
dialog.addEventListener('close',()=>{if(!dialog.open)closePlayer()});

function api(path, data) {
  return requestJson('/api/' + path, {
    method: data ? 'POST' : 'GET', cache:'no-store',
    headers: {Authorization:'Bearer ' + key, 'Content-Type':'application/json'},
    body: data ? JSON.stringify(data) : undefined
  });
}

function clear() {
  epoch++;
  desk?.dispose?.();
  closePlayer();
  key = '';
  latest = null;
  clearTimeout(timer);
  clearTimeout(feedbackTimer);
  dialogTicket++;
  submit = syncDialog = null;
  dialog.close();
  $('fields').replaceChildren();
  $('dialog-error').textContent = '';
  $('feedback').textContent = '';
  $('workspace').hidden=true;
  $('workspace').replaceChildren();
  $('identity').textContent = '';
  if (portal==='dispatch') {
    document.querySelector('.rail nav').hidden=true;
    $('refresh').hidden=true;
    for (const id of ['role','issue-count','sync-state']) $(id).textContent='';
  }
  $('logout').hidden = true;
  $('status').textContent = '';
}

async function refresh() {
  if (!key) return;
  const turn = epoch, request = ++sequence;
  clearTimeout(timer);
  try {
    const model = await api('workspace/' + portal + '?' + desk.query());
    if (turn !== epoch || request !== sequence) return;
    latest = model;
    $('status').textContent = '';
    $('logout').hidden = false;
    desk.render(model);
    if (model.scanner?.failures) {
      $('status').textContent='定时检查已连续失败 '+model.scanner.failures+' 次，系统正在重试。上次成功 '+time(model.scanner.last_success);
    }
    if (dialog.open && syncDialog && !saving) syncDialog(model);
  } catch (error) {
    if (turn !== epoch || request !== sequence) return;
    if (error.status === 401 || error.status === 403) {
      clear();
      if (error.status === 401) forget();
      location.replace('/');
      return;
    }
    desk?.stale?.();
    $('status').textContent = '同步失败，请检查连接后重试。';
  } finally {
    if (turn === epoch && request === sequence && key) timer = setTimeout(refresh, 4000);
  }
}

$('logout').onclick = async () => {
  clear();
  $('status').textContent='本机已退出，正在注销服务器会话…';
  if (await signOut()) { location.replace('/'); return; }
  const login=button('重新登录',()=>location.replace('/'));
  $('status').replaceChildren(offlineExit,login);
  login.focus();
};
$('cancel').onclick = () => dialog.close();

function editor(title, content, onSubmit) {
  closePlayer();
  dialogTicket++;
  $('dialog-title').textContent = title;
  $('fields').replaceChildren(...content);
  $('dialog-error').textContent = '';
  $('confirm').hidden = !onSubmit;
  $('confirm').textContent = '确认';
  $('confirm').disabled = false;
  submit = onSubmit;
  syncDialog = null;
  if (!dialog.open) dialog.showModal();
}

function feedback(message) {
  const output = $('feedback');
  if (!output || !message) return;
  clearTimeout(feedbackTimer);
  output.textContent = message;
  feedbackTimer = setTimeout(() => { output.textContent = ''; }, 5000);
}

$('edit').onsubmit = async event => {
  event.preventDefault();
  if (!submit || saving || $('confirm').disabled) return;
  const turn = epoch, ticket = dialogTicket;
  saving = true;
  $('confirm').disabled = true;
  try {
    const result = await submit();
    if (turn !== epoch) return;
    if (ticket === dialogTicket) dialog.close();
    if (typeof result === 'string') feedback(result);
    await refresh();
  } catch (error) {
    if (turn === epoch && ticket === dialogTicket && dialog.open) {
      $('dialog-error').textContent = error.message;
      await refresh();
    }
  } finally {
    saving = false;
    $('confirm').disabled = false;
    if (dialog.open && syncDialog && latest) syncDialog(latest);
  }
};

function field(title, control) {
  const label = el('label', title);
  label.htmlFor = control.id = 'action-input';
  return [label, control];
}

function records(events) {
  return events.map(e => {
    const row = el('div', null, 'record');
    row.append(el('strong', e.action), el('p', [time(e.at), e.actor, e.detail].filter(Boolean).join(' · ')));
    return row;
  });
}

async function history(order) {
  const timeline = el('div', '正在读取操作记录…');
  editor('订单操作记录', [
    el('strong', order.id), el('p', order.store + ' → ' + order.station + ' · ' + order.item),
    el('p', '当前 ' + order.owner + ' / 下一步 ' + order.successor + ' · ' + order.label, 'detail-line'),
    el('p', '更新于 ' + time(order.changed) + (order.scheduled ? '　预约 ' + time(order.scheduled) : ''), 'muted'),
    ...(order.device?[button('查看上报轨迹',()=>track(order))]:[]),timeline
  ], null);
  const turn = epoch, ticket = dialogTicket;
  try {
    const events = await api('orders/' + encodeURIComponent(order.id) + '/history');
    if (turn === epoch && ticket === dialogTicket && dialog.open) {
      timeline.replaceChildren(...(events.length ? records(events) : [el('p', '暂无操作记录')]));
    }
  } catch (error) {
    if (turn === epoch && ticket === dialogTicket && dialog.open) timeline.textContent = error.message;
  }
}

function issueHistory(issue) {
  const details = el('p', '', 'detail-line'), timeline = el('div'), links = el('div', null, 'actions');
  if (issue.order_id) links.append(button('订单 ' + issue.order_id, () => { dialog.close(); desk.focusOrder(issue.order_id); }));
  if (issue.device) links.append(button('设备 ' + issue.device, () => { dialog.close(); desk.focusDevice(issue.device); }));
  const canReply=latest.role==='dispatch' && !issue.closed && ['complaint','refund'].includes(issue.kind);
  const input=el('textarea');
  input.maxLength=300;
  input.required=true;
  const fields=[links,details,timeline];
  if (canReply) fields.push(...field('公开答复 · 顾客可见',input),
    el('small','答复后关闭本次申请，配送状态不变。此操作不会发起支付退款。','muted'));
  editor(issue.label,fields,canReply?async()=>{
    await api('incidents/'+issue.id+'/reply',{reply:input.value.trim()});
    return '已答复顾客，申请已关闭';
  }:null);
  if (canReply) {
    $('confirm').textContent='发送答复';
    $('confirm').disabled=true;
  }
  const ticket=dialogTicket;
  let loading=false;
  timeline.textContent='正在读取处理记录…';
  syncDialog = async () => {
    if (loading) return;
    loading=true;
    try {
      const current=await api('incidents/'+issue.id+'/history');
      if (ticket!==dialogTicket || !dialog.open) return;
      details.textContent=current.status+' · 负责人 '+current.owner;
      timeline.replaceChildren(...records(current.history));
      if (canReply) {
        $('confirm').disabled=!!current.closed||saving;
        input.disabled=!!current.closed;
        if(current.closed)$('dialog-error').textContent='此申请已答复，请查看最新记录。';
      }
    } catch {
      if (ticket===dialogTicket && dialog.open) timeline.textContent='读取记录失败，稍后自动重试。';
    } finally { loading=false; }
  };
  syncDialog();
}

function note(issue) {
  const input = el('textarea');
  let pending=null;
  input.required = true;
  input.maxLength = 300;
  editor('受理并记录', [el('strong', issue.label), el('p', [issue.order_id, issue.device].filter(Boolean).join(' · ')),
    ...field('内部处理进展 · 顾客不可见', input)], async () => {
    const text=input.value.trim();
    if (pending?.note!==text) pending={note:text,request_key:crypto.randomUUID()};
    await api('incidents/' + issue.id + '/notes', pending);
    return '已保存异常处理记录';
  });
  syncDialog = model => {
    const current = model.incidents.find(i => i.id === issue.id);
    $('confirm').disabled = !current || !!current.closed || model.role !== 'dispatch';
    if ($('confirm').disabled) $('dialog-error').textContent = '异常状态已更新，请返回查看处理记录。';
  };
}

function assignment(order) {
  const select = el('select');
  select.required = true;
  const stationInfo = el('p', '', 'detail-line'), reason = el('p', '', 'muted');
  const title = order.device ? '改派任务' : labels.assign;
  editor(title, [el('strong', order.id), el('p', order.store + ' → ' + order.station), stationInfo,
    ...field('可用配送设备', select), reason], async () => {
    const device = select.value;
    await api('orders/' + encodeURIComponent(order.id) + '/actions', {version:order.version, action:'assign', device});
    return order.id + ' 已分配给 ' + device;
  });
  let previousChoices = null;
  syncDialog = model => {
    const current = model.orders.find(o => o.id === order.id);
    const station = model.stations.find(s => s.id === order.station);
    const choices = model.devices.filter(d => d.available);
    const options = JSON.stringify(choices.map(d => [d.id, d.carrier]));
    if (previousChoices !== options) {
      const prior = select.value;
      select.replaceChildren(new Option('请选择配送设备', ''));
      for (const device of choices) select.add(new Option(device.id + ' · ' + device.carrier, device.id));
      if (choices.some(d => d.id === prior)) select.value = prior;
      else if (!prior && choices.length === 1) select.value = choices[0].id;
      previousChoices = options;
    }
    stationInfo.textContent = station
      ? station.id + ' · 占用 ' + station.load + ' / ' + station.capacity + ' 位' + (order.device ? ' · 当前设备 ' + order.device : '')
      : '取餐站资料暂不可用';
    let blocked = '';
    if (current?.version !== order.version || !current.actions.includes('assign')) blocked = '订单已更新，请返回队列重新选择。';
    else if (!station || (!order.device && station.load >= station.capacity)) blocked = '站点无可用交接位，请等待容量释放。';
    else if (!choices.length) blocked = '暂无可用运力，请等待配送设备上线或释放。';
    reason.textContent = blocked || '可用运力 ' + choices.length + ' 台';
    select.disabled = !!blocked;
    $('confirm').disabled = !!blocked || !select.value || saving;
  };
  select.onchange = () => syncDialog(latest);
  syncDialog(latest);
}

function action(order, act) {
  if (act === 'assign') { assignment(order); return; }
  const body = {version:order.version, action:act};
  const content = [el('strong', order.item+' · '+order.station),el('p', order.id + ' · ' + order.label)];
  const instructions = {reject:'向客户说明原因', record_load:'确认已实际接货，填写核实情况和补录原因',
    resolve_pickup:'请先向站点核实餐品已取走，填写核查依据。确认后将释放站位。'};
  let input;
  if (act === 'priority') {
    input = el('select');
    ['普通','优先','紧急'].forEach((name, index) => input.add(new Option(name, String(index))));
    input.value = String(order.priority);
    content.push(...field('任务优先级', input));
  } else if (act === 'verify_pickup') {
    input=el('input');
    input.maxLength=6;
    input.minLength=6;
    input.required=true;
    input.autocomplete='off';
    input.pattern='[a-fA-F0-9]{6}';
    content.push(...field('核对订单，输入顾客出示的 6 位取餐码',input));
  } else if (instructions[act]) {
    input = el('textarea');
    input.required = true;
    input.maxLength = 200;
    content.push(...field(instructions[act], input));
  }
  editor(labels[act], content, async () => {
    if (act === 'priority') body.priority = Number(input.value);
    if (instructions[act]) body.reason = input.value;
    if (act === 'verify_pickup') body.pickup_code=input.value.trim();
    await api('orders/' + encodeURIComponent(order.id) + '/actions', body);
    return order.id + ' · ' + labels[act] + '成功';
  });
  syncDialog = model => {
    const current = model.orders.find(o => o.id === order.id);
    if (current?.version !== order.version || !current.actions.includes(act)) {
      $('confirm').disabled = true;
      $('dialog-error').textContent = '订单已更新，请返回查看最新进度。';
    }
  };
}

function report(d,action) {
  const body={action}, fields=[el('p',d.id)];
  const inputs=[];
  if (action==='position' && d.order_id) {
    fields.push(el('small','当前订单 '+d.order_id+'。请填写 WGS84 经纬度，两项均留空只更新时间。','muted'));
    for (const [name,label,max] of [['longitude','经度',180],['latitude','纬度',90]]) {
      const input=el('input'), wrap=el('label',label+'（可选）');
      input.type='number';input.min=-max;input.max=max;input.step='any';input.name=name;
      wrap.append(input);fields.push(wrap);inputs.push(input);
    }
  }
  editor(labels[action],fields,async()=>{
    const supplied=inputs.filter(input=>input.value!=='');
    if(supplied.length===1)throw Error('请同时填写经度和纬度，或全部留空。');
    const point=supplied.length?{order_id:d.order_id,longitude:+inputs[0].value,latitude:+inputs[1].value}:{};
    await api('devices/'+encodeURIComponent(d.id)+'/report',{...body,...point});
    return d.id+' · '+labels[action]+'成功';
  });
}

async function track(order) {
  const chart=el('div','正在读取本单位置…');
  const message=el('p','','muted');
  editor('上报轨迹',[el('strong',order.id),chart,message],null);
  dialog.classList.add('playback');
  const ticket=dialogTicket;
  let loading=false;
  syncDialog=async()=>{
    if(loading)return;
    loading=true;
    try{
      const [{createPlayback},points]=await Promise.all([
        import('./track.js?v=2'),api('orders/'+encodeURIComponent(order.id)+'/positions')
      ]);
      if(ticket!==dialogTicket || !dialog.open)return;
      const tiles=latest.geography ? latest.geography.tiles : latest.map_tiles;
      playback??=createPlayback(chart,tiles);
      playback.update(points);
      message.textContent='';
    }catch{
      if(ticket===dialogTicket && dialog.open){
        if(!playback)chart.replaceChildren();
        message.textContent='读取上报位置失败，稍后自动重试。';
      }
    }finally{loading=false}
  };
  await syncDialog();
}

if (key) {
  if (portal === 'dispatch') {
    const {createDispatchDesk} = await import('./dispatch.js?v=4');
    desk = createDispatchDesk({act:action, history, issueHistory, note, refresh, track});
  } else {
    const {createPartnerDesk}=await import('./partner.js?v=3');
    desk=createPartnerDesk({act:action,labels,report,refresh});
  }
  refresh();
} else location.replace('/');
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
