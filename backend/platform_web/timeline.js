/** Read the solver's flight times exactly, including queueing and service stops. */
function point(row, device) {
  return {device, at:row.time, longitude:row.lon, latitude:row.lat, altitude_m:row.alt,
    battery:row.battery};
}

function interpolate(a,b,at) {
  const t = Math.min(1,Math.max(0,(at-a.at)/(b.at-a.at || 1)));
  return {at,device:a.device,
    battery:a.battery!=null&&b.battery!=null ? a.battery + (b.battery-a.battery)*t : undefined,
    longitude:a.longitude + (b.longitude-a.longitude)*t,
    latitude:a.latitude + (b.latitude-a.latitude)*t,
    altitude_m:a.altitude_m + (b.altitude_m-a.altitude_m)*t};
}

// Plans count physical trips. Each item in a manifest has its own handoff
// clock, destination and order identity even if both parcels go to one site.
export function deliveriesFor(job) {
  return job.manifest?.length?job.manifest:[job];
}

export function poolLabel(job,task) {
  const stops=job?.manifest;
  if(!(stops?.length>1))return '';
  if(stops.every(s=>s.delivered_at===stops[0].delivered_at))return '同站合送 '+stops.length+' 单';
  return '合送 '+(stops.findIndex(s=>s.id===task)+1)+'/'+stops.length;
}

export function tripFor(plan,task) {
  return plan?.jobs.find(job=>deliveriesFor(job).some(stop=>stop.id===task));
}

export function obstaclesFor(plan) {
  return (plan.obstacles||[]).map(block=>block.corners.map(p=>({
    longitude:p.lon,latitude:p.lat,altitude_m:block.height_m
  })));
}

export function tracksFor(plan, routes, devices=[]) {
  const roster = new Map();
  for(const device of devices) {
    if(!device.origin||!device.home)continue;
    const {alias:id,origin,home,battery}=device;
    const distance=111320*Math.hypot(origin.lat-home.lat,(origin.lon-home.lon)*Math.cos(home.lat*Math.PI/180));
    const path=[point({...origin,time:0,battery},id)];
    roster.set(id,{id,device,flights:[],path,idle:distance>5?'原地待命':'站内待命'});
  }
  for (const job of plan.jobs) {
    const id = job.drone_id;
    if (!roster.has(id)) roster.set(id,{id,flights:[],path:[]});
    const stops=deliveriesFor(job).map(stop=>{
      const route=routes.find(r=>r.task===stop.id)||routes[Number(stop.id.split('-').pop())-1];
      // A single virtual trip encodes the handoff as two consecutive waypoints.
      const handoff_at=stop.handoff_at??(job.round&&stop.dropoff?
        job.timeline.findLast(p=>p.time<stop.delivered_at&&p.lon===stop.dropoff.lon&&p.lat===stop.dropoff.lat)?.time:undefined);
      return {id:stop.id,delivered_at:stop.delivered_at,handoff_at,route};
    });
    roster.get(id).flights.push({...job,route:stops[0].route,stops});
  }
  for (const craft of roster.values()) {
    craft.flights.sort((a,b)=>a.start-b.start);
    const path = craft.path;
    for (const job of craft.flights) {
      // A future trip may be preceded by a long idle period and a queue.
      // Keep the reported charge unchanged until the reserved slot opens.
      if(craft.device&&job.charge_seconds>0) {
        path.push({...path.at(-1),at:job.charge_start,battery:job.battery_at_charge});
        if(job.separation_seconds>0)path.push({...path.at(-1),
          at:job.charge_start+job.charge_seconds,battery:job.battery_before});
      }
      for (const step of job.timeline) {
        const next = point(step,craft.id);
        const previous = path.at(-1);
        // The desk renderer treats gaps over five minutes as missing reports.
        // A planned leg is continuous even when it lasts longer than that.
        if (previous) {
          for (let at=previous.at+180; at<next.at; at+=180) path.push(interpolate(previous,next,at));
        }
        path.push(next);
      }
    }
  }
  return [...roster.values()].sort((a,b)=>a.id.localeCompare(b.id));
}

export function frameFor(craft,time) {
  const {id,flights,path} = craft;
  const next = path.findIndex(p=>p.at>time);
  const points = next<0 ? path.slice() : path.slice(0,next);
  const last = next<0 ? path.at(-1) : next===0 ? {...path[0],at:time} : interpolate(path[next-1],path[next],time);
  if (points.at(-1)?.at !== last.at) points.push(last);
  const plan = next<0 ? [] : [last,...path.slice(next)];
  const job = flights.find(f=>f.return_at>time) || flights.at(-1);
  if(craft.device&&(!job||time<job.assigned_at||time>=job.return_at)) {
    const initial=!job||job===flights[0]&&time<job.assigned_at;
    return {id,device:craft.device.device,station:craft.device.base,last,points,plan,
      phase:initial?craft.idle:'站内待命',stale:false};
  }
  const stop=job.stops.find(s=>s.delivered_at>time)||job.stops.at(-1);
  const stopIndex=job.stops.indexOf(stop);
  const phase = time<(job.assigned_at??job.created_at) ? '站内待命' :
    time<job.start&&job.charge_seconds>0&&time<job.charge_start+job.charge_seconds ? time<job.charge_start?'等待充电':'充电中' :
    time<job.start&&job.separation_seconds>0 ? '错峰待飞' :
    time<job.start ? '等待出发' : time<job.pickup_at ? '前往取货' :
    time<job.depart_at ? '取货中' : time<(stop.handoff_at??stop.delivered_at) ? '配送中' :
    time<stop.delivered_at ? '交付中' :
    time<job.return_at ? '返航中' : job.dispatch_snapshot?'已送达':'已返回';
  return {id,device:stop.route.displayDevice||id,station:stop.route.station,last,points,plan,phase,route:stop.route,
    round:job.round,trip:job,stopIndex,stale:false};
}

export function clock(seconds) {
  const total = Math.max(0,Math.floor(seconds));
  return String(Math.floor(total/60)).padStart(2,'0')+':'+String(total%60).padStart(2,'0');
}

/** A parked aircraft's operational state is more useful than its cruise layer. */
export function stationaryLabel(phase,battery) {
  if(!['充电中','等待充电','站内待命','原地待命','错峰待飞','等待错峰'].includes(phase))return null;
  return phase+(Number.isFinite(battery)?' '+Math.round(battery)+'%':'');
}
