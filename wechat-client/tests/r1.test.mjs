import test from 'node:test';
import assert from 'node:assert/strict';
import {harness,flush,result,deferred,fixtureSnapshot,fixtureTrack,fixtureOrder,ApiError} from './helpers.mjs';

function assertDenied(c,clock){
  assert.equal(c.state.network,'DENIED','late results must not restore ONLINE');
  assert.equal(c.state.order,null,'denied order must remain empty');
  assert.equal(c.state.snapshot,null,'denied snapshot must remain empty');
  assert.equal(c.state.window,null,'denied trajectory must remain empty');
  const v=c.view();assert.deepEqual(v.markers,[]);assert.deepEqual(v.polyline,[]);assert.equal(v.mapReady,false);
  assert.equal(clock.timers.size,0,'denial must stop all related timers, including age timer');
}

import {DeliveryController,FakeApi,FakeClock,page,clone} from './helpers.mjs';
function observedHarness(){
  const clock=new FakeClock(),api=new FakeApi(clock),frames=[];
  const c=new DeliveryController(api.s.order_id,api,clock,()=>{
    frames.push({network:c.state.network,order:!!c.state.order,snapshot:!!c.state.snapshot,window:!!c.state.window,
      points:c.view().markers.length,lines:c.view().polyline.length});
  },{pollFallbackMs:2000,trackRefreshMs:10000,allowTestCoordinates:true});
  return {c,api,clock,frames};
}

test('R1-F02-G denied latch survives all ordinary entry points and even ineffective or throwing cancellation',async()=>{
  const {c,api,clock}=harness();const t=deferred();t.cancel=()=>{throw Error('cancellation unavailable')};api.trackHook=()=>t;
  await c.show();await flush();api.snapshotHook=()=>({promise:Promise.reject(rejection(403)),cancel(){}});
  await c.refresh();await flush();const n=api.calls.length;
  api.s.coordinate_publication_boundary='99';api.s.track_context='refreshed-token';api.s.coordinate_profile_id='another-profile';
  await c.refresh();await c.retryTrack();await c.continueTrack();await c.toggleHistory();
  c.setFollow(true);await c.select(api.s.order_id);c.hide();await c.show();
  t.resolve(fixtureTrack(api.s));await flush();await clock.advance(30000);
  assert.equal(api.calls.length,n);assertDenied(c,clock);assert.equal(c.state.follow,false);assert.equal(c.view().canRetry,false);c.destroy();
});

test('R1-F02-H no transient data or ONLINE publication occurs after denial, including stale finally callbacks',async()=>{
  const {c,api,clock,frames}=observedHarness(),t=deferred(),s=deferred();api.trackHook=()=>t;
  await c.show();await flush();api.snapshotHook=()=>s;const cycle=c.refresh();await flush();
  t.reject(rejection(401));await flush();const frameCount=frames.length;
  assert.equal(frames.at(-1).network,'DENIED');s.resolve(api.s);await cycle;await flush();
  assert.equal(frames.length,frameCount,'retired success/catch/finally must not publish');assertDenied(c,clock);c.destroy();
});

test('R1-F02-I new order context is independent of a denied old order',async()=>{
  const {c,api,clock}=harness();await c.show();await flush();
  api.snapshotHook=()=>({promise:Promise.reject(rejection(404)),cancel(){}});await c.refresh();await flush();assertDenied(c,clock);
  api.s=fixtureSnapshot('authorized-new-order',clock.now());api.snapshotHook=null;
  await c.select(api.s.order_id);await c.show();await flush();
  assert.equal(c.state.network,'ONLINE');assert.equal(c.state.order.order_id,api.s.order_id);assert.equal(c.view().mapReady,true);c.destroy();
});

async function launchOld(resource,h){
  const d=deferred();const saved=clone(h.api.s);
  h.api[resource+'Hook']=()=>d;
  const show=h.c.show();await flush();
  const value=resource==='snapshot'?saved:resource==='order'?fixtureOrder(saved):fixtureTrack(saved);
  return {d,show,value};
}

