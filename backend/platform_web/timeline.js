/** Read the solver's flight times exactly, including queueing and service stops. */
function point(row, device) {
  return {device, at:row.time, longitude:row.lon, latitude:row.lat, altitude_m:row.alt};
}

function interpolate(a,b,at) {
  const t = Math.min(1,Math.max(0,(at-a.at)/(b.at-a.at || 1)));
  return {at,device:a.device,
    longitude:a.longitude + (b.longitude-a.longitude)*t,
    latitude:a.latitude + (b.latitude-a.latitude)*t,
    altitude_m:a.altitude_m + (b.altitude_m-a.altitude_m)*t};
}

export function tracksFor(plan, routes) {
  const roster = new Map();
  for (const job of plan.jobs) {
    const id = job.drone_id;
    if (!roster.has(id)) roster.set(id,{id,flights:[],path:[]});
    const route = routes.find(r=>r.task===job.id) || routes[Number(job.id.split('-').pop())-1];
    roster.get(id).flights.push({...job,route});
  }
  for (const craft of roster.values()) {
    craft.flights.sort((a,b)=>a.start-b.start);
    const path = craft.path;
    for (const job of craft.flights) {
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
  const last = next<0 ? path.at(-1) : next===0 ? path[0] : interpolate(path[next-1],path[next],time);
  if (points.at(-1)?.at !== last.at) points.push(last);
  const plan = next<0 ? [] : [last,...path.slice(next)];
  const job = flights.find(f=>f.return_at>time) || flights.at(-1);
  const phase = time<job.start ? '等待出发' : time<job.pickup_at ? '前往取货' :
    time<job.depart_at ? '取货中' : time<job.delivered_at ? '配送中' :
    time<job.return_at ? '返航中' : '已返回';
  return {id,device:id,station:job.route.station,last,points,plan,phase,route:job.route,stale:false};
}

export function clock(seconds) {
  const total = Math.max(0,Math.floor(seconds));
  return String(Math.floor(total/60)).padStart(2,'0')+':'+String(total%60).padStart(2,'0');
}
