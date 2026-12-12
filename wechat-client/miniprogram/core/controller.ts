import {ApiError, authorityIdentity, Clock, compareDecimal, executionIdentity, MapApi, Order, RequestHandle, sharedIdentity, Snapshot} from './types';
import {TrackWindow} from './track-window';
import {mapMarkers, pickupMarker, segmentLines, stageHint, stageText} from './presentation';

export interface ControllerConfig {pollFallbackMs:number;trackRefreshMs:number;allowTestCoordinates:boolean}
export class DeliveryController {
  readonly state = {
    order:null as Order|null,snapshot:null as Snapshot|null,window:null as TrackWindow|null,
    historyExpanded:true,autoDisabled:false,disabledReason:'',batchUsed:0,
    network:'IDLE',trackMessage:'',mapUnavailable:false,follow:true,
  };
  private active=false;private dead=false;private life=0;private windowEpoch=0;private id:string;
  private authorizationEpoch=0;private denied=false;
  private sessionIdentity:string|null=null;private connected=true;
  private snapshotAt=0;private failures=0;private invalidCursorUsed=false;private rebuilds=0;
  private needBaseline=false;private needWindow=true;private rememberedExecution:string|null=null;
  private pollTimer:number|null=null;private ageTimer:number|null=null;private trackTimer:number|null=null;
  private trackDueAt:number|null=null;
  private completedWindowAt:number|null=null;
  private stationPrivacy=false;
  private snapshotHandle:RequestHandle<Snapshot>|null=null;private orderHandle:RequestHandle<Order>|null=null;
  private trackHandle:RequestHandle<unknown>|null=null;
  private snapshotJob:Promise<boolean>|null=null;private cycleJob:Promise<void>|null=null;private trackJob:Promise<void>|null=null;
  constructor(id:string,private api:MapApi,private clock:Clock,private changed:()=>void=()=>{},
    private config:ControllerConfig={pollFallbackMs:2000,trackRefreshMs:10000,allowTestCoordinates:false}){this.id=id;}
  get debug(){return {active:this.active,denied:this.denied,authorizationEpoch:this.authorizationEpoch,
    invalidCursorUsed:this.invalidCursorUsed,rebuilds:this.rebuilds,windowEpoch:this.windowEpoch}}
  private belongs(life:number,authorization:number,id:string):boolean {
    return this.active&&!this.dead&&!this.denied&&this.connected&&life===this.life&&authorization===this.authorizationEpoch&&id===this.id;
  }
  private cancel(handle:RequestHandle<unknown>|null){try{handle?.cancel()}catch{/* Cancellation is only best effort. */}}
  private retireRequests(){
    const handles=[this.snapshotHandle,this.orderHandle,this.trackHandle];
    // Detach first: even a synchronous/ineffective cancellation cannot regain ownership.
    this.snapshotHandle=null;this.orderHandle=null;this.trackHandle=null;
    this.snapshotJob=null;this.cycleJob=null;this.trackJob=null;
    handles.forEach(handle=>this.cancel(handle));
  }
  private emit(){if(!this.dead)this.changed()}
  private timerClear(which:'pollTimer'|'ageTimer'|'trackTimer'){
    const timer=this[which];if(timer!==null)this.clock.clearTimeout(timer);this[which]=null;
    if(which==='trackTimer')this.trackDueAt=null;
  }
  private dropWindow(abort=true){
    this.windowEpoch++;this.state.window=null;this.needWindow=true;
    if(abort){const handle=this.trackHandle;this.trackHandle=null;this.cancel(handle);}
  }
  private resetRecovery(){this.invalidCursorUsed=false;this.rebuilds=0;this.state.autoDisabled=false;this.state.disabledReason='';this.state.batchUsed=0;}
  private pause(reason:string){this.state.autoDisabled=true;this.state.disabledReason=reason;this.state.trackMessage='轨迹暂不可用，请手动重试';this.dropWindow();this.timerClear('trackTimer');}
  async show():Promise<void>{
    if(this.dead||this.active||this.denied)return;this.active=true;this.life++;this.needBaseline=true;
    this.tickAge();await this.refresh();
  }
  hide():void{
    this.active=false;this.life++;this.windowEpoch++;
    this.timerClear('pollTimer');this.timerClear('ageTimer');this.timerClear('trackTimer');
    this.retireRequests();
  }
  destroy():void{this.hide();this.dead=true;this.state.order=null;this.state.snapshot=null;this.state.window=null;}
  async select(id:string):Promise<void>{
    if(id===this.id){if(!this.denied&&this.active)await this.refresh();return;}
    const active=this.active;this.hide();this.authorizationEpoch++;this.denied=false;this.id=id;this.resetRecovery();this.dropWindow();
    this.state.order=null;this.state.snapshot=null;this.state.network='IDLE';this.state.historyExpanded=true;
    this.state.mapUnavailable=false;
    this.rememberedExecution=null;this.completedWindowAt=null;this.state.follow=true;
    this.stationPrivacy=false;
    if(active)await this.show();else this.emit();
  }
  /** Called only for an explicit logical identity change, never a natural token refresh. */
  async changeSession(identity:string|null):Promise<void>{
    if(this.dead||identity===this.sessionIdentity)return;
    const active=this.active;this.hide();this.sessionIdentity=identity;this.authorizationEpoch++;
    this.denied=identity===null;this.resetRecovery();this.dropWindow(false);
    this.state.order=null;this.state.snapshot=null;this.state.window=null;this.state.trackMessage='';
    this.state.mapUnavailable=false;
    this.state.network=this.denied?'DENIED':this.connected?'IDLE':'OFFLINE';this.state.follow=true;
    this.state.historyExpanded=true;this.completedWindowAt=null;this.rememberedExecution=null;this.stationPrivacy=false;
    this.emit();if(active&&!this.denied)await this.show();
  }
  /** Credential/policy rotation fences old work without resetting identity-scoped locks. */
  async invalidateAuthorization():Promise<void>{
    if(this.dead)return;
    const active=this.active;this.hide();this.authorizationEpoch++;this.dropWindow(false);
    this.state.order=null;this.state.snapshot=null;this.completedWindowAt=null;
    // Credential refresh is not an identity change: denial/recovery locks and budget survive.
    this.state.network=this.denied?'DENIED':this.connected?'IDLE':'OFFLINE';
    this.emit();if(active&&!this.denied)await this.show();
  }
  /** Actual connectivity events retire transport ownership; UNKNOWN observation health does not. */
  networkChanged(connected:boolean):void{
    if(this.dead||connected===this.connected)return;this.connected=connected;
    if(this.denied)return;
    if(!connected){
      this.life++;this.needBaseline=true;this.state.network='OFFLINE';
      this.timerClear('pollTimer');this.timerClear('trackTimer');this.retireRequests();
      if(this.active)this.emit();
    }else if(this.active){this.needBaseline=true;void this.refresh();}
  }
  private tickAge(){this.timerClear('ageTimer');if(!this.active||this.denied)return;
    this.ageTimer=this.clock.setTimeout(()=>{this.emit();this.tickAge()},1000);}
  private schedulePoll(){
    this.timerClear('pollTimer');if(!this.active||this.denied||!this.connected)return;
    const suggested=this.state.snapshot?.recommended_poll_interval_ms;
    const normal=typeof suggested==='number'&&Number.isFinite(suggested)&&suggested>0?suggested:this.config.pollFallbackMs;
    const delay=this.failures?Math.min(30000,normal*2**Math.min(this.failures,4))*(1+((this.clock.now()%997)/997)*0.15):normal;
    this.pollTimer=this.clock.setTimeout(()=>{void this.refresh()},delay);
  }
  private scheduleTrackRefresh(){
    if(!this.active||this.denied||!this.connected||!this.state.historyExpanded||this.state.autoDisabled||this.completedWindowAt===null){this.timerClear('trackTimer');return;}
    const due=this.completedWindowAt+this.config.trackRefreshMs;
    if(this.trackTimer!==null&&this.trackDueAt===due)return;
    this.timerClear('trackTimer');this.trackDueAt=due;
    const remaining=Math.max(0,due-this.clock.now());
    this.trackTimer=this.clock.setTimeout(()=>{
      this.trackTimer=null;this.trackDueAt=null;
      if(!this.active||this.denied||!this.connected||!this.state.historyExpanded||this.state.autoDisabled||this.completedWindowAt===null)return;
      // Only this independent completed-window timer (or an explicit user action)
      // starts a new batch. Ordinary polling/recovery never grants a fresh budget.
      this.completedWindowAt=null;this.state.batchUsed=0;this.dropWindow();this.needBaseline=true;
      void this.refresh();
    },remaining);
  }
  private handleReadError(error:unknown){
    const e=error instanceof ApiError?error:new ApiError(0,'NETWORK_UNAVAILABLE');
    if([401,403,404].includes(e.status)){
      this.denied=true;this.authorizationEpoch++;
      this.state.network='DENIED';this.state.snapshot=null;this.state.order=null;
      this.state.follow=false;this.state.historyExpanded=false;this.state.trackMessage='';
      this.dropWindow(false);this.completedWindowAt=null;this.needWindow=false;this.needBaseline=true;
      this.timerClear('trackTimer');this.timerClear('pollTimer');this.timerClear('ageTimer');
      this.retireRequests();this.emit();
    }else{
      this.failures++;
      if(e.status===409||e.status===410){this.state.network='RECONCILING';this.state.snapshot=null;this.dropWindow();this.needBaseline=true;}
      else this.state.network=e.status>=400?'UNAVAILABLE':'OFFLINE';
    }
  }
  /** All snapshots, including recovery snapshots, pass this single-flight gate. */
  private pullSnapshot():Promise<boolean>{
    if(!this.active||this.dead||this.denied||!this.connected)return Promise.resolve(false);
    if(this.snapshotJob)return this.snapshotJob;
    const life=this.life,authorization=this.authorizationEpoch,id=this.id;
    const handle=this.api.snapshot(id);this.snapshotHandle=handle;
    const job=(async()=>{
      try{
        const s=await handle.promise;
        if(!this.belongs(life,authorization,id)||this.snapshotHandle!==handle)return false;
        if(s.order_id!==this.id||s.view!=='USER')throw new ApiError(0,'INVALID_RESPONSE');
        this.acceptSnapshot(s);this.failures=0;this.state.network='ONLINE';this.needBaseline=false;return true;
      }catch(error){if(this.belongs(life,authorization,id)&&this.snapshotHandle===handle)this.handleReadError(error);return false;}
      finally{if(this.belongs(life,authorization,id)&&this.snapshotHandle===handle){this.snapshotHandle=null;this.snapshotJob=null;this.emit();}}
    })();
    this.snapshotJob=job;return job;
  }
  private acceptSnapshot(s:Snapshot){
    const old=this.state.snapshot;const incomingExecution=executionIdentity(s);
    const realChange=!!old&&(sharedIdentity(old)!==sharedIdentity(s)
      ||(incomingExecution!==null&&this.rememberedExecution!==null&&incomingExecution!==this.rememberedExecution));
    const authorityChanged=!!old&&authorityIdentity(old)!==authorityIdentity(s);
    const boundaryChanged=!!old&&old.coordinate_publication_boundary!==s.coordinate_publication_boundary;
    if(realChange){this.resetRecovery();this.completedWindowAt=null;this.state.order=null;this.stationPrivacy=false;}
    if(this.stationPrivacy&&s.tracking_mode!=='STATION_ONLY')throw new ApiError(409,'STALE_VISIBILITY_RESPONSE');
    if(old&&!realChange&&(compareDecimal(s.order_version,old.order_version)<0
      ||compareDecimal(s.business_event_seq,old.business_event_seq)<0))throw new ApiError(409,'STALE_SNAPSHOT');
    if(s.tracking_mode==='STATION_ONLY')this.stationPrivacy=true;
    if(authorityChanged){this.dropWindow();this.completedWindowAt=null;this.timerClear('trackTimer');}
    else if(boundaryChanged){
      // Coalesce changes into the latest snapshot. Do not overlap an in-flight
      // track request or grant a budget; its response is fenced by windowEpoch.
      this.dropWindow(false);
    }
    if(incomingExecution)this.rememberedExecution=incomingExecution;
    if(s.tracking_mode==='STATION_ONLY'&&old?.tracking_mode!=='STATION_ONLY'){
      this.state.historyExpanded=false;this.state.follow=false;this.timerClear('trackTimer');
    }
    this.state.snapshot=s;this.snapshotAt=this.clock.now();
    if(s.sync_state==='RECONCILING'||s.track_availability!=='AVAILABLE'){
      this.dropWindow();this.needWindow=false;this.state.trackMessage='暂时没有可用的配送轨迹';
    }
    // track_context is deliberately excluded from every invalidation key.
  }
  private async pullOrder(){
    if(!this.active||this.orderHandle||this.denied||!this.connected)return;
    const life=this.life,authorization=this.authorizationEpoch,id=this.id;
    const handle=this.api.order(id);this.orderHandle=handle;
    try{
      const o=await handle.promise;if(!this.belongs(life,authorization,id)||this.orderHandle!==handle)return;
      if(o.order_id!==this.id)throw new ApiError(0,'INVALID_RESPONSE');
      const old=this.state.order;
      if(old&&old.database_id!==o.database_id){
        this.resetRecovery();this.dropWindow();this.state.snapshot=null;this.needBaseline=true;
        this.rememberedExecution=null;this.stationPrivacy=false;this.completedWindowAt=null;this.timerClear('trackTimer');
      }
      if(!old||old.database_id!==o.database_id||old.stream_generation!==o.stream_generation
        ||compareDecimal(o.order_version,old.order_version)>=0)this.state.order=o;
      const s=this.state.snapshot;
      if(s&&(o.stream_id!==s.stream_id||o.stream_generation!==s.stream_generation||o.binding_generation!==s.binding_generation
        ||(o.current_task?.delivery_task_id??null)!==s.delivery_task_id)){
        this.state.snapshot=null;this.dropWindow();this.needBaseline=true;
      }
      if(['READY_FOR_PICKUP','COMPLETED'].includes(o.order_status)&&s&&s.tracking_mode!=='STATION_ONLY'){
        this.state.snapshot=null;this.dropWindow();this.needBaseline=true;
      }
    }catch(error){if(this.belongs(life,authorization,id)&&this.orderHandle===handle)this.handleReadError(error)}
    finally{if(this.belongs(life,authorization,id)&&this.orderHandle===handle){this.orderHandle=null;this.emit();}}
  }
  refresh():Promise<void>{
    if(!this.active||this.dead||this.denied||!this.connected)return Promise.resolve();
    if(this.cycleJob)return this.cycleJob;
    const life=this.life,authorization=this.authorizationEpoch,id=this.id;
    const job=(async()=>{
      const ok=await this.pullSnapshot();if(ok&&this.belongs(life,authorization,id))await this.pullOrder();
      if(this.belongs(life,authorization,id)){this.schedulePoll();this.scheduleTrackRefresh();void this.loadTracks();}
    })();
    this.cycleJob=job;
    void job.finally(()=>{if(this.belongs(life,authorization,id)&&this.cycleJob===job)this.cycleJob=null;});return job;
  }
  loadTracks():Promise<void>{
    if(!this.active||this.dead||this.denied||!this.connected)return Promise.resolve();
    if(this.trackJob)return this.trackJob;
    const life=this.life,authorization=this.authorizationEpoch,id=this.id;
    const job=this.driveTracks(life,authorization,id);this.trackJob=job;
    void job.finally(()=>{if(this.belongs(life,authorization,id)&&this.trackJob===job)this.trackJob=null;});return job;
  }
  private async driveTracks(life:number,authorization:number,id:string):Promise<void>{
    while(this.belongs(life,authorization,id)&&this.state.historyExpanded&&!this.state.autoDisabled&&this.state.batchUsed<3){
      if(this.needBaseline&&!await this.pullSnapshot())break;
      if(!this.belongs(life,authorization,id))return;
      const s=this.state.snapshot;
      if(!s||s.track_availability!=='AVAILABLE'||!s.track_context||s.sync_state==='RECONCILING')break;
      if(this.state.window&&!this.state.window.hasMore)break;
      if(!this.needWindow&&!this.state.window)break;
      const epoch=this.windowEpoch;const cursor=this.state.window?.nextCursor??undefined;
      const query=cursor?{cursor,limit:100}:{context:s.track_context,limit:100};
      const handle=this.api.track(id,query);this.trackHandle=handle;this.state.batchUsed++;this.emit();
      try{
        const page=await handle.promise;
        if(!this.belongs(life,authorization,id))return;
        if(epoch!==this.windowEpoch||this.trackHandle!==handle)continue;
        const current=this.state.snapshot;if(!current)break;
        if(page.availability==='UNAVAILABLE'){
          this.state.window=null;this.needWindow=false;this.state.trackMessage='暂时没有可用的配送轨迹';break;
        }
        const window=this.state.window??new TrackWindow();
        window.append(current,page,cursor);
        this.state.window=window;this.needWindow=false;this.state.trackMessage=window.hasGaps?'已记录轨迹存在缺口':'已记录的模拟配送轨迹';
        if(!window.hasMore){this.completedWindowAt=this.clock.now();this.scheduleTrackRefresh();break;}
      }catch(error){
        if(!this.belongs(life,authorization,id))return;
        if(epoch!==this.windowEpoch||this.trackHandle!==handle)continue;
        const e=error instanceof ApiError?error:new ApiError(0,'NETWORK_UNAVAILABLE');
        if([401,403,404].includes(e.status)){this.handleReadError(e);break;}
        if(e.code==='INVALID_CURSOR'&&e.status===422){
          if(this.invalidCursorUsed){this.pause('INVALID_CURSOR');break;}
          this.invalidCursorUsed=true;this.dropWindow();this.needBaseline=true;continue;
        }
        if(e.code==='VALIDATION_ERROR'||e.code==='INVALID_RESPONSE'||e.code==='CLIENT_SAMPLE_CONFLICT'){
          this.pause(e.code);break;
        }
        if(e.status===409||e.status===410){
          if(this.rebuilds>=1){this.pause('WINDOW_RECOVERY_EXHAUSTED');break;}
          this.rebuilds++;this.dropWindow();this.needBaseline=true;this.emit();continue;
        }
        this.state.trackMessage='轨迹加载失败，可继续加载或手动重试';break;
      }finally{if(this.belongs(life,authorization,id)&&this.trackHandle===handle){this.trackHandle=null;this.emit();}}
    }
    if(this.belongs(life,authorization,id))this.emit();
  }
  async retryTrack():Promise<void>{
    if(!this.active||this.denied)return;
    this.resetRecovery();this.completedWindowAt=null;this.timerClear('trackTimer');this.dropWindow();
    this.needBaseline=true;this.state.historyExpanded=true;
    await this.refresh();await this.loadTracks();
  }
  async continueTrack():Promise<void>{
    if(!this.active||this.denied||this.state.autoDisabled||this.trackHandle)return;
    this.state.batchUsed=0;await this.loadTracks();
  }
  async toggleHistory():Promise<void>{
    if(!this.active||this.denied)return;
    this.state.historyExpanded=!this.state.historyExpanded;
    if(!this.state.historyExpanded){this.timerClear('trackTimer');this.windowEpoch++;const handle=this.trackHandle;this.trackHandle=null;this.cancel(handle);}
    else{this.scheduleTrackRefresh();await this.loadTracks();}this.emit();
  }
  setMapUnavailable(unavailable=true){
    if(!this.active||this.denied||this.state.mapUnavailable===unavailable)return;
    this.state.mapUnavailable=unavailable;this.emit();
  }
  setFollow(value:boolean){if(!this.active||this.denied)return;this.state.follow=value;this.emit()}
  view(){
    const s=this.state.snapshot;
    const age=s?.position_age_ms===null||s?.position_age_ms===undefined?null:s.position_age_ms+Math.max(0,this.clock.now()-this.snapshotAt);
    const stationOnly=s?.tracking_mode==='STATION_ONLY';
    const markers=mapMarkers(s,age,this.config.allowTestCoordinates,stationOnly);
    const hasDeliveryPosition=markers.some(marker=>marker.id===3);
    const station=s?pickupMarker(s.markers):undefined;
    const lines=this.state.historyExpanded&&this.state.window?segmentLines(this.state.window.items,this.config.allowTestCoordinates):[];
    const center=(stationOnly?markers.find(m=>m.id===1):this.state.follow?markers.find(m=>m.id===3):undefined)??markers[0];
    let health='位置暂不可用';
    if(s?.sync_state==='RECONCILING')health='配送数据正在核对';
    else if(s?.sync_state==='SYNCING')health='配送位置同步中';
    else if(stationOnly)health='交接已完成，地图以取餐站为目标';
    else if(hasDeliveryPosition&&age!==null&&s&&age>=s.health_config.stale_after_ms)health='位置更新延迟，显示最后记录位置';
    else if(hasDeliveryPosition)health='显示最近记录的模拟位置';
    else if(s?.current_position)health='位置坐标尚未就绪';
    const stationName=station?.name||this.state.order?.locations.pickup_station.name||'取餐站信息待更新';
    const stationAddress=station?.address||this.state.order?.locations.pickup_station.address||'地址信息待更新';
    return {stage:stageText(this.state.order,s),stageHint:stageHint(s),stationName,stationAddress,health,
      networkMessage:this.state.network==='DENIED'?'订单不可访问，请返回订单列表':this.state.network==='OFFLINE'?'网络连接中断，正在等待重试':
        this.state.network==='RECONCILING'?'配送数据正在核对，请稍后刷新':this.state.network==='UNAVAILABLE'?'配送数据暂不可用，正在等待重试':'',
      mapReady:!!center&&!this.state.mapUnavailable,mapUnavailable:this.state.mapUnavailable,
      latitude:center?.latitude??0,longitude:center?.longitude??0,
      markers,polyline:lines,stationOnly,historyExpanded:this.state.historyExpanded,
      positionFresh:!!s&&hasDeliveryPosition&&s.position_health==='FRESH'&&age!==null&&age<s.health_config.stale_after_ms,
      trackMessage:this.state.trackMessage||'正在获取已记录轨迹',
      canContinue:!this.denied&&!this.state.autoDisabled&&!!this.state.window?.hasMore&&this.state.batchUsed>=3,
      canRetry:!this.denied&&(this.state.autoDisabled||this.state.batchUsed>=3),
      historyButton:this.state.historyExpanded?'收起历史轨迹':'展开历史轨迹',
      mapFallback:this.state.mapUnavailable?'地图暂不可用，仍可查看配送阶段与站点':'坐标尚未就绪，仍可查看配送阶段与站点',
    };
  }
}
