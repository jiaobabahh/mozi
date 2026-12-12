import {Coordinate, Marker, Order, Position, Sample, Snapshot} from './types';
import {incrementDecimal} from './track-window';
export interface MapMarker {id:number; latitude:number; longitude:number; iconPath:string; width:number; height:number;
  callout:{content:string;display:'ALWAYS'|'BYCLICK';color:string;padding:number;borderRadius:number}}
export interface Polyline {points:{latitude:number;longitude:number}[];color:string;width:number}
export function displayPosition(value:Coordinate|null|undefined,allowTest=false):Position|null {
  if(!value||!value.conversion||!['SUCCESS','PASSTHROUGH'].includes(value.conversion.status)
    ||(!allowTest&&value.conversion.verification_mode==='TEST_DOUBLE'))return null;
  const p=value.display_position;
  return p?.coordinate_system==='GCJ-02'&&typeof p.latitude==='number'&&typeof p.longitude==='number'
    &&Number.isFinite(p.latitude)&&Number.isFinite(p.longitude)&&Math.abs(p.latitude)<=90&&Math.abs(p.longitude)<=180?p:null;
}
export function segmentLines(items:Sample[],allowTest=false):Polyline[] {
  const lines:Polyline[]=[];let previous:Sample|null=null;let current:Polyline|null=null;
  for(const sample of items){
    const p=displayPosition(sample,allowTest);
    if(!p||!sample.display_segment_id){previous=null;current=null;continue;}
    const previousPosition=displayPosition(previous,allowTest);
    const connect=!!previous&&!!previousPosition&&sample.connect_to_previous===true
      &&sample.display_segment_id===previous.display_segment_id
      &&incrementDecimal(previous.sample_seq)===sample.sample_seq
      &&Date.parse(sample.sampled_at)>=Date.parse(previous.sampled_at);
    const point={latitude:p.latitude,longitude:p.longitude};
    if(connect){
      if(!current){current={points:[{latitude:previousPosition!.latitude,longitude:previousPosition!.longitude}],color:'#007488',width:5};lines.push(current);}
      current.points.push(point);
    }else current=null;
    previous=sample;
  }
  return lines;
}
const orderCopy:Record<string,string>={PENDING_PAYMENT:'等待模拟支付',PENDING_ACCEPTANCE:'等待商家接单',PREPARING:'商家备餐中',
  WAITING_DELIVERY:'等待配送安排',DELIVERING:'配送处理中',READY_FOR_PICKUP:'交接已确认，可以前往取餐站',
  COMPLETED:'已领取',CANCELLED:'订单已取消',REJECTED:'商家未接单',CLOSED:'订单已关闭',EXCEPTION:'订单需要处理'};
export function stageText(order:Order|null,snapshot:Snapshot|null):string {
  if(snapshot?.tracking_mode==='STATION_ONLY')return orderCopy[order?.order_status||snapshot.order_status]||'交接已完成，请关注取餐站';
  const task=snapshot?snapshot.delivery_task_status:order?.order_status==='DELIVERING'?order.current_task?.status:null;
  if(task==='ARRIVED')return '已到站，等待交接';
  if(task==='LOADED')return '已装载，等待运输';
  if(task==='IN_TRANSIT')return '正在配送至取餐站';
  return orderCopy[order?.order_status||snapshot?.order_status||'']||'正在获取订单阶段';
}
export function stageHint(snapshot:Snapshot|null):string {
  if(snapshot?.tracking_mode==='STATION_ONLY')return '请关注下方取餐站信息。已记录的配送轨迹可按需展开。';
  if(snapshot?.delivery_task_status==='ARRIVED')return '站点工作人员确认交接后，才可以取餐。';
  return '配送阶段由已确认的业务记录提供，地图移动不代表交付完成。';
}
export function mapMarkers(snapshot:Snapshot|null,age:number|null,allowTest=false,stationOnly=false):MapMarker[] {
  if(!snapshot)return [];
  const result:MapMarker[]=[];
  function add(id:number,c:Coordinate,name:string,icon:string){const p=displayPosition(c,allowTest);if(p)result.push({id,
    latitude:p.latitude,longitude:p.longitude,iconPath:'/assets/'+icon+'.png',width:32,height:32,
    callout:{content:name,display:id===1?'ALWAYS':'BYCLICK',color:'#152C43',padding:6,borderRadius:6}});}
  for(const m of snapshot.markers){
    if(m.kind!=='PICKUP_STATION'&&m.kind!=='HANDOVER_POINT')continue;
    if(stationOnly&&m.kind!=='PICKUP_STATION')continue;
    add(m.kind==='PICKUP_STATION'?1:2,m,m.kind==='PICKUP_STATION'?'取餐站':'交货点',m.kind==='PICKUP_STATION'?'station':'handover');
  }
  const sample=snapshot.current_position;
  const sameSample=sample&&sample.stream_id===snapshot.stream_id&&sample.stream_generation===snapshot.stream_generation
    &&sample.delivery_task_id===snapshot.delivery_task_id&&sample.binding_generation===snapshot.binding_generation
    &&sample.execution_id===snapshot.execution_id&&sample.execution_stream_id===snapshot.execution_stream_id
    &&sample.execution_generation===snapshot.execution_generation;
  if(!stationOnly&&snapshot.tracking_mode==='FOLLOW_EXECUTION'&&snapshot.sync_state!=='RECONCILING'
    &&['FRESH','STALE'].includes(snapshot.position_health)&&sameSample)
    add(3,sample!,age!==null&&age>=snapshot.health_config.stale_after_ms?'最后记录位置':'配送位置','drone');
  return result;
}
export function pickupMarker(markers:Marker[]):Marker|undefined{return markers.find(m=>m.kind==='PICKUP_STATION')}
