import {lifecycle} from '../../services/runtime';
import {BrokenIntent,clearBroken,forgetIntent,Intent,pendingKey,persist,readIntent} from '../../services/pending-order';
import {serviceOrigin,localPort,wechatEnabled} from '../../services/fulfillment-config';
const useWechat=!!serviceOrigin||wechatEnabled;
function devtools(){
  return wx.getDeviceInfo().platform==='devtools'&&wx.getAccountInfoSync().miniProgram.envVersion==='develop';
}
function origin(){
  if(/^https:\/\/[a-zA-Z0-9.-]+(:\d+)?$/.test(serviceOrigin))return serviceOrigin;
  if(!serviceOrigin&&devtools()){
    return 'http://127.0.0.1:'+localPort;
  }
  throw Error('请先配置配送服务的 HTTPS 域名');
}
interface Product {id:string;name:string;store:string;price:number}
function meal(p:Product){
  return {...p,priceText:'¥'+(p.price/100).toFixed(2),
    photo:p.id==='noodle'&&p.name==='时蔬拌面'?'noodle':p.id==='rice'&&p.name==='香菇鸡肉饭'?'rice':''};
}
interface Order {id:string;stage:string;label:string;item:string;store:string;station:string;amount:number;
  eta?:{state:string;at:number|null;minutes:number|null};
  reason:string;hint:string;pickup_code?:string;pickup_reported?:boolean;version:number;scheduled:number|null;actions?:string[]}
