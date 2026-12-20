import {forget, isTrial, offlineExit, requestJson, sessionToken, signOut} from './session.js?v=4';
import {button, el, time} from './workspace-ui.js?v=2';
import {assignment,modePanel,decisionPanel} from './dispatch-controls.js';

const $ = id => document.getElementById(id);
const portal = document.body.dataset.portal;
const entry=portal==='partner'?'/?roles=partner':'/';
const exitPage='/?roles';
const dialog = document.querySelector('dialog');
const labels = {
  accept:'接单', reject:'拒单', ready:'确认备餐完成', assign:'分配运力', priority:'调整优先级',
  load:'确认接货', arrive:'确认到站', handover:'确认交接', online:'设备上线', offline:'设备下线',
  verify_pickup:'核验取餐码', record_load:'补录接货', resolve_pickup:'复核已取餐',
  heartbeat:'上报心跳', position:'上报位置', telemetry:'上报状态', takeover:'人工接管',resume:'恢复调度'
};
let key = sessionToken(), epoch = 0, sequence = 0, latest = null, timer = null, desk = null;
let submit = null, syncDialog = null, dialogTicket = 0, saving = false, feedbackTimer = null;
let playback = null, disconnected = false;
function closePlayer(){
  playback?.dispose();
  playback=null;
  dialog.classList.remove('playback','smart-dialog','route-dialog');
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
    $('desk-return').hidden=$('view-loading').hidden=true;
    for (const id of ['role','issue-count','sync-state']) $(id).textContent='';
  }
  $('logout').hidden = true;
  $('status').textContent = '';
}

function scheduleSearch() {
  // Invalidate outstanding polls immediately so they cannot refill a newly filtered table.
  sequence++;
  clearTimeout(timer);
  timer = setTimeout(refresh, 220);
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
    disconnected = false;
    if (model.scanner?.failures) {
      $('status').textContent='定时检查已连续失败 '+model.scanner.failures+' 次，系统正在重试。上次成功 '+time(model.scanner.last_success);
    }
    if (dialog.open && syncDialog && !saving) syncDialog(model);
  } catch (error) {
    if (turn !== epoch || request !== sequence) return;
    if (error.status === 401 || error.status === 403) {
      clear();
      if (error.status === 401) forget();
      location.replace(exitPage);
      return;
    }
    disconnected = true;
    desk?.stale?.();
    if (dialog.open && submit) {
      // Invalidate pending panel callbacks too. A recovered poll must not authorize an old draft.
      dialogTicket++;
      submit = syncDialog = null;
      $('confirm').hidden = $('confirm').disabled = true;
      $('dialog-error').textContent = '同步中断，已暂停提交。恢复后请返回列表，核对最新进度再操作。';
    }
    $('status').textContent = '同步失败，已暂停操作。请检查连接，系统将自动重试。';
  } finally {
    if (turn === epoch && request === sequence && key) timer = setTimeout(refresh, 4000);
  }
}

