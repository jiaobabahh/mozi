import {button,el} from './workspace-ui.js?v=2';
import {createAtlas,drawPath} from './atlas.js';
import {timeline,mappable,continuous,trackEvents} from './map-data.js';
import {createAirScene} from './air-scene.js';
import {known} from './air-geometry.js';

// Use the same point index and discontinuities as the map and the scrubber.
function altitudeChart(canvas,points,index,seek){
  const width=canvas.clientWidth,height=canvas.clientHeight;
  if(!width||!height)return;
  const ratio=Math.min(2,devicePixelRatio||1);
  canvas.width=width*ratio;canvas.height=height*ratio;
  const ctx=canvas.getContext('2d');
  ctx.scale(ratio,ratio);
  const peak=Math.max(...points.filter(known).map(p=>p.altitude_m));
  const max=Math.max(1,Math.ceil(peak));
  const label=max+' m';
  ctx.font='11px system-ui';
  const left=ctx.measureText(label).width+15;
  canvas.onclick=e=>seek(Math.round((e.offsetX-left)/(width-left-12)*(points.length-1)));
  const x=i=>left+(width-left-12)*(points.length===1 ? .5 : i/(points.length-1));
  const y=p=>height-12-(height-24)*(p.altitude_m/max);
  ctx.fillStyle='#496d66';
  ctx.fillText(label,7,15);ctx.fillText('0 m',7,height-9);
  ctx.fillStyle='#ccdcd6';
  for(const n of [12,height-12])ctx.fillRect(left,n,width-left-12,1);
  ctx.lineWidth=2;
  ctx.strokeStyle='#19846d';
  points.forEach((p,i)=>{
    if(!known(p))return;
    const prev=points[i-1];
    if(known(prev)&&continuous(prev,p)){
      ctx.beginPath();ctx.moveTo(x(i-1),y(prev));ctx.lineTo(x(i),y(p));ctx.stroke();
    }
    ctx.fillStyle='#106755';ctx.beginPath();ctx.arc(x(i),y(p),2,0,Math.PI*2);ctx.fill();
  });
  ctx.fillStyle='#b95014';
  ctx.fillRect(x(index)-.75,5,1.5,height-10);
  if(known(points[index])){
    ctx.beginPath();ctx.arc(x(index),y(points[index]),4,0,Math.PI*2);ctx.fill();
    ctx.strokeStyle='#fff';ctx.stroke();
  }
  canvas.setAttribute('aria-label','按上报顺序显示离地高度，最高 '+Number(peak.toFixed(1))+' 米');
}

