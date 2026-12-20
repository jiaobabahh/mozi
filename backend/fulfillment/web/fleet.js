import {button,el} from './workspace-ui.js?v=2';
import {canCommit} from './fleet-state.js';

const $=id=>document.getElementById(id);
const minutes=seconds=>Math.ceil(seconds/60)+' 分钟';
const elapsed=seconds=>Math.floor(seconds/60)+'分'+String(seconds%60).padStart(2,'0')+'秒';
const mean=plan=>plan.served?(plan.energy/plan.served).toFixed(1)+'%':'—';
const support=t=>t.source && t.source!==t.station;
const count=t=>t.orders.length===2?'两单合送':'单送';
function link(text,handler){
  if(!handler)return el('strong',text);
  const node=button(text,handler);
  node.className='text-button';
  return node;
}

function rules(){
  const fields=[
    ['订单与站位','只匹配已备餐、未被人工接管的待派单。每份餐品占用一个取餐位，每台设备每轮只跑一趟。同一家店、同一取餐站、航线目标和关闭通道一致，才可两单合送。'],
    ['合送与时效','核对合计重量和整趟能耗。第二份餐品增加 30 秒接货时间。到站前须保留至少 10% 的预计电量。配送员核对两单后统一接货、到站，站点逐单交接。'],
    ['目标与对照','先多派单，再优先服务排队靠前的订单。节能优先降低各趟总耗电，时效优先降低每单平均预计用时。与同一队列的一机一单批量匹配比较，单均耗电为各趟预计消耗的电量百分比之和除以派单量。'],
    ['计算范围','常规队列联合比较所有可行组合。候选超过 12 单时先保证原批量方案覆盖的订单，再追加同路订单、合并有收益的单送任务，最后重新分配腾出的设备。'],
    ['跨站支援','上报位置 1 公里内最近的取餐站作为参考起点。从该站附近接单送往其他取餐站，记为一次支援。只调整派单，保留顾客选定的站点。'],
    ['充电安排','配送优先。未分配且电量低于 30% 的在线设备按电量从低到高排队，比较抵达时间、预留电量和现有预约。预约仅占队列，实际充电和释放以设备上报或调度员核实为准。']
  ].map(([name,desc])=>{
    const node=el('div',null,'batch-rule');
    node.append(el('strong',name),el('p',desc));
    return node;
  });
  return {title:'全局运力计算规则',fields,refresh(){}};
}

function review(plan,api,connected){
  const sample=plan.scenario==='peak';
  const list=el('div',null,'review-list');
  for(const t of plan.trips){
    const row=el('article');
    row.append(el('strong',t.device+'　'+t.store+' → '+t.station+'　'+count(t)),
      el('span',t.orders.join('、')),el('small',t.grams+' / '+t.capacity+' 克，预计到站余电 '+t.arrival+'%'));
    list.append(row);
  }
  for(const c of plan.charges){
    const row=el('article');
    row.append(el('strong',c.device+'　预约 '+c.station+' 充电位'),
      el('small','当前 '+c.battery+'%，预计到站后'+(c.wait?'等待 '+minutes(c.wait):'可开始充电')));
    list.append(row);
  }
  const intro=sample?'演练仅展示预计结果，不会修改订单或充电预约。':
    '确认后将同时派出 '+plan.served+' 单，预留 '+plan.served+' 个取餐位，新增 '+plan.charges.length+' 台充电预约。';
  let invalid=false;
  return {title:sample?'演练方案清单':'复核全局方案',fields:[el('p',intro),list],
    refresh(model){
      if(sample)return;
      invalid=invalid||!canCommit(model,plan,connected());
      $('confirm').textContent='确认整批执行';
      $('confirm').disabled=invalid;
      if(invalid)$('dialog-error').textContent='方案已变化或同步中断，请返回核对最新安排。';
    },
    submit:sample?null:async()=>{
      const result=await api('dispatch/fleet',{objective:plan.objective,token:plan.token});
      return '方案 #'+result.id+' 已确认，分配 '+result.served+' 单，预约充电 '+result.charges+' 台';
    }};
}

function range(start,end,cls,title){
  const segment=el('span',null,cls);
  segment.style.left=start+'%';
  segment.style.width=(end-start)+'%';
  segment.title=title;
  return segment;
}

