import {el,button} from './workspace-ui.js?v=2';
import {canSubmit,pressure} from './batch-data.js';

const $=id=>document.getElementById(id);
const priorities=['普通','优先','紧急'];
const minutes=seconds=>Math.ceil(seconds/60)+' 分钟';
function action(label,handler){
  const b=button(label,handler);
  b.className='text-button';
  return b;
}
function pill(label,tone=''){
  return el('span',label,'tag '+tone);
}
function metric(label,value){
  const cell=el('div');
  cell.append(el('small',label),el('strong',value));
  return cell;
}

function assignment(m,isPreview,openOrders){
  const row=el('article',null,'match-row');
  const route=el('div',null,'match-route');
  const title=el('div',null,'pair-name');
  title.append(pill(priorities[m.priority],['','warn','danger'][m.priority]),el('strong',m.store+' → '+m.station));
  const meta=el('div',null,'match-meta');
  meta.append(isPreview?el('span',m.order_id):action(m.order_id,()=>openOrders('queued',{field:'id',value:m.order_id})),
    el('span','已等 '+m.minutes+' 分钟 · '+m.weight_g+' g'));
  route.append(title,meta);
  const device=el('div',null,'match-device');
  device.append(el('strong',m.device),el('small','载荷上限 '+m.payload_g+' g'));
  const estimate=el('div',null,'match-eta');
  estimate.append(el('strong','约 '+minutes(m.seconds)),el('small','到站余电 '+m.arrival+'%'));
  const detail=el('details',null,'why-pair');
  detail.dataset.order=m.order_id;
  const callout=m.eligible===1?'仅 1 台符合条件':m.eligible+' 台符合条件';
  detail.append(el('summary',callout+' · 综合 '+m.score.toFixed(1)+' 分'),el('p',m.reason),
    el('p',m.eligible===1?'此订单只有一台合适设备，优先保留该设备。':'在满足取餐位和载荷要求的前提下，选择能覆盖更多订单的组合。'));
  row.append(route,device,estimate,detail);
  return row;
}

function forecast(site,example,openOrders){
  const section=el('article',null,'forecast-site'),head=el('div',null,'pair-name');
  const name=example?el('strong',site.id):action(site.id,()=>openOrders('all',{field:'station',value:site.id}));
  head.append(name,el('small','已占 '+site.load+' / '+site.capacity+' 位'));
  if(site.gap)head.append(pill('缺 '+site.gap+' 位','warn'));
  else head.append(pill(site.load===site.capacity?'已满':'有余位',site.load===site.capacity?'':'good'));
  const bars=el('div',null,'forecast-bars');
  site.forecast.forEach((base,i)=>{
    const extra=site.additional[i],total=base+extra;
    const time=i?'+'+i*5+' 分':'现在';
    const column=el('div',null,'slot-column');
    const well=el('div',null,'slot-well');
    for(const count of [base,extra]){
      const bar=el('i');
      bar.style.height=100*count/Math.max(1,site.capacity)+'%';
      well.append(bar);
    }
    column.append(el('strong',total),well,el('small',time));
    column.title=time+' · 已分配 '+base+' 单，方案新增 '+extra+' 单';
    column.setAttribute('aria-label',column.title);
    bars.append(column);
  });
  section.append(head,bars,el('p','在站 '+site.onsite+' · 待到站 '+site.incoming+' · 本批拟派 '+site.proposed,'muted'),
    el('p','当前空余 '+Math.max(0,site.capacity-site.load)+' 位 · 待派需求 '+site.waiting+' 位','muted'));
  if(site.unknown)section.append(el('p',site.unknown+' 单到站时间待更新，已保留站位','attention'));
  return section;
}

function workload(batch,example,openFleet){
  const max=Math.max(1,...batch.fleet.map(d=>d.recent));
  const host=$('fleet-load');
  host.replaceChildren();
  for(const d of batch.fleet){
    const row=el('div',null,'load-line');
    const bar=el('div',null,'load-scale'),fill=el('i');
    fill.style.width=d.recent/max*100+'%';
    bar.append(fill);
    row.append(example?el('strong',d.id):action(d.id,()=>openFleet('all',d.id)),
      el('span',d.state,'muted'),bar,el('strong',d.recent+' 单'));
    host.append(row);
  }
  if(!batch.fleet.length)host.append(el('div','尚未登记设备','empty'));
}

function risks(batch,example,openOrders){
  const host=$('queue-risks');
  const {pending}=pressure(batch);
  host.replaceChildren();
  const notes=el('div',null,'queue-notes');
  if(batch.late)notes.append(pill(batch.late+' 单已等 10 分钟以上','danger'));
  if(batch.warning)notes.append(pill(batch.warning+' 单接近 10 分钟','warn'));
  if(batch.held)notes.append(pill(batch.held+' 单已人工接管'));
  if(notes.childElementCount)host.append(notes);
  for(const q of batch.unmatched){
    const row=el('div',null,'queue-block');
    const route=el('div');
    route.append(el('strong',q.store+' → '+q.station),el('small',q.reason));
    row.append(route,el('span','等候 '+q.minutes+' 分钟',q.minutes>=8?'attention':'muted'));
    if(!example)row.append(action('查看订单',()=>openOrders('queued',{field:'id',value:q.order_id})));
    host.append(row);
  }
  if(!pending)host.append(el('p',batch.matches.length?'当前方案已覆盖全部可参与匹配的订单。':
    batch.held?'已接管的订单保留人工处理。':'当前没有待派积压。','batch-foot'));
  else if(pending>batch.unmatched.length)host.append(el('p','另有 '+(pending-batch.unmatched.length)+' 单待处理，请查看完整队列。','batch-foot'));
}

