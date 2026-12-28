import {clock} from './timeline.js';

const phases={outbound:'取送',joint:'合送',inbound:'返航',charge:'充电',queued:'等位',stagger:'错峰'};

function append(parent,tag,cls,text='') {
  const node=document.createElement(tag);
  node.className=cls;
  node.textContent=text;
  parent.append(node);
  return node;
}

// Each band is both a time interval and a shortcut into the same map clock.
export function renderRounds(box,cycle,tracks,duration,jump) {
  box.replaceChildren();
  box.hidden=!cycle||!tracks.length||!duration;
  if(box.hidden)return ()=>{};
  const percent=at=>(100*at/duration)+'%';
  const head=append(box,'div','round-head');
  append(head,'strong','','预计排班');
  const flights=tracks.flatMap(t=>t.flights);
  for(const [key,label] of Object.entries(phases)) {
    if(key==='queued'&&!flights.some(j=>j.charge_start>j.assigned_at))continue;
    if(key==='joint'&&!flights.some(j=>j.stops.length>1))continue;
    if(key==='stagger'&&!flights.some(j=>j.separation_seconds>0))continue;
    if(key==='charge'&&!flights.some(j=>j.charge_seconds>0))continue;
    if(key==='inbound'&&!flights.some(j=>j.return_at>j.delivered_at))continue;
    if(key==='outbound'&&!flights.some(j=>j.stops.length===1))continue;
    append(head,'span',key,label);
  }
  const arrivals=new Set(cycle.releases.map(r=>r.at).filter(t=>t>0&&t<duration));
  if(arrivals.size)append(head,'span','release','来单');
  const list=append(box,'div','round-list');
  const meters=[];
  for(const track of tracks) {
    const {device,base,battery}=cycle.devices.find(d=>d.alias===track.id)||
      {device:track.id};
    const row=append(list,'div','round-row');
    const name=append(row,'span','round-device',device);
    name.title=base?device+' · 返航至'+base+' · 初始电量 '+battery+'%':device;
    const lane=append(row,'div','round-lane');
    for(const job of track.flights) {
      const segment=(phase,from,to,detail)=>{
        if(!(to>from))return;
        const band=append(lane,'button',phase);
        const text=[device,'第 '+job.round+' 趟',job.stops.map(s=>s.id).join('、'),phases[phase],
          clock(from)+' – '+clock(to),detail].filter(Boolean).join(' · ');
        band.title=text;
        band.setAttribute('aria-label',text);
        band.style.left=percent(from);
        band.style.width=percent(to-from);
        band.onclick=()=>jump(track.id,from);
        return band;
      };
      if(job.charge_start>job.assigned_at)segment('queued',job.assigned_at,job.charge_start,'等待充电位');
      if(job.charge_seconds>0)segment('charge',job.charge_start,job.charge_start+job.charge_seconds,
        Math.round(job.battery_at_charge)+'% → '+Math.round(job.battery_before)+'%');
      if(job.separation_seconds>0)segment('stagger',job.charge_start+job.charge_seconds,job.start,
        '错峰待飞 '+Math.ceil(job.separation_seconds)+' 秒'+(job.separation_reason?' · '+job.separation_reason:''));
      const joint=job.stops.length>1;
      const path=[job.route.store,...new Set(job.stops.map(s=>s.route.station+' '+clock(s.delivered_at)))];
      const flight=segment(joint?'joint':'outbound',job.start,job.delivered_at,path.join(' → '));
      if(joint&&flight) {
        const first=job.stops[0].delivered_at;
        if(first<job.delivered_at)append(flight,'i','stop').style.left=
          (100*(first-job.start)/(job.delivered_at-job.start))+'%';
      }
      segment('inbound',job.delivered_at,job.return_at,
        (base||'返站')+' · 余电 '+Math.round(job.battery_after)+'%');
    }
    for(const at of arrivals)append(lane,'i','release').style.left=percent(at);
    append(lane,'i','cursor');
    const meter=append(row,'span','round-battery');
    meter.setAttribute('aria-label',device+' 剩余电量');
    meters.push(meter);
  }
  return (time,frames)=>{
    box.style.setProperty('--at',percent(time));
    frames.forEach((frame,index)=>{
      const meter=meters[index];
      const charge=frame.last.battery;
      const text=charge==null?'—':charge.toFixed(1)+'%';
      if(meter.textContent!==text)meter.textContent=text;
      if(meter.title!==frame.phase)meter.title=frame.phase;
      meter.classList.toggle('charging',frame.phase==='充电中');
    });
  };
}