function timeline(trips,select){
  const host=$('wave-timeline'),legend=el('div',null,'wave-legend');
  const span=Math.max(600,Math.ceil(Math.max(...trips.map(t=>t.seconds))/300)*300);
  const axis=el('div',null,'wave-axis'),ticks=el('div');
  for(let n=0;n<=4;n++)ticks.append(el('span',(n?'+':'')+span*n/240+'′'));
  axis.append(el('span','设备'),ticks,el('span','预计用时'));
  legend.append(el('span','前往门店与接货'),el('span','配送至取餐站'),el('small','点选设备查看明细'));
  host.replaceChildren(legend,axis);
  for(const t of trips){
    const row=button('',()=>select(t));
    row.dataset.device=t.device;
    row.className='wave-run';
    const name=el('span'),duration=el('span'),track=el('span',null,'wave-track');
    name.append(el('strong',t.device),el('small',count(t)));
    const mid=t.pickup_seconds/span*100,end=t.seconds/span*100;
    track.append(range(0,mid,'wave-pickup','接货 '+elapsed(t.pickup_seconds)),
      range(mid,end,'wave-drop','配送 '+elapsed(t.seconds-t.pickup_seconds)));
    const path=el('span',null,'wave-path');
    path.append(el('span',t.store+' → '+t.station),track);
    duration.append(el('strong',elapsed(t.seconds)),el('small','余电 '+t.arrival+'%'));
    row.append(name,path,duration);
    host.append(row);
  }
}

function detail(t,sample,openFleet,openOrders){
  const host=$('wave-detail');
  const header=el('div',null,'wave-between'),route=el('ol',null,'wave-stops');
  header.append(link(t.device,sample?null:()=>openFleet('all',t.device)),
    el('span',support(t)?'跨站支援':'常规配送','wave-flag'));
  const pickup=el('li'),station=el('li'),source=el('li');
  source.append(el('strong',t.source?t.source+'附近':'当前上报点'),el('small','距门店 '+t.pickup_km.toFixed(2)+' km'));
  pickup.append(el('strong',t.store),el('small','接货约 '+elapsed(t.pickup_seconds)));
  station.append(el('strong',t.station),el('small','到站约 '+elapsed(t.seconds)));
  route.append(source,pickup,station);
  const weight=el('div',null,'wave-between'),power=el('div',null,'wave-between');
  weight.append(el('span','总载荷'),el('strong',t.grams+' / '+t.capacity+' 克'));
  power.append(el('span','预计电量'),el('strong',t.battery+'% → '+t.arrival+'%'));
  const codes=el('div',null,'wave-orders');
  codes.append(el('strong',count(t)));
  for(const id of t.orders)codes.append(link(id,sample?null:()=>openOrders('queued',{field:'id',value:id})));
  const bar=el('div',null,'wave-watts');
  bar.append(range(0,t.arrival,'wave-drop','预计剩余 '+t.arrival+'%'),
    range(t.arrival,t.battery,'wave-use','本趟预计消耗 '+t.energy+'%'));
  host.replaceChildren(header,route,codes,weight,power,bar);
}

function resources(plan,openFleet,openOrders){
  const sample=plan.scenario==='peak';
  $('wave-count').textContent=plan.transfers+' 趟跨站支援';
  const sites=$('wave-sites');
  sites.replaceChildren();
  for(const s of plan.sites){
    const row=el('article'),meta=el('div',null,'wave-between');
    meta.append(link(s.id,sample?null:()=>openOrders('all',{field:'station',value:s.id})),
      el('span','已占 '+s.load+'，拟增 '+s.proposed+' / 共 '+s.capacity+' 位'));
    const bar=el('div',null,'wave-slots');
    const scale=100/Math.max(s.capacity,1);
    bar.append(range(0,s.load*scale,'wave-filled','已占 '+s.load+' 位'),
      range(s.load*scale,(s.load+s.proposed)*scale,'wave-drop','拟增 '+s.proposed+' 位'));
    if(s.capacity<=30)bar.style.setProperty('--slot',scale+'%');
    const caption=el('div',null,'wave-between');
    caption.append(el('small','支援本站 '+s.inbound+' 趟，支援外站 '+s.outbound+' 趟'));
    if(s.pending)caption.append(el('strong','仍待派 '+s.pending+' 单','attention'));
    row.append(meta,bar,caption);
    sites.append(row);
  }
  if(!plan.sites.length)sites.append(el('p','尚未登记取餐站','wave-empty'));
  const device=id=>link(id,sample?null:()=>openFleet('all',id));
  const charging=$('wave-charges');
  charging.replaceChildren();
  $('wave-target').textContent=plan.charges.length+' 台拟预约';
  for(const c of plan.charges){
    const row=el('article'),line=el('div',null,'wave-between');
    const s=plan.sites.find(s=>s.id===c.station);
    line.append(device(c.device),el('strong',c.battery+'%','attention'),el('strong',c.station),
      el('span',c.wait?'到站等 '+minutes(c.wait):'到站即充','wave-charge-flag'));
    row.append(line,el('p','当前占用 '+s.used+' / '+s.slots+' 位，排队 '+s.waiting+' 台。预计 '+minutes(c.seconds)+' 后充至 80%。'));
    charging.append(row);
  }
  if(!plan.charges.length)charging.append(el('p','暂无新增预约。已预约、执行中和状态过期的设备不参与排队。','wave-empty'));
  const idle=$('wave-idle');
  idle.replaceChildren();
  if(plan.idle.length){
    idle.append(el('strong','其余设备'));
    for(const d of plan.idle){
      const row=el('span');
      row.append(device(d.device),document.createTextNode(d.reason));
      idle.append(row);
    }
  }
}