export function renderBatch(model,{openOrders,openFleet,review,showExample}){
  const b=model.batch,example=b.scenario==='peak',count=b.matches.length;
  const {pending,shortfall,sites}=pressure(b);
  const open=new Set([...document.querySelectorAll('#batch-pairs details[open]')].map(d=>d.dataset.order));
  $('live-batch').setAttribute('aria-pressed',String(!example));
  $('peak-batch').setAttribute('aria-pressed',String(example));
  $('batch-source').textContent=example?'批量匹配演练 · '+b.total+' 单 · 仅试算，无法派单':'按全站待派订单计算';
  $('open-fleet').textContent=example?'切换至全局演练（独立样本）':'全局运力调度';
  $('batch-source').classList.toggle('demo-label',example);
  $('review-batch').hidden=!canSubmit(model,b.token);
  $('review-batch').disabled=false;
  $('review-batch').textContent='复核 '+count+' 单';
  $('review-batch').onclick=review;
  $('check-queue').hidden=example;
  $('check-queue').onclick=()=>openOrders('queued');
  $('match-counts').replaceChildren(metric('待派总数',b.total),metric('本批可派',count),
    metric('仍需等待',pending),metric('人工接管',b.held));
  const gain=count-b.sequential;
  $('match-note').textContent=example||count?
    '同一队列按顺序可派 '+b.sequential+' 单'+(gain?'，协同匹配多派 '+gain+' 单':'，协同匹配可派 '+count+' 单'):
    model.policy.mode==='auto'?'可用运力恢复后自动重新匹配。':
    model.policy.mode==='manual'?'手动模式下保留逐单分配。':'推荐方案由调度员复核后生效。';
  const list=$('batch-pairs');
  list.replaceChildren(...b.matches.map(m=>assignment(m,example,openOrders)));
  list.querySelectorAll('details').forEach(d=>d.open=open.has(d.dataset.order));
  if(!count){
    const empty=el('div',null,'empty');
    empty.append(el('strong',!b.total?'当前没有待派订单':'当前没有可批量分配的订单'),
      el('p',!b.total?'商家确认备餐后，系统会检查设备和取餐位。':
        model.policy.mode==='manual'?'启用智能推荐后可复核整批方案。':'请核对待派原因、人工接管和站位状态。'));
    if(!example)empty.append(action('试算午高峰队列 →',showExample));
    list.append(empty);
  }
  const gap=$('capacity-gap');
  gap.className=shortfall?'gap-warning':'muted';
  gap.textContent=sites?sites+' 个站点缺 '+shortfall+' 位':'暂无缺口';
  const legend=el('div',null,'occupancy-key');
  legend.append(el('span','已分配'),el('span','方案新增'));
  $('occupancy').replaceChildren(legend,...b.stations.map(s=>forecast(s,example,openOrders)));
  workload(b,example,openFleet);
  risks(b,example,openOrders);
}

export function batchReview(batch,api){
  const preview=el('div',null,'review-list');
  for(const m of batch.matches){
    const row=el('article');
    row.append(el('strong',m.order_id+' → '+m.device),el('span',m.store+' → '+m.station),
      el('small','约 '+minutes(m.seconds)+' · 到站余电 '+m.arrival+'%'));
    preview.append(row);
  }
  let invalid=false;
  return {title:'复核批量派单',fields:[el('p','确认后将同时绑定以下设备并预留取餐位。'),preview],
    refresh(model){
      invalid=invalid||!canSubmit(model,batch.token);
      $('confirm').textContent='确认派出 '+batch.matches.length+' 单';
      $('confirm').disabled=invalid;
      if(invalid)$('dialog-error').textContent='方案已更新，请返回查看最新匹配结果。';
    },
    async submit(){
      const result=await api('dispatch/batch',{token:batch.token});
      return '已批量分配 '+result.count+' 单';
    }
  };
}

export function batchRules(){
  const rules=[
    ['先检查资源','人工接管的订单不参与批量匹配。设备需在线、空闲、状态有效且满足载荷与余电要求。取餐站必须有空位。'],
    ['优先多派单','先尽量覆盖更多订单，再优先处理排队靠前的订单，最后比较总评分。对照值按同一队列逐单选择最高分设备。'],
    ['照顾久等订单','每提高一级优先级，相当于多等 5 分钟。待派满 8 分钟时额外增加 3 分钟排序权重并预警，满 10 分钟升级为重要。'],
    ['分散设备负载','距离、电量和载荷构成基础分。设备近 1 小时每完成一单交接减 3 分，最多减 12 分。'],
    ['区分预留和到站','每站缺口按未接管的待派订单减去空位计算，最低为零。柱形图预测站内餐品数量，包含拟派方案。位置过期的订单保留站位，暂不计入预计到站。']
  ];
  return {title:'协同调度规则',fields:rules.map(([title,text])=>{
    const line=el('div',null,'batch-rule');
    line.append(el('strong',title),el('p',text));
    return line;
  }),refresh(){}};
}