$('logout').onclick = async () => {
  clear();
  $('status').textContent='本机已退出，正在注销服务器会话…';
  if (await signOut()) { location.replace(exitPage); return; }
  const login=button('返回入口',()=>location.replace(exitPage));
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
  if (!submit || saving || disconnected || $('confirm').disabled) return;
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
    if (dialog.open && ticket === dialogTicket && !disconnected) {
      $('confirm').disabled = false;
      if (syncDialog && latest) syncDialog(latest);
    }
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
  const guidance=el('p',issue.advice,'detail-line');
  guidance.hidden=!issue.advice;
  const fields=[links,details,guidance,timeline];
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
      guidance.hidden=!current.advice;
      guidance.textContent=current.severity+' · '+current.advice;
      timeline.replaceChildren(...records(current.history));
      if (canReply) {
        $('confirm').disabled=!!current.closed||saving||disconnected;
        input.disabled=!!current.closed;
        if(current.closed)$('dialog-error').textContent='此申请已答复，请查看最新记录。';
      }
    } catch {
      if (ticket===dialogTicket && dialog.open) {
        timeline.textContent='读取记录失败，稍后自动重试。';
        if (canReply) $('confirm').disabled=true;
      }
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

function openDispatchPanel(panel) {
  editor(panel.title,panel.fields,panel.submit);
  dialog.classList.add('smart-dialog');
  if(panel.dispose)playback=panel;
  if(panel.className)dialog.classList.add(panel.className);
  const ticket=dialogTicket;
  syncDialog=model=>panel.refresh(model,()=>ticket===dialogTicket&&dialog.open&&!saving);
  syncDialog(latest);
}

function action(order, act) {
  if (act === 'assign') { openDispatchPanel(assignment(order,api)); return; }
  const body = {version:order.version, action:act};
  const content = [el('strong', order.item+' · '+order.station),el('p', order.id + ' · ' + order.label)];
  if(order.companion && ['load','record_load','arrive'].includes(act)){
    body.companion=order.companion;
    content.push(el('strong','本趟合送 2 单'),el('p',(order.secondItem||'另一份餐品')+' · '+order.companion.id),
      el('p','请核对两份餐品。本次操作会同时更新两单，站点将逐单交接。'));
  }
  if (act==='takeover') content.push(el('p','仅暂停本单的自动派单和自动改派。原有设备与站位保留，配送方仍可接货。','detail-line'));
  if (act==='resume') content.push(el('p','本单将重新跟随当前模式。全自动模式下可能立即派单或改派。','detail-line'));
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
    if (current?.version !== order.version || !current.actions.includes(act)
        || JSON.stringify(current.companion)!==JSON.stringify(order.companion)) {
      $('confirm').disabled = true;
      $('dialog-error').textContent = '订单已更新，请返回查看最新进度。';
    }
  };
}

function report(d,action) {
  const body={action}, fields=[el('p',d.id)];
  const altitude=el('input');
  Object.assign(altitude,{name:'altitude_m',type:'number',min:0,step:'any',placeholder:'留空表示高度未知'});
  const heightField=el('label','离地高度（米，选填）');
  heightField.append(altitude);
  function height(){
    return altitude.value===''?{}:{altitude_m:altitude.valueAsNumber};
  }
  if(action==='telemetry'){
    const telemetry=el('div',null,'telemetry-inputs');
    const controls={};
    for(const [name,label,min,max,step] of [
      ['longitude','经度',-180,180,'any'],['latitude','纬度',-90,90,'any'],
      ['battery','当前电量（%）',0,100,1],['max_payload_g','最大载荷（克）',1,100000,1]
    ]){
      const input=el('input'),wrap=el('label',label);
      Object.assign(input,{name,type:'number',required:true,min,max,step});
      if(name==='max_payload_g'&&d[name]!=null)input.value=d[name];
      controls[name]=input;
      wrap.append(input);telemetry.append(wrap);
    }
    const charging=el('select'),state=el('label','充电状态');
    charging.name='charging';charging.required=true;
    charging.add(new Option('请选择',''));
    charging.add(new Option('未充电','no'));charging.add(new Option('充电中','yes'));
    state.append(charging);
    if(d.order_id)telemetry.append(heightField);
    fields.push(el('small',d.order_id?'位置会同时记录到当前订单 '+d.order_ids.join('、'):'空闲位置用于匹配任务，不写入订单轨迹。'),
      el('small','请按当前状态填写 WGS84 经纬度及设备参数，5 分钟后需重新上报。'),telemetry,state);
    editor('上报设备状态',fields,async()=>{
      const values=Object.fromEntries(Object.entries(controls).map(([key,node])=>[key,node.valueAsNumber]));
      await api('devices/'+encodeURIComponent(d.id)+'/report',{action,order_id:d.order_id,...values,...height(),charging:charging.value==='yes'});
      return d.id+' · 状态已更新';
    });
    syncDialog=model=>{
      const current=model.devices.find(row=>row.id===d.id);
      const changed=!current||JSON.stringify(current.order_ids)!==JSON.stringify(d.order_ids)||current.manually_offline;
      $('confirm').disabled=changed;
      if(changed)$('dialog-error').textContent='设备或任务已变化，请返回后重新上报。';
    };
    return;
  }
  const inputs=[];
  if (action==='position' && d.order_id) {
    fields.push(el('small','当前订单 '+d.order_ids.join('、')+'。请填写 WGS84 经纬度，全部留空只更新时间。','muted'));
    for (const [name,label,max] of [['longitude','经度',180],['latitude','纬度',90]]) {
      const input=el('input'), wrap=el('label',label+'（可选）');
      input.type='number';input.min=-max;input.max=max;input.step='any';input.name=name;
      wrap.append(input);fields.push(wrap);inputs.push(input);
    }
    fields.push(heightField);
  }
  editor(labels[action],fields,async()=>{
    const supplied=inputs.filter(input=>input.value!=='');
    if(supplied.length!==2&&(supplied.length||altitude.value!==''))throw Error('请同时填写经度和纬度，或全部留空。');
    const point=supplied.length?{order_id:d.order_id,longitude:+inputs[0].value,latitude:+inputs[1].value,...height()}:{};
    await api('devices/'+encodeURIComponent(d.id)+'/report',{...body,...point});
    return d.id+' · '+labels[action]+'成功';
  });
  if(action==='position')syncDialog=model=>{
    const current=model.devices.find(item=>item.id===d.id);
    if(!current||JSON.stringify(current.order_ids)!==JSON.stringify(d.order_ids)){
      $('confirm').disabled=true;
      $('dialog-error').textContent='设备关联订单已变化，请返回后重新上报。';
    }
  };
}

