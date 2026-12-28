import {createAirScene} from '/assets/air-scene.js';
import {clock, frameFor, tracksFor, stationaryLabel, deliveriesFor, tripFor, obstaclesFor, poolLabel} from './timeline.js';
import {renderRounds} from './rounds.js';

const $ = id=>document.getElementById(id);
const host = $('air-host');
const transport = $('seek');
const play = $('play');
const expand = $('expand');
const rounds = $('rounds');
let cycle = null, network=null, obstacles=[];
let updateRounds = null;
let time = 0, duration = 0, animation = 0, lastUpdate = 0;
let tracks = [], sites = [], extent = [], selected = null, jobs = [], deliveries = [], tiles = null, manual = false;
const scene = createAirScene(host,null,{
  select:id => focus(id),
  overview:()=>focus(null),
  manual:()=>{ manual=true; }
});

function focus(id) {
  selected = id;
  manual = false;
  for (const button of $('fleet').children) {
    button.setAttribute('aria-pressed',String((button.dataset.device || null)===id));
  }
  draw(!selected);
}

function draw(fitAll=false) {
  if (!sites.length) return;
  const frames = tracks.map(craft=>{
    const frame=frameFor(craft,time);
    if(cycle)frame.stationaryLabel=stationaryLabel(frame.phase,frame.last.battery);
    return frame;
  });
  if(cycle?.initial_battery!=null) {
    const base=sites.find(s=>s.charging);
    if(base)base.charging.used=frames.filter(f=>f.phase==='充电中').length;
  }
  const active = frames.find(c=>c.id===selected);
  scene.setData({sites,jobs:frames,network,obstacles,selected,guides:true,showTrace:true,showPlan:true},
    {fitAll,extent,follow:manual?null:active?.last,tiles});
  const done = deliveries.filter(j=>j.delivered_at<=time).length;
  let text = active?.route ? active.route.store+' → '+active.station+' · '+active.phase
    : '已送达 '+done+' / '+deliveries.length+' 单';
  if(cycle) {
    updateRounds(time,frames);
    const arrived=cycle.releases.filter(r=>r.at<=time).length;
    if(active) {
      const base=cycle.devices.find(d=>d.alias===active.id)?.base;
      const stops=active.trip?.stops;
      if(stops?.length>1) {
        const path=[stops[0].route.store,...stops.map(s=>s.route.station)];
        const route=path.filter((name,i)=>!i||name!==path[i-1]).join(' → ');
        text=poolLabel(active.trip,active.route.task)+' · '+route+' · '+active.phase;
      }
      if(base&&active.phase==='返航中')text=active.station+' → '+base+' · 返航中';
      if(base&&['站内待命','等待充电','充电中'].includes(active.phase))text=base+' · '+active.phase;
      if(active.phase==='错峰待飞')text='错峰待飞 · '+Math.ceil(active.trip.start-time)+' 秒后起飞';
      if(active.phase==='原地待命')text=active.phase;
      if(active.round)text='第 '+active.round+' 趟 · '+text;
    }
    else text='已来单 '+arrived+' / '+cycle.releases.length+' · 已送达 '+done+' · 已返站 '+jobs.filter(j=>j.return_at<=time).length+' 趟';
  }
  if ($('frame-info').textContent!==text) $('frame-info').textContent=text;
  $('elapsed').textContent=clock(time);
  transport.value = time>=duration?transport.max:time;
  transport.style.setProperty('--progress', (time/(duration||1)*100)+'%');
  transport.setAttribute('aria-valuetext',clock(time));
}

function pause() {
  cancelAnimationFrame(animation);
  animation=0;
  play.querySelector('path').setAttribute('d','m6 4 14 8-14 8z');
  play.title='播放预演';
  play.setAttribute('aria-label',play.title);
}

function advance(stamp) {
  if (stamp-lastUpdate>=40) {
    time = Math.min(duration,time+Math.min(250,stamp-lastUpdate)*Number($('rate').value)/1000);
    lastUpdate=stamp;
    draw();
  }
  if (time>=duration) pause();
  else animation=requestAnimationFrame(advance);
}

play.onclick = ()=>{
  if (animation) return pause();
  if (time>=duration) time=0;
  lastUpdate=performance.now();
  play.title='暂停预演';
  play.setAttribute('aria-label',play.title);
  play.querySelector('path').setAttribute('d','M6 4h4v16H6zM14 4h4v16h-4z');
  animation=requestAnimationFrame(advance);
};
transport.oninput = ()=>{ pause(); time=Math.min(duration,transport.valueAsNumber); draw(); };
function resize() {
  const big = document.body.classList.toggle('wide');
  expand.title=big?'收起地图':'展开地图';
  expand.setAttribute('aria-label',expand.title);
  expand.setAttribute('aria-pressed',String(big));
}
expand.onclick = resize;
document.addEventListener('visibilitychange',()=>{ if(document.hidden) pause(); });
window.addEventListener('pagehide',()=>{ pause(); scene.dispose(); });