for(const resource of ['snapshot','order','track'])for(const completion of ['success','denied-error','network-error']){
  test(`R1-F14-${resource}-${completion} late old response cannot mutate new order or publish stale finally`,async()=>{
    const h=observedHarness(),{c,api,clock,frames}=h,old=await launchOld(resource,h);
    api.snapshotHook=null;api.orderHook=null;api.trackHook=null;api.s=fixtureSnapshot('new-order',clock.now());
    await c.select('new-order');await flush();assert.equal(c.state.network,'ONLINE');const view=clone(c.view()),count=frames.length;
    if(completion==='success')old.d.resolve(old.value);else old.d.reject(completion==='denied-error'?rejection(403):new ApiError(0,'NETWORK_UNAVAILABLE'));
    await old.show;await flush();assert.deepEqual(c.view(),view);assert.equal(frames.length,count);
    assert.equal(c.state.order.order_id,'new-order');assert.ok(c.state.window.items.every(s=>s.stream_id==='business-new-order'));c.destroy();
  });
}

test('R1-F14-handle-ownership old finally cannot detach a reused current request handle or defeat deduplication',async()=>{
  const {c,api,clock,frames}=observedHarness(),old=deferred(),fresh=deferred();
  const shared={promise:old.promise,cancel(){}};api.snapshotHook=()=>shared;
  const first=c.show();await flush();api.s=fixtureSnapshot('new-handle-order',clock.now());shared.promise=fresh.promise;
  const next=c.select(api.s.order_id);await flush();const currentJob=c.snapshotJob,currentCycle=c.cycleJob,count=frames.length;
  old.reject(rejection(401));await first;await flush();
  assert.equal(c.snapshotHandle,shared);assert.equal(c.snapshotJob,currentJob);assert.equal(c.cycleJob,currentCycle);
  assert.equal(frames.length,count);void c.refresh();assert.equal(api.snapshotCount,2);
  fresh.resolve(api.s);await next;await flush();assert.equal(c.state.network,'ONLINE');assert.equal(c.state.order.order_id,api.s.order_id);c.destroy();
});

for(const completion of ['success','error'])test(`R1-F03-${completion} handover removes drone immediately while old track is still pending`,async()=>{
  const {c,api}=harness(),d=deferred(),before=clone(api.s);api.trackHook=()=>d;
  await c.show();await flush();assert.ok(c.view().markers.some(m=>m.id===3));
  api.s.tracking_mode='STATION_ONLY';api.s.order_status='READY_FOR_PICKUP';api.s.delivery_task_status='DELIVERED';
  api.s.execution_id=null;api.s.execution_stream_id=null;api.s.execution_generation=null;api.s.current_position=null;
  await c.refresh();await flush();assert.equal(c.state.follow,false);assert.equal(c.state.historyExpanded,false);
  assert.deepEqual(c.view().markers.map(m=>m.id),[1]);assert.deepEqual(c.view().polyline,[]);
  const oldPage=fixtureTrack(before);oldPage.items.at(-1).display_position.longitude=115;
  if(completion==='success')d.resolve(oldPage);else d.reject(rejection(401));await flush();
  assert.equal(c.state.network,'ONLINE');assert.equal(c.state.snapshot.tracking_mode,'STATION_ONLY');assert.equal(c.state.window,null);
  assert.deepEqual(c.view().markers.map(m=>m.id),[1]);assert.equal(c.state.follow,false);
  api.trackHook=()=>{const p=fixtureTrack(before);p.coverage.clipped_at_handover=true;p.coverage.handover_cutoff_sample_seq='4';return result(p)};
  await c.toggleHistory();await flush();assert.equal(c.state.window.items.length,4);
  assert.ok(c.state.window.items.every(s=>Number(s.sample_seq)<=4&&s.display_position.longitude<115));
  assert.deepEqual(c.view().markers.map(m=>m.id),[1]);assert.equal(c.state.follow,false);c.destroy();
});

test('R1-F05 normal pages produce one connected four-point polyline through the controller',async()=>{
  const {c,api}=harness(),tail=deferred();const first=page(api.s,1,2,true),second=page(api.s,3,2,false);
  let n=0;api.trackHook=()=>n++===0?result(first):tail;await c.show();await flush();
  assert.equal(c.view().polyline[0].points.length,2);tail.resolve(second);await flush();
  assert.equal(c.state.window.items.length,4);assert.deepEqual(c.view().polyline.map(l=>l.points.length),[4]);
  assert.deepEqual(c.view().polyline[0].points.map(p=>p.longitude),[...first.items,...second.items].map(s=>s.display_position.longitude));c.destroy();
});

