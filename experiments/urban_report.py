"""Render a portable, offline view of the city workload benchmark."""
import json


def render(report: dict) -> str:
    """Embed the benchmark once, without making the data executable as HTML."""
    payload = json.dumps(report, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))
    return _PAGE.replace('@@REPORT@@', payload.replace('<', r'\u003c'))


_PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>城市配送压力测试 · MOZI</title>
<style>
:root{--ink:#102f40;--teal:#007363;--muted:#4b6473;--line:#d9e4e8;--wash:#edf5f6;--amber:#ffbf72}
*{box-sizing:border-box}
body{margin:0;background:#f3f7f8;color:var(--ink);font:15px/1.58 "Segoe UI","Microsoft YaHei UI","PingFang SC",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1330px;margin:auto;padding:0 clamp(14px,3vw,44px) 36px}
header,.row,.filters,label,.brand{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header,.row{justify-content:space-between}
header{padding:16px 0;border-bottom:1px solid #c7d9de}
.brand b{font:bold italic 23px Arial;letter-spacing:-1px}
.brand span{padding-left:12px;border-left:1px solid #c7d9de}
label,small,.muted,p{font-size:13px;color:var(--muted)}
label{gap:6px}
select,button{font:inherit;color:var(--ink);cursor:pointer;border:1px solid #c5d7db;background:white;border-radius:6px}
select{padding:6px 8px;font-weight:600}
:focus-visible{outline:3px solid #b75609;outline-offset:2px}
h1,h2,h3,p,dl,dd{margin:0}
h1{font-size:clamp(25px,2.5vw,34px);line-height:1.35;letter-spacing:-.5px}
h2{font-size:18px}
h3{font-size:16px}
.intro{margin:25px 0 21px}
.intro p{font-size:14px;margin-top:7px}
#scope{border-left:3px solid var(--teal);padding-left:10px}
.timeout{color:#944b10;font-size:13px}
.layout{display:grid;grid-template-columns:1.17fr 1fr;background:white;border-radius:14px;overflow:hidden;border:1px solid var(--line)}
.panel{padding:clamp(16px,2vw,28px);min-width:0}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:right;white-space:nowrap;padding:10px 8px;border-bottom:1px solid var(--line)}
th{font-weight:600;color:var(--muted)}
th:first-child{text-align:left}
.grid{margin:14px 0 10px;table-layout:fixed}
.grid th,.grid td{border:none;padding:5px;text-align:center}
.grid th:first-child{width:71px;text-align:left;padding-left:0}
.grid th small{display:block;font-size:12px;font-weight:400}
.grid button{width:100%;min-height:59px;display:flex;flex-direction:column;justify-content:center;align-items:start;gap:8px;
  background:#f1f6f7;border:1px solid transparent;font-size:clamp(15px,1.55vw,21px);line-height:1.15;
  padding:10px 12px;font-weight:650}
.grid button:hover{border-color:var(--teal)}
.grid button[aria-pressed=true]{background:var(--teal);color:white}
.rail{width:100%;height:5px;border-radius:3px;background:#cadce0;overflow:hidden}
.rail i{display:block;height:100%;background:#268f83;border-radius:3px}
[aria-pressed=true] .rail{background:#045247}
[aria-pressed=true] i{background:#87f5d8}
.trace{background:#0c2a3a;color:white;display:flex;flex-direction:column;justify-content:space-between}
.trace p,.trace small{color:#bbd2dd}
.trace .row{gap:6px}
#peak{color:var(--amber);font-weight:bold}
#plot{width:100%;height:178px;margin-top:11px;cursor:crosshair}
input[type=range]{width:100%;margin:8px 0;accent-color:var(--amber);cursor:ew-resize}
#reading{font-size:14px;display:flex;justify-content:space-between;gap:5px;flex-wrap:wrap}
#reading strong{color:var(--amber)}
.sheet{margin-top:24px}
.sheet .row{margin-bottom:10px}
.scroll{overflow:auto;border:1px solid var(--line);background:white;border-radius:10px}
.scroll thead th{background:#e6eff2;font-weight:500}
.scroll th:first-child{position:sticky;left:0;background:white}
.scroll tr:last-child :is(td,th){border:none}
.scroll tr.active>*{background:#e1f4ee;color:#075d53;font-weight:650}
.scroll button{border:0;padding:2px 5px;text-decoration:underline;text-underline-offset:3px;background:transparent;color:var(--teal)}
.detail{display:grid;grid-template-columns:repeat(3,1fr);gap:clamp(15px,3vw,38px);margin:25px 0}
.detail dl{display:grid;grid-template-columns:1fr auto;gap:6px;margin-top:9px;font-size:14px;border-top:2px solid #afc9cd;padding-top:10px}
dt{color:var(--muted)} dd{text-align:right;font-weight:600}
#issues{background:#ffebeb;color:#97283a;padding:10px 14px;border-radius:6px;overflow-wrap:anywhere}
#pair{margin-top:8px;padding-left:10px;border-left:3px solid var(--teal);color:#28505b}
details{border-top:1px solid #cadce0;padding:13px 0}
summary{cursor:pointer;font-weight:600}
details p{max-width:80em;margin-top:9px}
.geo{display:flex;flex-wrap:wrap;gap:24px;margin:12px 0}
.geo>div{flex:1;min-width:min(285px,100%)}
#map{width:min(100%,345px);border:1px solid #b8d3d9;background:#e5f1f1;border-radius:10px}
.scroll .bad{color:#962836}
@media(max-width:950px){.layout{grid-template-columns:1fr}.trace{display:block}.detail{grid-template-columns:1fr 1fr}}
@media(max-width:600px){
  .detail{grid-template-columns:1fr}.filters{gap:8px}.grid th,.grid td{padding:3px}
  .grid th:first-child{width:50px}.grid button{padding:8px 4px;min-height:48px;font-size:14px}
  .grid th{font-size:12px}.panel{padding:14px 11px}#reading{font-size:12px}#plot{height:150px}
}
@media print{*{print-color-adjust:exact}main{padding:0}.layout{grid-template-columns:1fr 1fr}
  .panel,th,td{padding:4px}.scroll table{font-size:10px}.detail{grid-template-columns:repeat(3,1fr)}}
</style>
</head>
<body>
<main>
<header>
  <div class="brand"><svg width="30" height="30" viewBox="0 0 32 32" aria-hidden="true">
    <path d="M2 25 10.5 6l5.7 11L22 6l8 19h-6l-2.5-7-5.3 9-5.3-9-2.8 7z" fill="#007363"/>
    <path d="m11 4 5 2 5-2-5 8z" fill="#12394c"/></svg><b>MOZI</b><span>第五阶段验证</span></div>
  <div class="filters"><label>冲突检查<select id="engine"></select></label><label>地理条件<select id="geometry"></select></label><label>随机种子<select id="seed"></select></label></div>
</header>
<div class="intro"><h1>城市配送压力测试</h1><p id="context"></p><p id="scope"></p></div>
<noscript>请打开浏览器的 JavaScript 功能，或直接查看同批次的结果文件。</noscript>
<section id="report">
  <div class="layout">
    <section class="panel">
      <div class="row"><h2>机队规模与订单压力</h2><label>指标<select id="metric"></select></label></div>
      <table class="grid" id="grid" aria-label="选择一组实验查看详情"></table>
      <p id="rule"></p>
      <p>点击数值查看排队过程。超时表示计算超过预算，不计入拒单。</p>
    </section>
    <section class="panel trace">
      <div>
        <div class="row"><h2>待派队列</h2><span id="peak"></span></div>
        <p id="selection" aria-live="polite"></p>
      </div>
      <svg id="plot" role="img" aria-label="横轴为仿真分钟，纵轴为等待派单的订单数"></svg>
      <div>
        <input type="range" min="0" value="0" id="cursor" aria-label="选择仿真采样时刻">
        <div id="reading"></div>
      </div>
    </section>
  </div>
  <section class="sheet">
    <div class="row"><h2 id="comparison"></h2><small>同一压力与种子下，点选机队查看明细</small></div>
    <div class="scroll" tabindex="0" role="region" aria-label="机队对比表">
      <table><thead><tr><th>机队</th><th>到单</th><th>收单结束时送达</th><th>最终送达</th><th>拒单</th><th>按时率</th><th>派单等待 P95</th>
        <th>每单成本</th><th>调度耗时 P95</th><th>校验异常</th></tr></thead><tbody id="rows"></tbody>
      </table>
    </div>
  </section>
  <h2 id="detail" style="margin-top:24px"></h2>
  <p id="issues" hidden></p>
  <p id="pair" hidden></p>
  <p id="reference"></p>
  <p id="spread"></p>
  <details id="groupPanel" open>
    <summary>同一压力下的多批订单汇总</summary>
    <p>按时率包含拒单。每单成本按各批总成本之和除以总送达单量。只汇总已完成的试验，比较机队时请核对种子。</p>
    <div class="scroll"><table><thead><tr><th>机队</th><th>种子</th><th>按时 / 到单</th><th>按时率</th><th>按时率范围</th><th>每单成本</th><th>平均在途利用率</th></tr></thead><tbody id="groups"></tbody></table></div>
  </details>
  <section class="detail">
    <div><h3>交付与积压</h3><dl id="service"></dl></div>
    <div><h3>运行成本估算</h3><dl id="cost"></dl></div>
    <div><h3>引擎与计算资源</h3><dl id="runtime"></dl></div>
  </section>
  <details open><summary>如何解读压测结果</summary>
    <p id="method"></p>
    <p>按时率以所有到达订单为分母，包括拒单。等待与送达时长只统计最终交付的订单，从订单释放起分别计至分配和送达。P95 表示第 95 百分位。</p>
    <p>调度耗时按每次有待派订单时触发的调度调用计，包含无空闲飞机的轮次。搜索受限表示引擎限制了候选或组合搜索范围，不能据此判定求解失败。计算耗时采用本机时间，其余配送时间采用仿真时钟。</p>
    <p>多组实验在独立进程中并行运行，本机耗时受并发负载影响。仿真时钟在派单计算期间不推进。未测试在线接口、存档写入和实飞吞吐。</p>
    <p id="parameters"></p>
  </details>
  <details><summary>城市空间与模拟边界</summary>
    <div class="geo"><svg id="map" viewBox="0 0 330 250" role="img" aria-label="取送锚点和建筑边界示意图，北向上"></svg>
    <div><h3 id="city"></h3><p id="maplegend"></p>
    <p>地理数据来自 <a href="https://data.ny.gov/Transportation/MTA-Subway-Stations-and-Complexes/5f5g-n3cz">MTA 站点坐标</a>与<a href="https://data.cityofnewyork.us/City-Government/BUILDING/5zhs-2jue">纽约市建筑轮廓</a>。选取 24 栋屋顶高度超过 660 英尺的楼宇，用外接矩形向外再扩 30 米。站点仅提供经纬度。</p>
    <p>航网、机队、订单与时限采用仿真输入。矩形不代表法定禁飞区，结果不能证明实飞安全、城市实际运力或商业收益。</p></div></div>
  </details>
</section>
</main>
<script type="application/json" id="data">@@REPORT@@</script>
<script>
'use strict';
const $=id=>document.getElementById(id);
const {runs,timeouts=[],groups=[],city,config:c}=JSON.parse($('data').textContent);
const names={steady:'均匀到达',peak:'中段高峰',overload:'持续高压'};
const valid=x=>Number.isFinite(x);
const fmt=(n,d=0,unit='')=>valid(n)?n.toLocaleString('zh-CN',{minimumFractionDigits:d,maximumFractionDigits:d})+unit:'—';
const ratio=(x,n)=>n>0?100*x/n:null;
const rate=r=>ratio(r.on_time,r.orders);
const metrics={
  ontime:['按时率',rate,1,'%', '按时送达数占全部到单量的比例。'],
  window:['窗口交付率',r=>ratio(r.delivered_end,r.orders),1,'%','停止收单时已送达的订单占全部到单量的比例。'],
  rejected:['拒单率',r=>ratio(r.rejected,r.orders),1,'%','拒单数占全部到单量的比例。'],
  queue:['最大积压',r=>r.peak_queue,0,' 单','单次运行中等待派单的订单数量峰值。'],
  utilization:['在途利用率',r=>r.utilization_pct,1,'%','各机从起飞至返站的累计用时除以整队计费机时。'],
  throughput:['平均吞吐',r=>r.orders_per_hour,1,' 单/h','按整个收单窗口和尾程折算的每小时送达数。'],
  wait:['派单等待 P95',r=>r.wait_p95_s==null?null:r.wait_p95_s/60,2,' 分','从订单释放到分配的仿真分钟数。'],
  unit:['每单成本',r=>r.cost_per_delivery,2,' 元','模型估算总成本除以最终送达数。'],
  timing:['调度耗时 P95',r=>r.dispatch_p95_ms,2,' ms','本机单轮调度调用耗时。']
};
const unique=list=>[...new Set(list)].sort((a,b)=>a-b);
function el(tag,parent,value){
  const item=document.createElement(tag);
  if(value!=null)item.textContent=value;
  parent.append(item);return item;
}
function shape(parent,type,attrs,value){
  const item=document.createElementNS('http://www.w3.org/2000/svg',type);
  for(const [k,v] of Object.entries(attrs))item.setAttribute(k,v);
  if(value!=null)item.textContent=value;
  parent.append(item);return item;
}
function options(id,list){
  const node=$(id),old=node.value;
  node.replaceChildren();
  for(const [key,name] of list)node.add(new Option(name,key));
  if(list.some(([key])=>String(key)===old))node.value=old;
}
function facts(id,items){
  const list=$(id);list.replaceChildren();
  for(const [key,value] of items){el('dt',list,key);el('dd',list,value)}
}
let subset=[],missed=[],active,scaleX;
function engines(){
  const data=runs.filter(r=>r.engine===$('engine').value);
  options('geometry',[['city','城市建筑约束'],['clear','无障碍对照']].filter(([v])=>data.some(r=>r.geometry===v)));
  seeds();
}
function seeds(){
  const engine=$('engine').value;
  const current=r=>r.engine===engine&&r.geometry===$('geometry').value;
  const group=runs.filter(current);
  options('seed',unique(group.map(r=>r.seed)).map(n=>[n,n]));
  subset=group.filter(r=>String(r.seed)===$('seed').value);
  missed=timeouts.filter(r=>current(r)&&String(r.seed)===$('seed').value);
  const fleet=active?.fleet,profile=active?.profile||'overload';
  const matches=subset.filter(r=>r.profile===profile).sort((a,b)=>a.fleet-b.fleet);
  active=matches.find(r=>r.fleet===fleet)||matches[Math.floor(matches.length/2)]||subset[0];
  if(!active){$('report').hidden=true;$('context').textContent='没有可展示的实验记录。';return}
  const clear=active.geometry==='clear';
  $('context').textContent=city.city+'　'+(clear?'无建筑障碍对照':city.blocks.length+' 个模拟障碍')+
    '，'+city.points.length+' 个地理锚点。连续收单 '+fmt(c.duration_s/60)+' 分钟，每单时限 '+fmt(c.deadline_s/60)+' 分钟。';
  const baseCount=runs.filter(x=>x.engine==='original').length;
  const baseTimeouts=timeouts.filter(x=>x.engine==='original').length;
  $('scope').textContent=engine==='original'?'原引擎逐对检查冲突。当前筛选下完成 '+subset.length+' 组，超时 '+missed.length+' 组。':
    '离线加速版先排除时空不相交的航段，耗时仅适用于此版本。'+
    (baseCount+baseTimeouts?'原引擎共完成 '+baseCount+' 组，超时 '+baseTimeouts+' 组，可在上方切换查看。':'');
  matrix();select(active);
}
function matrix(){
  const grid=$('grid'),[label,get,digits,unit,rule]=metrics[$('metric').value];
  const top=unit==='%'?100:Math.max(0,...subset.map(get).filter(valid));
  $('rule').textContent=rule+' 条长按'+(unit==='%'?' 100%':'当前表内最大值')+'折算。';
  grid.replaceChildren();
  const header=grid.createTHead().insertRow();el('th',header,'机队');
  const attempted=[...subset,...missed];
  const profiles=Object.keys(names).filter(k=>attempted.some(r=>r.profile===k));
  for(const k of profiles){
    const th=el('th',header,names[k]);
    const sizes=unique(subset.filter(r=>r.profile===k).map(r=>r.orders));
    if(sizes.length===1)el('small',th,sizes[0]+' 单');
  }
  const body=grid.createTBody();
  for(const fleet of unique(attempted.map(r=>r.fleet))){
    const row=body.insertRow();el('th',row,fleet+' 架').scope='row';
    for(const k of profiles){
      const item=subset.find(r=>r.fleet===fleet&&r.profile===k),cell=row.insertCell();
      if(!item){
        const failed=missed.find(r=>r.fleet===fleet&&r.profile===k);
        cell.textContent=failed?'超时 '+failed.timeout_s+' 秒':'未测';
        if(failed)cell.className='timeout';
        continue;
      }
      const number=get(item),button=el('button',cell,fmt(number,digits,unit));
      button.dataset.index=subset.indexOf(item);
      button.setAttribute('aria-label',[fleet+' 架',names[k],label,button.textContent].join(' '));
      button.setAttribute('aria-pressed',String(item===active));
      const rail=el('span',button);rail.className='rail';
      el('i',rail).style.width=(top&&valid(number)?100*number/top:0)+'%';
      button.onclick=()=>select(item);
    }
  }
}
function select(r){
  active=r;
  for(const button of $('grid').querySelectorAll('button'))button.setAttribute('aria-pressed',String(subset[button.dataset.index]===r));
  const title=r.fleet+' 架飞机，'+names[r.profile]+' '+r.orders+' 单';
  $('selection').textContent=title;
  $('peak').textContent='峰值 '+r.peak_queue+' 单';
  $('comparison').textContent=names[r.profile]+'下的机队对比';
  $('detail').textContent=title+'的运行明细';
  const rows=$('rows');rows.replaceChildren();
  for(const candidate of subset.filter(x=>x.profile===r.profile).sort((a,b)=>a.fleet-b.fleet)){
    const row=rows.insertRow();
    if(candidate===r)row.className='active';
    const button=el('button',el('th',row),candidate.fleet+' 架');
    button.onclick=()=>{select(candidate);$('rows').querySelector('.active button').focus({preventScroll:true})};
    for(const n of [candidate.orders,candidate.delivered_end,candidate.delivered,candidate.rejected,
        fmt(rate(candidate),1,'%'),fmt(candidate.wait_p95_s,1,' 秒'),fmt(candidate.cost_per_delivery,2,' 元'),
        fmt(candidate.dispatch_p95_ms,2,' ms'),candidate.violations.length])row.insertCell().textContent=n;
    if(candidate.violations.length)row.lastElementChild.className='bad';
  }
  $('issues').hidden=!r.violations.length;
  $('issues').textContent=r.violations.join(' / ');
  const same=x=>x.seed===r.seed&&x.profile===r.profile&&x.fleet===r.fleet;
  const ref=runs.find(x=>x.engine===r.engine&&x.geometry!==r.geometry&&same(x)&&x.input_sha256===r.input_sha256);
  const other=x=>same(x)&&x.engine!==r.engine&&x.geometry===r.geometry;
  const paired=runs.find(other),timeout=timeouts.find(other);
  const repeated=runs.filter(x=>x.profile===r.profile&&x.fleet===r.fleet&&x.engine===r.engine&&x.geometry===r.geometry);
  const values=repeated.map(rate);
  const groupRows=$('groups');groupRows.replaceChildren();
  for(const g of groups.filter(x=>x.profile===r.profile&&x.engine===r.engine&&x.geometry===r.geometry)){
    const row=groupRows.insertRow();
    if(g.fleet===r.fleet)row.className='active';
    for(const v of [g.fleet+' 架',g.seeds,g.on_time+' / '+g.orders,fmt(g.on_time_pct,1,'%'),
      fmt(g.min_pct,1,'%')+' – '+fmt(g.max_pct,1,'%'),fmt(g.cost_per_delivery,2,' 元'),fmt(g.mean_utilization_pct,1,'%')])
        row.insertCell().textContent=v;
  }
  $('groupPanel').hidden=!groupRows.rows.length;
  $('spread').textContent=values.length<2?'':'相同配置下的 '+values.length+' 组不同订单流，按时率范围为 '+fmt(Math.min(...values),1,'%')+' 至 '+fmt(Math.max(...values),1,'%')+'。';
  $('reference').textContent=paired?'原版与加速版的航程、事件和拒单记录逐项一致。原版实测 '+fmt((r.engine==='original'?r:paired).wall_s,2,' 秒')+'，加速版实测 '+fmt((r.engine==='filtered'?r:paired).wall_s,2,' 秒')+'。':
    timeout?'同条件的'+(timeout.engine==='original'?'原版':'加速版')+'在 '+timeout.timeout_s+' 秒内未算完，无法逐项核对。':'本组未做两种冲突检查方式的配对验证。';
  $('pair').hidden=!ref;
  if(ref){
    const [cityRun,clearRun]=r.geometry==='city'?[r,ref]:[ref,r];
    $('pair').textContent='同机队、同压力、同种子下，加入建筑障碍前后，最终送达量从 '+clearRun.delivered+' 单变为 '+
      cityRun.delivered+' 单，每单航程从 '+fmt(clearRun.delivered?clearRun.distance_km/clearRun.delivered:null,2)+' km 变为 '+fmt(cityRun.delivered?cityRun.distance_km/cityRun.delivered:null,2)+' km。';
  }
  facts('service',[
    ['收单结束时待派',fmt(r.backlog_end,0,' 单')],['收单结束后送达',fmt(r.delivered-r.delivered_end,0,' 单')],
    ['按时送达',fmt(r.on_time,0,' 单')],['超时送达',fmt(r.delivered-r.on_time,0,' 单')],
    ['送达时长 P95',fmt(r.delivery_p95_s,1,' 秒')],['收单结束至仿真完成',fmt(r.tail_s/60,1,' 分钟')],
    ['全程平均吞吐',fmt(r.orders_per_hour,1,' 单/h')],['峰值在途',fmt(r.peak_active,0,' 架')]]);
  facts('cost',[
    ['累计航程',fmt(r.distance_km,2,' km')],['补能电量',fmt(r.energy_kwh,2,' kWh')],
    ['补能电费',fmt(r.energy_kwh*c.kwh_price,2,' 元')],['运行总成本',fmt(r.cost_yuan,2,' 元')],
    ['每单成本',fmt(r.cost_per_delivery,2,' 元')],['计费机时',fmt(r.fleet_hours,1,' 架时')],
    ['充电次数',fmt(r.charge_count)],['合送趟数',fmt(r.pooled_trips)]]);
  facts('runtime',[
    ['调度轮次',fmt(r.waves)],['搜索受限轮次',fmt(r.limited_waves)],
    ['实际耗时',fmt(r.wall_s,3,' 秒')],['CPU 用时',fmt(r.cpu_s,3,' 秒')],['进程峰值内存',fmt(r.peak_rss_mb,1,' MiB')],
    ['单轮最慢',fmt(r.dispatch_max_ms,2,' ms')],['错峰起飞',fmt(r.staggered_trips,0,' 趟')],['在途利用率',fmt(r.utilization_pct,1,'%')]]);
  const samples=r.series;
  $('cursor').max=Math.max(0,samples.length-1);
  $('cursor').value=samples.reduce((j,x,i)=>x.queue>samples[j].queue?i:j,0);
  draw();map();
}
function draw(){
  const svg=$('plot'),samples=active.series,w=svg.clientWidth,h=svg.clientHeight;
  svg.replaceChildren();$('cursor').disabled=samples.length<2;
  if(!samples.length){$('reading').textContent='没有队列采样记录';return}
  const end=Math.max(1,c.duration_s,samples.at(-1).t);
  const max=Math.max(1,active.peak_queue,...samples.map(v=>v.queue));
  scaleX=t=>35+(w-51)*t/end;
  const y=q=>h-24-(h-42)*q/max;
  const label=(x,y,text,anchor='middle')=>shape(svg,'text',{x,y,fill:'#c7dce5','font-size':12,'text-anchor':anchor},text);
  for(const count of unique([0,Math.round(max/2),max])){
    shape(svg,'line',{x1:35,x2:w-16,y1:y(count),y2:y(count),stroke:'#345362'});
    label(28,y(count)+4,count,'end');
  }
  const step=Math.max(1,Math.ceil(end/60/(w<400?3:5)));
  for(let t=0;t<=end;t+=step*60)label(scaleX(t),h-4,t/60+'分');
  const path='M'+scaleX(samples[0].t)+' '+y(0)+samples.map(v=>'H'+scaleX(v.t)+'V'+y(v.queue)).join('');
  shape(svg,'path',{d:path+'V'+y(0)+'Z',fill:'#ffbf7220'});
  shape(svg,'path',{d:path,stroke:'#ffbf72','stroke-width':2,fill:'none'});
  const stop=scaleX(c.duration_s);
  shape(svg,'line',{x1:stop,x2:stop,y1:16,y2:y(0),stroke:'#b0ccd7','stroke-dasharray':'4 4'});
  label(stop-4,12,'停止收单','end');
  shape(svg,'line',{id:'pin',y1:15,y2:y(0),stroke:'#7ce7d4'});
  read();
}
function read(){
  const sample=active.series[+$('cursor').value];
  if(!sample)return;
  for(const attr of ['x1','x2'])$('pin').setAttribute(attr,scaleX(sample.t));
  const text=$('reading');text.replaceChildren();
  el('span',text,fmt(sample.t/60,1,' 分钟'));el('span',text,'到单 '+sample.arrived);
  el('strong',text,'待派 '+sample.queue);el('span',text,'已送达 '+sample.delivered);
  $('cursor').setAttribute('aria-valuetext',text.textContent);
}
$('plot').onclick=e=>{
  const x=e.clientX-$('plot').getBoundingClientRect().left;
  const a=active.series;
  $('cursor').value=a.reduce((j,s,i)=>Math.abs(scaleX(s.t)-x)<Math.abs(scaleX(a[j].t)-x)?i:j,0);
  read();
};
function map(){
  const svg=$('map');svg.replaceChildren();
  const [lon,lat]=city.center,cos=Math.cos(lat*Math.PI/180),blocks=active.geometry==='clear'?[]:city.blocks;
  const spanX=Math.max(.00001,...city.points.map(p=>Math.abs(p.lon-lon)),...city.blocks.map(b=>Math.max(lon-b.west,b.east-lon)));
  const spanY=Math.max(.00001,...city.points.map(p=>Math.abs(p.lat-lat)),...city.blocks.map(b=>Math.max(lat-b.south,b.north-lat)));
  const s=Math.min(148/spanX/cos,111/spanY),x=v=>165+s*(v-lon)*cos,y=v=>125-s*(v-lat);
  for(const b of blocks)shape(svg,'rect',{x:x(b.west),y:y(b.north),width:x(b.east)-x(b.west),height:y(b.south)-y(b.north),fill:'#7e919d'});
  for(const p of city.points){
    const dot=shape(svg,'circle',{cx:x(p.lon),cy:y(p.lat),r:4,fill:'#007363',stroke:'white','stroke-width':1.5});
    shape(dot,'title',{},p.name||p.id);
  }
  $('city').textContent=city.city;
  $('maplegend').textContent='北向上。绿色圆点为 '+city.points.length+' 处取送锚点。'+
    (blocks.length?'灰色矩形为 '+blocks.length+' 处障碍外接框。':'本组对照移除了建筑障碍。');
}
$('method').textContent='每组仿真连续收单 '+fmt(c.duration_s/60)+' 分钟，停止收单后继续处理在途和待派订单。表内每格显示一次独立运行，切换随机种子可查看重复实验。长横线表示指标无可用值。';
$('parameters').textContent='成本按收单窗口和尾程计入整队机时，每架每小时 '+c.fleet_hour_cost+' 元，航程每公里 '+c.km_cost+
  ' 元，电价每千瓦时 '+c.kwh_price+' 元。电池容量假设为 '+c.pack_kwh+' kWh，补能效率 '+fmt(100*c.charge_efficiency,1,'%')+'。这些参数仅用于估算。';
options('engine',[['filtered','离线加速版'],['original','原引擎']].filter(([v])=>runs.some(r=>r.engine===v)));
options('metric',Object.entries(metrics).map(([key,v])=>[key,v[0]]));
$('seed').onchange=$('geometry').onchange=seeds;
$('engine').onchange=engines;
$('metric').onchange=matrix;
$('cursor').oninput=read;
window.addEventListener('resize',()=>{if(active)draw()});
if(runs.length)engines();
</script>
</body></html>"""
