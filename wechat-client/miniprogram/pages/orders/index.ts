import {api,isFixture,lifecycle,session,sourceNotice} from '../../services/runtime';
import {ApiError,Order,RequestHandle,OrderList} from '../../core/types';
import {stageText} from '../../core/presentation';
import {fixtureNightDispatchId,fixtureStore} from '../../dev/fixtures';
import {fixtureJourneyId} from '../../dev/fixture-journey';
function cancelQuietly(handle:RequestHandle<OrderList>|null){try{handle?.cancel()}catch{/* Request epochs provide the actual fence. */}}
interface OrdersPage {
  setData(data:unknown):void;visible:boolean;epoch:number;handle:RequestHandle<OrderList>|null;
  cursor:string|null;items:Order[];unsubscribe:(()=>void)|null;
  denied:boolean;destroyed:boolean;
  unsubscribeSession:(()=>void)|null;
  reload():Promise<void>;load(more?:boolean):Promise<void>;
}
Page({
  data:{pickupOnly:false,fontSize:16,fixture:isFixture,sourceNotice:sourceNotice(),items:[],pickupCount:0,loading:false,error:'',hasMore:false},
  visible:false,epoch:0,handle:null,cursor:null,items:[],unsubscribe:null,unsubscribeSession:null,denied:false,destroyed:false,
  onLoad(this:OrdersPage){this.unsubscribe=lifecycle.subscribe(active=>{
    if(!active){this.epoch++;const handle=this.handle;this.handle=null;cancelQuietly(handle);}else if(this.visible)void this.reload();
  });this.unsubscribeSession=session.subscribe((identity,identityChanged)=>{
    this.epoch++;const handle=this.handle;this.handle=null;cancelQuietly(handle);this.items=[];this.cursor=null;
    this.denied=identityChanged?identity===null:this.denied||identity===null;
    this.setData({fixture:isFixture,sourceNotice:sourceNotice(),items:[],pickupCount:0,hasMore:false,loading:false,error:this.denied?'会话不可用，请返回后重试':''});
    if(!this.denied&&this.visible&&lifecycle.foreground)void this.reload();
  })},
  onShow(this:OrdersPage){
    this.visible=true;
    const fontSize=wx.getAppBaseInfo?.().fontSizeSetting||16;
    this.setData({fontSize,fixture:isFixture,sourceNotice:sourceNotice()});
    if(lifecycle.foreground)void this.reload();
  },
  onHide(this:OrdersPage){this.visible=false;this.epoch++;const handle=this.handle;this.handle=null;cancelQuietly(handle)},
  onUnload(this:OrdersPage){this.destroyed=true;this.visible=false;this.epoch++;const handle=this.handle;this.handle=null;cancelQuietly(handle);this.unsubscribe?.();this.unsubscribeSession?.()},
  async reload(this:OrdersPage){if(this.denied||this.destroyed)return;this.epoch++;const handle=this.handle;this.handle=null;cancelQuietly(handle);await this.load()},
  async load(this:OrdersPage,more=false){
    if(!this.visible||!lifecycle.foreground||this.denied||this.destroyed||this.handle)return;
    if(more&&!this.cursor)return;
    const epoch=this.epoch,handle=api.orders(more?this.cursor??undefined:undefined);this.handle=handle;
    this.setData({loading:true,error:''});
    try{
      const result=await handle.promise;if(epoch!==this.epoch||!this.visible||!lifecycle.foreground||this.denied||this.destroyed||this.handle!==handle)return;
      this.items=more?[...this.items,...result.items]:result.items;this.cursor=result.next_cursor;
      const rows=this.items.map(o=>{
        const nightDemo=isFixture&&o.order_id===fixtureNightDispatchId;
        const held=nightDemo&&o.order_status==='DELIVERING'&&o.current_task?.status==='LOADED';
        return {id:o.order_id,stage:held?'夜间配送暂缓':stageText(o,null),station:o.locations.pickup_station.name,
          amount:(o.total_amount_fen/100).toFixed(2),ready:o.order_status==='READY_FOR_PICKUP',
          demoTitle:nightDemo?'夜间配送演示':
            isFixture&&o.order_id===fixtureJourneyId?'完整配送演示':
            isFixture&&o.order_id===fixtureStore.orderId?fixtureStore.name:''};
      });
      const pickupCount=rows.filter(row=>row.ready).length;
      rows.sort((a,b)=>Number(b.ready)-Number(a.ready));
      this.setData({items:rows,pickupCount,hasMore:!!this.cursor});
    }catch(error){if(epoch===this.epoch&&this.visible&&lifecycle.foreground&&!this.denied&&!this.destroyed&&this.handle===handle){
      if(error instanceof ApiError&&[401,403,404].includes(error.status)){
        this.denied=true;this.epoch++;this.items=[];this.cursor=null;this.handle=null;
        try{handle.cancel()}catch{}this.setData({items:[],pickupCount:0,hasMore:false,loading:false});
      }
      this.setData({error:'订单暂不可用，请稍后重试'});
    }}
    finally{if(epoch===this.epoch&&this.visible&&lifecycle.foreground&&!this.denied&&!this.destroyed&&this.handle===handle){this.handle=null;this.setData({loading:false})}}
  },
  selectFilter(this:OrdersPage,event:{currentTarget:{dataset:{filter:string}}}){
    this.setData({pickupOnly:event.currentTarget.dataset.filter==='pickup'});
  },
  more(this:OrdersPage){void this.load(true)},
  open(this:OrdersPage,event:{currentTarget:{dataset:{id:string}}}){if(this.denied||this.destroyed)return;const id=event.currentTarget.dataset.id;if(id)wx.navigateTo({url:'/pages/delivery-map/index?orderId='+encodeURIComponent(id)})},
});