for(const kind of ['missing-sample','conversion-at-page-tail','conversion-at-page-head']){
  test(`R1-F06-${kind} page boundary preserves a visible break without drawing a bridge`,async()=>{
    const {c,api}=harness(),tail=deferred(),first=page(api.s,1,2,true);
    const second=kind==='missing-sample'?page(api.s,4,2,false):page(api.s,3,kind==='conversion-at-page-head'?3:2,false);
    second.coverage.scanned_from_seq='3';
    if(kind==='missing-sample'){
      second.items[0].connect_to_previous=false;second.items.forEach(s=>s.display_segment_id='after-gap');
      second.gaps=[{from_sample_seq:'3',through_sample_seq:'3',reason:'NOT_AVAILABLE_IN_FIXED_VIEW'}];
    }else if(kind==='conversion-at-page-tail'){
      first.items[1].display_position=null;first.items[1].conversion.status='FAILED';
      first.gaps=[{from_sample_seq:'2',through_sample_seq:'2',reason:'COORDINATE_CONVERSION_UNAVAILABLE'}];
      second.items[0].connect_to_previous=false;second.items.forEach(s=>s.display_segment_id='after-conversion');
    }else{
      second.items[0].display_position=null;second.items[0].conversion.status='FAILED';second.items[1].connect_to_previous=false;
      second.items[1].display_segment_id='after-conversion';second.items[2].display_segment_id='after-conversion';
      second.gaps=[{from_sample_seq:'3',through_sample_seq:'3',reason:'COORDINATE_CONVERSION_UNAVAILABLE'}];
    }
    let n=0;api.trackHook=()=>n++===0?result(first):tail;await c.show();await flush();tail.resolve(second);await flush();
    const lines=c.view().polyline;
    assert.deepEqual(lines.map(l=>l.points.length),kind==='conversion-at-page-tail'?[2]:[2,2]);
    for(const line of lines)for(let i=1;i<line.points.length;i++)assert.ok(Math.abs(line.points[i].longitude-line.points[i-1].longitude)<0.000011);
    assert.equal(c.state.window.hasGaps,true);assert.match(c.view().trackMessage,/缺口/);c.destroy();
  });
}

for(const resource of ['snapshot','order','track'])for(const completion of ['success','error']){
  test(`R1-F16-pending-${resource}-${completion} resume waits for a fresh snapshot and old finally cannot steal it`,async()=>{
    const h=observedHarness(),{c,api,clock,frames}=h,old=await launchOld(resource,h);
    c.hide();const calls=api.calls.length;assert.equal(clock.timers.size,0);await clock.advance(5000);assert.equal(api.calls.length,calls);
    const fresh=deferred();api.snapshotHook=()=>fresh;api.orderHook=null;api.trackHook=null;
    api.s=fixtureSnapshot(api.s.order_id,clock.now());api.s.coordinate_publication_boundary='2';
    const resumed=c.show();await flush();assert.equal(api.calls[calls][0],'snapshot');assert.equal(api.calls.length,calls+1);
    const job=c.snapshotJob,frameCount=frames.length;
    if(completion==='success')old.d.resolve(old.value);else old.d.reject(rejection(403));
    await old.show;await flush();assert.equal(c.snapshotHandle,fresh);assert.equal(c.snapshotJob,job);assert.equal(frames.length,frameCount);
    assert.equal(api.calls.length,calls+1);fresh.resolve(api.s);await resumed;await flush();
    assert.equal(c.state.network,'ONLINE');assert.equal(c.state.snapshot.coordinate_publication_boundary,'2');assert.equal(c.view().mapReady,true);c.destroy();
  });
  test(`R1-F16-completed-${resource}-${completion} old results cannot overwrite a rendered foreground baseline`,async()=>{
    const h=observedHarness(),{c,api,clock,frames}=h,old=await launchOld(resource,h);
    c.hide();assert.equal(clock.timers.size,0);api.snapshotHook=null;api.orderHook=null;api.trackHook=null;
    api.s=fixtureSnapshot(api.s.order_id,clock.now());api.s.coordinate_publication_boundary='2';api.s.current_position.display_position.longitude=114.08;
    const offset=api.calls.length;await c.show();await flush();assert.equal(api.calls[offset][0],'snapshot');
    const expected=clone(c.view()),count=frames.length;
    if(completion==='success')old.d.resolve(old.value);else old.d.reject(new ApiError(0,'NETWORK_UNAVAILABLE'));
    await old.show;await flush();assert.deepEqual(c.view(),expected);assert.equal(frames.length,count);
    assert.equal(c.state.network,'ONLINE');assert.equal(c.view().markers.find(m=>m.id===3).longitude,114.08);c.destroy();
  });
}

