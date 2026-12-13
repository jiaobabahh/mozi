import {button,el} from './workspace-ui.js?v=2';
import {createAtlas,drawPath} from './atlas.js';
import {timeline,mappable} from './map-data.js';

export function createPlayback(host,tiles,sample=false){
  const clock=timeline();
  const frame=el('div',null,'atlas'),surface=el('div',null,'street-map');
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
  let atlas,layer,timer=null,previous='',lastView='';
  const fit=button('全程',()=>atlas.fit(clock.points));
  fit.className='map-tool';
  frame.append(surface,fit);
  const play=button('回放',toggle),latest=button('返回最新',()=>{stop();clock.live();draw(true)});
  controls.append(play,slider,latest);
  slider.oninput=()=>{stop();clock.seek(+slider.value);draw()};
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
  function layout(){
    host.replaceChildren(frame,controls,details,note);
    if(!window.L){
      frame.hidden=true;
      note.textContent='地图未能加载，仍可按上报顺序查看每个坐标。';
      return;
    }
    atlas=createAtlas(surface,tiles);
    atlas.map.on('resize',()=>{if(clock.points.length)atlas.fit(clock.points)});
    layer=window.L.layerGroup().addTo(atlas.map);
  }
  function draw(refit=false){
    const points=clock.points,i=clock.index,p=points[i];
    if(!p)return;
    play.disabled=points.length<2;
    latest.disabled=clock.following;
    slider.max=String(points.length-1);
    slider.value=String(i);
    slider.disabled=points.length<2;
    const mode=sample?'模拟轨迹':clock.following?'最近上报':'历史回放';
    const count=(i+1)+' / '+points.length;
    slider.setAttribute('aria-valuetext',mode+'，第 '+(i+1)+' 个，共 '+points.length+' 个点');
    const time=new Date(p.at*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});
    details.replaceChildren(el('strong',mode+' · '+count+' · '+p.device),
      el('span',time+' 北京时间'),el('span','经度 '+p.longitude.toFixed(6)+'　纬度 '+p.latitude.toFixed(6)));
    if(!atlas)return;
    if(refit)atlas.fit(points);
    layer.clearLayers();
    drawPath(layer,points.slice(0,i+1));
    if(mappable(p)){
      const pos=[p.latitude,p.longitude];
      window.L.circleMarker(pos,{radius:8,color:'#fff',weight:3,fillColor:'#b95115',fillOpacity:1}).addTo(layer);
      if(!atlas.map.getBounds().pad(-.06).contains(pos))atlas.map.panTo(pos,{animate:false});
    }else details.append(el('span','当前位置超出地图显示范围'));
  }
  function update(points){
    const signature=JSON.stringify(points);
    if(signature===previous)return;
    previous=signature;
    clock.update(points);
    if(!clock.following)return;
    if(!points.length){
      host.textContent='本单暂无坐标。只有心跳或位置更新时间时，无法绘制轨迹。';
      return;
    }
    if(!host.contains(controls))layout();
    const view=points[0].device+'-'+points[0].at;
    draw(view!==lastView);
    lastView=view;
  }
  return {update,dispose(){stop();atlas?.destroy()}};
}
