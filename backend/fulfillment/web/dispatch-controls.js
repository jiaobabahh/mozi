import {button,el,time} from './workspace-ui.js?v=2';
import {chooseDevice} from './dispatch-choice.js';

const $=id=>document.getElementById(id);
const modes={
  manual:['手动派单','调度员逐单选设备，系统检查设备和站位。'],
  recommend:['智能推荐','综合距离、电量、载荷与近期负载，支持批量确认。'],
  auto:['全自动','自动批量匹配订单，接货前设备异常时优先改派。']
};

export function displayPolicy(model){
  const mode=model.policy.mode;
  $('policy-strip').dataset.mode=mode;
  $('mode-label').textContent=modes[mode][0];
  $('mode-note').textContent=modes[mode][1];
  $('change-policy').hidden=model.role!=='dispatch';
  $('change-policy').textContent=mode==='auto'?'切换或暂停':'切换模式';
}

export function modePanel(policy,api){
  let selected=policy.mode;
  const options=el('div',null,'strategy-options'),warning=el('p',null,'policy-warning');
  const check=el('input'),ack=el('label','');
  check.type='checkbox';
  ack.append(check,el('span','确认自动处理当前队列和后续订单，包括接货前的异常改派。'));
  function paint(){
    for(const item of options.children)item.setAttribute('aria-pressed',String(item.dataset.mode===selected));
    ack.hidden=selected!=='auto'||selected===policy.mode;
    warning.textContent=selected==='auto'?'只调度系统内的订单。缺少有效设备状态、点位或重量时等待人工处理。已接管的订单保持不变。':
      '本工作台的派单模式对所有调度员生效。已分配的设备和站位会保留。';
    $('confirm').textContent='切换至'+modes[selected][0];
    $('confirm').disabled=selected===policy.mode||(!ack.hidden&&!check.checked);
  }
  for(const [key,[name,description]] of Object.entries(modes)){
    const row=button('',()=>{selected=key;check.checked=false;paint()});
    row.dataset.mode=key;
    row.append(el('strong',name),el('span',description));
    if(key===policy.mode)row.append(el('small','当前'));
    options.append(row);
  }
  check.onchange=paint;
  return {title:'派单模式',fields:[options,warning,ack],refresh(model){
    if(model.policy.version!==policy.version){
      $('confirm').disabled=true;
      options.querySelectorAll('button').forEach(b=>b.disabled=true);
      check.disabled=true;
      warning.textContent='模式已被其他调度员修改，请返回后重新打开。';
    }else paint();
  },async submit(){
    const result=await api('dispatch/policy',{mode:selected,version:policy.version});
    return '当前模式 · '+modes[result.mode][0];
  }};
}

export function decisionPanel(api){
  const list=el('div','正在读取…','decision-list');
  let request=0,signature=null;
  return {title:'调度决策记录',fields:[el('small','最近 30 条派单、接管、航线和充电记录','muted'),list],
    async refresh(model,current){
      const id=++request;
      try{
        const data=await api('dispatch/decisions');
        if(!current()||id!==request||signature===JSON.stringify(data))return;
        signature=JSON.stringify(data);
        list.replaceChildren();
        if(!data.length)list.append(el('p','还没有派单或策略变更记录。'));
        for(const e of data){
          const row=el('article');
          row.append(el('strong',e.action),el('time',time(e.at)+' · '+e.actor));
          if(e.order_id)row.append(el('small',e.order_id));
          if(e.detail)row.append(el('p',e.detail));
          list.append(row);
        }
      }catch{if(current()&&id===request){signature=null;list.textContent='暂时无法读取，正在重试。'}}
    }};
}

function deviceCard(item,index,plan,choose){
  const node=button('',choose);
  node.className='candidate';
  node.dataset.device=item.id;
  node.disabled=!item.selectable;
  const identity=el('div',null,'candidate-name');
  const rated=item.score!=null, best=plan.recommended===item.id;
  if(rated)identity.append(el('span',String(index+1).padStart(2,'0'),'candidate-rank'));
  identity.append(el('strong',item.id),el('span',item.carrier));
  if(best)identity.append(el('b','推荐','pick-label'));
  const status=el('div',null,'candidate-status');
  if(rated){
    status.append(el('strong',item.score.toFixed(1)),el('small',' 分'));
  }else status.textContent=item.selectable?'人工选择':'不可选';
  const facts=el('div',null,'candidate-facts');
  const battery=el('span',null,'power-readout');
  if(item.battery!=null){
    const shape=el('i'),fill=el('i');
    fill.style.width=item.battery+'%';
    shape.append(fill);
    battery.append(shape);
  }
  battery.append(item.battery==null?'电量未知':item.battery+'%'+(item.charging?' · 充电中':''));
  facts.append(battery,el('span',item.max_payload_g?('载荷上限 '+item.max_payload_g+' g'):'载荷未知'));
  if(item.pickup_km!=null)facts.prepend(el('span','距商家 '+item.pickup_km.toFixed(2)+' km'));
  if(item.energy)facts.append(el('span','模拟 '+Math.ceil(item.seconds/60)+' 分钟 · 耗电 '+item.energy.cost_pct+'% · 到站余电 '+item.energy.arrival_pct+'%'));
  const foot=el('div',item.reason,'candidate-reason');
  if(item.telemetry_at)foot.append(el('time',new Date(item.telemetry_at*1000).toLocaleTimeString('zh-CN',{hour12:false})+' 上报'));
  node.append(identity,status,facts,foot);
  return node;
}