import {HttpMapApi} from './helpers.mjs';
test('R1-F02-HTTP success delivered by the real request adapter after ineffective abort stays fenced',async()=>{
  const {c,api,clock}=harness(),t=deferred(),wire=deferred();api.trackHook=()=>t;
  const http=new HttpMapApi({get(){return wire}},()=>({baseUrl:'https://example.invalid',token:'client-fixture-session'}));
  await c.show();await flush();api.snapshotHook=id=>http.snapshot(id);const cycle=c.refresh();await flush();
  t.reject(rejection(403));await flush();wire.resolve({statusCode:200,data:api.s});await cycle;await flush();
  assertDenied(c,clock);c.destroy();
});

import {createRequire} from 'node:module';
const require=createRequire(import.meta.url);
async function withOrdersPage(action){
  const savedWx=globalThis.wx,savedPage=globalThis.Page;let template;
  globalThis.wx={request(){throw Error('No network permitted')},navigateTo(){},onNetworkStatusChange(){},offNetworkStatusChange(){}};
  globalThis.Page=options=>{template=options};
  const runtime=require('../build/miniprogram/services/runtime.js'),original=runtime.api.orders;
  const modulePath=require.resolve('../build/miniprogram/pages/orders/index.js');delete require.cache[modulePath];require(modulePath);
  const page={...template,data:clone(template.data),patches:[],setData(patch){this.patches.push(clone(patch));Object.assign(this.data,patch)}};
  try{runtime.lifecycle.set(true);page.onLoad.call(page);await action(page,runtime)}
  finally{page.onHide.call(page);page.onUnload.call(page);runtime.api.orders=original;runtime.lifecycle.set(true);globalThis.wx=savedWx;globalThis.Page=savedPage;}
}

test('R1-F02-LIST denied newest list request rejects older success and ordinary refresh/foreground reopening',async()=>{
  await withOrdersPage(async(p,runtime)=>{
    const old=deferred(),current=deferred();let calls=0;runtime.api.orders=()=>calls++===0?old:current;
    p.onShow.call(p);await flush();const loading=p.reload();await flush();current.reject(rejection(401));await loading;await flush();
    assert.equal(p.denied,true);const count=p.patches.length;
    old.resolve({items:[fixtureOrder(fixtureSnapshot())],next_cursor:null});await flush();
    assert.deepEqual(p.data.items,[]);assert.equal(p.data.loading,false);assert.equal(p.patches.length,count);
    await p.reload();p.more.call(p);p.onHide.call(p);p.onShow.call(p);runtime.lifecycle.set(false);runtime.lifecycle.set(true);await flush();
    assert.equal(calls,2);assert.equal(p.denied,true);assert.deepEqual(p.data.items,[]);
  });
});
test('R1-F14-LIST old error/finally cannot detach the current reused handle or clear its loading state',async()=>{
  await withOrdersPage(async(p,runtime)=>{
    const old=deferred(),fresh=deferred(),shared={promise:old.promise,cancel(){}};runtime.api.orders=()=>shared;
    p.onShow.call(p);await flush();shared.promise=fresh.promise;const loading=p.reload();await flush();const count=p.patches.length;
    old.reject(rejection(404));await flush();assert.equal(p.handle,shared);assert.equal(p.data.loading,true);assert.equal(p.denied,false);
    assert.equal(p.patches.length,count);fresh.resolve({items:[fixtureOrder(fixtureSnapshot())],next_cursor:null});await loading;await flush();
    assert.equal(p.data.items.length,1);assert.equal(p.data.loading,false);assert.equal(p.denied,false);
  });
});
test('R1-F16-LIST hide/unload rejects both stale success and failure without setData',async()=>{
  for(const completion of ['success','error'])await withOrdersPage(async(p,runtime)=>{
    const old=deferred();runtime.api.orders=()=>old;p.onShow.call(p);await flush();p.onHide.call(p);p.onUnload.call(p);const count=p.patches.length;
    if(completion==='success')old.resolve({items:[fixtureOrder(fixtureSnapshot())],next_cursor:null});else old.reject(rejection(403));
    await flush();assert.equal(p.patches.length,count);assert.deepEqual(p.data.items,[]);assert.equal(p.denied,false);
  });
});

