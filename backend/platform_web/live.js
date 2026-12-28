import {createAirScene} from '/assets/air-scene.js';
import {deliveriesFor,frameFor,tracksFor,stationaryLabel,obstaclesFor} from './timeline.js';

const position = p=>({longitude:p.lon,latitude:p.lat,altitude_m:p.alt});
const atSite = (a,b)=>Math.abs(a.lon-b.lon)<1e-6 && Math.abs(a.lat-b.lat)<1e-6;

// The READY frame contains local input coordinates but no assigned routes yet.
// Use the WGS84 LocalFrame scale for site markers only, never to invent a path.
function localToGeo({lon,lat}) {
  const phi=lat*Math.PI/180, e2=6.69437999014e-3;
  const d=1-e2*Math.sin(phi)**2, radius=6378137*Math.PI/180;
  const east=radius*Math.cos(phi)/Math.sqrt(d), north=radius*(1-e2)/d**1.5;
  return ([x,y])=>({lon:lon+x/east,lat:lat+y/north,alt:0});
}

function liveRoutes(snapshot,link) {
  const plan=snapshot.plan.optimized;
  const names=link?.source==='orders'?link.sources:link?.labels||[];
  const devices=new Map(link?.devices?.map(d=>[d.alias,d]));
  const sites=new Map(), routes=[];
  const known=point=>[point.lon.toFixed(6),point.lat.toFixed(6)].join(',');
  const deliveries=plan.jobs.flatMap(deliveriesFor);
  const inputNumber=new Map(snapshot.input_events?.map((row,i)=>[row.order_id,i+1]));
  for (const [i,station] of snapshot.plan.stations.entries()) {
    const to=deliveries.find(j=>atSite(j.dropoff,station));
    const label=names.find(n=>n.task===to?.id);
    const charge=snapshot.stations?.find(s=>s.id===station.id);
    const resident=snapshot.plan.drones.find(d=>atSite(d.home,station));
    sites.set(known(station),{
      ...position(station),field:'station',
      name:link?.station_names?.[station.id]||devices.get(resident?.id)?.base||label?.station||(!link&&station.id)||'站点 '+(i+1),
      charging:charge?{used:charge.charging_count,slots:charge.charging_slots}:null
    });
  }
  for (const job of plan.jobs) for (const stop of deliveriesFor(job)) {
    const number=inputNumber.get(stop.id)??routes.length+1;
    const label=names.find(n=>n.task===stop.id);
    const hold=(point,field,title)=>{
      const key=known(point);
      if (!sites.has(key)) sites.set(key,{...position(point),field,name:title,tasks:[]});
      sites.get(key).tasks?.push(stop.id);
      return sites.get(key).name;
    };
    const displayDevice=devices.get(job.drone_id)?.device||label?.assigned_device;
    const loaded=job.loaded||(job.dispatch_snapshot&&link?.source!=='route'&&job.depart_at===0);
    routes.push({task:stop.id,displayDevice,
      store:hold(job.pickup,'store',loaded?
        '上报点 '+(displayDevice||job.drone_id):label?.store||'取货点 '+number),
      station:hold(stop.dropoff,'dropoff',label?.station||'交付点 '+number)});
  }
  if(snapshot.continuous&&snapshot.input_events?.length) {
    const toGeo=localToGeo(snapshot.plan.center);
    const decided=new Set(snapshot.orders.filter(o=>o.dispatch_status!=='WAITING').map(o=>o.id));
    for(const [i,input] of snapshot.input_events.entries()) {
      if(decided.has(input.order_id))continue;
      const label=names.find(n=>n.task===input.order_id);
      const add=(xy,field,name)=>{
        const point=toGeo(xy), key=known(point);
        if(!sites.has(key))sites.set(key,{...position(point),field,name});
      };
      if(label?.snapshot_stage!=='transit')add(input.pickup,'store',label?.store||'取货点 '+(i+1));
      add(input.dropoff,'dropoff',label?.station||'交付点 '+(i+1));
    }
  }
  const tracks=tracksFor(plan,routes);
  return {sites:[...sites.values()],tracks,devices};
}

