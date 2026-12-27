import {createAirScene} from '/assets/air-scene.js';
import {clock, frameFor, tracksFor} from './timeline.js';

const $ = id=>document.getElementById(id);
const host = $('air-host');
const transport = $('seek');
const play = $('play');
const expand = $('expand');
let time = 0, duration = 0, animation = 0, lastUpdate = 0;
let tracks = [], sites = [], extent = [], selected = null, jobs = [], tiles = null, manual = false;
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
  const frames = tracks.map(craft=>frameFor(craft,time));
  const active = frames.find(c=>c.id===selected);
  scene.setData({sites,jobs:frames,selected,guides:true,showTrace:true,showPlan:true},
    {fitAll,extent,follow:manual?null:active?.last,tiles});
  const done = jobs.filter(j=>j.delivered_at<=time).length;
  const text = active ? active.route.store+' → '+active.station+' · '+active.phase
    : '已送达 '+done+' / '+jobs.length+' 单';
  if ($('frame-info').textContent!==text) $('frame-info').textContent=text;
  $('elapsed').textContent=clock(time);
  transport.value = time;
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
transport.oninput = ()=>{ pause(); time=transport.valueAsNumber; draw(); };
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
  if (!plan.jobs.length) {
    resetScene('没有符合条件的航线，请调整时限或机队参数');
    return;
  }
  $('air-host').classList.remove('empty');
  $('empty-scene').hidden=true;
  $('source').textContent=report.source==='sample'?'示例任务 · 深圳':
    (report.source==='route'?'自选航线':'订单快照')+(report.demo_coordinates?' · 示例坐标':'');
  jobs = plan.jobs;
  tiles = report.map_tiles===undefined?'dispatch':report.map_tiles;
  tracks = tracksFor(plan,report.routes);
  sites = [...new Map(report.routes.flatMap(r=>[r.pickup,r.dropoff]).map(p=>[p.field+'/'+p.name,p])).values()];
  extent = [...sites,...tracks.flatMap(c=>c.path)];
  duration = Math.max(plan.makespan_seconds,...tracks.map(c=>c.path.at(-1).at));
  // Start in the first delivery leg, so the projected height and direction are visible.
  const first = jobs[0];
  time=Math.min(duration,first.depart_at+(first.delivered_at-first.depart_at)*.42);
  transport.max=duration;
  $('duration').textContent=clock(duration);
  play.disabled=transport.disabled=false;
  $('fleet').replaceChildren();
  for (const id of [null,...tracks.map(c=>c.id)]) {
    const button = document.createElement('button');
    button.textContent=id||'全部航线';
    button.dataset.device=id||'';
    button.onclick=()=>focus(id);
    $('fleet').append(button);
  }
  focus(null);
}