async function track(order) {
  const chart=el('div','正在读取本单位置…');
  const message=el('p','','muted');
  editor(order.sample?'示例轨迹回放':'上报轨迹',[el('strong',order.id),chart,message],null);
  dialog.classList.add('playback');
  const ticket=dialogTicket;
  let loading=false;
  syncDialog=async()=>{
    if(loading)return;
    loading=true;
    try{
      const [{createPlayback},points]=await Promise.all([
        import('./track.js?v=4'),order.sample||api('orders/'+encodeURIComponent(order.id)+'/positions')
      ]);
      if(ticket!==dialogTicket || !dialog.open)return;
      const tiles=latest.geography ? latest.geography.tiles : latest.map_tiles;
      playback??=createPlayback(chart,tiles,!!order.sample);
      playback.update(points);
      if(order.sample)syncDialog=null;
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
  if(isTrial())$('logout').textContent='切换角色';
  if (portal === 'dispatch') {
    const {createDispatchDesk} = await import('./dispatch.js?v=12');
    const {batchReview,batchRules}=await import('./coordination.js?v=2');
    const review=()=>openDispatchPanel(batchReview(latest.batch,api));
    const rules=()=>openDispatchPanel(batchRules());
    const {flightPanel}=await import('./flight.js');
    const {chargePanel}=await import('./energy.js');
    const plan=order=>openDispatchPanel(flightPanel(latest,order,api));
    const charge=(action,id)=>openDispatchPanel(chargePanel(latest,action,id,api));
    $('change-policy').onclick=()=>openDispatchPanel(modePanel(latest.policy,api));
    $('show-decisions').onclick=()=>openDispatchPanel(decisionPanel(api));
    desk = createDispatchDesk({act:action, history, issueHistory, note, refresh, scheduleSearch, track, plan, charge,review,rules,api,openPanel:openDispatchPanel});
  } else {
    const {createPartnerDesk}=await import('./partner.js?v=6');
    desk=createPartnerDesk({act:action,labels,report,refresh});
  }
  refresh();
} else location.replace(entry);
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