test('R1-F02-MAP denial clears cached camera coordinates even after a manual map gesture',async()=>{
  const savedWx=globalThis.wx,savedPage=globalThis.Page;let template;
  const listeners=new Set();globalThis.wx={request(){throw Error('No networking')},navigateTo(){},
    onNetworkStatusChange(fn){listeners.add(fn)},offNetworkStatusChange(fn){listeners.delete(fn)}};
  globalThis.Page=o=>{template=o};
  const runtime=require('../build/miniprogram/services/runtime.js'),original=runtime.api.snapshot;
  const modulePath=require.resolve('../build/miniprogram/pages/delivery-map/index.js');delete require.cache[modulePath];require(modulePath);
  const p={...template,data:clone(template.data),setData(patch){Object.assign(this.data,patch)}};
  try{
    runtime.lifecycle.set(true);p.onLoad.call(p,{orderId:'fixture-flight'});p.onShow.call(p);await flush();
    assert.equal(p.data.mapReady,true);assert.notEqual(p.data.longitude,0);p.manualCamera=true;p.controller.setFollow(false);
    runtime.api.snapshot=()=>({promise:Promise.reject(rejection(403)),cancel(){}});
    await p.controller.refresh();await flush();assert.equal(p.data.mapReady,false);assert.deepEqual(p.data.markers,[]);assert.deepEqual(p.data.polyline,[]);
    assert.equal(p.data.longitude,0);assert.equal(p.data.latitude,0);assert.match(p.data.networkMessage,/不可访问/);
  }finally{p.onHide.call(p);p.onUnload.call(p);runtime.api.snapshot=original;runtime.lifecycle.set(true);globalThis.wx=savedWx;globalThis.Page=savedPage;}
  assert.equal(listeners.size,0);
});
function rejection(status){return new ApiError(status,'ACCESS_DENIED')}

for(const status of [401,403,404]){
  test(`R1-B01-A-${status} track denial fences an already pending successful snapshot`,async()=>{
    const {c,api,clock}=harness();const t=deferred(),s=deferred();api.trackHook=()=>t;
    await c.show();await flush();api.snapshotHook=()=>s;const cycle=c.refresh();await flush();
    t.reject(rejection(status));await flush();s.resolve(api.s);await cycle;await flush();
    assertDenied(c,clock);c.destroy();
  });
  test(`R1-B01-B-${status} track denial fences an already pending successful order detail`,async()=>{
    const {c,api,clock}=harness();const t=deferred(),o=deferred();api.trackHook=()=>t;
    await c.show();await flush();api.orderHook=()=>o;const cycle=c.refresh();await flush();
    t.reject(rejection(status));await flush();o.resolve(fixtureOrder(api.s));await cycle;await flush();
    assertDenied(c,clock);c.destroy();
  });
  test(`R1-B01-C-${status} snapshot denial fences a late successful track page`,async()=>{
    const {c,api,clock}=harness();const t=deferred();api.trackHook=()=>t;
    await c.show();await flush();api.snapshotHook=()=>({promise:Promise.reject(rejection(status)),cancel(){}});
    await c.refresh();await flush();t.resolve(fixtureTrack(api.s));await flush();assertDenied(c,clock);c.destroy();
  });
  test(`R1-B01-D-${status} order denial fences a late successful track page`,async()=>{
    const {c,api,clock}=harness();const t=deferred();api.trackHook=()=>t;
    await c.show();await flush();api.orderHook=()=>({promise:Promise.reject(rejection(status)),cancel(){}});
    await c.refresh();await flush();t.resolve(fixtureTrack(api.s));await flush();assertDenied(c,clock);c.destroy();
  });
  test(`R1-B01-E-${status} recovery snapshot denial fences concurrent order success`,async()=>{
    const {c,api,clock}=harness();const t=deferred(),o=deferred(),s=deferred();api.trackHook=()=>t;
    await c.show();await flush();api.orderHook=()=>o;const cycle=c.refresh();await flush();
    api.snapshotHook=()=>s;t.reject(new ApiError(422,'INVALID_CURSOR'));await flush();
    assert.ok(api.snapshotCount>=3,'a recovery snapshot and order detail are actually concurrent');
    s.reject(rejection(status));await flush();o.resolve(fixtureOrder(api.s));await cycle;await flush();
    assertDenied(c,clock);c.destroy();
  });
  test(`R1-B01-F-${status} order denial fences concurrent recovery snapshot success`,async()=>{
    const {c,api,clock}=harness();const t=deferred(),o=deferred(),s=deferred();api.trackHook=()=>t;
    await c.show();await flush();api.orderHook=()=>o;const cycle=c.refresh();await flush();
    api.snapshotHook=()=>s;t.reject(new ApiError(422,'INVALID_CURSOR'));await flush();
    assert.ok(api.snapshotCount>=3,'a recovery snapshot and order detail are actually concurrent');
    o.reject(rejection(status));await cycle;await flush();s.resolve(api.s);await flush();
    assertDenied(c,clock);c.destroy();
  });
}

