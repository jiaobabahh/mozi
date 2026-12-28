import {button,el} from './workspace-ui.js?v=2';
import {createAtlas,droneIcon,stampText} from './atlas.js';
import {sampleRoute} from './map-data.js';

const $=id=>document.getElementById(id);
const goals={time:'最快',distance:'最短',energy:'节能'};
const lanes={direct:'直连线',express:'快线',eco:'经济线'};
const colors={time:'#2c52bc',distance:'#9c4c16',energy:'#087766'};
const coord=p=>[p.latitude,p.longitude];

function previewPlayer(){
  const host=el('div',null,'preview-player'),slider=el('input'),power=el('select');
  const metrics=el('output'),play=button('播放 ×30',toggle);
  slider.type='range';
  slider.min='0';
  slider.step='1';
  slider.setAttribute('aria-label','模拟已用时间，单位秒');
  power.setAttribute('aria-label','模拟起始电量');
  for(const value of [86,50,23])power.add(new Option('起始 '+value+'%',value));
  host.append(play,slider,power,metrics);
  host.hidden=true;
  let frame=0,elapsed=0,route,marker,indicator,reserve;
  function pause(){
    cancelAnimationFrame(frame);
    frame=0;
    play.textContent='播放 ×30';
  }
  function render(){
    const p=sampleRoute(route,elapsed,Number(power.value));
    const low=Number(power.value)-route.cost_pct<reserve;
    slider.value=String(Math.floor(elapsed));
    if(marker){
      marker.setLatLng(coord(p));
      marker.setOpacity(elapsed>0&&p.left>0?1:0);
      indicator.style.transform='rotate('+p.angle+'deg)';
    }
    const time=p.left?'剩余 '+Math.floor(p.left/60)+'分'+String(p.left%60).padStart(2,'0')+'秒':'模拟到站';
    const text=time+' · '+p.battery.toFixed(1)+'%'+(low?' · 到站余电不足':'');
    if(metrics.textContent!==text)metrics.textContent=text;
    metrics.classList.toggle('low',low);
  }
  function toggle(){
    if(frame){pause();return}
    if(elapsed>=route.seconds)elapsed=0;
    const base=elapsed,started=performance.now();
    play.textContent='暂停';
    function tick(now){
      elapsed=Math.min(route.seconds,base+Math.max(0,now-started)*.03);
      render();
      if(elapsed<route.seconds)frame=requestAnimationFrame(tick);
      else pause();
    }
    frame=requestAnimationFrame(tick);
  }
  slider.oninput=()=>{pause();elapsed=Number(slider.value);render()};
  power.onchange=render;
  return {host,pause,get battery(){return Number(power.value)},reset(selected,layer,threshold){
    pause();
    route=selected;
    reserve=threshold;
    marker=null;
    host.hidden=!route;
    if(!route)return;
    elapsed=0;
    slider.max=String(route.seconds);
    if(layer){
      indicator=droneIcon(0);
      const icon=window.L.divIcon({html:indicator,className:'sim-drone',iconSize:[37,37],iconAnchor:[18,18]});
      marker=window.L.marker(coord(route.path[0]),{icon,keyboard:false,interactive:false,opacity:0}).addTo(layer);
    }
    render();
  }};
}

