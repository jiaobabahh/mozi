/** CLIENT TEST FIXTURES ONLY. Coordinates are synthetic, not Tencent or flight evidence. */
import {ApiError, Clock, MapApi, Order, RequestHandle, Sample, Snapshot, TrackPage} from '../core/types';
import type {Coordinate} from '../core/types';
import {fixtureElapsedFlightSeconds,fixtureFlightSeconds,fixtureRecordedRoute,fixtureRouteWaypoints} from './delivery-route';
import {evaluateNightFlight,shenzhenClock} from './night-flight';
import type {NightFlightDecision,NightReadiness} from './night-flight';
import {FixtureJourney,fixtureJourneyId} from './fixture-journey';
import type {FixtureJourneyAction} from './fixture-journey';
export const fixtureNightDispatchId = 'fixture-night-dispatch';
export interface FixtureDispatch extends NightFlightDecision { takeoffAtMs:number }
interface FixtureSnapshot extends Snapshot { fixtureDispatch?:FixtureDispatch }
const flightReadiness:NightReadiness = {
  weatherClear:true, visibilityAdequate:true, departureLighting:true, arrivalLighting:true,
  positionLinkHealthy:true, batteryReservePercent:45,
};
const holdReadiness:NightReadiness = {...flightReadiness,arrivalLighting:null,batteryReservePercent:24};

