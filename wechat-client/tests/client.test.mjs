import test from 'node:test';import assert from 'node:assert/strict';import fs from 'node:fs';import path from 'node:path';
import {harness,flush,result,deferred,page,clone,fixtureSnapshot,fixtureTrack,fixtureOrder,TrackWindow,displayPosition,
  segmentLines,stageText,compareDecimal,incrementDecimal,ApiError,HttpMapApi,FakeClock,FixtureApi,decodeSnapshot,decodeTrack} from './helpers.mjs';

test('order cards and tracking share confirmed stages and terminal orders ignore stale task status',()=>{
  const snapshot=fixtureSnapshot();
  for(const status of ['IN_TRANSIT','LOADED','ARRIVED']){
    snapshot.delivery_task_status=status;
    const order=fixtureOrder(snapshot);
    assert.equal(stageText(order,null),stageText(order,snapshot));
  }
  const order=fixtureOrder(snapshot);
  assert.equal(stageText({...order,current_task:null},null),'配送处理中');
  assert.equal(stageText({...order,order_status:'READY_FOR_PICKUP'},null),'交接已确认，可以前往取餐站');
  assert.equal(stageText({...order,order_status:'CANCELLED'},null),'订单已取消');
});

test('R01 only validated GCJ-02 display coordinates are drawable; raw and test results never silently escape',()=>{
  const s=fixtureSnapshot(),sample=s.current_position;
  assert.equal(displayPosition(sample),null);assert.ok(displayPosition(sample,true));
  for(const change of [p=>p.display_position=null,p=>p.conversion.status='FAILED',p=>p.conversion.status='UNAVAILABLE',
    p=>p.display_position.coordinate_system='WGS84',p=>p.display_position.latitude=NaN,
    p=>p.display_position.longitude=Infinity,p=>p.display_position.latitude=true,p=>p.display_position.longitude=181]){
    const item=clone(sample);change(item);assert.equal(displayPosition(item,true),null);
  }
  assert.equal(displayPosition({raw_position:{latitude:22,longitude:114},conversion:{status:'SUCCESS'}},true),null);
});
test('R02 cross-page lines require both display segment identity and connect flag',()=>{
  const s=fixtureSnapshot(),p=page(s,1,4,false),items=p.items;
  assert.equal(segmentLines(items,true)[0].points.length,4);
  items[1].display_position=null;items[2].connect_to_previous=false;items[2].display_segment_id='segment-two';items[3].display_segment_id='segment-two';
  const lines=segmentLines(items,true);assert.equal(lines.length,1);assert.equal(lines[0].points.length,2);
  items[3].connect_to_previous=false;assert.equal(segmentLines(items,true).length,0);
});
test('R03 missing sequence, false flag, time reversal and segment mismatch cannot be joined',()=>{
  const s=fixtureSnapshot();
  for(const mutate of [i=>i[1].sample_seq='3',i=>i[1].connect_to_previous=false,
    i=>i[1].sampled_at='2020-01-01T00:00:00Z',i=>i[1].display_segment_id='other']){
    const items=page(s,1,2,false).items;mutate(items);assert.equal(segmentLines(items,true).length,0);
  }
});
test('R04 first page compares shared identity, binding, coordinate profile and boundary before commit',()=>{
  const s=fixtureSnapshot();
  for(const field of ['order_id','stream_id','stream_generation','delivery_task_id','binding_generation',
    'execution_id','execution_stream_id','execution_generation','coordinate_profile_id','coordinate_publication_boundary']){
    const w=new TrackWindow(),p=fixtureTrack(s);p[field]='different';assert.throws(()=>w.append(s,p));assert.equal(w.items.length,0);
  }
});
test('R05 first-page race has finite automatic rebuilds and then pauses',async()=>{
  const {c,api}=harness();api.trackHook=()=>{const p=fixtureTrack(api.s);p.coordinate_publication_boundary='9';return result(p)};
  await c.show();await flush();assert.equal(api.trackCount,2);assert.equal(c.state.autoDisabled,true);assert.equal(c.state.window,null);c.destroy();
});
test('R06 STATION_ONLY accepts null execution identity with clipped authorized history, no drone follow',async()=>{
  const {c,api}=harness();const original=clone(api.s);api.s.tracking_mode='STATION_ONLY';api.s.order_status='READY_FOR_PICKUP';
  api.s.current_position=null;api.s.execution_id=null;api.s.execution_stream_id=null;api.s.execution_generation=null;
  api.trackHook=()=>{const p=fixtureTrack(original);p.coverage.clipped_at_handover=true;p.coverage.handover_cutoff_sample_seq='4';return result(p)};
  await c.show();await flush();assert.equal(api.trackCount,0);assert.equal(c.state.historyExpanded,false);
  await c.toggleHistory();await flush();assert.equal(c.state.window.items.length,4);
  assert.ok(c.view().markers.every(m=>m.id===1));assert.equal(c.state.follow,false);c.destroy();
});
test('R07 STATION_ONLY history without a safe handover cutoff or above cutoff is rejected',()=>{
  const s=fixtureSnapshot();s.tracking_mode='STATION_ONLY';s.execution_id=null;s.execution_stream_id=null;s.execution_generation=null;
  for(const mutate of [p=>p.coverage.clipped_at_handover=false,p=>p.coverage.handover_cutoff_sample_seq=null,p=>p.coverage.handover_cutoff_sample_seq='2']){
    const p=fixtureTrack(s);mutate(p);assert.throws(()=>new TrackWindow().append(s,p));
  }
});
test('R08 ARRIVED says waiting for handover; no credential entrance or invented ETA',async()=>{
  const {c,api}=harness();api.s.delivery_task_status='ARRIVED';await c.show();await flush();
  assert.equal(c.view().stage,'已到站，等待交接');
  const ui=JSON.stringify(c.view());assert.doesNotMatch(ui,/credential|倒计时|百分比|预计.*分钟/);assert.ok(api.calls.every(x=>!String(x[0]).includes('pickup')));c.destroy();
});
test('R09 natural track_context changes do not reset or refill an unfinished window',async()=>{
  const {c,api,clock}=harness();let seq=1;api.trackHook=()=>result(page(api.s,seq++,1,true));
  await c.show();await flush();const window=c.state.window;assert.equal(api.trackCount,3);
  for(let i=0;i<5;i++){api.s.track_context='new-natural-token-'+i;await clock.advance(2000);}
  assert.equal(api.trackCount,3);assert.equal(c.state.window,window);assert.equal(c.state.window.items.length,3);c.destroy();
});
test('R10 normal new samples never preempt an unfinished page chain; user continues with old cursor',async()=>{
  const {c,api}=harness();let seq=1;api.trackHook=()=>result(page(api.s,seq++,1,true));await c.show();await flush();
  api.s.current_position.sample_seq='900';api.s.business_event_seq='99';api.s.order_version='99';await c.refresh();await flush();
  assert.equal(api.trackCount,3);assert.equal(c.state.window.items.length,3);
  await c.continueTrack();assert.equal(api.trackCount,6);const fourth=api.calls.filter(x=>x[0]==='track')[3][2];
  assert.equal(fourth.cursor,'cursor-4');assert.equal(fourth.context,undefined);c.destroy();
});
test('R11 exhausted windows refresh independently after 10 seconds and replace instead of append',async()=>{
  const {c,api,clock}=harness();await c.show();await flush();const old=c.state.window;
  await clock.advance(9999);assert.equal(api.trackCount,1);
  await clock.advance(1);assert.equal(api.trackCount,2);assert.notEqual(c.state.window,old);assert.equal(c.state.window.items.length,4);c.destroy();
});
test('R12 collapsed history suppresses automatic track refresh while snapshot polling continues',async()=>{
  const {c,api,clock}=harness();await c.show();await flush();await c.toggleHistory();const n=api.snapshotCount;
  await clock.advance(30000);assert.equal(api.trackCount,1);assert.ok(api.snapshotCount>n);c.destroy();
});
test('R13 first page, empty page and failed calls all consume the same three-call budget across polling',async()=>{
  const {c,api,clock}=harness();let n=0;
  api.trackHook=()=>{n++;if(n===1){const p=page(api.s,1,1,true);p.items=[];p.gaps=[{from_sample_seq:'1',through_sample_seq:'1',reason:'SAMPLE_PROVENANCE_INVALID'}];return result(p)}
    return {promise:Promise.reject(new ApiError(0,'NETWORK_UNAVAILABLE')),cancel(){}}};
  await c.show();await flush();assert.equal(api.trackCount,2);await clock.advance(2000);assert.equal(api.trackCount,3);
  await clock.advance(20000);assert.equal(api.trackCount,3);assert.equal(c.state.batchUsed,3);c.destroy();
});
test('R14 INVALID_CURSOR allows one automatic rebuild; disable survives polling, context, profile, boundary and foreground',async()=>{
  const {c,api,clock}=harness();api.trackHook=()=>({promise:Promise.reject(new ApiError(422,'INVALID_CURSOR')),cancel(){}});
  await c.show();await flush();assert.equal(api.trackCount,2);assert.equal(c.state.autoDisabled,true);
  for(let i=0;i<5;i++){api.s.track_context='token-'+i;api.s.coordinate_publication_boundary=String(i+2);api.s.coordinate_profile_id='profile-'+i;await clock.advance(2000);}
  c.hide();await c.show();await flush();await clock.advance(20000);
  assert.equal(api.trackCount,2);assert.equal(c.state.autoDisabled,true);assert.equal(c.debug.invalidCursorUsed,true);c.destroy();
});
test('R15 explicit retry re-enables disabled track recovery without mixing old points',async()=>{
  const {c,api}=harness();api.trackHook=()=>({promise:Promise.reject(new ApiError(422,'INVALID_CURSOR')),cancel(){}});
  await c.show();await flush();api.trackHook=null;await c.retryTrack();await flush();
  assert.equal(c.state.autoDisabled,false);assert.equal(c.state.window.items.length,4);assert.equal(c.state.batchUsed,1);c.destroy();
});
test('R16 a real business identity change, unlike token changes, permits recovery again',async()=>{
  const {c,api}=harness();api.trackHook=()=>({promise:Promise.reject(new ApiError(422,'INVALID_CURSOR')),cancel(){}});
  await c.show();await flush();api.s.stream_generation='2';api.s.current_position.stream_generation='2';api.trackHook=null;
  await c.refresh();await flush();assert.equal(c.state.autoDisabled,false);assert.equal(c.state.window.items.length,4);c.destroy();
});
test('R17 VALIDATION_ERROR does not get cursor recovery',async()=>{
  const {c,api,clock}=harness();api.trackHook=()=>({promise:Promise.reject(new ApiError(422,'VALIDATION_ERROR')),cancel(){}});
  await c.show();await flush();await clock.advance(20000);assert.equal(api.trackCount,1);assert.equal(c.debug.invalidCursorUsed,false);assert.equal(c.state.autoDisabled,true);c.destroy();
});
test('R18 continuous coordinate boundaries coalesce in-flight loads, cannot replenish budget or append stale pages',async()=>{
  const {c,api}=harness();const pending=[];
  api.trackHook=()=>{const d=deferred();pending.push({d,p:fixtureTrack(api.s)});return d};
  await c.show();await flush();assert.equal(api.trackCount,1);
  for(let i=0;i<3;i++){
    for(let j=0;j<4;j++){api.s.coordinate_publication_boundary=String(10+i*4+j);await c.refresh();await flush();}
    assert.equal(api.trackCount,i+1);pending[i].d.resolve(pending[i].p);await flush();
  }
  assert.equal(api.trackCount,3);assert.equal(c.state.batchUsed,3);assert.equal(c.state.window,null);
  await c.refresh();await flush();assert.equal(api.trackCount,3);c.destroy();
});
test('R19 identity change immediately retires an old track response',async()=>{
  const {c,api}=harness();const d=deferred(),old=fixtureTrack(api.s);let first=true;
  api.trackHook=()=>first?(first=false,d):result(fixtureTrack(api.s));await c.show();await flush();
  api.s.binding_generation='2';api.s.current_position.binding_generation='2';await c.refresh();await flush();assert.equal(d.cancelled,true);
  d.resolve(old);await flush();assert.ok(c.state.window.items.every(x=>x.binding_generation==='2'));c.destroy();
});
test('R20 background stops timers and rejects late snapshot responses',async()=>{
  const {c,api,clock}=harness();const d=deferred();api.snapshotHook=()=>d;const showing=c.show();await flush();
  c.hide();d.resolve(api.s);await showing;await clock.advance(30000);assert.equal(c.state.snapshot,null);assert.equal(api.snapshotCount,1);assert.equal(clock.timers.size,0);c.destroy();
});
test('R21 foreground resumes with snapshot before any new track request',async()=>{
  const {c,api}=harness();await c.show();await flush();c.hide();const n=api.calls.length;await c.show();await flush();
  assert.equal(api.calls[n][0],'snapshot');c.destroy();
});
test('R22 repeated refresh and load calls do not overlap same-category network requests',async()=>{
  const {c,api}=harness();const d=deferred();api.snapshotHook=()=>d;const start=c.show();await flush();
  void c.refresh();void c.refresh();assert.equal(api.snapshotCount,1);d.resolve(api.s);await start;await flush();c.destroy();
});
test('R23 switching orders fences late old snapshot and track responses',async()=>{
  const {c,api}=harness();const d=deferred(),old=clone(api.s);api.snapshotHook=()=>d;const showing=c.show();await flush();
  api.s=fixtureSnapshot('new-order');api.snapshotHook=null;await c.select('new-order');await flush();d.resolve(old);await showing;await flush();
  assert.equal(c.state.snapshot.order_id,'new-order');assert.ok(c.state.window.items.every(x=>x.stream_id==='business-new-order'));c.destroy();
});
test('R24 destroy clears timers, state and ignores late completions',async()=>{
  const {c,api,clock}=harness();const d=deferred();api.trackHook=()=>d;await c.show();await flush();c.destroy();
  d.resolve(fixtureTrack(api.s));await flush();await clock.advance(30000);assert.equal(clock.timers.size,0);assert.equal(c.state.window,null);assert.equal(c.state.snapshot,null);
});
test('R25 failed snapshot polls back off without falsely claiming paused execution',async()=>{
  const {c,api,clock}=harness();api.snapshotHook=()=>({promise:Promise.reject(new ApiError(0,'NETWORK_UNAVAILABLE')),cancel(){}});
  await c.show();await flush();await clock.advance(30000);assert.ok(api.snapshotCount<8);assert.equal(c.state.network,'OFFLINE');assert.doesNotMatch(JSON.stringify(c.view()),/暂停/);c.destroy();
});
for(const code of [401,403,404])test('R26 denied '+code+' stops reads and clears sensitive map state',async()=>{
  const {c,api,clock}=harness();await c.show();await flush();api.snapshotHook=()=>({promise:Promise.reject(new ApiError(code,'DENIED')),cancel(){}});
  await c.refresh();await flush();const count=api.calls.length;await clock.advance(30000);assert.equal(api.calls.length,count);assert.equal(c.state.window,null);assert.equal(c.view().mapReady,false);c.destroy();
});
test('R27 HTTP adapter only GETs user routes, encodes ids/cursors, reads token per request and sanitizes errors',async()=>{
  const calls=[];let token='dev-session-one',response={statusCode:200,data:fixtureTrack(fixtureSnapshot())};
  const transport={get(url,headers){calls.push({url,headers});return result(response)}};
  const api=new HttpMapApi(transport,()=>({baseUrl:'https://example.invalid',token}));
  await api.track('order/a',{cursor:'a/b?secret',limit:100}).promise;
  assert.match(calls[0].url,/orders\/order%2Fa\/map-track\?cursor=a%2Fb%3Fsecret&limit=100/);
  token='dev-session-two';response={statusCode:422,data:{error:{code:'INVALID_CURSOR',message:'do-not-expose'}}};
  await assert.rejects(api.snapshot('a').promise,e=>e.code==='INVALID_CURSOR'&&!e.message.includes('do-not-expose'));
  assert.equal(calls[1].headers.Authorization,'Bearer dev-session-two');assert.ok(calls.every(x=>!x.url.includes('/ops/')));
});
test('R28 position age advances without refreshing sampling time or treating successful reads as fresh samples',async()=>{
  const {c,api,clock}=harness();await c.show();await flush();const timestamp=c.state.snapshot.current_position.sampled_at;
  api.snapshotHook=()=>{const s=clone(api.s);s.position_age_ms=clock.now()-Date.parse(timestamp);return result(s)};
  await clock.advance(12000);assert.match(c.view().health,/更新延迟/);assert.equal(c.state.snapshot.current_position.sampled_at,timestamp);c.destroy();
});
test('R29 map unavailable preserves order stage and station text',async()=>{
  const {c}=harness();await c.show();await flush();c.setMapUnavailable();assert.equal(c.view().mapReady,false);
  assert.match(c.view().stage,/配送/);assert.match(c.view().stationName,/取餐站/);c.destroy();
});
test('R30 reconciling, syncing, invalid time and coordinate health remain independent',async()=>{
  const {c,api}=harness();api.s.sync_state='SYNCING';await c.show();await flush();assert.match(c.view().health,/同步/);
  api.s.sync_state='RECONCILING';await c.refresh();await flush();assert.equal(c.view().markers.some(m=>m.id===3),false);assert.match(c.view().health,/核对/);
  api.s.sync_state='IN_SYNC';api.s.position_health='INVALID_TIME';await c.refresh();await flush();assert.equal(c.view().markers.some(m=>m.id===3),false);c.destroy();
});
test('R31 native UI contains no credential controls, raw execution identifiers, tokens or invented ETA',()=>{
  const root=path.resolve('miniprogram/pages');
  for(const name of ['orders','delivery-map']){
    const source=fs.readFileSync(path.join(root,name,'index.wxml'),'utf8');
    assert.doesNotMatch(source,/<input|credential|取餐码|令牌|Key|watermark|sample_seq|stream_generation|倒计时|百分比/);
  }
  const runtime=fs.readFileSync('miniprogram/services/runtime.ts','utf8');assert.match(runtime,/createWxTransport/);
  const transport=fs.readFileSync('miniprogram/services/wx-transport.ts','utf8');assert.match(transport,/method:'GET'/);assert.doesNotMatch(transport,/method:'POST'/);
});
test('R32 development fixtures do not advance samples on reads, require explicit test-coordinate display',async()=>{
  const clock=new FakeClock(),api=new FixtureApi(clock);const a=await api.snapshot('fixture-flight').promise;
  await clock.advance(20000);const b=await api.snapshot('fixture-flight').promise;
  assert.equal(a.current_position.sample_seq,b.current_position.sample_seq);assert.equal(a.current_position.sampled_at,b.current_position.sampled_at);
  assert.equal(b.position_health,'STALE');assert.equal(displayPosition(b.current_position),null);
});
test('R33 duplicate samples are idempotent; conflicting duplicates reject atomically',()=>{
  const s=fixtureSnapshot(),w=new TrackWindow(),p=page(s,1,1,true);w.append(s,p);
  const next=page(s,1,2,false);next.coverage.scanned_from_seq='2';w.append(s,next,'cursor-2');assert.equal(w.items.length,2);
  const bad=page(s,2,1,false);bad.items[0].display_position.longitude=115;
  assert.throws(()=>w.append(s,bad));assert.equal(w.items.length,2);assert.notEqual(w.items[1].display_position.longitude,115);
});
test('R34 future-window, no-progress cursor and sample provenance mismatches are rejected',()=>{
  const s=fixtureSnapshot();
  for(const mutate of [p=>p.items[0].execution_generation='bad',p=>p.items[0].sample_execution_watermark.execution_seq='999',
    p=>p.has_more=true,p=>p.view='OPS']){
    const p=fixtureTrack(s);mutate(p);assert.throws(()=>new TrackWindow().append(s,p));
  }
});
test('R35 64-bit sequence comparison and increment do not use lossy Number conversion',()=>{
  assert.equal(compareDecimal('9007199254740993','9007199254740992'),1);assert.equal(incrementDecimal('9007199254740999'),'9007199254741000');
});
test('R36 authorized STATION_ONLY cannot regress to FOLLOW_EXECUTION in the same scope',async()=>{
  const {c,api}=harness();api.s.tracking_mode='STATION_ONLY';api.s.order_status='READY_FOR_PICKUP';api.s.execution_id=null;api.s.execution_stream_id=null;api.s.execution_generation=null;
  await c.show();await flush();api.s=fixtureSnapshot();api.s.order_id='test-order';api.s.stream_id='business-test-order';
  // Keep task binding identical to simulate a stale visibility reply.
  api.s.delivery_task_id=c.state.snapshot.delivery_task_id;
  await c.refresh();await flush();assert.notEqual(c.state.snapshot?.tracking_mode,'FOLLOW_EXECUTION');assert.ok(c.view().markers.every(m=>m.id!==3));c.destroy();
});
test('R37 response decoders reject operator snapshots and contradictory paging metadata',()=>{
  const s=fixtureSnapshot();s.view='OPS';assert.throws(()=>decodeSnapshot(s));
  const p=fixtureTrack(fixtureSnapshot());p.has_more=true;assert.throws(()=>decodeTrack(p));
});
test('R38 empty pages must advance their scan range, not merely change a cursor string',()=>{
  const s=fixtureSnapshot(),w=new TrackWindow(),p=page(s);w.append(s,p);
  const next=page(s);next.items=[];next.next_cursor='different-but-no-progress';
  assert.throws(()=>w.append(s,next,'cursor-2'));assert.equal(w.items.length,1);
});
test('R39 current position with stale task binding or execution cannot render a drone',async()=>{
  const {c,api}=harness();api.s.current_position.execution_generation='old';await c.show();await flush();
  assert.equal(c.view().markers.some(m=>m.id===3),false);c.destroy();
});
test('R40 successful recovery does not replenish the INVALID_CURSOR allowance for later windows',async()=>{
  const {c,api,clock}=harness();let calls=0;
  api.trackHook=()=>{calls++;return calls===2?result(fixtureTrack(api.s)):{promise:Promise.reject(new ApiError(422,'INVALID_CURSOR')),cancel(){}}};
  await c.show();await flush();assert.equal(api.trackCount,2);assert.equal(c.state.autoDisabled,false);
  await clock.advance(10000);assert.equal(api.trackCount,3);assert.equal(c.state.autoDisabled,true);c.destroy();
});
test('R41 coordinate profile changes cancel a pending page immediately without clearing recovery gates',async()=>{
  const {c,api}=harness();const d=deferred(),old=fixtureTrack(api.s);let n=0;
  api.trackHook=()=>n++===0?d:result(fixtureTrack(api.s));await c.show();await flush();
  api.s.coordinate_profile_id='new-profile';await c.refresh();await flush();assert.equal(d.cancelled,true);
  d.resolve(old);await flush();assert.equal(c.state.window.items.length,4);assert.equal(c.state.batchUsed,2);c.destroy();
});
test('R42 page modules clean up network/app listeners on hide and unload; no native network call is made',async()=>{
  const {createRequire}=await import('node:module');const require=createRequire(import.meta.url);
  const previousWx=globalThis.wx,previousPage=globalThis.Page;const pages=[],listeners=new Set();let nativeRequests=0;
  globalThis.wx={request(){nativeRequests++;throw Error('native networking forbidden in offline tests')},
    onNetworkStatusChange(fn){listeners.add(fn)},offNetworkStatusChange(fn){listeners.delete(fn)},
    navigateTo(){},createMapContext(){return {includePoints(){}}}};
  globalThis.Page=o=>pages.push(o);
  try{
    require('../build/miniprogram/pages/orders/index.js');require('../build/miniprogram/pages/delivery-map/index.js');
    for(const original of pages){const page={...original,data:{...original.data},setData(data){Object.assign(this.data,data)}};
      page.onLoad.call(page,{orderId:'fixture-flight'});page.onShow.call(page);await flush();
      assert.doesNotMatch(JSON.stringify(page.data),/Bearer|client-fixture-context|processed_execution_watermark/);
      page.onHide.call(page);page.onUnload.call(page);await flush();}
    assert.equal(listeners.size,0);assert.equal(nativeRequests,0);
  }finally{globalThis.wx=previousWx;globalThis.Page=previousPage;}
});
test('R43 completed-window throttle follows the latest completed replacement, not an old timer',async()=>{
  const {c,api,clock}=harness();await c.show();await flush();
  await clock.advance(2000);api.s.coordinate_publication_boundary='2';await c.refresh();await flush();assert.equal(api.trackCount,2);
  await clock.advance(9999);assert.equal(api.trackCount,2);
  await clock.advance(1);assert.equal(api.trackCount,3);c.destroy();
});
test('R44 fixture API refuses unknown orders instead of falling back to somebody else\'s order',async()=>{
  const api=new FixtureApi(new FakeClock());await assert.rejects(api.snapshot('missing').promise,e=>e.status===404);
  await assert.rejects(api.order('missing').promise,e=>e.status===404);
});
test('R45 business database identity changes invalidate the old snapshot and trajectory',async()=>{
  const {c,api}=harness();await c.show();await flush();const previous=c.state.window;assert.ok(previous);const offset=api.calls.length;
  api.orderHook=()=>{const o=fixtureOrder(api.s);o.database_id='another-database';return result(o)};
  await c.refresh();await flush();assert.equal(c.state.order.database_id,'another-database');
  assert.notEqual(c.state.window,previous);
  assert.deepEqual(api.calls.slice(offset).map(x=>x[0]),['snapshot','order','snapshot','track']);c.destroy();
});
test('R46 server reconciliation is not mislabeled as a network disconnection',async()=>{
  const {c,api}=harness();await c.show();await flush();
  api.snapshotHook=()=>({promise:Promise.reject(new ApiError(409,'RECOVERY_REQUIRED')),cancel(){}});
  await c.refresh();await flush();assert.match(c.view().networkMessage,/核对/);assert.doesNotMatch(c.view().networkMessage,/网络/);
  assert.equal(c.state.window,null);c.destroy();
});
