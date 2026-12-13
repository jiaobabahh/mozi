import {el,button,pager} from './workspace-ui.js?v=2';
import {createAtlas} from './atlas.js';
import {outlook,rate} from './operations-data.js';
import {createSandbox} from './sandbox.js';

const $=id=>document.getElementById(id);
const clock=at=>new Date(at*1000).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false,timeZone:'Asia/Shanghai'});
const quantity=site=>site.demand.reduce((a,b)=>a+b,0);

function heatMap(select){
  let atlas,layer,signature='',tiles='';
  const host=$('heat-map');
  let positions=[];
  function fit(){if(positions.length)atlas?.fit(positions)}
  $('heat-fit').onclick=fit;
  function dispose(){
    atlas?.destroy();
    atlas=null;
    signature='';
  }
  function render(data,heat,showTrial){
    const sites=data.sites.filter(site=>site.point);
    const future=heat==='forecast';
    const value=site=>future?quantity(site):site.orders;
    const max=Math.max(0,...data.sites.map(value));
    const scope=data.station||'全部站点';
    $('heat-scope').textContent=scope+' · '+(data.demo?'试用点位':'配置点位');
    $('heat-note').textContent=sites.length<data.sites.length?
      (data.sites.length-sites.length)+' 个站点未定位，见区域需求':future?'预计新增订单，不含积压':'点选站点查看履约和轨迹';
    const empty=$('heat-empty');
    const show=!!(window.L&&sites.length&&max);
    empty.hidden=show;
    host.hidden=$('heat-fit').hidden=!show;
    if(!show){
      dispose();
      empty.replaceChildren(el('strong',!max?(future?'暂无预计新增需求':'当前周期还没有订单'):'地图暂不可用'));
      if(!max&&data.scenario==='live')empty.append(button('查看午高峰示例',showTrial,true));
      else empty.append(el('span','可在区域需求中查看各站数据'));
      return;
    }
    const source=JSON.stringify(data.tiles);
    if(source!==tiles)dispose();
    if(!atlas){
      tiles=source;
      atlas=createAtlas(host,data.tiles);
      layer=window.L.layerGroup().addTo(atlas.map);
      atlas.map.on('resize',fit);
    }
    const shape=JSON.stringify(sites.map(s=>s.point));
    atlas.resize();
    layer.clearLayers();
    positions=sites.map(s=>s.point);
    if(shape!==signature)fit();
    signature=shape;
    for(const site of sites){
      const count=value(site),ratio=count/max,selected=site.id===data.station;
      const pin=button('',()=>select(selected?'':site.id));
      pin.className='heat-pin';
      pin.style.setProperty('--diameter',Math.round(42+106*Math.sqrt(ratio))+'px');
      pin.dataset.level=count===0?'off':ratio>.7?'high':ratio>.4?'medium':'low';
      pin.setAttribute('aria-pressed',String(selected));
      pin.setAttribute('aria-label',site.id+' '+count+' 单');
      pin.append(el('b',String(count)),el('span',site.id));
      const icon=window.L.divIcon({className:'heat-anchor',html:pin,iconSize:[0,0],iconAnchor:[0,0]});
      window.L.marker([site.point.latitude,site.point.longitude],{icon,keyboard:false,zIndexOffset:selected?900:count}).addTo(layer);
    }
  }
  return {render,dispose};
}

function forecast(data,peak){
  const {slots,samples,available,backlog}=data.forecast;
  const hottest=slots[peak.index],gap=hottest.gap;
  const max=Math.max(1,hottest.need);
  $('ops-sample').textContent=samples?'历史样本 '+samples+' 天':'仅已知需求';
  $('ops-available').textContent='当前可用 '+available+' 架';
  $('ops-peak').replaceChildren(el('strong',peak.total||samples?String(peak.total):'—'),
    el('span','单待承接'),el('b',gap?'高峰缺 '+gap+' 架':peak.total?'预计可覆盖':samples?'暂无缺口':'待积累样本'));
  const bars=$('ops-slots');
  function describe(index){
    const slot=slots[index];
    for(const [i,node] of [...bars.children].entries())node.setAttribute('aria-pressed',String(index===i));
    $('slot-detail').textContent=clock(slot.at)+'–'+clock(slot.at+900)+'　'+(samples?'推算 '+slot.predicted+' 单':'缺少历史')+
      '，预约 '+slot.reserved+' 单'+(index===0?'，积压 '+backlog+' 单':'')+(slot.gap?'，缺 '+slot.gap+' 架':'')+'。';
  }
  bars.replaceChildren(...slots.map((slot,i)=>{
    const node=button('',()=>describe(i));
    node.onfocus=()=>describe(i);
    node.setAttribute('aria-label',clock(slot.at)+' 需承接 '+slot.need+' 单，缺 '+slot.gap+' 架');
    const bar=el('i'),fill=el('i');
    bar.style.height=(100*slot.need/max)+'%';
    fill.style.height=(100*slot.gap/(slot.need||1))+'%';
    bar.append(fill,el('b',String(slot.need)));
    node.append(bar,el('span',clock(slot.at)));
    return node;
  }));
  describe(peak.index);
  const when=clock(hottest.at);
  const timing=peak.index===0?'当前':when+' 前';
  $('ops-advice').textContent=!peak.total?(samples?'本时段暂无预计需求。':'积累同一时段的历史订单后，可预测新增需求。'):
    (gap?timing+'建议增派 '+gap+' 架，优先保障'+peak.site+'。':when+' 需求最高，优先核对'+peak.site+'取餐位。')+
    (peak.total>80?'超过仿真上限，可自定义缩小规模。':'');
  $('trial-demand').hidden=!peak.canImport;
}

