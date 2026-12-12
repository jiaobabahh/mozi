import {createRequire} from 'node:module';
const require=createRequire(import.meta.url);
export const {DeliveryController}=require('../build/miniprogram/core/controller.js');
export const {TrackWindow,incrementDecimal}=require('../build/miniprogram/core/track-window.js');
export const {displayPosition,segmentLines,stageText}=require('../build/miniprogram/core/presentation.js');
export const {ApiError,compareDecimal}=require('../build/miniprogram/core/types.js');
export const {fixtureSnapshot,fixtureOrder,fixtureTrack,FixtureApi,clone}=require('../build/miniprogram/dev/fixtures.js');
export const {HttpMapApi}=require('../build/miniprogram/services/http.js');
export const {decodeSnapshot,decodeTrack}=require('../build/miniprogram/core/decode.js');
export async function flush(){for(let i=0;i<50;i++)await Promise.resolve();}
export function deferred(){let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b});return {promise,resolve,reject,cancelled:false,cancel(){this.cancelled=true}};}
export class FakeClock {
  t=Date.parse('2026-11-05T04:00:00Z');timers=new Map();serial=0;
  now=()=>this.t;
  setTimeout=(fn,ms)=>{const id=++this.serial;this.timers.set(id,{time:this.t+Math.max(1,ms),fn});return id;};
  clearTimeout=id=>{this.timers.delete(id)};
  async advance(ms){const end=this.t+ms;let count=0;
    while(true){await flush();const entries=[...this.timers].filter(([,v])=>v.time<=end).sort((a,b)=>a[1].time-b[1].time);
      if(!entries.length)break;if(++count>10000)throw Error('timer loop');const [id,job]=entries[0];this.t=job.time;this.timers.delete(id);job.fn();}
    this.t=end;await flush();
  }
}
export function result(v){return {promise:Promise.resolve(clone(v)),cancel(){}}}
export class FakeApi {
  calls=[];snapshotHook=null;orderHook=null;trackHook=null;
  constructor(clock){this.clock=clock;this.s=fixtureSnapshot('test-order',clock.now());}
  orders(){this.calls.push(['orders']);return result({items:[fixtureOrder(this.s)],next_cursor:null})}
  order(id){this.calls.push(['order',id]);return this.orderHook?this.orderHook(id):result(fixtureOrder(this.s))}
  snapshot(id){this.calls.push(['snapshot',id]);return this.snapshotHook?this.snapshotHook(id):result(this.s)}
  track(id,q){this.calls.push(['track',id,clone(q)]);return this.trackHook?this.trackHook(id,q):result(fixtureTrack(this.s))}
  get trackCount(){return this.calls.filter(x=>x[0]==='track').length}
  get snapshotCount(){return this.calls.filter(x=>x[0]==='snapshot').length}
}
export function page(s,start=1,length=1,more=true){
  const p=fixtureTrack(s),template=p.items[0];
  p.items=Array.from({length},(_,i)=>({...clone(template),sample_seq:String(start+i),
    sampled_at:new Date(Date.parse(s.server_time)-1000+(start+i-1)).toISOString(),connect_to_previous:start+i>1,
    display_segment_id:'segment-one',display_position:{coordinate_system:'GCJ-02',longitude:114+(start+i)/100000,latitude:22.5}}));
  p.through_sample_seq='1000';p.publication_boundary='1000';
  p.next_cursor=more?'cursor-'+(start+length):null;p.has_more=more;
  p.coverage.fixed_window_exhausted=!more;p.coverage.scanned_from_seq=String(start);p.coverage.scanned_through_seq=String(start+length-1);
  return p;
}
export function harness(config={}){
  const clock=new FakeClock(),api=new FakeApi(clock);let changes=0;
  const c=new DeliveryController(api.s.order_id,api,clock,()=>{changes++},{pollFallbackMs:2000,trackRefreshMs:10000,allowTestCoordinates:true,...config});
  return {c,api,clock,get changes(){return changes}};
}