export function assignment(order,api){
  const path='orders/'+encodeURIComponent(order.id);
  const summary=el('div',null,'trip-summary'),scope=el('span'),details=el('span');
  summary.append(el('strong',order.store+' → '+order.station),scope,details);
  const options=el('div',null,'candidates'),message=el('p','正在核对设备与站位…','match-message');
  const hint=el('small',null,'match-rule');
  message.setAttribute('role','status');
  let plan,selection,signature=null,request=0;
  function renderChoice(){
    for(const node of options.children)node.setAttribute('aria-pressed',String(node.dataset.device===selection.id));
    const recommended=selection.id&&selection.id===plan.recommended;
    $('confirm').textContent=selection.id?(recommended?'采纳推荐 · ':'确认分配 · ')+selection.id:'请选择设备';
    $('confirm').disabled=!selection.id;
    if(!plan.devices.some(d=>d.selectable)){
      message.textContent=plan.station.load>=plan.station.capacity&&!order.device?'取餐站已满，等待核验释放站位。':'暂无可分配设备，请先处理设备状态。';
    }else if(!selection.id)message.textContent='请选择设备。资料不完整时，须先人工核实。';
    else if(recommended)message.textContent='推荐 '+selection.id+'，可改选其他设备。';
    else message.textContent='已手动选择 '+selection.id+'，请确认设备状态适合本单。';
  }
  function fail(text){
    message.textContent=text;
    options.replaceChildren();
    $('confirm').disabled=true;
    signature=null;
    selection=null;
    plan=null;
  }
  async function refresh(model,current){
    const id=++request;
    if(!plan)$('confirm').disabled=true;
    const row=model.orders.find(o=>o.id===order.id);
    if(row?.version!==order.version||!row.actions.includes('assign')||row.companion?.id!==order.companion?.id){
      fail('订单已变化，请返回队列查看最新进度。');return;
    }
    try{
      const next=await api(path+'/candidates');
      if(id!==request||!current())return;
      if(next.version!==order.version){fail('订单已变化，请返回队列重新选择。');return}
      if(signature===JSON.stringify(next)){renderChoice();return}
      const focus=options.contains(document.activeElement)?document.activeElement.dataset.device:null;
      plan=next;
      const previous=selection;
      selection=chooseDevice(plan,previous);
      const station=plan.station;
      scope.textContent=order.item+' · '+(plan.weight_g?plan.weight_g+' g':'重量未知')+' · 站位 '+station.load+' / '+station.capacity;
      details.textContent=modes[plan.policy.mode][0]+(order.device?' · 原设备 '+order.device:'')+(order.manual_hold?' · 人工接管中':'');
      if(order.companion)details.textContent+='。改派将拆分合送，另一单 '+order.companion.id+' 仍由原设备配送。';
      const manual=plan.policy.mode==='manual';
      hint.textContent=manual?'手动模式不计算推荐排名。':
        (plan.demo?'试用点位 · ':'')+'取货距离 50 分、电量 30 分、载荷余量 20 分。距离为直线估算，评分仅用于派单。';
      options.replaceChildren(...plan.devices.map((item,index)=>deviceCard(item,index,plan,()=>{
        selection=chooseDevice(plan,selection,item.id);
        renderChoice();
      })));
      renderChoice();
      if(previous?.id&&!selection.id)message.textContent='候选或模式已变化，请重新选择设备。';
      if(focus)[...options.children].find(n=>n.dataset.device===focus)?.focus({preventScroll:true});
      signature=JSON.stringify(plan);
    }catch{
      if(id===request&&current())fail('无法获取候选设备，请检查网络或返回队列。');
    }
  }
  async function submit(){
    if(!plan||!selection.id)throw Error('请先选择设备。');
    const device=selection.id;
    await api(path+'/actions',{version:order.version,action:'assign',device,
      policy_version:selection.version,recommended:plan.recommended===device});
    return order.id+' 已分配给 '+device;
  }
  return {title:order.device?'改派任务':'分配运力',fields:[summary,message,options,hint],refresh,submit};
}
