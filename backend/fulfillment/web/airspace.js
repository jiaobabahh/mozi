import {el,button,etaText} from './workspace-ui.js?v=2';
import {stampText} from './atlas.js';
import {heading,mappable,positionAge} from './map-data.js?v=2';
import {known,remainingProfile,exampleTrack,exampleAt} from './air-geometry.js';
import {createAirScene} from './air-scene.js';

const $=id=>document.getElementById('air-'+id);
const pressed=id=>$(id).getAttribute('aria-pressed')==='true';
const mark=(node,value)=>node.setAttribute('aria-pressed',String(value));
const stages={assigned:'待接货',transit:'配送中',arrived:'待交接'};
const elapsed=seconds=>Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');

function activeJob(job,sites,disconnected){
  const {order,last,resource,reason}=job;
  const path=order.flight?.path||[];
  const pickup=order.stage==='assigned'&&sites.find(s=>s.field==='store'&&s.name===order.store);
  const plan=path.every(mappable)?remainingProfile(path,last,pickup):[];
  return {...job,id:order.id,device:order.device,store:order.store,station:order.station,
    plan,stale:!!reason&&reason!=='等待定位',
    battery:resource?.online&&resource.telemetry_fresh&&!disconnected?resource.battery:null};
}

export function createAirspace({openOrders,track,plan,openFleet,api,liveView,select}){
  const counts=document.getElementById('geo-counts');
  let scene,provider,model,disconnected,live=[],jobs=[],selected,scope='',mode='all',asOf=0;
  let example=null,progress=0,frame=0,generation=0,error='',visible=false;
  const current=()=>jobs.find(j=>j.id===selected);
  const canFollow=j=>mappable(j?.last)&&!j.reason;
  function stop(){
    cancelAnimationFrame(frame);
    frame=0;
    $('play').textContent=progress===1?'重播':'播放';
  }
  function setMode(next){
    mode=next;
    if(!example)liveView.mode=next;
    for(const id of ['all','single','follow'])mark($(id),mode===id);
    $('follow').title=mode==='follow'?'停止跟随，查看单机全程':'跟随设备，优先显示前方航线';
  }
  function overview(){
    setMode('all');
    refresh(true);
  }
  function choose(id){
    const job=jobs.find(j=>j.id===id);
    if(!visible||!job)return;
    error='';
    if(!example)select(job);
    selected=id;
    setMode('single');
    refresh(true);
  }
  function ensureScene(){
    const config=model.geography.tiles,key=JSON.stringify([config,!!example]);
    if(scene&&provider===key)return;
    scene?.dispose();
    provider=key;
    scope='';
    scene=createAirScene($('host'),config,{
      select:choose,
      site:example?null:p=>openOrders('all',{field:p.field,value:p.name}),
      overview,manual:()=>setMode('single'),
      changeView:(tilt,bearing)=>{$('angle').textContent='倾角 '+tilt+'° · 旋转 '+bearing+'°'}
    });
  }
  function paint(fitAll=false){
    const allSites=example?.sites||model.geography.sites;
    const j=current(),solo=mode!=='all'&&j;
    const sites=solo?allSites.filter(s=>s.name===j[s.field]):allSites;
    const extent=example&&(solo?[...sites,...j.sample]:example.extent);
    scene.setData({sites,jobs:solo?[j]:jobs,selected,guides:pressed('posts'),showPlan:pressed('plan'),showTrace:pressed('trace')},
      {fitAll,extent,follow:mode==='follow'?j?.last:null,smooth:!example});
  }
  function updateProgress(){
    const seconds=progress*example.duration;
    jobs=example.flights.map(f=>exampleAt(f,seconds/f.seconds));
    $('seek').value=String(Math.round(progress*1000));
    $('elapsed').textContent=elapsed(Math.round(seconds))+' / '+elapsed(example.duration);
    $('seek').setAttribute('aria-valuetext',$('elapsed').textContent);
    updateReadings();
  }
  let readings={};
  function updateReadings(){
    const j=current();
    if(!j||j.id!==readings.id)return;
    const write=(node,text)=>{if(node&&node.textContent!==text)node.textContent=text};
    const course=canFollow(j)?heading(j.points):null;
    write(readings.height,known(j.last)?Number(j.last.altitude_m.toFixed(1))+' m':'未上报');
    write(readings.course,course==null?'—':course+'°');
    if(example){
      const left=Math.max(0,j.seconds-Math.round(progress*example.duration));
      write(readings.left,left?elapsed(left):'已到站');
      write(readings.stage,left?'模拟配送中':'模拟已到站');
    }else{
      write(readings.age,disconnected&&j.last?stampText(j.last.at):positionAge(j.last,asOf));
    }
  }
  function details(j){
    const host=$('details');
    host.replaceChildren();
    readings={};
    if(!j)return;
    const route=el('div',null,'air-summary'),actions=el('div',null,'air-links');
    const metrics=el('dl',null,'air-metrics');
    function metric(label,value){
      const item=el('div'),number=el('dd',value);
      item.append(el('dt',label),number);
      metrics.append(item);
      return number;
    }
    const stage=el('span',null,j.reason?'air-warning':'');
    route.append(el('strong',j.device+' · '+j.store+' → '+j.station),stage);
    readings={id:j.id,stage,height:metric(j.stale?'上次高度':'离地高度'),course:metric('航向')};
    if(j.stale)readings.height.className='air-warning';
    if(example){
      readings.left=metric('模拟剩余');
      metric('全程用时',elapsed(j.seconds));
      actions.append(button('轨迹回放',()=>{stop();track({id:j.device+' · '+j.store+' → '+j.station,sample:j.sample})}));
    }else{
      const {order,last,ids}=j;
      const status=stages[order.stage],estimate=j.reason||etaText(order.eta);
      stage.textContent=status+(estimate?' · '+estimate:'');
      route.title=order.id+' · '+j.device+' · '+status;
      if(order.flight)metric('计划剩余',order.flight.km.toFixed(2)+' km');
      const power=metric('上报电量',j.battery==null?'—':j.battery+'%');
      if(j.battery==null)power.title='暂无有效电量数据';
      if(last){
        const age=readings.age=metric(disconnected?'末次定位':'位置上报');
        age.title=stampText(last.at)+' 上报'+(mappable(last)?' · WGS84 · 经度 '+last.longitude.toFixed(6)+'，纬度 '+last.latitude.toFixed(6):' · 坐标超界');
        if(j.reason)age.classList.add('air-warning');
      }
      actions.append(button('轨迹回放',()=>track(order)));
      if(order.eta)actions.append(button('比较航线',()=>plan(order)));
      actions.append(button('查看设备',()=>openFleet('all',j.device)));
      for(const id of ids){
        const link=button(ids.length>1?id:'查看订单 · '+id,()=>openOrders('all',{field:'id',value:id}));
        link.title=(id===order.id?'当前订单 ':'合送订单 ')+id;
        if(id===order.id)link.setAttribute('aria-current','true');
        actions.append(link);
      }
    }
    host.append(route,metrics,actions);
    updateReadings();
  }
  function refresh(fitAll=false){
    ensureScene();
    const config=model.geography;
    if(example)updateProgress();
    else{
      jobs=live;
      selected=liveView.target?.orderId;
      if(mode==='follow'&&liveView.mode!=='follow')fitAll=true;
      setMode(liveView.mode);
    }
    const j=current();
    if(!j)setMode('all');
    else if(mode==='follow'&&!canFollow(j))setMode('single');
    const fresh=live.filter(canFollow).length;
    counts.textContent=example?exampleStatus():disconnected?'同步中断 · 显示上次记录':
      (live.length?fresh+' / '+live.length+' 台有近期坐标':config.sites.length+' 个配送点')+' · 每 4 秒同步';
    $('source').textContent=example?'演示 · 深圳':disconnected?'同步中断':config.invalid?'点位配置有误':
      config.demo?'深圳 · 试用点位':'实时 · WGS84';
    $('source').classList.toggle('warning',!!example||disconnected||config.invalid);
    $('scrub').hidden=!example;
    mark($('example'),!!example);
    $('example').textContent=example?'返回实时':'航线演示';
    $('trace').lastChild.textContent=example?'模拟轨迹':'上报轨迹';
    const active=document.activeElement;
    const focus=$('jobs').contains(active)||$('details').contains(active)?active.textContent:null;
    const choices=jobs.map(item=>{
      const b=button('',()=>choose(item.id));
      mark(b,item.id===selected);
      const info=example?'演示':item.reason||stages[item.order.stage];
      b.append(el('strong',item.device),el('span',info+(item.ids?.length>1?' · 合送':'')));
      return b;
    });
    $('jobs').replaceChildren(...(choices.length?choices:[el('strong','暂无执行中任务')]));
    $('views').hidden=!j;
    $('follow').disabled=!canFollow(j);
    details(j);
    if(focus)[...document.querySelectorAll('#air-jobs button,#air-details button')]
      .find(b=>b.textContent===focus)?.focus({preventScroll:true});
    const note=example?'点击无人机聚焦，选择「跟随设备」查看降落。演示数据独立于实时订单。':
      !j&&jobs.length?'点击航线或选择设备，查看本趟任务。':
      !j?'分配设备后可跟踪配送任务。选择「航线演示」体验三维跟随和回放。':
      j.stale?'跟随已暂停，仅保留最近记录。计划高度为示意。':
      !j.last?'等待设备上报坐标。计划高度为示意。':
      '计划高度为示意。未上报高度的点仅显示地面投影。';
    const message=!example&&liveView.notice?liveView.notice:error||note;
    if($('message').textContent!==message)$('message').textContent=message;
    const watched=mode==='all'?jobs:[j];
    const nextScope=example?'example':JSON.stringify([config.sites.map(s=>[s.latitude,s.longitude]),
      watched.map(x=>[x.id,x.device,x.last?.leg,mappable(x.last),!!x.plan.length])]);
    paint(fitAll||scope!==nextScope&&mode!=='follow');
    scope=nextScope;
    scene.show(true);
  }
  function exampleStatus(){
    const activity=disconnected?' · 实时同步中断':live.length?' · 实时任务 '+live.length+' 趟':'';
    return '航线演示 · 模拟轨迹与高度'+activity;
  }
  $('all').onclick=overview;
  $('single').onclick=()=>choose(selected);
  $('follow').onclick=()=>{
    if(!canFollow(current()))return;
    const wasAll=mode==='all';
    setMode(mode==='follow'?'single':'follow');
    refresh(wasAll||mode==='single');
  };
  for(const id of ['plan','trace','posts'])$(id).onclick=()=>{
    mark($(id),!pressed(id));
    paint();
  };
  $('seek').oninput=()=>{
    progress=Number($('seek').value)/1000;
    stop();updateProgress();paint();
  };
  $('play').onclick=()=>{
    if(frame){stop();return}
    if(progress===1)progress=0;
    const start=performance.now()-progress*45000;
    $('play').textContent='暂停';
    function step(time){
      progress=Math.max(0,Math.min(1,(time-start)/45000));
      updateProgress();paint();
      if(progress===1)stop();else frame=requestAnimationFrame(step);
    }
    frame=requestAnimationFrame(step);
  };
  $('example').onclick=async()=>{
    error='';
    if(example){
      stop();example=null;refresh(true);
      return;
    }
    const token=++generation;
    $('example').disabled=true;
    try{
      const {sites,flights}=await api('dispatch/route-example');
      if(token!==generation)return;
      const epoch=Math.floor(Date.now()/1000)-Math.max(...flights.map(f=>f.seconds));
      const tracks=flights.map((f,i)=>exampleTrack(f,i,epoch));
      example={sites,flights:tracks,duration:Math.max(...flights.map(f=>f.seconds)),
        extent:[...sites,...tracks.flatMap(f=>f.sample)]};
      progress=.38;
      stop();setMode('all');selected=tracks[0].id;
      refresh(true);
    }catch{
      if(token===generation)$('message').textContent=error='演示加载失败，请重试。';
    }finally{if(token===generation)$('example').disabled=false}
  };
  function leaveExample(){
    generation++;
    $('example').disabled=false;
    stop();example=null;scope='';error='';
  }
  function hide(){
    if(!visible)return;
    visible=false;
    leaveExample();
    scene?.show(false);
  }
  return {
    render(next,trips,interrupted,focus){
      if(focus)leaveExample();
      model=next;
      disconnected=interrupted;
      asOf=next.as_of;
      live=trips.map(j=>activeJob(j,model.geography.sites,interrupted));
      visible=true;
      if(example)counts.textContent=exampleStatus();else refresh(focus);
    },
    tick(stamp){
      asOf=stamp;
      if(visible&&!example&&!disconnected)updateReadings();
    },
    hide,dispose(){hide();scene?.dispose()}
  };
}
