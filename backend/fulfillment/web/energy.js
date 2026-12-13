import {button,el} from './workspace-ui.js?v=2';

const $=id=>document.getElementById(id);
const clock=stamp=>new Date(stamp*1000).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false,timeZone:'Asia/Shanghai'});
const eligible=model=>model.devices.filter(d=>!d.order_id&&!d.charge_station);
function link(label,action){
  const control=button(label,action);
  control.className='text-button';
  return control;
}

export function renderEnergy(model,charge){
  const board=$('energy-board'),schedule=$('schedule-charge');
  const writable=model.role==='dispatch';
  schedule.hidden=!writable;
  if(!model.energy){
    board.textContent='等待充电站数据';
    schedule.disabled=true;
    return;
  }
  const {sites}=model.energy;
  const total=field=>sites.reduce((n,s)=>n+s[field],0);
  const available=eligible(model);
  schedule.disabled=!available.length||!sites.length;
  schedule.onclick=()=>charge('enqueue');
  $('charge-summary').textContent='已占用 '+total('used')+' / '+total('slots')+' 位　·　排队 '+total('waiting')+' 台'+
    (available.length?'':'　·　暂无空闲设备');
  board.replaceChildren();
  for(const site of sites){
    const tile=el('article',null,'station-tile'),header=el('div',null,'resource-label');
    header.append(el('h3',site.id),el('span',site.used+' / '+site.slots+' 位','slot-count'));
    if(writable)header.append(link('调整容量',()=>charge('capacity',site.id)));
    const slots=el('div',null,'slot-track');
    slots.setAttribute('aria-hidden','true');
    for(let i=0;i<site.slots;i++)slots.append(el('i',null,i<site.used?'occupied':''));
    tile.append(header,slots);
    if(!site.queue.length)tile.append(el('p','全部空闲，可接受预约','muted'));
    const waitingOnUpdate=site.queue.some(q=>q.overdue);
    for(const q of site.queue){
      const line=el('div',null,'charge-row');
      const device=model.devices.find(d=>d.id===q.device);
      const battery=device?.battery==null?'':' · '+device.battery+'%';
      const occupied=q.admitted!=null;
      const state=occupied?(q.charging?'充电中':'已占位'):'排队中';
      const timing=q.overdue?'预计时间已过，待设备确认':
        !occupied&&waitingOnUpdate?'前序设备待确认':occupied?'预计 '+clock(q.finish)+' 达标':'预计 '+clock(q.start)+' 入位';
      const info=el('div');
      info.append(el('strong',q.device+battery),el('small',timing,q.overdue?'attention':'muted'));
      line.append(info,el('span',state,'tag '+(q.overdue||!occupied?'warn':'good')));
      if(writable&&!q.charging)line.append(link('取消预约',()=>charge('cancel',q.device)));
      tile.append(line);
    }
    board.append(tile);
  }
  if(!sites.length)board.append(el('p','尚未配置充电站','muted'));
}

export function chargePanel(model,action,id,api){
  const {version,sites}=model.energy;
  const fields=[],device=el('select'),station=el('select'),slots=el('select');
  const title={enqueue:'安排充电',cancel:'取消充电预约',capacity:'调整充电位'}[action];
  const add=(label,control)=>{
    const field=el('label',label,'power-input');
    field.append(control);
    fields.push(field);
  };
  const note=el('p','','policy-warning');
  if(action==='enqueue'){
    for(const d of eligible(model)){
      device.add(new Option(d.id+' · '+(d.battery==null?'未报电量':d.battery+'%')+(d.telemetry_fresh&&d.online?'':' · 需指定站点'),d.id));
    }
    if(id)device.value=id;
    station.add(new Option('智能安排 · 按距离和等待时间选择',''));
    for(const s of sites)station.add(new Option(s.id+' · 空余 '+(s.slots-s.used)+' 位 · 等候 '+s.waiting+' 台',s.id));
    add('设备',device);
    add('充电站',station);
    note.textContent='排队和占位期间暂停派单。智能安排使用最近上报的坐标，预约只登记到调度台。';
  }else if(action==='capacity'){
    const site=sites.find(s=>s.id===id);
    for(let i=Math.max(1,site.used);i<=8;i++)slots.add(new Option(i+' 位',String(i)));
    slots.value=String(site.slots);
    add(site.id+' · 充电位数量',slots);
    note.textContent='新增空位将按排队顺序分配，取餐站容量保持不变。';
  }else{
    fields.push(el('strong',id+' · '+model.devices.find(d=>d.id===id).charge_station));
    note.textContent='请确认设备未在充电。取消后，符合条件的设备可重新参与派单。';
  }
  fields.push(note);
  let latest=model,validation='';
  function check(){
    const d=latest.devices.find(item=>item.id===(action==='enqueue'?device.value:id));
    const changed=latest.energy?.version!==version||
      (action==='enqueue'&&(!d||d.order_id||d.charge_station))||
      (action==='cancel'&&(!d?.charge_station||d.charging));
    const missing=action==='enqueue'&&!station.value&&(!d?.online||!d?.telemetry_fresh);
    $('confirm').textContent=title;
    $('confirm').disabled=!!(changed||missing);
    const warning=changed?'设备或队列已变化，请返回后重新确认。':
      missing?'设备缺少近期状态，请手动选择充电站。':'';
    if(warning||validation)$('dialog-error').textContent=warning;
    validation=warning;
  }
  device.onchange=station.onchange=()=>{$('dialog-error').textContent='';check()};
  return {title,fields,refresh(next){latest=next;check()},async submit(){
    const data=action==='capacity'?{station:id,slots:Number(slots.value)}:
      action==='cancel'?{device:id}:{device:device.value,station:station.value};
    const result=await api('dispatch/charging',{action,version,...data});
    return result.station+' · '+(action==='enqueue'?data.device+' 已登记充电预约':title+'成功');
  }};
}
