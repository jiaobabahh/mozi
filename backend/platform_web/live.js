import {createAirScene} from '/assets/air-scene.js';
import {frameFor,tracksFor} from './timeline.js';

const position = p=>({longitude:p.lon,latitude:p.lat,altitude_m:p.alt});
const atSite = (a,b)=>Math.abs(a.lon-b.lon)<1e-6 && Math.abs(a.lat-b.lat)<1e-6;

function liveRoutes(snapshot,link) {
  const plan=snapshot.plan.optimized;
  const names=link?.source==='orders'?link.sources:link?.labels||[];
  const sites=new Map(), routes=[];
  const known=point=>[point.lon.toFixed(6),point.lat.toFixed(6)].join(',');
  for (const [i,station] of snapshot.plan.stations.entries()) {
    const to=plan.jobs.find(j=>atSite(j.dropoff,station));
    const label=names.find(n=>n.task===to?.id);
    const charge=snapshot.stations?.find(s=>s.id===station.id);
    sites.set(known(station),{
      ...position(station),field:'station',name:label?.station||(!link&&station.id)||'站点 '+(i+1),
      charging:charge?{used:charge.charging_count,slots:charge.charging_slots}:null
    });
  }
  for (const [i,job] of plan.jobs.entries()) {
    const label=names.find(n=>n.task===job.id);
    const hold=(point,field,title)=>{
      const key=known(point);
      if (!sites.has(key)) sites.set(key,{...position(point),field,name:title,tasks:[]});
      sites.get(key).tasks?.push(job.id);
      return sites.get(key).name;
    };
    routes.push({task:job.id,
      store:hold(job.pickup,'store',label?.store||'取货点 '+(i+1)),
      station:hold(job.dropoff,'dropoff',label?.station||'交付点 '+(i+1))});
  }
  const tracks=tracksFor(plan,routes);
  return {sites:[...sites.values()],tracks};
}

export function createLiveScene(host,selectOrder) {
  let run=null, selected=null, latest=null, displayed=[], manual=false;
  const scene=createAirScene(host,null,{
    select(id) {
      const craft=displayed.find(d=>d.id===id);
      if (!craft) return;
      selected=selected===id?null:id;
      manual=false;
      if (craft.route?.task) selectOrder(craft.route.task);
      paint(!selected);
    },
    overview(){ selected=null; manual=false; paint(true); },
    manual(){ manual=true; }
  });

  function paint(fitAll) {
    const {frame,link,tiles,order}=latest;
    const {sites,tracks}=liveRoutes(frame,link);
    displayed=frame.drones.map(drone=>{
      const track=tracks.find(t=>t.id===drone.id);
      const job=track?frameFor(track,frame.time):{
        id:drone.id,device:drone.id,points:[],plan:[],stale:false
      };
      // The server clock and reported position are authoritative. Never advance
      // a second simulation locally while the run is paused or disconnected.
      const last={...position(drone.position),device:drone.id,at:frame.time};
      if (job.points.length) job.points[job.points.length-1]=last;
      if (job.plan.length) job.plan[0]=last;
      // A city run can have many future trips per drone. Keep its current
      // round trip readable instead of stacking every future route on it.
      if (!link && track) {
        const trip=track.flights.find(f=>f.id===job.route.task);
        if(trip)job.plan=job.plan.filter(p=>p.at<=trip.return_at);
      }
      return {...job,last,phase:drone.phase};
    });
    const extent=[...sites,...tracks.flatMap(t=>t.path),...displayed.map(d=>d.last)];
    const visible=new Set([order,...displayed.map(d=>d.route?.task)]);
    const markers=link?sites:sites.filter(s=>!s.tasks||s.tasks.some(id=>visible.has(id)));
    const obstacles=frame.plan.obstacles.map(block=>block.corners.map(p=>({
      ...position(p),altitude_m:block.height_m
    })));
    const follow=manual?null:displayed.find(d=>d.id===selected)?.last;
    scene.setData({sites:markers,jobs:displayed,obstacles,selected,guides:true,showTrace:true,showPlan:true},
      {extent,fitAll,follow,smooth:true,tiles});
  }

  return {
    update(frame,link,order,tiles) {
      if (!frame.plan) return;
      const reset=run!==frame.id;
      if (reset) { run=frame.id; selected=null; manual=false; }
      else if (latest?.order!==order) {
        selected=frame.orders.find(o=>o.id===order)?.drone_id||null;
        manual=false;
      }
      latest={frame,link,order,tiles};
      paint(reset);
    },
    dispose:scene.dispose
  };
}
