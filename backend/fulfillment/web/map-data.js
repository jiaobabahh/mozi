export function activeTrips(orders){
  const devices=new Map();
  for(const order of orders){
    if(!devices.has(order.device))devices.set(order.device,{order,ids:[]});
    devices.get(order.device).ids.push(order.id);
  }
  return [...devices.values()];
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

// Use the same break rules for marker interpolation and for drawing the line.
export function continuous(prev,p){
  return mappable(prev)&&mappable(p)&&p.device===prev.device&&p.leg===prev.leg&&
    p.at>=prev.at&&p.at-prev.at<=300&&Math.abs(p.longitude-prev.longitude)<=180;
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