export function createFleet({refresh,api,openPanel,openOrders,openFleet}){
  let scenario='live',objective='economy',focus='',connected=false,checking=null;
  const reviewButton=$('wave-review');
  $('confirm').closest('dialog').addEventListener('close',()=>{checking=null});
  function stale(){
    connected=false;
    reviewButton.disabled=true;
    if(checking&&$('confirm').closest('dialog').open)checking.refresh(null);
  }
  function request(next,goal){
    stale();
    if(next!==scenario)focus='';
    scenario=next;
    objective=goal;
    $('wave-source').textContent='正在重新计算…';
    refresh();
  }
  const sources=document.querySelectorAll('[data-wave-source]'),goals=document.querySelectorAll('.wave-goals button');
  for(const b of sources)b.onclick=()=>request(b.dataset.waveSource,objective);
  for(const b of goals)b.onclick=()=>request(scenario,b.dataset.goal);
  $('wave-rules').onclick=()=>openPanel(rules());
  function render(model){
    const plan=model.fleet,sample=plan.scenario==='peak';
    connected=true;
    for(const b of sources)b.setAttribute('aria-pressed',String(b.dataset.waveSource===plan.scenario));
    for(const b of goals)b.setAttribute('aria-pressed',String(b.dataset.goal===plan.objective));
    $('wave-source').textContent=sample?'全局运力演练 · 独立样本 '+plan.total+' 单 · 仅试算，无法派单':plan.demo?'实时队列，点位为示例坐标':'实时队列，时间与电量为模拟估算';
    $('wave-return').textContent=sample?'返回批量演练（切换样本）':'返回批量匹配';
    $('wave-source').className=sample?'demo-label':'';
    const base=plan.baseline;
    const pending=plan.total-plan.served-plan.held;
    $('wave-title').textContent=plan.runs?plan.runs+' 台配送 '+plan.served+' 单，'+(plan.served-plan.runs)+' 趟合送':
      plan.total?'暂时没有可派方案':'当前没有待派订单';
    $('wave-compare').textContent=plan.runs?'一机一单可派 '+base.served+' 单，单均耗电 '+mean(base)+'。本方案单均耗电 '+mean(plan)+'。':
      '确认备餐后，系统会核对设备状态、载荷和站点余位。';
    const select=t=>{
      focus=t.device;
      for(const b of $('wave-timeline').querySelectorAll('button'))b.setAttribute('aria-pressed',String(b.dataset.device===focus));
      detail(t,sample,openFleet,openOrders);
    };
    if(plan.trips.length){
      const trips=[...plan.trips].sort((a,b)=>b.priority-a.priority||a.device.localeCompare(b.device));
      timeline(trips,select);
      select(trips.find(t=>t.device===focus)||trips[0]);
    }else{
      const host=$('wave-timeline');
      host.replaceChildren();
      const text=plan.held===plan.total&&plan.total?'全部待派订单已由人工接管。':plan.total?
        '请检查取餐位、设备状态和派单模式。':'可以用同一组午高峰订单，对比节能与时效。';
      host.append(el('p',text),button('试算午高峰',()=>request('peak',objective)));
      $('wave-detail').replaceChildren(el('h3','队列概况'),el('p','共 '+plan.total+' 单待派，'+plan.held+' 单人工接管。'),
        link('查看待派订单',()=>openOrders('queued')),link('检查运力与站点',()=>openFleet('all')));
    }
    const mode=model.role==='observer'?'只读观察':model.policy.mode!=='recommend'?'切换至智能推荐可复核方案':'';
    $('wave-note').replaceChildren(...[plan.runs?'单均预计用时 '+elapsed(plan.seconds):'',
      '仍待派 '+pending+' 单','人工接管 '+plan.held+' 单',plan.exact?'':'大队列按批量结果追加合送',sample?'':mode]
      .filter(Boolean).map(note=>el('span',note)));
    reviewButton.hidden=!sample&&!canCommit(model,plan,connected);
    reviewButton.disabled=false;
    reviewButton.textContent=sample?'查看演练清单':'复核整批方案';
    reviewButton.onclick=()=>{
      if(!sample&&!canCommit(model,plan,connected))return;
      checking=review(plan,api,()=>connected);
      openPanel(checking);
    };
    resources(plan,openFleet,openOrders);
  }
  return {render,stale,pending:()=>!connected,reset(value){scenario=value;objective='economy';focus=''},
    query(params){params.set('scenario',scenario);params.set('objective',objective)}};
}