function nextNightTakeoff(now:number):number {
  const local=shenzhenClock(now);
  if(!local)return NaN;
  const tonight=Date.parse(local.date+'T21:00:00+08:00');
  return tonight>=now?tonight:tonight+86_400_000;
}
function checkFixtureDeparture(snapshot:FixtureSnapshot,takeoffAtMs:number,readiness:NightReadiness):void {
  const decision=evaluateNightFlight(takeoffAtMs,takeoffAtMs+fixtureFlightSeconds*1000,readiness);
  snapshot.fixtureDispatch={takeoffAtMs,...decision};
  if(!decision.allowed){
    Object.assign(snapshot,{
      delivery_task_status:'LOADED',tracking_mode:'NO_POSITION',execution_state:null,
      execution_id:null,execution_stream_id:null,execution_generation:null,current_position:null,
      position_health:'UNAVAILABLE',position_age_ms:null,track_availability:'UNAVAILABLE',
      track_context:null,track_reason:'NOT_STARTED',
    });
  }
}
export function fixtureDispatchFor(snapshot:Snapshot|null):FixtureDispatch|null {
  if(snapshot?.coordinate_profile_id!=='client-fixture-profile'
    ||(snapshot.order_id!==fixtureNightDispatchId&&snapshot.order_id!=='fixture-flight'&&snapshot.order_id!==fixtureJourneyId))return null;
  return (snapshot as FixtureSnapshot).fixtureDispatch??null;
}
// The public store address is a sample for the UI. This anchor belongs to the synthetic scene.
export const fixtureStore = {
  orderId:'fixture-flight',
  name:'星巴克深圳湾生态园7栋店',
  level:'7 栋 B 座 · 1 层 · 05–08、11–12 号商铺',
  address:'深圳市南山区沙河西路 1819 号',
  coordinate:{
    display_position:fixtureRouteWaypoints[0],
    conversion:{status:'SUCCESS',verification_mode:'TEST_DOUBLE'},
  } satisfies Coordinate,
};
export function clone<T>(v:T):T{return JSON.parse(JSON.stringify(v)) as T}
export function fixtureSnapshot(id='fixture-flight',now=Date.now()):Snapshot{
  const identity={order_id:id,stream_id:'business-'+id,stream_generation:'1',delivery_task_id:'fixture-task-'+id,
    binding_generation:'1',execution_id:'fixture-execution-'+id,execution_stream_id:'fixture-stream-'+id,
    execution_generation:'1',coordinate_profile_id:'client-fixture-profile'};
  const coord=(longitude:number,latitude:number)=>({display_position:{coordinate_system:'GCJ-02' as const,longitude,latitude},
    conversion:{status:'SUCCESS',verification_mode:'TEST_DOUBLE'}});
  const lastRecorded=fixtureRecordedRoute[fixtureRecordedRoute.length-1].position;
  const station=fixtureRouteWaypoints[fixtureRouteWaypoints.length-1];
  const sample:Sample={stream_id:identity.stream_id,stream_generation:'1',delivery_task_id:identity.delivery_task_id,
    binding_generation:'1',execution_id:identity.execution_id,execution_stream_id:identity.execution_stream_id,
    execution_generation:'1',sample_seq:'4',sampled_at:new Date(now-1000).toISOString(),
    sample_execution_watermark:{execution_stream_id:identity.execution_stream_id,execution_generation:'1',execution_seq:'4'},
    display_segment_id:identity.execution_stream_id+':display:1',connect_to_previous:true,
    ...coord(lastRecorded.longitude,lastRecorded.latitude)};
  return {...identity,schema_version:'mozi.map.snapshot.v1',view:'USER',server_time:new Date(now).toISOString(),
    order_status:'DELIVERING',order_version:'5',business_event_seq:'5',recovery_state:'ACTIVE',delivery_task_status:'IN_TRANSIT',
    tracking_mode:'FOLLOW_EXECUTION',sync_state:'IN_SYNC',execution_state:'IN_TRANSIT',current_position:sample,
    position_health:'FRESH',position_age_ms:1000,observation_health:'UNKNOWN',
    markers:[{kind:'HANDOVER_POINT',id:'fixture-h',name:'演示交货点',address:'客户端测试地址，非真实站点',...coord(114.060,22.544)},
      {kind:'PICKUP_STATION',id:'fixture-s',name:'深圳演示取餐站',address:'客户端测试地址，非真实站点',
        ...coord(station.longitude,station.latitude)}],
    coordinate_publication_boundary:'1',track_context:'client-fixture-context',track_availability:'AVAILABLE',track_reason:null,
    recommended_poll_interval_ms:2000,health_config:{stale_after_ms:10000}};
}
export function fixtureOrder(s:Snapshot):Order{
  return {order_id:s.order_id,order_status:s.order_status,order_version:s.order_version,stream_id:s.stream_id,
    stream_generation:s.stream_generation,database_id:'client-fixture-database',binding_generation:s.binding_generation,
    total_amount_fen:2500,current_task:s.delivery_task_id?{delivery_task_id:s.delivery_task_id,status:s.delivery_task_status||'QUEUED'}:null,
    locations:{pickup_station:{name:'深圳演示取餐站',address:'客户端测试地址，非真实站点'}}};
}
export function fixtureTrack(s:Snapshot):TrackPage{
  const exemplar=s.current_position??fixtureSnapshot(s.order_id,Date.parse(s.server_time)).current_position!;
  const lastSampleTime=Date.parse(exemplar.sampled_at);
  const samples=fixtureRecordedRoute.map(({position,secondsBeforeCurrent},i)=>({...clone(exemplar),sample_seq:String(i+1),
    sampled_at:new Date(lastSampleTime-Math.round(secondsBeforeCurrent*1000)).toISOString(),
    connect_to_previous:i>0,display_segment_id:'client-fixture-display-segment',
    display_position:clone(position)}));
  return {order_id:s.order_id,stream_id:s.stream_id,stream_generation:s.stream_generation,delivery_task_id:s.delivery_task_id,
    binding_generation:s.binding_generation,coordinate_profile_id:s.coordinate_profile_id,
    execution_id:exemplar.execution_id,execution_stream_id:exemplar.execution_stream_id,
    execution_generation:exemplar.execution_generation,schema_version:'mozi.map.track.v1',view:'USER',availability:'AVAILABLE',
    source_kind:'SIMULATION',trajectory_kind:'RECORDED_SAMPLES',items:samples,gaps:[],next_cursor:null,has_more:false,
    through_sample_seq:'4',publication_boundary:'4',coordinate_publication_boundary:s.coordinate_publication_boundary,
    processed_execution_watermark:{execution_stream_id:exemplar.execution_stream_id,execution_generation:'1',execution_seq:'4'},
    coverage:{full_flight_coverage:'NOT_PROVEN',clipped_at_handover:s.tracking_mode==='STATION_ONLY',
      handover_cutoff_sample_seq:s.tracking_mode==='STATION_ONLY'?'4':null,has_gaps_through_page:false,
      scanned_from_seq:'1',scanned_through_seq:'4',fixed_window_exhausted:true}};
}
export class FixtureApi implements MapApi{
  private entries:FixtureSnapshot[];
  private journey:FixtureJourney;
  private flightStarted=false;
  constructor(private clock:Clock){
    const s=fixtureSnapshot('fixture-flight',clock.now());
    const arrived=fixtureSnapshot('fixture-arrived',clock.now());arrived.delivery_task_status='ARRIVED';
    const station=fixtureSnapshot('fixture-station',clock.now());
    station.order_status='READY_FOR_PICKUP';station.tracking_mode='STATION_ONLY';station.delivery_task_status='DELIVERED';
    station.current_position=null;station.execution_id=null;station.execution_stream_id=null;station.execution_generation=null;
    station.position_health='UNAVAILABLE';station.position_age_ms=null;
    const missing=fixtureSnapshot('fixture-missing',clock.now());
    missing.markers.forEach(m=>{m.display_position=null;m.conversion.status='UNAVAILABLE'});
    if(missing.current_position){missing.current_position.display_position=null;missing.current_position.conversion.status='FAILED'}
    missing.track_availability='UNAVAILABLE';missing.track_context=null;
    const nightDispatch=fixtureSnapshot(fixtureNightDispatchId,clock.now());
    checkFixtureDeparture(nightDispatch,nextNightTakeoff(clock.now()),holdReadiness);
    this.entries=[s,arrived,station,missing,nightDispatch];
    this.journey=new FixtureJourney(clock,now=>fixtureSnapshot(fixtureJourneyId,now),flightReadiness);
  }
  private result<T>(v:T):RequestHandle<T>{return {promise:Promise.resolve(clone(v)),cancel(){}}}
  private find(id:string):FixtureSnapshot|null{return this.entries.find(s=>s.order_id===id)??null}
  private missing<T>():RequestHandle<T>{return {promise:Promise.reject(new ApiError(404,'RESOURCE_NOT_FOUND')),cancel(){}}}
  private trackingEntry(id:string,now:number):FixtureSnapshot|null{
    const found=this.find(id);
    if(id==='fixture-flight'&&!this.flightStarted&&found?.current_position){
      // Start the sample's freshness clock on the first tracking read, once per fixture session.
      this.flightStarted=true;
      found.server_time=new Date(now).toISOString();
      const sampleAt=now-1000;
      found.current_position.sampled_at=new Date(sampleAt).toISOString();
      checkFixtureDeparture(found,sampleAt-fixtureElapsedFlightSeconds*1000,flightReadiness);
    }
    return found;
  }
  orders(){return this.result({items:[this.journey.snapshot(),...this.entries].map(fixtureOrder),next_cursor:null})}
  order(id:string){
    const s=id===fixtureJourneyId?this.journey.snapshot():this.find(id);
    return s?this.result(fixtureOrder(s)):this.missing<Order>();
  }
  journeyCommand(action:FixtureJourneyAction){return this.journey.command(action)}
  snapshot(id:string){
    if(id===fixtureJourneyId)return this.result(this.journey.snapshot());
    const now=this.clock.now();
    const found=this.trackingEntry(id,now);if(!found)return this.missing<Snapshot>();
    const s=clone(found);s.server_time=new Date(now).toISOString();
    if(s.current_position){s.position_age_ms=Math.max(0,now-Date.parse(s.current_position.sampled_at));
      s.position_health=s.position_age_ms>=s.health_config.stale_after_ms?'STALE':'FRESH';}
    return this.result(s);
  }
  track(id:string){
    if(id===fixtureJourneyId){
      try{return this.result(this.journey.track())}
      catch(error){return {promise:Promise.reject<TrackPage>(error),cancel(){}}}
    }
    const s=this.trackingEntry(id,this.clock.now());
    if(!s)return this.missing<TrackPage>();
    if(s.fixtureDispatch?.allowed===false){
      return {promise:Promise.reject<TrackPage>(new ApiError(409,'DISPATCH_HELD')),cancel(){}};
    }
    return this.result(fixtureTrack(s));
  }
}