test('native delivery map leaves zoom ownership with its renderer',()=>{
  const fs=require('node:fs');
  const template=fs.readFileSync('build/miniprogram/pages/delivery-map/index.wxml','utf8');
  const map=template.match(/<map id="delivery-map"[\s\S]*?\/>/)?.[0];
  assert.ok(map);
  assert.doesNotMatch(map,/\s(?:scale|include-points)=/);
});
test('map camera stays put across position updates and explicit locate is one-shot',async()=>{
  const savedWx=globalThis.wx,savedPage=globalThis.Page;let template;const frames=[];
  globalThis.wx={request(){throw Error('No networking')},onNetworkStatusChange(){},offNetworkStatusChange(){},
    createMapContext:()=>({includePoints(args){frames.push(args)}})};
  globalThis.Page=o=>{template=o};
  const runtime=require('../build/miniprogram/services/runtime.js');
  const modulePath=require.resolve('../build/miniprogram/pages/delivery-map/index.js');delete require.cache[modulePath];require(modulePath);
  const p={...template,data:clone(template.data),setData(patch){Object.assign(this.data,patch)}};
  try{
    runtime.lifecycle.set(true);p.onLoad({orderId:'fixture-flight'});p.onShow();await flush();
    assert.equal(p.data.mapReady,true);const center=p.data.longitude;
    const actualView=p.controller.view();const drone=actualView.markers.find(m=>m.id===3);assert.ok(drone);
    let step=1;p.controller.view=()=>({...actualView,longitude:center+step*.001,
      markers:actualView.markers.map(m=>m.id===3?{...m,longitude:drone.longitude+step*.001}:m)});
    p.render();assert.equal(p.data.longitude,center);assert.equal(p.data.markers.find(m=>m.id===3).longitude,drone.longitude+.001);
    for(const event of [{type:'begin',causedBy:'gesture'},{type:'end',causedBy:'scale'},{type:'end',detail:{causedBy:'drag'}},{type:'end',detail:{causedBy:'gesture'}}]){
      p.manualCamera=false;p.region(event);assert.equal(p.manualCamera,true);
      p.render();assert.equal(p.data.longitude,center);assert.equal(frames.length,0);
    }
    p.manualCamera=false;p.region({type:'end',causedBy:'update'});assert.equal(p.manualCamera,false);
    p.locate();assert.equal(frames.length,1);
    assert.equal(p.data.longitude,center);step=2;p.render();assert.equal(p.data.longitude,center);assert.equal(frames.length,1);
    assert.equal(p.data.markers.find(m=>m.id===3).longitude,drone.longitude+.002);
  }finally{p.onHide();p.onUnload();runtime.lifecycle.set(true);globalThis.wx=savedWx;globalThis.Page=savedPage;}
});
