import {clock} from './timeline.js';

const action={continue:'继续配送',assign:'派出',reassign:'改派',wait:'等待',cancel:'取消'};
const lanes={express:'快线',direct:'直连线',eco:'经济线'};
const goals={time:'最快',distance:'最短',energy:'节能'};
const $=id=>document.getElementById(id);
function el(tag,text,cls=''){
  const node=document.createElement(tag);
  node.className=cls;
  node.textContent=text;
  return node;
}

export function dispatchPanel(report,method,recompute,clearProposal,tryDevice) {
  const box=$('decision-panel');
  const state=report?.decision;
  box.hidden=!state;
  if (!state) { box.replaceChildren(); return; }
  const previous=[...box.querySelectorAll('details[open]')].map(n=>n.dataset.id);
  const custom=report.source==='route';
  const stamp=new Date(report.as_of*1000).toLocaleTimeString('zh-CN',{hour12:false});
  const devices=new Map(state.devices.map(d=>[d.id,d]));
  const title=el('div','','resource');
  title.append(el('span',custom?'单程试算 · 从门店起飞':stamp+' 快照 · 每台设备只计当前一程'));
  if(!custom) {
    const refresh=el('button','更新快照','link');
    refresh.onclick=recompute;
    title.append(refresh);
  }
  const list=el('div','','detail-list');
  const matches=state.matches[method];
  for (const [i,t] of state.tasks.entries()) {
    const chosen=matches[i],route=report.routes[i];
    const card=el('details','');
    card.dataset.id=t.id;
    card.open=state.tasks.length===1||previous.includes(t.id);
    const station=state.stations.find(s=>s.id===t.station);
    const deadline=t.remaining_seconds<0?'已超时 '+clock(-t.remaining_seconds):'剩余 '+clock(t.remaining_seconds);
    const summary=chosen.device?(custom?'单程':action[chosen.action]+' '+chosen.device)+' · '+
      clock(chosen.seconds)+' 到站 · '+(chosen.late_by?'预计晚 '+clock(chosen.late_by):'可按时到站'):'未派出 · '+chosen.reason;
    card.append(el('summary',(state.tasks.length>1?route.station+' · ':'')+summary,chosen.late_by||!chosen.device?'reason':''));
    const origin=t.stage==='transit'?'上报位置':route.store;
    const conditions=[origin+' → '+route.station,goals[t.goal],t.closed?'关闭'+lanes[t.closed]:'全部开放',deadline];
    card.append(el('div',conditions.join(' · '),'cue'));
    if(!custom)card.append(el('div',
      (t.due_source==='route'?'按业务预计到站时间':'按试算时限扣除已等待时间')+
      ' · 站位 '+station.load+'/'+station.capacity+' · 充电 '+station.charging_used+'/'+station.charging_slots+
      (station.charging_waiting?' · 排队 '+station.charging_waiting+' 架':''),'cue'));
    if(t.proposal){
      const revert=el('button','恢复原单通道','link');
      revert.onclick=clearProposal;
      const line=el('div','仅试算本次改线 · ','reason');
      line.append(revert); card.append(line);
    }
    if(t.trial_device){
      const restore=el('button','恢复自动匹配','link');
      restore.onclick=()=>tryDevice(t.id,null);
      const line=el('div','试选 '+t.trial_device+' · ','cue');
      line.append(restore);card.append(line);
    }
    for (const c of t.candidates) {
      const d=devices.get(c.device);
      const picked=c.device===chosen.device&&c.action===chosen.action;
      const header=(custom?'模拟设备':action[c.action]+(c.device?' '+c.device:''))+
        (picked?' · 已选':'')+(d?.battery!=null?' · 电量 '+d.battery+'%':'')+
        (d?.max_payload_g?' · 载重上限 '+d.max_payload_g+' g':'');
      const row=el('div','','candidate');
      row.append(el('span',header,picked?'chosen':''));
      if(c.eligible&&!picked&&t.trial_device!==c.device) {
        const simulate=el('button','试选此设备','link');
        simulate.onclick=()=>tryDevice(t.id,c.device);
        row.append(simulate);
      }
      if (c.seconds!=null&&c.path) {
        const late=c.seconds-t.remaining_seconds;
        row.append(el('div',[lanes[c.lane],(c.distance_m/1000).toFixed(2)+' km',
          clock(c.seconds)+' 到站','余电 '+c.battery_after+'%',late>0?'晚 '+clock(late):late===0?'准时':'提前 '+clock(-late)].join(' · '),
          late>0?'reason':'cue'));
      }
      if(c.reason)row.append(el('div',c.reason,'reason'));
      card.append(row);
    }
    for (const a of t.alternatives) {
      card.append(el('div',action[a.action]+(a.seconds!=null?' '+clock(a.seconds):'')+' · '+a.reason,'cue'));
    }
    list.append(card);
  }
  box.replaceChildren(title,list);
}