export function createLiveScene(host,selectOrder) {
  let run=null, selected=null, latest=null, displayed=[], manual=false;
  const scene=createAirScene(host,null,{
    select(id) {
      const craft=displayed.find(d=>d.id===id);
      if (!craft) return;
      selected=selected===id?null:id;
      manual=false;
      if (craft.order) selectOrder(craft.order);
      paint(!selected);
    },
    overview(){ selected=null; manual=false; paint(true); },
    manual(){ manual=true; }
  });

  function paint(fitAll) {
    const {frame,link,tiles,order,edgeId}=latest;
    const {sites,tracks,devices}=liveRoutes(frame,link);
    displayed=frame.drones.map(drone=>{
      const track=tracks.find(t=>t.id===drone.id);
      const job=track?frameFor(track,frame.time):{
        id:drone.id,device:devices.get(drone.id)?.device||drone.id,points:[],plan:[],stale:false
      };
      // The server clock and reported position are authoritative. Never advance
      // a second simulation locally while the run is paused or disconnected.
      const last={...position(drone.position),device:drone.id,at:frame.time};
      if(drone.faulted)return {id:drone.id,device:job.device,last,points:[],plan:[],stale:true,
        phase:drone.phase,stationaryLabel:drone.phase,order:drone.order_id};
      if (job.points.length) job.points[job.points.length-1]=last;
      if (job.plan.length) job.plan[0]=last;
      // A city run can have many future trips per drone. Keep its current
      // round trip readable instead of stacking every future route on it.
      if ((!link||frame.continuous) && job.trip)job.plan=job.plan.filter(p=>p.at<=job.trip.return_at);
      if(frame.continuous)job.stationaryLabel=stationaryLabel(drone.phase,drone.battery);
      const stops=job.trip?.stops;
      const simultaneous=stops?.length>1&&stops[0].delivered_at===stops.at(-1).delivered_at;
      const parcel=simultaneous&&stops.some(s=>s.id===order)?order:drone.order_id||job.route?.task;
      return {...job,last,phase:drone.phase,order:parcel};
    });
    const extent=[...sites,...tracks.flatMap(t=>t.path),...displayed.map(d=>d.last)];
    const visible=new Set([order,...displayed.flatMap(d=>d.trip?.stops.map(s=>s.id)??[])]);
    const markers=link&&!frame.continuous?sites:sites.filter(s=>!s.tasks||s.tasks.some(id=>visible.has(id)));
    const obstacles=obstaclesFor(frame.plan);
    const follow=manual?null:displayed.find(d=>d.id===selected)?.last;
    scene.setData({sites:markers,jobs:displayed,obstacles,network:frame.plan.network,edgeId,
      selected,guides:true,showTrace:true,showPlan:true},
      {extent,fitAll,follow,smooth:true,tiles});
  }

  return {
    update(frame,link,order,tiles,edgeId=null) {
      if (!frame.plan) return;
      const reset=run!==frame.id;
      const routeChanged=frame.continuous&&frame.plan.optimized.jobs.length!==latest?.frame.plan.optimized.jobs.length;
      if (reset) { run=frame.id; selected=null; manual=false; }
      else if (latest?.order!==order&&!(routeChanged&&!latest?.order)) {
        selected=frame.orders.find(o=>o.id===order)?.drone_id||null;
        manual=false;
      } else if(selected&&routeChanged&&order) {
        // The same parcel can move to a replacement drone after a fault.
        selected=frame.orders.find(o=>o.id===order)?.drone_id||selected;
      }
      latest={frame,link,order,tiles,edgeId};
      paint(reset||routeChanged&&!selected&&!manual);
    },
    dispose:scene.dispose
  };
}
