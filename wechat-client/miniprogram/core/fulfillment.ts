/** Customer-facing orders use a different lifecycle from the map demo. */
export interface Product {id:string; name:string; store:string; price:number}
interface Order {
  id:string; stage:string; label:string; item:string; store:string; station:string; amount:number;
  eta?:{state:string; at:number|null; minutes:number|null};
  reason:string; hint:string; pickup_code?:string; pickup_reported?:boolean;
  version:number; scheduled:number|null; actions?:string[];
}
export interface CustomerWorkspace {
  products:Product[]; stations:string[]; orders:Order[]; page:number; page_size:number;
  total:number; receipt?:string|null; receipt_scope:string;
}
export type SupportKind='complaint'|'refund';
export interface SupportRequest {kind:SupportKind; message:string; request_key:string}
interface Support {id:number; label:string; opened:number; closed:number|null; message:string; reply:string|null}
export interface OrderProgress {
  order:Order;
  milestones:{label:string; at:number}[];
  support?:Support[];
  support_kinds?:SupportKind[];
}

const instructions:Record<string,string>={
  reserved:'预约时间到后，订单会自动发送给商家。', pending:'已通知商家，接单后会在这里更新。',
  preparing:'商家正在准备餐品，请等待备餐完成。', queued:'餐品已备好，调度正在安排配送。',
  assigned:'配送任务已分配，正在等待接货。', transit:'餐品正在送往取餐站，暂时不用出发。',
  arrived:'站点正在交接，取餐码出现后再去领取。', ready:'领取时请向站点工作人员出示取餐码。',
  collected:'本次配送已完成。', rejected:'订单已结束，可以返回重新选餐。',
  cancelled:'订单已取消，可在历史订单中查看。'
};

function localTime(stamp:number){
  const d=new Date(stamp*1000);
  return (d.getMonth()+1)+'月'+d.getDate()+'日 '+d.toTimeString().slice(0,5);
}

export function localDate(){
  const d=new Date();
  return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
}

function meal(p:Product){
  return {...p,priceText:'¥'+(p.price/100).toFixed(2),
    photo:p.id==='noodle'&&p.name==='时蔬拌面'?'noodle':p.id==='rice'&&p.name==='香菇鸡肉饭'?'rice':''};
}

function ticket(o:Order){
  const eta=o.eta,etaLate=eta?.state==='delayed';
  const etaText=!eta?'':eta.minutes==null?'到站时间待更新':
    (etaLate?'配送延误 · ':'')+(eta.minutes?'约 '+eta.minutes+' 分钟到站':'等待到站确认');
  const etaNote=eta?.at?'模拟预计 '+localTime(eta.at)+' 到站，取餐请等站点确认。':
    eta?.state==='stale'?'配送信息暂未更新，我们会在收到新进度后重新估算。':'收到配送信息后将重新估算。';
  const next=o.stage==='ready'&&o.pickup_reported?'请等待站点核验。如有误，可以撤回反馈。':instructions[o.stage];
  return {...o,etaText,etaNote,etaLate,canCancel:o.actions?.includes('cancel')??false,
    scheduledText:o.scheduled?localTime(o.scheduled):'',price:(o.amount/100).toFixed(2),next};
}

export type Meal=ReturnType<typeof meal>;
export type Ticket=ReturnType<typeof ticket>;
export type SupportEntry=Support & {time:string};

interface MenuSelection {productId:string|null; stationId:string|null; history:boolean}

export function menuView(view:CustomerWorkspace,selection:MenuSelection){
  // Preserve IDs across refreshes. Missing selections stay invalid until the customer chooses again.
  const productId=selection.productId??view.products[0]?.id??null;
  const stationId=selection.stationId??view.stations[0]??null;
  return {
    products:view.products.map(meal),productId,stationId,stations:view.stations,
    product:view.products.findIndex(p=>p.id===productId),station:stationId===null?-1:view.stations.indexOf(stationId),
    orders:view.orders.map(ticket),page:view.page||1,pages:Math.max(1,Math.ceil((view.total||0)/(view.page_size||10))),
    emptyText:view.orders.length?'':selection.history?'暂无历史订单':'暂无进行中的订单'
  };
}

export function progressView(progress:OrderProgress,cancelVersion:number){
  const detail=ticket(progress.order), kinds=progress.support_kinds??[];
  return {
    detail,journal:progress.milestones.map(m=>({label:m.label,time:localTime(m.at)})).reverse(),
    cancelVersion:detail.canCancel&&detail.version===cancelVersion?detail.version:0,
    canComplain:kinds.includes('complaint'),canRefund:kinds.includes('refund'),
    support:(progress.support??[]).map(c=>({...c,time:localTime(c.opened)}))
  };
}

export function pendingSummary(intent:{product:string;station:string;scheduled:number|null}|null,products:Product[]){
  if(!intent)return '';
  const product=products.find(p=>p.id===intent.product);
  return (product?.name||intent.product)+' · '+intent.station+
    (intent.scheduled?' · 预约 '+localTime(intent.scheduled):' · 立即下单');
}