export function resetScene(message) {
  pause();
  cycle=null;
  network=null;
  obstacles=[];
  updateRounds=renderRounds(rounds,null);
  $('empty-scene').textContent=message;
  $('empty-scene').hidden=false;
  $('air-host').classList.add('empty');
  $('fleet').replaceChildren();
  $('frame-info').textContent='';
  $('source').textContent='';
  play.disabled=transport.disabled=true;
  transport.value=0;
  transport.style.setProperty('--progress','0%');
  $('elapsed').textContent=$('duration').textContent='00:00';
  sites=[];
}

export function renderScene(report,plan) {
  pause();
  if (!plan.jobs.length && !report.decision&&!report.continuous?.devices.some(d=>d.origin)) {
    resetScene(report.continuous&&report.source==='orders'?
      '当前无可派任务，请查看订单限制':'没有符合条件的航线，请调整时限或机队参数');
    return;
  }
  $('air-host').classList.remove('empty');
  $('empty-scene').hidden=true;
  cycle=report.continuous;
  network=report.network;
  obstacles=obstaclesFor(report);
  $('obstacle-key').hidden=!obstacles.length;
  $('source').textContent=cycle?(cycle.city_network?'城市航网':cycle.coordinated?'协同调度':'连续调度')+' · '+
    (report.source==='sample'?'示例':report.demo_coordinates?'示例坐标':'订单'):
    report.source==='sample'?'示例任务 · 深圳':
    (report.source==='route'?'自选航线':report.decision?'调度快照':'虚拟试算')+(report.demo_coordinates?' · 示例坐标':'');
  jobs = plan.jobs;
  deliveries=jobs.flatMap(deliveriesFor);
  tiles = report.map_tiles===undefined?'dispatch':report.map_tiles;
  const routes=report.routes.map(r=>{
    const assignment=report.decision?.matches[plan.method].find(d=>d.task===r.task);
    if(assignment?.device)r={...r,displayDevice:assignment.device};
    const j=tripFor(plan,r.task);
    if(cycle&&j)r={...r,displayDevice:cycle.devices.find(d=>d.alias===j.drone_id)?.device};
    if(!(report.decision||cycle)||r.stage!=='transit')return r;
    return {...r,store:'上报位置',pickup:j?{longitude:j.pickup.lon,latitude:j.pickup.lat,
      field:'store',name:'上报点 '+r.device}:null};
  });
  tracks = tracksFor(plan,routes,cycle?.devices);
  sites = [...new Map(routes.flatMap(r=>[r.pickup,r.dropoff]).filter(Boolean).map(p=>[p.field+'/'+p.name,p])).values()];
  // The charging base can be different from every order's pickup and dropoff.
  for(const track of tracks) {
    const base=cycle?.devices.find(d=>d.alias===track.id)?.base;
    if(!base||sites.some(s=>s.field==='station'&&s.name===base))continue;
    const home=track.device?.home;
    const last=track.path.at(-1);
    sites.push({field:'station',name:base,longitude:home?.lon??last.longitude,latitude:home?.lat??last.latitude,
      charging:report.source==='sample'?{used:0,slots:cycle.charging_slots}:null});
  }
  extent = [...sites,...tracks.flatMap(c=>c.path)];
  duration = Math.max(plan.makespan_seconds,...tracks.map(c=>c.path.at(-1).at),
    ...(cycle?.releases.map(r=>r.at)||[]));
  // Start in the first delivery leg, so the projected height and direction are visible.
  const first = jobs[0];
  time=report.decision||cycle?0:Math.min(duration,first.depart_at+(first.delivered_at-first.depart_at)*.42);
  updateRounds=renderRounds(rounds,cycle,tracks,duration,(id,at)=>{
    pause();
    time=at;
    focus(id);
  });
  // A tenth-of-a-second slider must still reach a fractional return instant.
  transport.max=Math.ceil(duration*10)/10;
  $('duration').textContent=clock(duration);
  play.disabled=transport.disabled=!jobs.length;
  $('fleet').replaceChildren();
  for (const id of [null,...tracks.map(c=>c.id)]) {
    const button = document.createElement('button');
    const track=tracks.find(t=>t.id===id);
    button.textContent=track?.device?.device||track?.flights[0]?.route.displayDevice||id||'全部航线';
    button.dataset.device=id||'';
    button.onclick=()=>focus(id);
    $('fleet').append(button);
  }
  focus(null);
  if(!jobs.length)$('frame-info').textContent='暂无可执行航段';
}
