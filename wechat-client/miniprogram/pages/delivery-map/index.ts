import {DeliveryController} from '../../core/controller';
import {displayPosition, MapMarker, Polyline} from '../../core/presentation';
import type {Snapshot} from '../../core/types';
import {fixtureDispatchFor,fixtureStore} from '../../dev/fixtures';
import {fixtureDeliveryRoute,fixtureFlightSeconds} from '../../dev/delivery-route';
import {fixtureJourneyId} from '../../dev/fixture-journey';
import type {FixtureJourneyAction} from '../../dev/fixture-journey';
import {shenzhenClock} from '../../dev/night-flight';
import type {ShenzhenClock} from '../../dev/night-flight';
import {api,canControlFixtureJourney,clock,controllerConfig,isFixture,lifecycle,runFixtureJourney,session,sourceNotice} from '../../services/runtime';
import {DistrictPins,DistrictPlace as Place,DistrictSurface,districtPinHeight,districtPinWidth,drawDistrict} from './district';
import {deliveryTheme} from './time-theme';
const pickupPinId = 1;
const deliveryPinId = 3;
const storePinId = 4;
const districtScales = [.8,1,1.2,1.4,1.6];
const defaultScaleIndex = 1;
interface MapPage {
  data:{historyDetailsOpen:boolean;mapPolylines:Polyline[];journeyAction:FixtureJourneyAction|null};
  setData(data:unknown,callback?:()=>void):void;controller:DeliveryController|null;visible:boolean;unsubscribe:(()=>void)|null;
  manualCamera:boolean;lastStationOnly:boolean;networkListener:((r:{isConnected:boolean})=>void)|null;
  unsubscribeSession:(()=>void)|null;
  place:Place;
  toolsOpen:boolean;
  view3D:boolean;
  showDistrict:boolean;useGeographicMap:boolean;districtSurface:DistrictSurface|null;
  districtPins:DistrictPins|null;
  districtScaleIndex:number;
  focusDistrict:Place|null;districtYaw:number;drag:{x:number;yaw:number}|null;
  render():void;
  paintDistrict():void;
}
function demoStoreFor(controller:DeliveryController) {
  const snapshot=controller.state.snapshot;
  return isFixture && snapshot && [fixtureStore.orderId,fixtureJourneyId].includes(snapshot.order_id)
    && snapshot.tracking_mode!=='STATION_ONLY' ? fixtureStore : null;
}
function createController(page:MapPage,orderId:string):DeliveryController {
  const controller=new DeliveryController(orderId,api,clock,()=>page.render(),controllerConfig);
  page.controller=controller;
  void controller.changeSession(session.identity);
  return controller;
}
function nextJourneyAction(snapshot:Snapshot|null):FixtureJourneyAction|null {
  if(!canControlFixtureJourney()||snapshot?.order_id!==fixtureJourneyId)return null;
  if(snapshot.tracking_mode==='STATION_ONLY')return snapshot.order_status==='READY_FOR_PICKUP'?'reset':null;
  if(snapshot.delivery_task_status==='LOADED')return 'start';
  if(snapshot.delivery_task_status==='ARRIVED')return 'confirm';
  return null;
}
function formatDistance(meters:number):string {
  return meters<1000?`${Math.round(meters)} 米`:`${(meters/1000).toFixed(2)} 公里`;
}
function formatFlightTime(seconds:number):string {
  const rounded=Math.ceil(seconds/5)*5;
  const minutes=Math.floor(rounded/60);
  const remainder=rounded%60;
  return `约 ${minutes?`${minutes} 分`:''}${remainder?`${minutes?' ':''}${remainder} 秒`:''}`;
}
function taskTime(timestamp:number,local:ShenzhenClock|null):string {
  const event=shenzhenClock(timestamp);
  if(!event)return '';
  if(event.date===local?.date)return event.time;
  return `${event.date.slice(5).replace('-', ' 月 ')} 日 ${event.time}`;
}
function deliveryTip(snapshot:Snapshot|null,network:string,hasRoute:boolean,fresh:boolean):string {
  if(!snapshot)return '';
  if(snapshot.tracking_mode==='STATION_ONLY'){
    return snapshot.order_status==='READY_FOR_PICKUP'?'到站后请按现场指引取餐。':'';
  }
  if(snapshot.delivery_task_status==='ARRIVED')return '请等待工作人员确认交接，订单显示可取餐后再前往取餐站。';
  if(snapshot.delivery_task_status==='LOADED')return '餐品已装载，起飞后可在这里关注配送进度。';
  if(snapshot.delivery_task_status!=='IN_TRANSIT')return '';
  if(network==='OFFLINE')return '网络恢复后会重新获取配送进度。';
  if(!hasRoute)return '路线和预计到站时间暂不可用，请关注订单状态。';
  if(!fresh)return '当前位置更新延迟，预计到站时间暂停显示。';
  return '到站后还需确认交接，请等订单显示可取餐。';
}
function placePoint(place:Place,store:ReturnType<typeof demoStoreFor>,markers:MapMarker[]) {
  return place==='store'
    ? displayPosition(store?.coordinate,controllerConfig.allowTestCoordinates)
    : markers.find(point=>point.id===pickupPinId);
}
function focusNativeMap(page:MapPage,{latitude,longitude}:Polyline['points'][number]) {
  // Frame the nearby streets as well as the marker. A single point zooms to building level.
  const extent=.0025;
  wx.createMapContext('delivery-map',page).includePoints({
    points:[
      {latitude:Math.max(-90,latitude-extent),longitude:Math.max(-180,longitude-extent)},
      {latitude:Math.min(90,latitude+extent),longitude:Math.min(180,longitude+extent)},
    ],
    padding:[36,28,36,28],
  });
}
function focusPlace(page:MapPage,place:Place) {
  const controller=page.controller;
  if(!controller)return;
  const view=controller.view();
  const store=demoStoreFor(controller);
  if(place==='store'&&!store)return;
  page.place=place;
  page.focusDistrict=place;
  const marker=placePoint(place,store,view.markers);
  if(!view.mapReady||!marker){page.render();page.paintDistrict();return;}
  page.manualCamera=true;
  controller.setFollow(false);
  const center={latitude:marker.latitude,longitude:marker.longitude};
  page.setData({place,...center});
  if(page.showDistrict)page.paintDistrict();
  else focusNativeMap(page,center);
}
Page({
  data:{fontSize:16,historyDetailsOpen:false,toolsOpen:false,fixture:isFixture,sourceNotice:sourceNotice(),mapReady:false,stage:'正在获取订单阶段',stageHint:'',stationName:'取餐站信息待更新',stationAddress:'',health:'',
    markers:[],polyline:[],mapPolylines:[],routeSummary:null,deliveryTip:'',networkMessage:'',mapFallback:'正在准备地图数据',historyExpanded:false,trackMessage:'',canContinue:false,canRetry:false,historyButton:'展开历史轨迹',
    localTime:'',themeStyle:deliveryTheme(shenzhenClock(clock.now())?.daylight??0),nightDispatch:null,journeyAction:null,
    demoStore:null,place:'pickup',view3D:true,canLocatePickup:false,canLocateDelivery:false,canShowHistory:false,accessDenied:false,showDistrict:false,
    scaleIndex:defaultScaleIndex,maxScaleIndex:districtScales.length-1,scalePercent:100},
  toolsOpen:false,controller:null,visible:false,unsubscribe:null,unsubscribeSession:null,manualCamera:false,lastStationOnly:false,networkListener:null,place:'pickup',view3D:true,
  showDistrict:false,useGeographicMap:true,districtSurface:null,districtPins:null,focusDistrict:null,districtYaw:-.26,drag:null,
  districtScaleIndex:defaultScaleIndex,
  onLoad(this:MapPage,options:{orderId?:string}){
    if(!options.orderId){this.setData({stage:'订单不可访问',accessDenied:true});return;}
    createController(this,options.orderId);
    this.unsubscribeSession=session.subscribe((identity,identityChanged)=>{this.manualCamera=false;this.place='pickup';
      this.toolsOpen=false;this.useGeographicMap=true;this.focusDistrict=null;this.districtYaw=-.26;this.drag=null;this.districtScaleIndex=defaultScaleIndex;
      this.setData({toolsOpen:false,historyDetailsOpen:false,fixture:isFixture,sourceNotice:sourceNotice(),scaleIndex:defaultScaleIndex,scalePercent:100});
      const controller=this.controller;
      const update=identityChanged?controller?.changeSession(identity):controller?.invalidateAuthorization();
      void update?.then(()=>{if(this.controller===controller&&this.visible&&lifecycle.foreground&&session.identity===identity)void controller?.show()})});
    this.unsubscribe=lifecycle.subscribe(active=>{
      if(active&&this.visible){void this.controller?.show();this.render();}
      else this.controller?.hide();
    });
    this.networkListener=r=>{this.controller?.networkChanged(r.isConnected)};
    wx.onNetworkStatusChange(this.networkListener);
  },
  render(this:MapPage){
    if(!this.controller)return;const view=this.controller.view();
    const now=clock.now();
    const local=shenzhenClock(now);
    // An empty/denied map must clear cached camera coordinates as well as overlays.
    if(!view.mapReady)this.manualCamera=false;
    if(view.stationOnly&&!this.lastStationOnly)this.manualCamera=false;
    if(this.data.historyDetailsOpen&&(!this.controller.state.snapshot||(view.stationOnly&&!this.lastStationOnly)))this.setData({historyDetailsOpen:false});
    this.lastStationOnly=view.stationOnly;
    const demoStore=demoStoreFor(this.controller);
    if(!demoStore)this.place='pickup';
    const showDistrict=!!demoStore&&!this.useGeographicMap&&view.mapReady;
    const mountDistrict=showDistrict&&!this.showDistrict;
    this.showDistrict=showDistrict;
    if(!showDistrict){this.districtSurface=null;this.districtPins=null;}
    const storePosition=displayPosition(demoStore?.coordinate,controllerConfig.allowTestCoordinates);
    const storeMarker:MapMarker|null=view.mapReady&&storePosition?{
      id:storePinId,latitude:storePosition.latitude,longitude:storePosition.longitude,iconPath:'/assets/store.png',width:32,height:32,
      callout:{content:'模拟门店点',display:'BYCLICK',color:'#152C43',padding:6,borderRadius:6},
    }:null;
    const {snapshot,network}=this.controller.state;
    const dispatch=isFixture?fixtureDispatchFor(snapshot):null;
    const held=dispatch?.allowed===false;
    const nightDispatch=dispatch?.night?{
      held,
      plannedDeparture:held?taskTime(dispatch.takeoffAtMs,local):'',
      reasons:dispatch.reasons,
    }:null;
    const hasDeliveryMarker=view.markers.some(marker=>marker.id===deliveryPinId);
    const route=isFixture&&this.controller.debug.active&&network==='ONLINE'&&hasDeliveryMarker
      ?fixtureDeliveryRoute(snapshot):null;
    const sampledAt=Date.parse(snapshot?.current_position?.sampled_at??'');
    const arrivalAt=route
      ?snapshot?.order_id===fixtureJourneyId&&dispatch
        ?dispatch.takeoffAtMs+fixtureFlightSeconds*1000
        :sampledAt+route.remainingSeconds*1000
      :NaN;
    const arrivalTime=view.positionFresh&&arrivalAt>now?taskTime(arrivalAt,local):'';
    const routeSummary=route?{
      recordedPercent:Math.round(100*(1-route.remainingMeters/route.totalMeters)),
      totalDistance:formatDistance(route.totalMeters),
      remainingDistance:formatDistance(route.remainingMeters),
      remainingLabel:arrivalTime?'剩余航程':'最后记录点至站',
      arrivalTime,
      arrivalEstimate:arrivalTime?formatFlightTime((arrivalAt-now)/1000):'',
      referenceDuration:arrivalTime?'':formatFlightTime(route.remainingSeconds),
      positionTime:arrivalTime?'':taskTime(sampledAt,local),
    }:null;
    const polyline=view.polyline.map(line=>({...line,color:'#12856D',borderColor:'#DAFFE8',borderWidth:1}));
    const mapPolylines=route?[...polyline,{points:route.remainingPoints,color:'#087F9D',width:4,borderColor:'#EAFBFF',borderWidth:1,dottedLine:true}]:polyline;
    const readyForPickup=view.stationOnly && (this.controller.state.order?.order_status ?? snapshot?.order_status)==='READY_FOR_PICKUP';
    const data={...view,readyForPickup,polyline,mapPolylines,routeSummary,nightDispatch,
      journeyAction:network==='ONLINE'&&this.controller.debug.active?nextJourneyAction(snapshot):null,
      localTime:local?.time??'',themeStyle:deliveryTheme(local?.daylight??0),
      stage:held?'夜间配送暂缓':view.stage,
      deliveryTip:held?'满足夜间起飞条件后才会执行配送，请留意订单状态。':deliveryTip(snapshot,network,!!route,!!arrivalTime),
      place:this.place,accessDenied:this.controller.debug.denied,showDistrict,
      demoStore:demoStore?{name:demoStore.name,level:demoStore.level,address:demoStore.address}:null,
      canLocatePickup:view.mapReady&&view.markers.some(marker=>marker.id===pickupPinId),
      canLocateDelivery:view.mapReady&&!showDistrict&&hasDeliveryMarker,
      canShowHistory:!held&&snapshot?.track_availability==='AVAILABLE',
      markers:storeMarker?[...view.markers,storeMarker]:view.markers};
    const afterRender=mountDistrict?()=>this.paintDistrict():undefined;
    // The first usable view places the camera once. Polling may update markers, never the viewport.
    if(this.manualCamera){const {latitude,longitude,...rest}=data;this.setData(rest,afterRender);}
    else {
      if(view.mapReady&&!showDistrict)this.manualCamera=true;
      this.setData(data,afterRender);
    }
  },
  paintDistrict(this:MapPage){
    if(!this.showDistrict)return;
    const draw=(surface:DistrictSurface)=>{
      this.districtPins=drawDistrict(surface,{perspective:this.view3D,yaw:this.districtYaw,zoom:districtScales[this.districtScaleIndex],
        focus:this.focusDistrict,selected:this.place});
    };
    if(this.districtSurface){draw(this.districtSurface);return;}
    wx.createSelectorQuery().in(this).select('#district-canvas').fields({node:true,size:true},surface=>{
      if(!this.showDistrict||!surface?.node||!surface.width||!surface.height)return;
      this.districtSurface=surface;
      draw(surface);
    }).exec();
  },
  onShow(this:MapPage){
    this.visible=true;
    const fontSize=wx.getAppBaseInfo?.().fontSizeSetting||16;
    this.setData({fontSize,fixture:isFixture,sourceNotice:sourceNotice()});
    if(lifecycle.foreground){void this.controller?.show();this.render();}
  },
  onHide(this:MapPage){this.visible=false;this.controller?.hide()},
  onUnload(this:MapPage){this.visible=false;this.showDistrict=false;this.districtSurface=null;this.controller?.destroy();this.unsubscribe?.();this.unsubscribeSession?.();if(this.networkListener)wx.offNetworkStatusChange(this.networkListener);this.controller=null},
  refresh(this:MapPage){
    this.controller?.setMapUnavailable(false);
    void this.controller?.refresh();
  },
  journeyCommand(this:MapPage,event:{currentTarget:{dataset:{action:FixtureJourneyAction}}}){
    const controller=this.controller;
    const action=event.currentTarget.dataset.action;
    if(!controller?.debug.active||controller.debug.denied||controller.state.network!=='ONLINE'
      ||!action||action!==this.data.journeyAction||action!==nextJourneyAction(controller.state.snapshot))return;
    const accepted=runFixtureJourney(action);
    if(action==='start'){void controller.refresh();return;}
    if(!accepted)return;
    if(action==='confirm'){void controller.invalidateAuthorization();return;}
    controller.destroy();
    this.place='pickup';this.manualCamera=false;this.focusDistrict=null;this.useGeographicMap=true;this.toolsOpen=false;
    this.setData({toolsOpen:false,historyDetailsOpen:false});
    const next=createController(this,fixtureJourneyId);
    if(this.visible&&lifecycle.foreground)void next.show();
  },
  retry(this:MapPage){void this.controller?.retryTrack()},
  more(this:MapPage){void this.controller?.continueTrack()},
  toggleTools(this:MapPage){this.toolsOpen=!this.toolsOpen;this.setData({toolsOpen:this.toolsOpen})},
  history(this:MapPage){
    if(this.controller?.state.snapshot?.track_availability!=='AVAILABLE')return;
    const open=!this.data.historyDetailsOpen;
    if(open&&this.showDistrict){this.useGeographicMap=true;this.manualCamera=false;this.render()}
    this.setData({historyDetailsOpen:open});
    if(open!==this.controller.state.historyExpanded)void this.controller.toggleHistory();
  },
  region(this:MapPage,event:{type:string;causedBy?:string;detail?:{causedBy?:string}}){
    const cause=event.causedBy??event.detail?.causedBy;
    if(event.type==='begin' ? cause==='gesture' : event.type==='end'&&(cause==='drag'||cause==='scale'||cause==='gesture')){
      this.manualCamera=true;
      this.controller?.setFollow(false);
    }
  },
  locate(this:MapPage){
    const view=this.controller?.view();
    const marker=view?.markers.find(point=>point.id===deliveryPinId);
    if(!view?.mapReady||!marker||this.showDistrict)return;
    this.manualCamera=true;
    this.controller?.setFollow(false);
    focusNativeMap(this,marker);
  },
  locateStore(this:MapPage){focusPlace(this,'store')},
  locatePickup(this:MapPage){focusPlace(this,'pickup')},
  toggleView(this:MapPage){this.view3D=!this.view3D;this.setData({view3D:this.view3D});this.paintDistrict()},
  zoomDistrict(this:MapPage,event:{currentTarget:{dataset:{step:number}}}){
    if(!this.showDistrict)return;
    const step=event.currentTarget.dataset.step;
    if(step!==1&&step!==-1)return;
    const index=Math.max(0,Math.min(this.districtScaleIndex+step,districtScales.length-1));
    if(index===this.districtScaleIndex)return;
    this.districtScaleIndex=index;
    this.setData({scaleIndex:index,scalePercent:Math.round(districtScales[index]*100)});
    this.paintDistrict();
  },
  toggleMap(this:MapPage){
    if(!this.controller)return;
    const store=demoStoreFor(this.controller);
    if(!store)return;
    this.manualCamera=false;
    this.useGeographicMap=!this.useGeographicMap;
    const view=this.controller.view();
    const marker=this.useGeographicMap&&view.mapReady?placePoint(this.place,store,view.markers):null;
    if(marker){
      this.manualCamera=true;
      this.setData({latitude:marker.latitude,longitude:marker.longitude});
    }
    this.render();
  },
  startDistrictDrag(this:MapPage,event:{touches:{clientX:number}[]}){
    if(this.view3D&&event.touches.length===1)this.drag={x:event.touches[0].clientX,yaw:this.districtYaw};
  },
  moveDistrictDrag(this:MapPage,event:{touches:{clientX:number}[]}){
    if(!this.drag||event.touches.length!==1)return;
    this.districtYaw=Math.min(.9,Math.max(-.9,this.drag.yaw+(event.touches[0].clientX-this.drag.x)*.008));
    this.paintDistrict();
  },
  endDistrictDrag(this:MapPage){this.drag=null},
  tapDistrict(this:MapPage,event:{detail:{x:number;y:number}}){
    const pins=this.districtPins;
    if(!this.showDistrict||!pins)return;
    wx.createSelectorQuery().in(this).select('#district-canvas').boundingClientRect(rect=>{
      if(!rect||!this.showDistrict||this.districtPins!==pins)return;
      const {x,y}=event.detail;
      for(const place of ['store','pickup'] as const){
        const pin=pins[place];
        const left=x-rect.left,top=y-rect.top;
        if(Math.abs(left-pin.left)<=districtPinWidth/2&&top>=pin.top-districtPinHeight&&top<=pin.top){
          focusPlace(this,place);
          break;
        }
      }
    }).exec();
  },
  back(){wx.navigateBack({fail:()=>wx.reLaunch({url:'/pages/orders/index'})})},
  markerTap(this:MapPage,event:{detail:{markerId:number}}){
    if(event.detail.markerId===storePinId)focusPlace(this,'store');
    if(event.detail.markerId===pickupPinId)focusPlace(this,'pickup');
  },
  overview(this:MapPage){
    if(this.showDistrict){
      this.focusDistrict=null;this.districtYaw=-.26;this.districtScaleIndex=defaultScaleIndex;
      this.setData({scaleIndex:defaultScaleIndex,scalePercent:100});this.paintDistrict();return;
    }
    const view=this.controller?.view();if(!view?.mapReady)return;this.manualCamera=true;this.controller?.setFollow(false);
    const points=[...view.markers.map(m=>({latitude:m.latitude,longitude:m.longitude})),...this.data.mapPolylines.flatMap(line=>line.points)];
    const store=displayPosition(this.controller&&demoStoreFor(this.controller)?.coordinate,controllerConfig.allowTestCoordinates);
    if(store)points.push({latitude:store.latitude,longitude:store.longitude});
    const [first,...rest]=points;
    if(!first)return;
    if(rest.every(point=>point.latitude===first.latitude&&point.longitude===first.longitude)){
      focusNativeMap(this,first);
      return;
    }
    wx.createMapContext('delivery-map',this).includePoints({points,padding:[40,30,60,30]});
  },
  mapError(this:MapPage){this.controller?.setMapUnavailable()},
});