function performance(data){
  const s=data.summary;
  $('ops-scope').replaceChildren((data.station||'全网')+'履约',el('span','取消或拒单 '+s.cancelled+' 单'));
  $('clear-site').hidden=!data.station;
  function metric(label,value,hint){
    const row=el('div');
    row.append(el('span',label),el('strong',value),el('small',hint));
    return row;
  }
  $('ops-kpis').replaceChildren(
    metric('下单量',s.orders+' 单','到站 '+s.arrived+' 单'),
    metric('平均配送',s.seconds==null?'—':(s.seconds/60).toFixed(1)+' 分',s.durations+' 单有耗时'),
    metric('到站准时率',rate(s.on_time,s.timed),s.on_time+' / '+s.timed+' 单'),
    metric('单均估算耗电',s.energy==null?'—':s.energy+'%',s.modeled+' 单可估算'));
  const max=Math.max(...data.hours);
  const chart=$('ops-hours');
  function show(i){
    $('ops-hour').textContent=(max&&data.hours[i]===max?'峰值　':'')+i+' 时　'+data.hours[i]+' 单';
    for(const [n,node] of [...chart.children].entries())node.setAttribute('aria-pressed',String(i===n));
  }
  chart.replaceChildren(...data.hours.map((n,i)=>{
    const b=button('',()=>show(i)),bar=el('i');
    b.setAttribute('aria-label',i+' 时下单 '+n+' 单');
    b.onfocus=b.onpointerenter=()=>show(i);
    bar.style.height=(n*100/(max||1))+'%';
    b.append(bar,el('span',i%4?'':String(i).padStart(2,'0')));
    return b;
  }));
  show(data.hours.indexOf(max));
}

function breakdown(data,select,track,flip){
  const top=data.sites[0]?.orders||1;
  $('ops-rank').replaceChildren(...data.sites.map(site=>{
    const active=data.station===site.id;
    const b=button('',()=>select(active?'':site.id)),bar=el('i');
    b.setAttribute('aria-pressed',String(active));
    bar.style.setProperty('--share',site.orders/top*100+'%');
    b.append(el('span',site.id),bar,el('strong',site.orders+' / '+quantity(site)));
    return b;
  }));
  pager($('archive-pages'),data.total,data.page,data.page_size,flip);
  $('archive-caption').textContent=(data.station||'全网')+' · '+data.total+' 笔有轨迹的到站订单';
  const sample=data.scenario==='peak';
  $('ops-trips').replaceChildren(...data.archive.map(trip=>{
    const date=new Date(trip.created*1000).toLocaleDateString('zh-CN',{month:'numeric',day:'numeric',timeZone:'Asia/Shanghai'});
    const row=el('div');
    const replay=button(sample?'回放示例':'轨迹回放',()=>track(trip));
    replay.setAttribute('aria-label',replay.textContent+' '+trip.id);
    row.append(el('span',date+' '+clock(trip.created)),el('strong',trip.store+' → '+trip.station),
      el('span',trip.id),el('span',trip.device+' · '+(trip.points>200?'最近 200':trip.points)+' 点'),replay);
    return row;
  }));
  if(!data.total)$('ops-trips').append(el('p','暂无可回放轨迹。已到站且上报过坐标的订单会出现在这里。','muted'));
}

export function createOperations({refresh,track,api}){
  const state={days:7,scenario:'live',station:'',page:1};
  let heat='history',current=null,lab=null;
  const select=station=>update({station});
  const map=heatMap(select);
  function update(changes){
    Object.assign(state,{page:1},changes);
    refresh();
  }
  function source(scenario){
    heat='history';
    update({scenario,station:''});
  }
  function toggle(key,value){
    for(const b of document.querySelectorAll('#operations [data-'+key+']')){
      b.setAttribute('aria-pressed',String(b.dataset[key]===String(value)));
    }
  }
  function paint(){
    toggle('heat',heat);
    map.render(current,heat,()=>source('peak'));
  }
  for(const b of document.querySelectorAll('#operations [data-source]'))b.onclick=()=>source(b.dataset.source);
  for(const b of document.querySelectorAll('#operations [data-days]'))b.onclick=()=>update({days:Number(b.dataset.days)});
  for(const b of document.querySelectorAll('#operations [data-heat]'))b.onclick=()=>{heat=b.dataset.heat;paint()};
  $('clear-site').onclick=()=>select('');
  function render(data){
    current=data;
    if(lab)return;
    const sample=data.scenario==='peak';
    toggle('source',data.scenario);
    toggle('days',data.days);
    $('ops-source').textContent=sample?'午高峰示例以 11:30 为基准，订单与轨迹均为模拟数据。':'';
    paint();
    forecast(data,outlook(data));
    performance(data);
    breakdown(data,select,track,page=>update({page}));
  }
  function close(){
    lab?.dispose();
    lab=null;
    $('sandbox').hidden=true;
    $('ops-report').hidden=false;
  }
  function open(useDemand){
    $('ops-report').hidden=true;
    $('sandbox').hidden=false;
    map.dispose();
    const input=useDemand?outlook(current).waves:null;
    lab=createSandbox($('sandbox'),api,input,current,()=>{
      close();render(current);
      $('open-sandbox').focus({preventScroll:true});
      window.scrollTo(0,0);
    });
    window.scrollTo(0,0);
  }
  $('open-sandbox').onclick=()=>open(false);
  $('trial-demand').onclick=()=>open(true);
  return {render,query(params){for(const [key,value] of Object.entries(state))params.set(key,value)},
    hide(){close();map.dispose()}};
}
