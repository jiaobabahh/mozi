import {lifecycle} from '../../services/runtime';
import {BrokenIntent,clearBroken,forgetIntent,Intent,persist,readIntent} from '../../services/pending-order';
import {customer,FulfillmentError,revoke} from '../../services/fulfillment';
import {localDate,menuView,pendingSummary,progressView} from '../../core/fulfillment';
import type {Meal,SupportEntry,SupportKind,SupportRequest,Ticket} from '../../core/fulfillment';

type Tap={currentTarget:{dataset:{tab?:string;step?:number;id?:string;action?:string;kind?:SupportKind}}};
type EventValue={detail:{value:string}};
const emptyDetail={
  cancelVersion:0,supportKind:'' as SupportKind|'',supportText:'',support:[] as SupportEntry[],
  canRefund:false,canComplain:false,detailNotice:''
};
const immediate={scheduleOpen:false,date:'',time:''};
const initial={
  ...emptyDetail,...immediate,connecting:true,
  signed:false,products:[] as Meal[],stations:[] as string[],orders:[] as Ticket[],
  productId:null as string|null,stationId:null as string|null,
  product:0,station:0,today:'',history:false,busy:false,error:'',notice:'',
  uncertain:false,pendingText:'',storageError:'',corrupt:false,page:1,pages:1,emptyText:'',detailId:'',detail:null as Ticket|null,
  journal:[] as {label:string;time:string}[]
};
interface Instance {
  data:typeof initial;setData(value:Record<string,unknown>):void;key:string;epoch:number;
  timer:number|null;visible:boolean;unsubscribe:(()=>void)|null;pending:Intent|null;storageKey:string;brokenKey:string;
  enterCustomer():Promise<void>;
  supportIntent:SupportRequest|null;
  reset():void;pause():void;refresh():Promise<void>;resume():void;list(history:boolean,page:number):void;
}
function errorText(error:unknown){return error instanceof Error?error.message:'请求失败，请重试'}
function live(p:Instance,epoch:number){return p.visible&&lifecycle.foreground&&p.epoch===epoch}
function settle(p:Instance,intent:Intent){
  if(p.pending!==intent)return;
  forgetIntent(p.storageKey,intent);
  p.pending=null;
}
function failed(p:Instance,error:unknown){
  const expired=error instanceof FulfillmentError&&error.status===401;
  if(error instanceof FulfillmentError&&[401,403].includes(error.status))p.reset();
  p.setData({connecting:false,error:expired?'连接已过期，请重新加载菜单。':errorText(error),
    uncertain:!!p.pending,pendingText:pendingSummary(p.pending,p.data.products)});
}
function requestKey(){return Date.now().toString(36)+'-'+Math.random().toString(36).slice(2)}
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
      const session=await customer.openSession(()=>live(this,epoch));
      if(!session)return;
      if(!live(this,epoch)){revoke(session);return}
      this.key=session;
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
        const v=await customer.progress(this.key,detailId);
        if(!live(this,epoch))return;
        const closeForm=this.data.supportKind&&!(v.support_kinds??[]).includes(this.data.supportKind);
        if(closeForm)this.supportIntent=null;
        this.setData({...progressView(v,this.data.cancelVersion),error:'',
          ...(closeForm?{supportKind:'',supportText:''}:{})});
        return;
      }
      let intent=this.pending,storageError='';
      const load=(order:Intent|null)=>customer.workspace(this.key,history,page,order);
      let v=await load(intent);
      if(!live(this,epoch))return;
      if(!this.storageKey){
        this.brokenKey='';
        const key=customer.receiptKey(v.receipt_scope);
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
      this.setData({
        ...menuView(v,this.data),signed:true,connecting:false,today:localDate(),error:'',uncertain:!!this.pending,
        pendingText:pendingSummary(this.pending,v.products),storageError,corrupt:!!this.brokenKey
      });
    }catch(error){
      if(!live(this,epoch))return;
      // Only renew an established session on a read. The new session must load once before it can renew.
      if(this.data.signed&&error instanceof FulfillmentError&&error.status===401){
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
          await customer.support(this.key,id,this.supportIntent);
          if(!live(this,epoch))return;
          this.supportIntent=null;
          this.setData({supportKind:'',supportText:'',detailNotice:'申请已提交，答复会显示在本单详情中。'});
        }else if(action==='cancel'){
          if(!order.canCancel||this.data.cancelVersion!==order.version)throw Error('订单状态已变化，请重新核对');
          await customer.change(this.key,id,action,order.version);
          if(!live(this,epoch))return;
          this.setData({cancelVersion:0,history:true,page:1});
        }else{
          if(order.stage!=='ready')throw Error('请先刷新订单状态');
          const feedback=order.pickup_reported?'undo_collect':'collect';
          await customer.change(this.key,id,feedback,order.version);
        }
      }else{
        // Retry the original payload, including a reservation whose time has since passed.
        const intent=this.pending??newIntent(this.data);
        if(!this.pending)persist(this.storageKey,intent);
        this.pending=intent;
        const receipt=await customer.purchase(this.key,intent);
        // A hidden page may settle its own intent, never a later login or purchase.
        settle(this,intent);
        if(!live(this,epoch))return;
        this.setData({notice:'下单成功 · '+receipt.id,history:false,page:1,orders:[],emptyText:'',uncertain:false,...immediate});
      }
    }catch(error){
      if(!live(this,epoch))return;
      if(id&&error instanceof FulfillmentError&&error.status===409){
        this.setData({busy:false,cancelVersion:0,detailNotice:'订单已更新，请核对最新状态。'});
        await this.refresh();
        return;
      }
      if(!id&&this.pending&&error instanceof FulfillmentError&&error.status===422)settle(this,this.pending);
      failed(this,error);
      if(!id&&this.data.uncertain)wx.pageScrollTo?.({scrollTop:0,duration:0});
      if(live(this,epoch))this.timer=setTimeout(()=>void this.refresh(),4000);
      return;
    }finally{if(live(this,epoch))this.setData({busy:false})}
    if(live(this,epoch))await this.refresh();
  },
  demo(){wx.navigateTo({url:'/pages/orders/index'})}
});