export function createPlayback(host,tiles,sample=false){
  const clock=timeline();
  const frame=el('div',null,'atlas'),surface=el('div',null,'street-map');
  const terrain=el('div',null,'replay-air'),switches=el('div',null,'replay-switch');
  const chart=el('canvas',null,'replay-chart');
  chart.setAttribute('role','img');
  surface.setAttribute('role','region');
  surface.setAttribute('aria-label','订单历史上报位置');
  const controls=el('div',null,'player'),details=el('div',null,'track-meta');
  const note=el('small','每步一个上报点，连线仅表示上报顺序。改派或间隔超过 5 分钟时断开。','muted');
  if(sample)note.textContent='示例点位由模拟航线生成，仅供体验回放。';
  const slider=el('input');
  slider.type='range';
  slider.min='0';
  slider.step='1';
  slider.setAttribute('aria-label','回放到第几个上报点');
  let atlas,layer,scene,timer=null,previous='',lastView='',spatial=true;
  const resize=new ResizeObserver(()=>{if(!chart.hidden&&clock.points.length)altitudeChart(chart,clock.points,clock.index,seek)});
  chart.title='点击高度曲线定位上报点';
  const air=button('三维轨迹',()=>setMode(true)),flat=button('平面地图',()=>setMode(false));
  const jumps=el('select',null,'replay-jumps');
  jumps.setAttribute('aria-label','跳到轨迹断点');
  jumps.onchange=()=>{
    if(jumps.value==='')return;
    stop();clock.seek(Number(jumps.value));draw(true);
  };
  switches.append(air,flat,jumps);
  flat.disabled=!window.L;
  const fit=button('全程',()=>atlas.fit(clock.points));
  fit.className='map-tool';
  frame.append(surface,fit);
  const play=button('回放',toggle),latest=button('返回最新',()=>{stop();clock.live();draw(true)});
  controls.append(play,slider,latest);
  function seek(index){stop();clock.seek(index);draw()}
  slider.oninput=()=>seek(+slider.value);
  function stop(){
    clearInterval(timer);
    timer=null;
    play.textContent='回放';
  }
  function toggle(){
    if(timer){stop();return}
    clock.seek(clock.index===clock.points.length-1?0:clock.index);
    draw(true);
    play.textContent='暂停';
    timer=setInterval(()=>{
      clock.seek(clock.index+1);
      draw();
      if(clock.index>=clock.points.length-1)stop();
    },650);
  }
  function setMode(on){
    spatial=on;
    air.setAttribute('aria-pressed',String(on));
    flat.setAttribute('aria-pressed',String(!on));
    frame.hidden=on;terrain.hidden=!on;
    if(!on&&!atlas){
      atlas=createAtlas(surface,tiles);
      atlas.map.on('resize',()=>{if(clock.points.length)atlas.fit(clock.points)});
      layer=window.L.layerGroup().addTo(atlas.map);
    }
    if(!on)atlas.resize();
    scene.show(on);
    draw(true);
  }
  let lastPoints=null,events=[];
  function displayBreaks(points,i){
    if(points!==lastPoints){
      lastPoints=points;
      events=trackEvents(points,known);
      jumps.hidden=!events.length;
      jumps.replaceChildren(new Option('定位断点（'+events.length+'）',''),
        ...events.map(e=>new Option('第 '+(e.index+1)+' 点 · '+e.label,String(e.index))));
      jumps.options[0].disabled=true;
    }
    const event=events.find(e=>e.index===i);
    jumps.value=event?String(i):'';
    if(event)details.append(el('span',event.label,'replay-event'));
  }
  function draw(refit=false){
    const points=clock.points,i=clock.index,p=points[i];
    if(!p){
      dispose();
      host.textContent='本单暂无坐标。只有心跳或位置更新时间时，无法绘制轨迹。';
      lastView='';
      return;
    }
    play.disabled=points.length<2;
    latest.disabled=clock.following;
    slider.max=String(points.length-1);
    slider.value=String(i);
    slider.disabled=points.length<2;
    const mode=sample?'模拟轨迹':clock.following?'最近上报':'历史回放';
    const count=(i+1)+' / '+points.length;
    slider.setAttribute('aria-valuetext',mode+'，第 '+(i+1)+' 个，共 '+points.length+' 个点');
    const time=new Date(p.at*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});
    const height=known(p)?'离地 '+Number(p.altitude_m.toFixed(1))+' m':'高度未知 · 地面投影';
    details.replaceChildren(el('strong',mode+' · '+count+' · '+p.device),el('strong',height),
      el('span',time+' 北京时间'),el('span','经度 '+p.longitude.toFixed(6)+'　纬度 '+p.latitude.toFixed(6)));
    displayBreaks(points,i);
    if(!mappable(p))details.append(el('span','当前位置超出地图显示范围'));
    chart.hidden=!points.some(known);
    if(!chart.hidden)altitudeChart(chart,points,i,seek);
    if(spatial){
      const job={id:'track',device:p.device,points:points.slice(0,i+1),last:p,plan:[]};
      scene.setData({sites:[],jobs:[job],selected:job.id,guides:true,showTrace:true,showPlan:false},
        {fitAll:refit,extent:points});
      return;
    }
    if(refit)atlas.fit(points);
    layer.clearLayers();
    drawPath(layer,points.slice(0,i+1));
    if(mappable(p)){
      const pos=[p.latitude,p.longitude];
      window.L.circleMarker(pos,{radius:8,color:'#fff',weight:3,fillColor:'#b95115',fillOpacity:1}).addTo(layer);
      if(!atlas.map.getBounds().pad(-.06).contains(pos))atlas.map.panTo(pos,{animate:false});
    }
  }
  function update(points){
    const signature=JSON.stringify(points);
    if(signature===previous)return;
    previous=signature;
    clock.update(points);
    if(!clock.following)return;
    if(!points.length){draw();return}
    const view=points[0].device+'-'+points[0].at;
    if(!host.contains(controls)){
      host.replaceChildren(switches,terrain,frame,chart,controls,details,note);
      scene=createAirScene(terrain,tiles);
      resize.observe(chart);
      setMode(spatial);
    }else draw(view!==lastView||spatial);
    lastView=view;
  }
  function dispose(){
    stop();resize.disconnect();scene?.dispose();atlas?.destroy();
    atlas=scene=null;
  }
  return {update,dispose};
}