interface View {products:Product[];stations:string[];orders:Order[];page:number;page_size:number;total:number;receipt?:string|null;receipt_scope:string}
class Failure extends Error {constructor(message:string,readonly status:number){super(message)}}
function request<T>(key:string,path:string,data?:unknown,method:'POST'|'GET'|'DELETE'=data?'POST':'GET'):Promise<T>{
  const header:Record<string,string>={'Content-Type':'application/json'};
  if(key)header.Authorization='Bearer '+key;
  if(path==='local/customer-session')header['X-Mozi-Miniprogram']='1';
  return new Promise((resolve,reject)=>wx.request({url:origin()+'/api/'+path,method,
    header,data,dataType:'json',timeout:8000,
    success:r=>{
      if(r.statusCode>=200&&r.statusCode<300)resolve(r.data as T);
      else{const detail=(r.data as {detail?:unknown})?.detail;
        reject(new Failure(typeof detail==='string'?detail:'提交内容无效，请检查',r.statusCode))}
    },fail:()=>reject(Error('连接配送服务失败，请检查网络后重试'))}));
}
function revoke(key:string){
  if(key.startsWith('ws.'))void request(key,'session',undefined,'DELETE').catch(()=>{});
}
type CustomerSession={session:string;portal:string};
async function wechatSession(p:Instance,epoch:number){
  origin(); // Reject a missing device service before requesting a WeChat credential.
  const code=await new Promise<string>((resolve,reject)=>wx.login({
    timeout:8000,success:r=>r.code?resolve(r.code):reject(Error('未获取微信登录凭证')),
    fail:()=>reject(Error('微信登录暂不可用，请稍后重试'))
  }));
  if(live(p,epoch))return request<CustomerSession>('','session/wechat',{code});
}
type SupportKind='complaint'|'refund';
interface Support {id:number;label:string;opened:number;closed:number|null;message:string;reply:string|null}
interface Progress {order:Order;milestones:{label:string;at:number}[];support?:Support[];support_kinds?:SupportKind[]}
type Tap={currentTarget:{dataset:{tab?:string;step?:number;id?:string;action?:string;kind?:SupportKind}}};
type EventValue={detail:{value:string}};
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
function display(o:Order){
  const eta=o.eta,etaLate=eta?.state==='delayed';
  const etaText=!eta?'':eta.minutes==null?'到站时间待更新':
    (etaLate?'配送延误 · ':'')+(eta.minutes?'约 '+eta.minutes+' 分钟到站':'等待到站确认');
  const etaNote=eta?.at?'模拟预计 '+localTime(eta.at)+' 到站，取餐请等站点确认。':
    eta?.state==='stale'?'配送信息暂未更新，我们会在收到新进度后重新估算。':'收到配送信息后将重新估算。';
  const next=o.stage==='ready'&&o.pickup_reported?'请等待站点核验。如有误，可以撤回反馈。':instructions[o.stage];
  return {...o,etaText,etaNote,etaLate,canCancel:o.actions?.includes('cancel')??false,
    scheduledText:o.scheduled?localTime(o.scheduled):'',price:(o.amount/100).toFixed(2),next};
}
type Ticket=ReturnType<typeof display>;
const emptyDetail={
  cancelVersion:0,supportKind:'' as SupportKind|'',supportText:'',support:[] as (Support&{time:string})[],
  canRefund:false,canComplain:false,detailNotice:''
};
const immediate={scheduleOpen:false,date:'',time:''};
const initial={
  ...emptyDetail,...immediate,connecting:true,
  signed:false,products:[] as ReturnType<typeof meal>[],stations:[] as string[],orders:[] as Ticket[],
  productId:null as string|null,stationId:null as string|null,
  product:0,station:0,today:'',history:false,busy:false,error:'',notice:'',
  uncertain:false,pendingText:'',storageError:'',corrupt:false,page:1,pages:1,emptyText:'',detailId:'',detail:null as Ticket|null,
  journal:[] as {label:string;time:string}[]
};
interface Instance {
  data:typeof initial;setData(value:Record<string,unknown>):void;key:string;epoch:number;
  timer:number|null;visible:boolean;unsubscribe:(()=>void)|null;pending:Intent|null;storageKey:string;brokenKey:string;
  enterCustomer():Promise<void>;
  supportIntent:{kind:SupportKind;message:string;request_key:string}|null;
  reset():void;pause():void;refresh():Promise<void>;resume():void;list(history:boolean,page:number):void;
}
function errorText(error:unknown){return error instanceof Error?error.message:'请求失败，请重试'}
function live(p:Instance,epoch:number){return p.visible&&lifecycle.foreground&&p.epoch===epoch}
function summary(intent:Intent|null,products:Product[]){
  if(!intent)return '';
  const product=products.find(p=>p.id===intent.product);
  return (product?.name||intent.product)+' · '+intent.station+
    (intent.scheduled?' · 预约 '+localTime(intent.scheduled):' · 立即下单');
}
function settle(p:Instance,intent:Intent){
  if(p.pending!==intent)return;
  forgetIntent(p.storageKey,intent);
  p.pending=null;
}
function failed(p:Instance,error:unknown){
  const expired=error instanceof Failure&&error.status===401;
  if(error instanceof Failure&&[401,403].includes(error.status))p.reset();
  p.setData({connecting:false,error:expired?'连接已过期，请重新加载菜单。':errorText(error),
    uncertain:!!p.pending,pendingText:summary(p.pending,p.data.products)});
}
function requestKey(){return Date.now().toString(36)+'-'+Math.random().toString(36).slice(2)}
function localDate(){
  const d=new Date();
  return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
}
function newIntent(d:typeof initial):Intent{
  const p=d.products[d.product],station=d.stations[d.station];
  if(!p||!station)throw Error('请选择餐品和取餐站');
  const scheduled=d.date&&d.time?new Date(d.date.replace(/-/g,'/')+' '+d.time+':00').getTime()/1000:null;
  if((d.scheduleOpen||d.date||d.time)&&(!scheduled||scheduled<=Date.now()/1000))throw Error('请选择未来的预约日期和时间');
  return {product:p.id,station,scheduled,request_key:requestKey()};
}
Page({
  data:initial,key:'',epoch:0,timer:null,visible:false,unsubscribe:null,pending:null,storageKey:'',brokenKey:'',supportIntent:null,
  onLoad(this:Instance){
    this.unsubscribe=lifecycle.subscribe(active=>{if(!active)this.pause();else if(this.visible)this.resume()});
  },
  onShow(this:Instance){this.visible=true;this.resume()},
  onHide(this:Instance){this.visible=false;this.pause()},
  onUnload(this:Instance){this.visible=false;this.pause();this.unsubscribe?.();revoke(this.key);this.key='';this.pending=null;this.storageKey=''},
  pause(this:Instance){
    this.epoch++;
    if(this.timer!==null)clearTimeout(this.timer);
    this.timer=null;
    this.setData({orders:[],products:[],stations:[],detail:null,journal:[],support:[],cancelVersion:0,pendingText:'',emptyText:'',busy:false});
  },
  resume(this:Instance){
    if(!lifecycle.foreground||this.data.busy)return;
    if(this.key)void this.refresh();
    else if(this.data.connecting)void this.enterCustomer();
  },
  reset(this:Instance){
    this.pause();revoke(this.key);this.key='';this.pending=null;this.supportIntent=null;
    this.storageKey='';this.brokenKey='';
    this.setData({...initial,connecting:false});
  },
  clearCorrupt(this:Instance){
    if(!this.data.corrupt||!this.brokenKey||!this.key)return;
    try{clearBroken(this.brokenKey);void this.refresh()}
    catch{this.setData({error:'未能清除损坏的下单记录，请稍后重试'})}
  },
  async enterCustomer(this:Instance){
    if(this.data.busy||this.data.signed||!this.visible||!lifecycle.foreground)return;
    if(this.key)this.reset();
    const epoch=++this.epoch;
    this.setData({busy:true,connecting:true,error:''});
    try{
      const auth=useWechat?await wechatSession(this,epoch):
        await request<CustomerSession>('','local/customer-session',{});
      if(!auth?.session?.startsWith('ws.'))throw Error('未能获取顾客会话，请重试');
      if(!live(this,epoch)){revoke(auth.session);return}
      if(auth.portal!=='customer'){revoke(auth.session);throw Error('当前身份无法进入顾客端')}
      this.key=auth.session;
    }catch(error){
      if(live(this,epoch))failed(this,error);
      return;
    }finally{if(live(this,epoch))this.setData({busy:false})}
    if(live(this,epoch))await this.refresh();
  },
  async refresh(this:Instance){
    if(!this.key||!this.visible||!lifecycle.foreground||this.data.busy)return;
    if(this.timer!==null)clearTimeout(this.timer);
    const epoch=++this.epoch;
    const {detailId,history,page}=this.data;
    try{
      if(detailId){
        const v=await request<Progress>(this.key,'orders/'+encodeURIComponent(detailId)+'/progress');
        if(!live(this,epoch))return;
        const detail=display(v.order), kinds=v.support_kinds??[];
        const closeForm=this.data.supportKind&&!kinds.includes(this.data.supportKind);
        if(closeForm)this.supportIntent=null;
        this.setData({detail,journal:v.milestones.map(m=>({label:m.label,time:localTime(m.at)})).reverse(),error:'',
          cancelVersion:detail.canCancel&&detail.version===this.data.cancelVersion?detail.version:0,
          canComplain:kinds.includes('complaint'),canRefund:kinds.includes('refund'),
          support:(v.support??[]).map(c=>({...c,time:localTime(c.opened)})),
          ...(closeForm?{supportKind:'',supportText:''}:{})});
        return;
      }
      let intent=this.pending,storageError='';
      const path='workspace/customer?phase='+(history?'finished':'current')+'&page='+page;
      const load=(order:Intent|null)=>request<View>(this.key,path+
        (order?'&pending_key='+encodeURIComponent(order.request_key):''));
      let v=await load(intent);
      if(!live(this,epoch))return;
      if(!this.storageKey){
        this.brokenKey='';
        const key=pendingKey(origin(),v.receipt_scope);
        if(!key)storageError='请先更新配送服务，核对上次订单后再下单。';
        else{
          try{
            intent=readIntent(key);
            this.pending=intent;
            this.storageKey=key;
          }catch(error){
            if(error instanceof BrokenIntent){
              this.brokenKey=key;
              storageError='本机上次下单记录不完整，请先核对进行中和历史订单。清除本机记录不会取消已下的订单。';
            }else storageError='本机订单记录暂时无法读取，请检查存储后重新进入。';
          }
          if(intent){
            v=await load(intent);
            if(!live(this,epoch))return;
          }
        }
      }
      if(intent&&intent===this.pending&&v.receipt){
        settle(this,intent);
        this.setData({notice:'已核对，下单成功 · '+v.receipt,...immediate});
      }
      // A fresh snapshot can reorder the catalog. Keep the customer's choice across hide/show too.
      const productId=this.data.productId??v.products[0]?.id??null;
      const stationId=this.data.stationId??v.stations[0]??null;
      this.setData({
        signed:true,connecting:false,products:v.products.map(meal),productId,stationId,today:localDate(),
        product:v.products.findIndex(p=>p.id===productId),station:stationId===null?-1:v.stations.indexOf(stationId),
        stations:v.stations,orders:v.orders.map(display),page:v.page||1,pages:Math.max(1,Math.ceil((v.total||0)/(v.page_size||10))),
        emptyText:v.orders.length?'':history?'暂无历史订单':'暂无进行中的订单',error:'',uncertain:!!this.pending,
        pendingText:summary(this.pending,v.products),storageError,corrupt:!!this.brokenKey
      });
    }catch(error){
      if(!live(this,epoch))return;
      // Only renew an established session on a read. The new session must load once before it can renew.
      if(this.data.signed&&error instanceof Failure&&error.status===401){
        this.reset();
        return this.enterCustomer();
      }
      if(detailId)this.setData({detail:null,journal:[]});
      failed(this,error);
    }finally{if(live(this,epoch)&&this.key&&this.data.signed)this.timer=setTimeout(()=>void this.refresh(),4000)}
  },
  select(this:Instance,e:{detail?:{value?:string|number};currentTarget:{dataset:{field:string;id?:string}}}){
    if(this.pending||this.data.busy)return;
    const {field,id}=e.currentTarget.dataset,value=e.detail?.value;
    if(field==='product'){
      const product=id===undefined?Number(value):this.data.products.findIndex(p=>p.id===id);
      const choice=this.data.products[product];
      if(choice)this.setData({product,productId:choice.id,notice:'',error:''});
    }else if(field==='station'){
      const station=Number(value),stationId=this.data.stations[station];
      if(stationId)this.setData({station,stationId,notice:'',error:''});
    }else if(field==='schedule'){
      this.setData({scheduleOpen:true,notice:'',today:localDate(),error:''});
    }else if((field==='date'||field==='time')&&typeof value==='string'){
      this.setData({[field]:value,notice:'',error:''});
    }
  },
  clearDate(this:Instance){if(!this.pending&&!this.data.busy)this.setData({...immediate,notice:'',error:''})},
  list(this:Instance,history:boolean,page:number){
    if(this.data.busy)return;
    this.supportIntent=null;
    this.setData({...emptyDetail,history,page,orders:[],emptyText:'',detailId:'',detail:null,journal:[],error:''});
    void this.refresh();
  },
  filter(this:Instance,e:Tap){this.list(e.currentTarget.dataset.tab==='history',1)},
  turn(this:Instance,e:Tap){
    const page=this.data.page+Number(e.currentTarget.dataset.step);
    if(page>=1&&page<=this.data.pages)this.list(this.data.history,page);
  },
  openOrder(this:Instance,e:Tap){
    const id=e.currentTarget.dataset.id;
    if(this.data.busy||!id||!this.data.orders.some(o=>o.id===id))return;
    this.setData({detailId:id,orders:[],error:'',notice:''});
    wx.pageScrollTo?.({scrollTop:0,duration:0});
    void this.refresh();
  },
  back(this:Instance){this.list(this.data.history,this.data.page)},
  askCancel(this:Instance){
    const o=this.data.detail;
    if(o?.canCancel&&!this.data.busy)this.setData({cancelVersion:this.data.cancelVersion?0:o.version});
  },
  chooseSupport(this:Instance,e:Tap){
    if(this.data.busy)return;
    const kind=e.currentTarget.dataset.kind||'';
    if((kind==='refund'&&!this.data.canRefund)||(kind==='complaint'&&!this.data.canComplain))return;
    this.setData({supportKind:kind,supportText:'',detailNotice:'',error:''});
  },
  inputSupport(this:Instance,e:EventValue){if(!this.data.busy)this.setData({supportText:e.detail.value})},
  async submit(this:Instance,e:Tap){
    if(this.data.busy||!this.key||!this.data.signed||!this.visible||!lifecycle.foreground)return;
    const {id,action}=e.currentTarget.dataset;
    // A background POST may have settled after the last receipt check was rendered.
    if(!id&&this.data.uncertain&&!this.pending)return this.refresh();
    if(this.timer!==null)clearTimeout(this.timer);
    const epoch=++this.epoch;
    this.setData({busy:true,error:'',notice:'',detailNotice:''});
    try{
      if(id){
        const order=this.data.detail;
        if(order?.id!==id)throw Error('请先刷新订单状态');
        if(action==='support'){
          const kind=this.data.supportKind,message=this.data.supportText.trim();
          if(!kind||!message)throw Error('请填写具体情况');
          if(this.supportIntent?.kind!==kind||this.supportIntent.message!==message){
            this.supportIntent={kind,message,request_key:requestKey()};
          }
          await request(this.key,'orders/'+id+'/support',this.supportIntent);
          if(!live(this,epoch))return;
          this.supportIntent=null;
          this.setData({supportKind:'',supportText:'',detailNotice:'申请已提交，答复会显示在本单详情中。'});
        }else if(action==='cancel'){
          if(!order.canCancel||this.data.cancelVersion!==order.version)throw Error('订单状态已变化，请重新核对');
          await request(this.key,'orders/'+id+'/actions',{action,version:order.version});
          if(!live(this,epoch))return;
          this.setData({cancelVersion:0,history:true,page:1});
        }else{
          if(order.stage!=='ready')throw Error('请先刷新订单状态');
          const feedback=order.pickup_reported?'undo_collect':'collect';
          await request(this.key,'orders/'+id+'/actions',{action:feedback,version:order.version});
        }
      }else{
        // Retry the original payload, including a reservation whose time has since passed.
        const intent=this.pending??newIntent(this.data);
        if(!this.pending)persist(this.storageKey,intent);
        this.pending=intent;
        const receipt=await request<{id:string}>(this.key,'orders',intent);
        // A hidden page may settle its own intent, never a later login or purchase.
        settle(this,intent);
        if(!live(this,epoch))return;
        this.setData({notice:'下单成功 · '+receipt.id,history:false,page:1,orders:[],emptyText:'',uncertain:false,...immediate});
      }
    }catch(error){
      if(!live(this,epoch))return;
      if(id&&error instanceof Failure&&error.status===409){
        this.setData({busy:false,cancelVersion:0,detailNotice:'订单已更新，请核对最新状态。'});
        await this.refresh();
        return;
      }
      if(!id&&this.pending&&error instanceof Failure&&error.status===422)settle(this,this.pending);
      failed(this,error);
      if(!id&&this.data.uncertain)wx.pageScrollTo?.({scrollTop:0,duration:0});
      if(live(this,epoch))this.timer=setTimeout(()=>void this.refresh(),4000);
      return;
    }finally{if(live(this,epoch))this.setData({busy:false})}
    if(live(this,epoch))await this.refresh();
  },
  demo(){wx.navigateTo({url:'/pages/orders/index'})}
});