export function flightPanel(model,order,api){
  const saved=order?.plan||{goal:'time',closed:''};
  const writable=order&&!order.companion&&model.role==='dispatch';
  let goal=saved.goal,atlas,group,result,current,reloadKey='',request=0,changed=false;
  const filters=el('div',null,'flight-filters'),frame=el('div',null,'atlas flight-map');
  const map=el('div',null,'street-map'),options=el('div',null,'flight-options');
  const stats=el('div',null,'search-stats'),intro=el('div',null,'flight-intro');
  const summary=el('div','正在计算模拟航线…','flight-summary');
  const player=order?null:previewPlayer();
  summary.setAttribute('role','status');
  map.setAttribute('aria-label','模拟通道与配送路线');
  frame.append(map);
  function select(label,items){
    const field=el('label',label),input=el('select');
    for(const [value,text] of items)input.add(new Option(text,value));
    field.append(input);
    filters.append(field);
    input.onchange=()=>load();
    return input;
  }
  let store,station;
  if(order){
    intro.append(el('strong',order.store+' → '+order.station),el('small',order.id,'muted'));
    filters.append(intro);
  }else{
    store=select('发货点',model.stores.map(name=>[name,name]));
    station=select('取餐站',model.stations.map(s=>[s.id,s.id]));
    if(model.stores.includes('禾田厨房'))store.value='禾田厨房';
    if(model.stations.some(s=>s.id==='海棠站'))station.value='海棠站';
  }
  const closure=select('通道状态',[['','全部开放'],['express','关闭快线'],['direct','关闭直连线'],['eco','关闭经济线']]);
  closure.value=saved.closed;
  const hint=el('small',order?'模拟路线仅用于到站预估与运力匹配。全自动模式下，接货前可能因余电不足改派。':
    '按里程模拟时间与电量变化，可拖动进度条。推演不会写入订单。','muted flight-hint');
  let linked;
  if(document.documentElement?.dataset?.platform==='dispatch' && !order?.sample) {
    linked=el('div',null,'platform-flight-link');
    linked.append(el('span',order?'沿用当前设备和所选通道试算，不会修改原单。':
      '沿用取送点、通道、封闭设置和起始电量，按 500 克试算。'));
    linked.append(button('转入三维推演',()=>{
      if (!result||changed) return;
      if (order) {
        sessionStorage.setItem('mozi.platform.focus',order.id);
        if(goal!==saved.goal||closure.value!==saved.closed)
          sessionStorage.setItem('mozi.platform.proposal',JSON.stringify({id:order.id,version:order.version,goal,closed:closure.value}));
      } else sessionStorage.setItem('mozi.platform.route',new URLSearchParams({
        pickup:store.value,dropoff:station.value,goal,closed:closure.value,battery:player.battery
      }).toString());
      location.assign('/');
    }));
  }
  if(order?.companion)hint.textContent='两单合送中，按合计重量试算。合送期间不可单独更改航线。';
  function validate(){
    if(linked)linked.querySelector('button').disabled=!result||changed;
    $('confirm').disabled=!result||changed||(goal===saved.goal&&closure.value===saved.closed);
    $('confirm').textContent='应用到本单';
    if(changed)$('dialog-error').textContent='订单状态已变化，请返回后重新打开。';
  }
  function paint(refit){
    const selected=result.alternatives.find(row=>row.goal===goal);
    for(const item of options.children)item.setAttribute('aria-pressed',String(item.dataset.goal===goal));
    const {astar,dijkstra,energy}=selected;
    const start=result.from_fix?stampText(result.fix_at)+' 上报点':'发货点';
    summary.replaceChildren(el('strong',goals[goal]+' · '+lanes[selected.lane]),
      el('span','从'+start+'起算 · '+(result.weight_g?result.weight_g+' g':'重量未知')));
    if(energy)summary.append(el('span','预计到站余电 '+energy.arrival_pct+'%'+(energy.risk?' · 低于预留值':''),energy.risk?'risk':''));
    stats.replaceChildren(el('span','搜索节点'),el('strong','Dijkstra　'+dijkstra.expanded),
      el('strong','A*　'+astar.expanded),el('span',dijkstra.cost===astar.cost?'最优代价一致':'代价存在差异','check-cost'));
    validate();
    if(!window.L){frame.hidden=true;player?.reset(selected,null,result.reserve);return}
    if(!atlas){
      atlas=createAtlas(map,model.geography?model.geography.tiles:model.map_tiles);
      group=window.L.layerGroup().addTo(atlas.map);
      atlas.map.on('resize',()=>{
        if(result&&map.clientWidth)atlas.fit(result.alternatives.flatMap(r=>r.path));
      });
    }
    group.clearLayers();
    if(refit)atlas.fit(result.alternatives.flatMap(r=>r.path));
    const line=(row,style)=>window.L.polyline(row.path.map(coord),{interactive:false,...style}).addTo(group);
    for(const item of result.alternatives){
      if(item.lane===selected.lane)continue;
      line(item,{weight:5,color:'white',opacity:.9});
      line(item,{weight:2.5,dashArray:'5 5',color:colors[item.goal],opacity:.85});
    }
    line(selected,{weight:8,color:'#fff'});
    line(selected,{weight:4.5,color:colors[goal]});
    const path=selected.path;
    for(const [point,name] of [[path[0],result.from_fix?'上报点':order?.store||store.value],[path.at(-1),order?.station||station.value]]){
      const label=el('strong',name);
      window.L.circleMarker(coord(point),{radius:6.5,color:'white',weight:2.5,fillColor:colors[goal],fillOpacity:1})
        .addTo(group).bindTooltip(label,{direction:'top',permanent:true,offset:[0,-10]});
    }
    player?.reset(selected,group,result.reserve);
  }
  async function load(){
    const turn=++request;
    result=null;
    player?.reset(null);
    validate();
    options.replaceChildren();
    stats.replaceChildren();
    group?.clearLayers();
    summary.textContent='正在计算模拟航线…';
    const params=new URLSearchParams(order?{oid:order.id}:{store:store.value,station:station.value});
    params.set('closed',closure.value);
    try{
      const data=await api('dispatch/preview?'+params);
      if(turn!==request||!current())return;
      if(order&&data.version!==order.version){changed=true;validate();summary.textContent='订单已更新';return}
      result=data;
      for(const row of data.alternatives){
        const card=button('',()=>{goal=row.goal;paint(false)});
        card.dataset.goal=row.goal;
        card.style.setProperty('--color',colors[row.goal]);
        const label=el('span',goals[row.goal]);
        label.append(el('small',lanes[row.lane]));
        const reading=el('strong',Math.floor(row.seconds/60)+'分'+String(row.seconds%60).padStart(2,'0')+'秒');
        const metrics=el('small',row.km.toFixed(2)+' km');
        metrics.append(el('em',row.cost_pct==null?'能耗未知':'耗电 '+row.cost_pct+'%'));
        card.append(label,reading,metrics);
        options.append(card);
      }
      paint(true);
    }catch(error){
      if(turn!==request||!current())return;
      result=null;
      validate();
      summary.replaceChildren(el('span',error.message),button('重试',load));
    }
  }
  return {className:'route-dialog',title:order?'比较航线':'航线推演',fields:[filters,frame,player?.host,summary,options,stats,hint,linked].filter(Boolean),
    refresh(next,active){
      current=active;
      const row=order&&next.orders.find(o=>o.id===order.id);
      changed=!!order&&row?.version!==order.version;
      validate();
      const key=JSON.stringify([row?.flight,row?.eta?.state]);
      if(!changed&&reloadKey!==key){reloadKey=key;load()}
    },
    submit:writable?async()=>{
      await api('orders/'+encodeURIComponent(order.id)+'/route',{version:order.version,goal,closed:closure.value});
      return '已应用'+goals[goal]+'方案 · '+closure.selectedOptions[0].text;
    }:null,
    dispose(){request++;player?.pause();atlas?.destroy()}
  };
}
