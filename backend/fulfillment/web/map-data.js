export function activeTrips(orders,preferredId){
  const devices=new Map();
  for(const order of orders){
    if(!devices.has(order.device))devices.set(order.device,{order,ids:[]});
    const trip=devices.get(order.device);
    trip.ids.push(order.id);
    // Keep replay and route actions bound to the requested parcel of a shared trip.
    if(order.id===preferredId)trip.order=order;
  }
  return [...devices.values()];
}

export function resolveTrip(jobs,target){
  const {orderId,device}=target||{};
  if(!orderId&&!device)return null;
  const matches=jobs.filter(j=>j.order.device&&(!device||j.order.device===device)&&
    (!orderId||j.ids.includes(orderId)));
  return matches.length===1?matches[0]:null;
}

export function mappable(p){
  return Number.isFinite(p?.latitude) && Math.abs(p.latitude)<=85.0511 &&
         Number.isFinite(p.longitude) && Math.abs(p.longitude)<=180;
}

export function coordinateState(points,stamp){
  const p=points.at(-1);
  if(!p)return 'empty';
  if(!mappable(p))return 'invalid';
  return stamp-p.at>300?'old':'fresh';
}

export function positionAge(point,stamp){
  if(!point||!Number.isFinite(point.at)||!Number.isFinite(stamp))return '暂无';
  const seconds=Math.max(0,Math.floor(stamp-point.at));
  if(seconds<60)return seconds+' 秒前';
  if(seconds<3600)return Math.floor(seconds/60)+' 分前';
  if(seconds<86400)return Math.floor(seconds/3600)+' 小时前';
  return Math.floor(seconds/86400)+' 天前';
}

// Marker interpolation, the drawn line and playback jumps share break rules.
function breakReason(prev,p){
  if(!mappable(prev)||!mappable(p))return '坐标超界';
  if(p.device!==prev.device)return '设备变更';
  if(p.leg!==prev.leg)return '派单变更';
  if(!(p.at>=prev.at))return '上报时间异常';
  if(p.at-prev.at>300)return '上报间隔超过 5 分钟';
  if(Math.abs(p.longitude-prev.longitude)>180)return '跨越日期变更线';
  return '';
}
export function continuous(prev,p){
  return !breakReason(prev,p);
}

export function trackEvents(points,hasHeight){
  const events=[],heights=points.some(hasHeight);
  points.forEach((p,index)=>{
    const prev=points[index-1];
    const notes=[];
    if(!mappable(p)){
      if(!prev||mappable(prev))notes.push('坐标超界');
    }else if(prev&&mappable(prev)){
      const reason=breakReason(prev,p);
      if(reason)notes.push(reason);
    }
    if(heights&&!hasHeight(p)&&(!prev||hasHeight(prev)))notes.push('高度缺失');
    if(notes.length)events.push({index,label:notes.join('、')});
  });
  return events;
}

export function heading(points){
  const last=points.at(-1);
  for(let i=points.length-2;i>=0;i--){
    const p=points[i];
    if(!continuous(p,last))break;
    const east=(last.longitude-p.longitude)*Math.cos(last.latitude*Math.PI/180);
    const north=last.latitude-p.latitude;
    if(east||north)return (Math.round(Math.atan2(east,north)*180/Math.PI)+360)%360;
  }
  return null;
}

// Standalone preview only. Distribute the route totals over local segment lengths.
export function sampleRoute(route,seconds,initial){
  const {path,cost_pct}=route;
  const elapsed=Math.min(route.seconds,Math.max(0,seconds)),ratio=elapsed/route.seconds;
  const lengths=path.slice(1).map((p,i)=>Math.hypot(p.latitude-path[i].latitude,
    (p.longitude-path[i].longitude)*Math.cos(p.latitude*Math.PI/180)));
  let remaining=lengths.reduce((sum,len)=>sum+len,0)*ratio,i=0;
  while(i<lengths.length-1&&remaining>lengths[i])remaining-=lengths[i++];
  const start=path[i],end=path[i+1],t=ratio===1||!lengths[i]?1:Math.min(1,remaining/lengths[i]);
  return {left:Math.ceil(route.seconds-elapsed),battery:Math.max(0,Math.round(10*(initial-cost_pct*ratio))/10),
    latitude:t===1?end.latitude:start.latitude+(end.latitude-start.latitude)*t,
    longitude:t===1?end.longitude:start.longitude+(end.longitude-start.longitude)*t,
    angle:heading([{...start,at:0},{...end,at:1}])};
}

export function segments(points){
  const sections=[];
  let prev=null;
  for(const p of points){
    if(!mappable(p)){prev=null;continue}
    if(!continuous(prev,p))sections.push([]);
    sections.at(-1).push(p);
    prev=p;
  }
  return sections;
}

// Freeze the exact set of reports while scrubbing. A rolling 200-point response can shift indices.
export function timeline(){
  let latest=[],frozen=null,index=0;
  return {
    update(points){latest=points},
    seek(i){frozen??=latest;index=Math.max(0,Math.min(i,frozen.length-1))},
    live(){frozen=null},
    get following(){return frozen===null},
    get points(){return frozen??latest},
    get index(){return frozen===null?latest.length-1:index}
  };
}
