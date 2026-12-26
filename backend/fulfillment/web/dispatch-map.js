import {el,button,etaText} from './workspace-ui.js?v=2';
import {createAtlas,drawPath,stampText,droneIcon} from './atlas.js';
import {activeTrips,resolveTrip,continuous,coordinateState,mappable,heading} from './map-data.js?v=2';
import {executing} from './dispatch-network.js?v=3';
import {createAirspace} from './airspace.js?v=2';

const $=id=>document.getElementById(id);
const stageName={assigned:'待接货',transit:'配送中',arrived:'待交接'};
const pinKey=p=>p.field+'/'+p.name;

const pathFor=job=>job.order.flight?.path||[];
function positionWarning(job,disconnected){
  return disconnected?'同步中断':!job.resource?.online?'设备离线':job.state==='invalid'?'坐标超界':
    job.state==='old'?'位置过期':!job.last?'等待定位':'';
}
export function createMapPanel({openOrders,track,network,plan,openFleet,api}){
  let atlas,group,model,tileKey,selectedSite=null,sites=[],jobs=[],previous=new Map();
  let mode='air', signature='', manual=false, lastScope='', disconnected=false;
  // One live binding for both maps. A camera change never changes the parcel.
  const liveView={target:null,mode:'all',notice:''};
  let initialSelection=true;
  const counts=$('geo-counts'),info=$('geo-inspector'),list=$('movements');
  const controls=[...$('map-mode').querySelectorAll('button')];
  const switches=$('map-mode');
  const air=createAirspace({openOrders,track,plan,openFleet,api,liveView,select});
  function select(job,camera='single',notice=''){
    initialSelection=false;
    liveView.target=job?{orderId:job.order.id,device:job.order.device}:null;
    liveView.mode=job?camera:'all';
    liveView.notice=notice;
    selectedSite=null;
    manual=false;
    lastScope='';
  }
  function isSelected(job){
    return job.order.id===liveView.target?.orderId&&job.order.device===liveView.target?.device;
  }
  function visiblePoints(){
    return [...sites,...jobs.flatMap(j=>[...j.points,...pathFor(j)])].filter(mappable);
  }
  function fit(){
    const job=jobs.find(isSelected);
    const points=job&&[...job.points,...pathFor(job)].filter(mappable);
    const ends=job&&sites.filter(p=>p.name===job.order[p.field]);
    atlas.fit(points?.length?points:ends?.length?ends:visiblePoints());
    manual=false;
  }
  function choose(job,site=null){
    const nextSite=selectedSite===site?null:site;
    select(job&&!isSelected(job)?job:null);
    selectedSite=nextSite;
    paint();
    if(!selectedSite)fit();
  }
  function marker(pos,label,name,click,priority){
    const node=button('',click);
    node.className='geo-pin '+name;
    node.setAttribute('aria-label',label);
    const icon=window.L.divIcon({className:'map-anchor',html:node,iconSize:[0,0],iconAnchor:[0,0]});
    window.L.marker([pos.latitude,pos.longitude],{icon,keyboard:false,zIndexOffset:priority}).addTo(group);
    return node;
  }
  function sitePin(p){
    const station=p.field==='station',key=pinKey(p);
    const node=marker(p,(station?'取餐站 ':'发货点 ')+p.name,p.field,()=>choose(null,key),selectedSite===key?1200:0);
    node.setAttribute('aria-pressed',String(selectedSite===key));
    node.append(el('span',station?'收':'发','geo-badge'),el('strong',p.name,'geo-label'));
    if(p.charging){
      const charge=p.charging;
      const badge=el('span','ϟ '+charge.used+'/'+charge.slots,'charge-pin');
      badge.classList.toggle('full',charge.used===charge.slots);
      node.append(badge);
      node.title=p.name+' · 充电位已用 '+charge.used+' / '+charge.slots;
    }
  }
  function vehiclePin(job,muted){
    const {order,last,state}=job;
    const node=marker(last,'定位 '+order.device+' '+order.id,'vehicle '+state,()=>choose(job),muted?100:900);
    node.setAttribute('aria-pressed',String(isSelected(job)));
    const angle=state==='fresh'?heading(job.points):null;
    node.append(droneIcon(angle),el('strong',order.device,'geo-label'));
    node.title=order.device+' · '+stampText(last.at)+' 上报'+(angle==null?'':' · 方向 '+angle+'°');
    const old=previous.get(order.id);
    if(state==='fresh'&&continuous(old,last)&&
       !matchMedia('(prefers-reduced-motion: reduce)').matches){
      const start=atlas.map.latLngToLayerPoint([old.latitude,old.longitude]);
      const end=atlas.map.latLngToLayerPoint([last.latitude,last.longitude]);
      const delta=start.subtract(end);
      if((delta.x||delta.y)&&Math.hypot(delta.x,delta.y)<450){
        node.animate?.([{translate:delta.x+'px '+delta.y+'px'},{translate:'0 0'}],
          {duration:500,easing:'ease-out'});
      }
    }
  }
  function showDetails(){
    info.hidden=!selectedSite&&!liveView.target;
    info.replaceChildren();
    if(info.hidden)return;
    const site=sites.find(p=>pinKey(p)===selectedSite);
    const job=jobs.find(isSelected);
    const actions=el('div',null,'actions'),text=el('div');
    if(site){
      const station=site.field==='station';
      const s=model.stations.find(s=>s.id===site.name);
      const count=station?s.load+' / '+s.capacity+' 位占用':
        model.routes.filter(r=>r.store===site.name).reduce((sum,r)=>sum+r.waiting,0)+' 单待派';
      text.append(el('strong',site.name),el('span',count));
      if(site.charging){
        const c=site.charging;
        text.append(el('span','充电位 '+c.used+' / '+c.slots+' · 等候 '+c.waiting+' 台'));
        actions.append(button('充电调度',()=>openFleet()));
      }
      actions.append(button('关联订单',()=>openOrders('all',{field:site.field,value:site.name})));
    }else if(job){
      const {order,last,state}=job;
      text.append(el('strong',order.device+' · '+order.store+' → '+order.station),
        el('span',order.id+' · '+stageName[order.stage]+(job.reason?' · '+job.reason:'')));
      if(last&&state!=='invalid'){
        text.append(el('span',stampText(last.at)+' 上报 · '+last.longitude.toFixed(5)+'，'+last.latitude.toFixed(5)));
      }
      if(order.eta){
        const f=order.flight,e=f?.energy;
        if(!job.reason)text.append(el('span',etaText(order.eta)+(f?' · 计划剩余 '+f.km.toFixed(2)+' km':'')));
        if(e&&!job.reason)text.append(el('span','模拟耗电 '+e.cost_pct+'% · 到站余电 '+e.arrival_pct+'%'+(e.risk?' · 余电预警':''),e.risk?'risk':''));
        actions.append(button('比较航线',()=>plan(order)));
      }
      actions.append(button('轨迹回放',()=>track(order)));
      for(const id of job.ids)actions.append(button(job.ids.length>1?id:'查看订单',()=>openOrders('all',{field:'id',value:id})));
    }
    actions.append(button('收起',()=>choose(null)));
    info.append(text,actions);
  }
  function paint(){
    const missing=model.stations.length+model.stores.length-sites.length;
    const fresh=jobs.filter(j=>!j.reason).length;
    const activity=jobs.length?fresh+' / '+jobs.length+' 台有近期坐标':sites.length+' 个配送点';
    counts.textContent=disconnected?'同步中断 · 显示上次记录':
      liveView.notice||activity+(missing?' · '+missing+' 处未定位':' · 每 4 秒同步');
    const focus=document.activeElement;
    const key=focus?.closest('#geography')&&focus.getAttribute('aria-label');
    group.clearLayers();
    const following=!!liveView.target;
    for(const job of jobs){
      const muted=following&&!isSelected(job);
      const path=pathFor(job),stale=job.order.eta?.state==='stale'||!!job.reason;
      if(path.length&&path.every(mappable)&&$('toggle-plan').getAttribute('aria-pressed')==='true'){
        const coords=path.map(p=>[p.latitude,p.longitude]);
        const opts={interactive:false,opacity:muted ? .22 : .93};
        window.L.polyline(coords,{...opts,color:'#fff',weight:6}).addTo(group);
        window.L.polyline(coords,{...opts,color:stale?'#64748b':'#3454c1',weight:3.5,dashArray:'8 8'}).addTo(group);
      }
      if($('toggle-trace').getAttribute('aria-pressed')==='true')drawPath(group,job.points,!!job.reason,muted);
    }
    for(const site of sites)sitePin(site);
    const buttons=[];
    for(const job of jobs){
      const {order,last,state}=job;
      if(mappable(last))vehiclePin({...job,state:job.reason?'old':state},following&&!isSelected(job));
      const control=button('',()=>choose(job));
      control.setAttribute('aria-label','定位任务 '+order.device+' '+job.ids.join('、'));
      control.setAttribute('aria-pressed',String(isSelected(job)));
      control.className='trip';
      control.dataset.state=job.reason&&state==='fresh'?'old':state;
      const tag=job.reason||stampText(last.at);
      control.append(el('strong',order.device),el('span',stageName[order.stage]+(job.ids.length>1?' · 两单合送':'')),el('time',tag));
      if(order.eta&&!job.reason)control.append(el('span',etaText(order.eta),order.eta.state==='on_time'?'':'risk'));
      buttons.push(control);
    }
    list.replaceChildren(...(buttons.length?buttons:[el('span','暂无执行中任务，分配设备后可在这里跟踪。')]));
    showDetails();
    previous=new Map(jobs.filter(j=>mappable(j.last)).map(j=>[j.order.id,j.last]));
    if(key&&!focus.isConnected){
      [...$('geography').querySelectorAll('button')].find(n=>n.getAttribute('aria-label')===key)?.focus({preventScroll:true});
    }
  }

  function draw(focus=false){
    if(!model)return;
    for(const job of jobs)job.reason=positionWarning(job,disconnected);
    if(liveView.mode==='follow'&&jobs.find(isSelected)?.reason)liveView.mode='single';
    const geo=mode==='geo',spatial=mode==='air';
    $('airspace').hidden=!spatial;
    $('geography').hidden=!geo;
    $('schematic').hidden=mode!=='network';
    $('network-title').textContent=mode==='network'?'配送网络':'配送地图';
    for(const b of controls)b.setAttribute('aria-pressed',String(b.dataset.map===mode));
    if(spatial){
      air.render(model,jobs,disconnected,focus);
      return;
    }
    air.hide();
    if(!geo){
      counts.textContent=window.L?'按发货点或取餐站筛选订单':'地图组件未加载，已显示关系图';
      network.render(model);
      return;
    }
    const config=model.geography, provider=JSON.stringify(config.tiles);
    if(!atlas||provider!==tileKey){
      atlas?.destroy();
      atlas=createAtlas($('street-map'),config.tiles);
      tileKey=provider;
      group=window.L.layerGroup().addTo(atlas.map);
      atlas.map.on('dragstart zoomstart',()=>{manual=true});
      atlas.map.on('resize',()=>{if(!manual&&$('street-map').clientWidth)fit()});
      lastScope='';
    }
    atlas.resize();
    $('map-source').textContent=config.invalid?'点位配置有误':config.demo&&sites.length?'深圳 · 试用点位':
      visiblePoints().length?'WGS84':'尚未配置点位';
    const scope=JSON.stringify([sites,jobs.map(j=>[j.order.id,j.order.plan,mappable(j.last)])]);
    if(!manual){
      const job=jobs.find(isSelected);
      const targets=job?[job.last]:jobs.map(j=>j.last);
      if(lastScope!==scope||targets.some(p=>mappable(p)&&
        !atlas.map.getBounds().pad(-.07).contains([p.latitude,p.longitude])))fit();
    }
    lastScope=scope;
    paint();
  }
  function tick(stamp){
    if(!model)return;
    const recovered=disconnected;
    disconnected=false;
    const states=jobs.map(j=>coordinateState(j.points,stamp));
    if(!recovered&&jobs.every((j,i)=>j.state===states[i])){
      if(mode==='air')air.tick(stamp);
      return;
    }
    jobs.forEach((job,i)=>job.state=states[i]);
    draw();
  }
  function buildJobs(active,preferredId){
    const devices=new Map(model.devices.map(d=>[d.id,d]));
    return activeTrips(active,preferredId).map(({order,ids})=>{
      const points=(model.tracks[order.id]||[]).filter(p=>!p.device||p.device===order.device);
      return {order,ids,points,last:points.at(-1),state:coordinateState(points,model.as_of),
        resource:devices.get(order.device)};
    });
  }
  function focusTrip(target){
    if(!model||disconnected)return false;
    let job=resolveTrip(jobs,target);
    if(!job)return false;
    if(target.orderId&&target.orderId!==job.order.id){
      const nextJobs=buildJobs(model.orders.filter(executing),target.orderId);
      job=resolveTrip(nextJobs,target);
      if(!job)return false;
      jobs=nextJobs;
    }
    select(job);
    mode='air';
    draw(true);
    return true;
  }
  function render(next){
    model=next;
    const active=model.orders.filter(executing);
    const nextSignature=JSON.stringify([model.geography,active,model.tracks,model.stations,model.routes,model.stores,
      model.devices.map(d=>[d.id,d.online,d.battery,d.telemetry_fresh])]);
    if(signature===nextSignature&&!disconnected)return;
    disconnected=false;
    sites=model.geography.sites;
    const prior=jobs.find(isSelected);
    jobs=buildJobs(active,liveView.target?.orderId);
    if(liveView.target){
      const current=jobs.find(isSelected);
      if(!current){
        const changed=resolveTrip(jobs,{orderId:liveView.target.orderId});
        select(null,'all',changed?'原订单已改派，请重新选择任务。':'原任务已结束或解除分配，请重新选择任务。');
      }else if(prior?.last&&(!current.last||prior.last.leg!==current.last.leg)){
        select(null,'all','派单记录已变化，请重新选择任务。');
      }else if(liveView.mode==='follow'&&!continuous(prior?.last,current.last)){
        liveView.mode='single';
      }
    }else if(initialSelection&&jobs.length){
      select(jobs.find(j=>!positionWarning(j,false))||jobs[0],'all');
    }else if(selectedSite&&!sites.some(s=>pinKey(s)===selectedSite)){
      select(null);
    }
    draw();
    signature=nextSignature;
  }
  switches.onclick=event=>{
    const control=event.target.closest('button[data-map]');
    if(!control||!model)return;
    mode=control.dataset.map;
    draw();
  };
  if(!window.L)controls.find(b=>b.dataset.map==='geo').disabled=true;
  for(const id of ['toggle-plan','toggle-trace']){
    const toggle=$(id);
    toggle.onclick=()=>{
      toggle.setAttribute('aria-pressed',String(toggle.getAttribute('aria-pressed')!=='true'));
      if(group)paint();
    };
  }
  $('fit-map').onclick=()=>choose(null);
  function setExpanded(expanded){
    $('delivery-map').classList.toggle('wide',expanded);
    const label=expanded?'收起地图':'展开地图';
    for(const id of ['wide-map','air-wide']){
      const button=$(id);
      if(button.hasAttribute('aria-label')){
        button.setAttribute('aria-label',label);
        button.title=label;
      }else button.textContent=label;
      button.setAttribute('aria-pressed',String(expanded));
    }
  }
  $('air-wide').onclick=$('wide-map').onclick=()=>{
    setExpanded(!$('delivery-map').classList.contains('wide'));
    $('delivery-map').scrollIntoView({block:'nearest'});
  };
  function stale(){
    if(!model||disconnected)return;
    disconnected=true;
    if(liveView.mode==='follow')liveView.mode='single';
    if(!$('delivery-map').closest('[data-screen]').hidden)draw();
  }
  return {render,tick,stale,focusTrip,hide(){
    signature='';
    air.hide();
    if($('delivery-map').classList.contains('wide'))setExpanded(false);
  },dispose(){air.dispose();atlas?.destroy();network.dispose()}};
}
