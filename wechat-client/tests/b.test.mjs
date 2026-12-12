import test from 'node:test';import assert from 'node:assert/strict';import {createRequire} from 'node:module';
import {harness,flush,result,deferred,page,clone,fixtureSnapshot,fixtureTrack,fixtureOrder,ApiError,FakeClock,HttpMapApi} from './helpers.mjs';
import {FixtureApi,DeliveryController} from './helpers.mjs';
const require=createRequire(import.meta.url);

async function nativePage(kind,action){
  const previousWx=globalThis.wx,previousPage=globalThis.Page,network=new Set(),mapFocus=[];let template;
  globalThis.wx={request(){throw Error('Offline test forbids native HTTP')},navigateTo(){},
    createSelectorQuery(){return {in(){return this},select(){return this},fields(){return this},exec(){}}},
    onNetworkStatusChange(fn){network.add(fn)},offNetworkStatusChange(fn){network.delete(fn)},createMapContext(){return {includePoints(options){mapFocus.push(options.points)}}}};
  globalThis.Page=options=>{template=options};
  const runtime=require('../build/miniprogram/services/runtime.js');
  const original={snapshot:runtime.api.snapshot,order:runtime.api.order,orders:runtime.api.orders,track:runtime.api.track};
  const path=require.resolve(`../build/miniprogram/pages/${kind}/index.js`);delete require.cache[path];require(path);
  const p={...template,data:clone(template.data),setData(data){Object.assign(this.data,data)}};
  try{runtime.lifecycle.set(true);runtime.session?.setIdentity('CLIENT_FIXTURE_USER');await action(p,runtime,network,mapFocus)}
  finally{p.onHide?.call(p);p.onUnload?.call(p);Object.assign(runtime.api,original);runtime.session?.setIdentity('CLIENT_FIXTURE_USER');
    runtime.lifecycle.set(true);globalThis.wx=previousWx;globalThis.Page=previousPage;}
}
function changedSnapshot(s,longitude){const next=clone(s);next.current_position.display_position.longitude=longitude;return next;}
function assertFocusFrame(points,{latitude,longitude}){
  assert.equal(points.length,2);
  assert.ok(points[0].latitude<latitude&&points[1].latitude>latitude);
  assert.ok(points[0].longitude<longitude&&points[1].longitude>longitude);
  assert.ok(Math.abs((points[0].latitude+points[1].latitude)/2-latitude)<1e-9);
  assert.ok(Math.abs((points[0].longitude+points[1].longitude)/2-longitude)<1e-9);
}

test('map focus uses the known store, pickup and drone coordinates without user location',async()=>{
  await nativePage('delivery-map',async(p,_runtime,_network,mapFocus)=>{
    p.onLoad({orderId:'fixture-flight'});p.onShow();await flush();
    assert.equal(p.data.canLocateDelivery,true);
    assert.equal(p.data.canLocatePickup,true);
    assert.equal(p.data.canShowHistory,true);
    p.locateStore();p.locatePickup();p.locate();
    assert.equal(mapFocus.length,3);
    [4,1,3].forEach((id,index)=>assertFocusFrame(mapFocus[index],p.data.markers.find(marker=>marker.id===id)));
    p.overview();
    const points=mapFocus.at(-1);
    const plotted=new Set(points.map(({latitude,longitude})=>`${latitude},${longitude}`));
    for(const {latitude,longitude} of p.data.mapPolylines.flatMap(line=>line.points)){
      assert.ok(plotted.has(`${latitude},${longitude}`));
    }
  });
});

test('pickup and held orders expose only the map actions supported by their state',async()=>{
  for(const id of ['fixture-station','fixture-night-dispatch','fixture-missing']){
    await nativePage('delivery-map',async(p,_runtime,_network,mapFocus)=>{
      p.onLoad({orderId:id});p.onShow();await flush();
      assert.equal(p.data.canLocateDelivery,false);
      assert.equal(p.data.canLocatePickup,id!=='fixture-missing');
      assert.equal(p.data.canShowHistory,id==='fixture-station');
      p.locate();
      assert.deepEqual(mapFocus,[]);
      if(id==='fixture-station'){
        p.locatePickup();
        assert.equal(mapFocus.length,1);
        assertFocusFrame(mapFocus[0],p.data.markers[0]);
        p.overview();
        assert.equal(mapFocus.length,2);
        assertFocusFrame(mapFocus[1],p.data.markers[0]);
      }
    });
  }
});

test('the night demo card identifies the held stage before opening details',async()=>{
  await nativePage('orders',async p=>{
    p.onLoad();p.onShow();await flush();
    const held=p.data.items.find(item=>item.id==='fixture-night-dispatch');
    assert.equal(held.demoTitle,'夜间配送演示');
    assert.equal(held.stage,'夜间配送暂缓');
  });
});

test('the order list applies the current WeChat text size each time it opens',async()=>{
  await nativePage('orders',async p=>{
    p.onLoad();
    globalThis.wx.getAppBaseInfo=()=>({fontSizeSetting:24});
    p.onShow();await flush();
    assert.equal(p.data.fontSize,24);
    assert.ok(p.data.items.some(item=>item.id==='fixture-journey'));
    globalThis.wx.getAppBaseInfo=()=>({fontSizeSetting:16});
    p.onShow();await flush();
    assert.equal(p.data.fontSize,16);
  });
});

test('one simulated order follows the route, confirms handover and replays with a fresh context',async()=>{
  await nativePage('delivery-map',async(p,runtime)=>{
    const clock=new FakeClock();
    clock.t=Date.now();
    const originalClock={...runtime.clock};
    Object.assign(runtime.clock,{now:clock.now,setTimeout:clock.setTimeout,clearTimeout:clock.clearTimeout});
    const orderId='fixture-journey';
    const act=action=>p.journeyCommand({currentTarget:{dataset:{action}}});
    try{
      p.onLoad({orderId});p.onShow();await flush();
      assert.equal(p.data.journeyAction,'start');
      assert.equal(p.data.routeSummary,null);
      act('confirm');await flush();
      assert.equal(p.controller.state.snapshot.delivery_task_status,'LOADED');
      act('start');await flush();
      const first=p.controller.state.snapshot;
      const eta=p.data.routeSummary.arrivalTime;
      const initialDistance=parseFloat(p.data.routeSummary.remainingDistance);
      assert.ok(eta);
      await clock.advance(18000);
      const moving=p.controller.state.snapshot;
      assert.equal(moving.order_id,orderId);
      assert.notDeepEqual(moving.current_position.display_position,first.current_position.display_position);
      assert.ok(parseFloat(p.data.routeSummary.remainingDistance)<initialDistance);
      assert.equal(p.data.routeSummary.arrivalTime,eta);
      assert.ok(p.data.polyline.length>0);
      await clock.advance(150000);
      assert.equal(p.controller.state.snapshot.order_status,'DELIVERING');
      assert.equal(p.data.journeyAction,'confirm');
      assert.equal(p.data.routeSummary,null);
      act('confirm');
      assert.deepEqual(p.data.mapPolylines,[]);
      assert.deepEqual(p.data.markers,[]);
      await flush();
      assert.equal(p.controller.state.snapshot.order_id,orderId);
      assert.equal(p.controller.state.snapshot.order_status,'READY_FOR_PICKUP');
      assert.deepEqual(p.data.markers.map(marker=>marker.id),[1]);
      assert.equal(p.data.journeyAction,'reset');
      p.history();await flush();
      assert.ok(p.data.polyline.length>0);
      const oldController=p.controller;
      act('reset');
      assert.deepEqual(p.data.mapPolylines,[]);
      await flush();
      assert.notEqual(p.controller,oldController);
      assert.equal(p.controller.state.snapshot.order_id,orderId);
      assert.notEqual(p.controller.state.snapshot.binding_generation,first.binding_generation);
      assert.equal(p.data.journeyAction,'start');
      assert.equal(p.data.routeSummary,null);
    }finally{
      p.onHide();
      Object.assign(runtime.clock,originalClock);
    }
  });
});

test('refresh recovery: a failed list refresh keeps the visible page and its usable cursor',async()=>{
  await nativePage('orders',async(p,runtime)=>{
    const first=fixtureOrder(fixtureSnapshot('page-one')),second=fixtureOrder(fixtureSnapshot('page-two'));
    const calls=[];
    runtime.api.orders=cursor=>{
      calls.push(cursor);
      if(calls.length===2)return {promise:Promise.reject(new ApiError(503,'UNAVAILABLE')),cancel(){}};
      return result(cursor?{items:[second],next_cursor:null}:{items:[first],next_cursor:'next'});
    };
    p.onLoad();p.onShow();await flush();
    await p.reload();assert.ok(p.data.error);assert.equal(p.data.hasMore,true);
    p.more();await flush();
    assert.deepEqual(calls,[undefined,undefined,'next']);
    assert.deepEqual(p.data.items.map(row=>row.id),['page-one','page-two']);
    await p.reload();assert.deepEqual(p.data.items.map(row=>row.id),['page-one']);
  });
});

test('refresh recovery: explicit refresh remounts a failed map while polling alone leaves the fallback stable',async()=>{
  await nativePage('delivery-map',async p=>{
    p.onLoad({orderId:'fixture-station'});p.onShow();await flush();
    p.mapError();await p.controller.refresh();await flush();
    assert.equal(p.data.mapReady,false);assert.ok(p.data.stationName);
    p.refresh();await flush();assert.equal(p.data.mapReady,true);
    assert.deepEqual(p.data.markers.map(m=>m.id),[1]);assert.deepEqual(p.data.polyline,[]);
  });
});

test('refresh recovery: expired samples without display coordinates do not promise a visible last position',async()=>{
  const {c,api}=harness();
  try{
    api.s.position_age_ms=30000;api.s.position_health='STALE';api.s.current_position.display_position=null;
    await c.show();await flush();
    assert.ok(c.view().markers.some(m=>m.id===1));assert.ok(!c.view().markers.some(m=>m.id===3));
    assert.equal(c.view().health,'位置坐标尚未就绪');
  }finally{c.destroy()}
});

test('tracking page preserves a break between two recorded segments when opening details',async()=>{
  await nativePage('delivery-map',async(p,runtime)=>{
    const track=fixtureTrack(fixtureSnapshot());
    track.items[2].connect_to_previous=false;
    track.items.slice(2).forEach(sample=>{sample.display_segment_id='after-break'});
    track.coverage.has_gaps_through_page=true;
    runtime.api.track=()=>result(track);
    p.onLoad({orderId:'fixture-flight'});p.onShow();await flush();
    p.history();
    assert.match(p.data.trackMessage,/缺口/);
    const points=track.items.map(({display_position:{latitude,longitude}})=>({latitude,longitude}));
    assert.deepEqual(p.data.polyline.map(line=>line.points),[points.slice(0,2),points.slice(2)]);
  });
});

test('B-F01-map-switch native session replacement clears A data and retires A success before B denial',async()=>{
  await nativePage('delivery-map',async(p,runtime)=>{
    runtime.session?.setIdentity('user-A');p.onLoad.call(p,{orderId:'fixture-flight'});p.onShow.call(p);await flush();
    assert.equal(p.data.mapReady,true);assert.equal(p.data.showDistrict,false);
    assert.equal(p.data.historyDetailsOpen,false);
    assert.ok(p.data.polyline.length);const initialLines=clone(p.data.polyline);
    p.history();assert.equal(p.data.historyDetailsOpen,true);assert.deepEqual(p.data.polyline,initialLines);
    p.toggleTools();assert.equal(p.data.toolsOpen,true);p.toggleMap();assert.equal(p.data.showDistrict,true);
    assert.equal(p.data.view3D,true);p.toggleView();assert.equal(p.data.view3D,false);
    p.markerTap({detail:{markerId:4}});
    assert.equal(p.data.place,'store');assert.equal(p.data.longitude,p.data.markers.find(m=>m.id===4).longitude);
    assert.match(p.data.demoStore.level,/7 栋 B 座/);
    p.zoomDistrict({currentTarget:{dataset:{step:1}}});
    assert.equal(p.data.scalePercent,120);
    p.toggleMap();
    assert.equal(p.data.place,'store');assert.equal(p.data.longitude,p.data.markers.find(m=>m.id===4).longitude);
    p.toggleMap();
    assert.equal(p.data.scalePercent,120);p.overview();assert.equal(p.data.scalePercent,100);
    p.markerTap({detail:{markerId:1}});
    assert.equal(p.data.place,'pickup');assert.equal(p.data.longitude,p.data.markers.find(m=>m.id===1).longitude);
    p.locateStore();
    p.zoomDistrict({currentTarget:{dataset:{step:-1}}});
    assert.equal(p.data.scalePercent,80);
    const old=deferred(),saved=clone(p.controller.state.snapshot);let user='A';
    runtime.api.snapshot=()=>user==='A'?old:{promise:Promise.reject(new ApiError(404,'RESOURCE_NOT_FOUND')),cancel(){}};
    const pending=p.controller.refresh();await flush();user='B';runtime.session?.setIdentity('user-B');
    assert.equal(p.data.demoStore,null);assert.equal(p.data.showDistrict,false);assert.equal(p.data.toolsOpen,false);assert.equal(p.data.scalePercent,100);
    assert.equal(p.data.historyDetailsOpen,false);
    assert.deepEqual(p.data.markers,[]);assert.equal(p.data.longitude,0);
    await flush();
    old.resolve(saved);await pending;await flush();
    assert.equal(p.data.mapReady,false);assert.deepEqual(p.data.markers,[]);assert.equal(p.controller.state.order,null);
    assert.equal(p.controller.state.network,'DENIED');
    assert.equal(p.data.demoStore,null);assert.equal(p.data.accessDenied,true);
  });
});
test('B-F01-list-switch native session replacement clears cached A orders and drops pending A list',async()=>{
  await nativePage('orders',async(p,runtime)=>{
    runtime.session?.setIdentity('user-A');p.onLoad.call(p);p.onShow.call(p);await flush();assert.ok(p.data.items.length);
    assert.equal(p.data.pickupCount,1);assert.equal(p.data.items[0].id,'fixture-station');
    const old=deferred();runtime.api.orders=()=>old;const pending=p.reload();await flush();
    const b=fixtureOrder(fixtureSnapshot('user-B-own-order'));runtime.api.orders=()=>result({items:[b],next_cursor:null});
    runtime.session?.setIdentity('user-B');assert.equal(p.data.pickupCount,0);
    await flush();old.resolve({items:[fixtureOrder(fixtureSnapshot('user-A-order'))],next_cursor:null});
    await pending;await flush();assert.deepEqual(p.data.items.map(o=>o.id),['user-B-own-order']);
  });
});
test('B-F01-cursor another-subject cursor rejection clears cached line; token refresh cannot clear the disable lock',async()=>{
  const {c,api,clock}=harness();let n=0;api.trackHook=()=>n++===0?result(page(api.s,1,2,true)):
    {promise:Promise.reject(new ApiError(422,'INVALID_CURSOR')),cancel(){}};
  await c.show();await flush();assert.equal(c.state.autoDisabled,true);assert.equal(c.view().polyline.length,0);
  const count=api.trackCount;api.s.track_context='different-signed-subject-token';await clock.advance(10000);
  assert.equal(api.trackCount,count);assert.equal(c.state.window,null);c.destroy();
  // This is a server-response fixture, not a claim of cryptographic/backend authorization testing.
  let token='user-A-session';const headers=[];const http=new HttpMapApi({get(url,h){headers.push(h.Authorization);
    return result({statusCode:422,data:{error:{code:'INVALID_CURSOR'}}})}},()=>({baseUrl:'https://example.invalid',token}));
  await assert.rejects(http.track('order-A',{cursor:'opaque-A-cursor',limit:100}).promise,e=>e.code==='INVALID_CURSOR');
  token='user-B-session';await assert.rejects(http.track('order-A',{cursor:'opaque-A-cursor',limit:100}).promise);
  assert.deepEqual(headers,['Bearer user-A-session','Bearer user-B-session']);
});

for(const reason of ['NO_EXECUTION','TRACK_CUTOFF_UNPROVEN'])test(`B-F04-${reason} unavailable snapshot removes previously rendered line but preserves station text`,async()=>{
  const {c,api}=harness();await c.show();await flush();assert.ok(c.view().polyline.length);
  api.s.track_availability='UNAVAILABLE';api.s.track_context=null;api.s.track_reason=reason;await c.refresh();await flush();
  assert.equal(c.state.window,null);assert.deepEqual(c.view().polyline,[]);assert.match(c.view().stationName,/取餐站/);
  assert.match(c.view().stage,/配送/);c.destroy();
});
test('B-F04-track-unavailable an unavailable next page removes already accepted pages',async()=>{
  const {c,api}=harness(),tail=deferred();let n=0;api.trackHook=()=>n++===0?result(page(api.s,1,2,true)):tail;
  await c.show();await flush();assert.ok(c.view().polyline.length);const p=fixtureTrack(api.s);p.availability='UNAVAILABLE';p.items=[];
  tail.resolve(p);await flush();assert.equal(c.state.window,null);assert.deepEqual(c.view().polyline,[]);assert.match(c.view().stationAddress,/测试地址/);c.destroy();
});
test('B-F08 every first, empty, recovery, continuation and explicit refresh request uses limit=100',async()=>{
  const {c,api,clock}=harness();let n=0;
  api.trackHook=()=>{n++;if(n===2)return {promise:Promise.reject(new ApiError(410,'TRACK_CURSOR_EXPIRED')),cancel(){}};
    const p=page(api.s,n,1,true);if(n===1)p.items=[];return result(p)};
  await c.show();await flush();await clock.advance(4000);await c.continueTrack();await c.retryTrack();await flush();
  const calls=api.calls.filter(x=>x[0]==='track');assert.ok(calls.length>=5);assert.ok(calls.every(x=>x[2].limit===100));c.destroy();
});
test('B-F09 advancing scan with repeated next_cursor stops without another page request',async()=>{
  const {c,api,clock}=harness();let n=0;api.trackHook=()=>{const p=page(api.s,++n,1,true);p.next_cursor='same-cursor';return result(p)};
  await c.show();await flush();assert.equal(api.trackCount,2);assert.equal(c.state.autoDisabled,true);assert.equal(c.state.window,null);
  await clock.advance(20000);assert.equal(api.trackCount,2);assert.deepEqual(c.view().polyline,[]);c.destroy();
});
test('B-F10 simultaneous station/current conversion failures do not create a point or fake map center',async()=>{
  const {c,api}=harness();api.s.markers.forEach(m=>{m.display_position=null;m.conversion.status='FAILED'});
  api.s.current_position.display_position=null;api.s.current_position.conversion.status='FAILED';api.s.track_availability='UNAVAILABLE';api.s.track_context=null;
  await c.show();await flush();assert.equal(c.view().mapReady,false);assert.deepEqual(c.view().markers,[]);assert.deepEqual(c.view().polyline,[]);
  assert.equal(c.view().latitude,0);assert.equal(c.view().longitude,0);assert.match(c.view().stage,/配送/);assert.match(c.view().stationName,/取餐站/);c.destroy();
});
for(const status of ['SUCCESS','PASSTHROUGH'])test(`B-F12-${status} LIVE_PROVIDER-labelled synthetic fixture draws without numerical accuracy claim`,async()=>{
  const {c,api}=harness({allowTestCoordinates:false});
  const decorate=item=>{item.conversion.status=status;item.conversion.verification_mode='LIVE_PROVIDER'};
  api.s.markers.forEach(decorate);decorate(api.s.current_position);
  api.trackHook=()=>{const p=fixtureTrack(api.s);p.items.forEach(decorate);return result(p)};
  await c.show();await flush();assert.equal(c.view().markers.length,3);assert.equal(c.view().polyline[0].points.length,4);
  assert.doesNotMatch(JSON.stringify(c.view()),/厘米|米级精度|精确落点|实测通过|真实腾讯/);c.destroy();
});

for(const completion of ['success','denied-error'])test(`B-F13-${completion} dynamic execution generation retires old page and replaces all old samples`,async()=>{
  const {c,api}=harness(),old=deferred(),saved=fixtureTrack(api.s);api.trackHook=()=>old;
  await c.show();await flush();api.s.execution_generation='2';api.s.current_position.execution_generation='2';
  api.s.current_position.sample_execution_watermark.execution_generation='2';api.s.current_position.display_position.longitude=114.09;
  api.trackHook=()=>{const p=fixtureTrack(api.s);p.processed_execution_watermark.execution_generation='2';return result(p)};
  await c.refresh();await flush();assert.equal(c.state.window,null);assert.equal(c.view().markers.find(m=>m.id===3).longitude,114.09);
  if(completion==='success')old.resolve(saved);else old.reject(new ApiError(401,'DENIED'));await flush();
  assert.equal(c.state.network,'ONLINE');assert.ok(c.state.window.items.every(s=>s.execution_generation==='2'));
  assert.equal(c.state.window.items.length,4);assert.ok(c.view().polyline.length);c.destroy();
});

for(const [suggestion,expected] of [[750,750],[undefined,2000],[0,2000],[NaN,2000]])test(`B-F15-interval-${String(suggestion)} suggestion/fallback is applied after completion`,async()=>{
  const {c,api,clock}=harness();api.s.recommended_poll_interval_ms=suggestion;await c.show();await flush();const count=api.snapshotCount;
  await clock.advance(expected-1);assert.equal(api.snapshotCount,count);await clock.advance(1);assert.equal(api.snapshotCount,count+1);c.destroy();
});
test('B-F15-peaks long requests have no overlap or queued bursts for snapshot/order/track categories',async()=>{
  const {c,api,clock}=harness();const active={snapshot:0,order:0,track:0},peaks={...active},queues={snapshot:[],order:[],track:[]};
  for(const category of Object.keys(active))api[category+'Hook']=()=>{const d=deferred();active[category]++;peaks[category]=Math.max(peaks[category],active[category]);
    queues[category].push(d);return {cancel(){},promise:d.promise.finally(()=>{active[category]--})}};
  const showing=c.show();await flush();for(let i=0;i<5;i++)void c.refresh();await clock.advance(15000);assert.equal(api.snapshotCount,1);
  queues.snapshot.shift().resolve(api.s);await flush();for(let i=0;i<5;i++)void c.refresh();await clock.advance(15000);
  assert.equal(api.calls.filter(x=>x[0]==='order').length,1);queues.order.shift().resolve(fixtureOrder(api.s));await showing;await flush();
  for(let i=0;i<5;i++)void c.loadTracks();await clock.advance(2000);assert.equal(queues.track.length,1);
  queues.snapshot.shift().resolve(api.s);await flush();queues.order.shift().resolve(fixtureOrder(api.s));await flush();
  queues.track.shift().resolve(fixtureTrack(api.s));await flush();assert.deepEqual(peaks,{snapshot:1,order:1,track:1});c.destroy();
});

for(const completion of ['success','error'])test(`B-F17-native-${completion} offline/online invalidates old network result before refreshing`,async()=>{
  await nativePage('delivery-map',async(p,runtime,network)=>{
    p.onLoad.call(p,{orderId:'fixture-flight'});p.onShow.call(p);await flush();const base=clone(p.controller.state.snapshot),old=deferred();
    runtime.api.snapshot=()=>old;const pending=p.controller.refresh();await flush();network.forEach(fn=>fn({isConnected:false}));await flush();
    runtime.api.snapshot=()=>result(changedSnapshot(base,114.222));network.forEach(fn=>fn({isConnected:true}));await flush();
    if(completion==='success')old.resolve(changedSnapshot(base,114.111));else old.reject(new ApiError(401,'DENIED'));
    await pending;await flush();assert.equal(p.controller.state.network,'ONLINE');assert.equal(p.data.markers.find(m=>m.id===3).longitude,114.222);
  });
});

for(const [status,code] of [[410,'TRACK_CURSOR_EXPIRED'],[409,'TRACK_BASELINE_UNAVAILABLE'],[409,'TRACK_BINDING_CHANGED'],
  [409,'TRACK_PROFILE_CHANGED'],[409,'TRACK_VISIBILITY_CHANGED'],[409,'TASK_BINDING_CHANGED']]){
  test(`B-F20-${code} error clears old pages, refreshes snapshot and never appends a new window to the old tail`,async()=>{
    const {c,api}=harness();let n=0;api.trackHook=()=>{n++;if(n===1)return result(page(api.s,1,2,true));
      if(n===2)return {promise:Promise.reject(new ApiError(status,code)),cancel(){}};
      const p=fixtureTrack(api.s);p.items.forEach(s=>s.display_position.longitude+=0.05);return result(p)};
    await c.show();await flush();assert.equal(api.trackCount,3);assert.ok(api.snapshotCount>=2);assert.equal(c.state.window.items.length,4);
    assert.ok(c.state.window.items.every(s=>s.display_position.longitude>114.1));assert.equal(c.state.batchUsed,3);c.destroy();
  });
}
test('B-F20-baseline-unavailable recovery snapshot without trusted cutoff stays station-only without old history',async()=>{
  const {c,api}=harness();let n=0;api.trackHook=()=>{n++;if(n===1)return result(page(api.s,1,2,true));
    api.s.track_availability='UNAVAILABLE';api.s.track_context=null;api.s.track_reason='TRACK_CUTOFF_UNPROVEN';
    return {promise:Promise.reject(new ApiError(409,'TRACK_BASELINE_UNAVAILABLE')),cancel(){}}};
  await c.show();await flush();assert.equal(api.trackCount,2);assert.equal(c.state.window,null);assert.deepEqual(c.view().polyline,[]);
  assert.match(c.view().stationName,/取餐站/);c.destroy();
});
test('B-F24 page-level false display summary retains legal segments but never promises full-flight coverage',async()=>{
  const {c,api}=harness();api.trackHook=()=>{const p=page(api.s,1,5,false);p.items[2].display_position=null;p.items[2].conversion.status='FAILED';
    p.items[3].connect_to_previous=false;p.items[3].display_segment_id='second';p.items[4].display_segment_id='second';
    p.gaps=[{from_sample_seq:'3',through_sample_seq:'3',reason:'COORDINATE_CONVERSION_UNAVAILABLE'}];
    p.coverage.display_coordinates_available=false;p.coverage.full_flight_coverage='NOT_PROVEN';return result(p)};
  await c.show();await flush();assert.deepEqual(c.view().polyline.map(l=>l.points.length),[2,2]);assert.equal(c.view().canContinue,false);
  assert.match(c.view().trackMessage,/缺口/);assert.doesNotMatch(JSON.stringify(c.view()),/完整飞行|全部航程|精度保证/);c.destroy();
});
for(const sync of ['IN_SYNC','SYNCING','RECONCILING'])test(`B-F25-${sync} missing station coordinates/current position keeps text without inferring pause/offline`,async()=>{
  const {c,api}=harness();api.s.sync_state=sync;api.s.current_position=null;api.s.position_health='UNAVAILABLE';api.s.position_age_ms=null;
  api.s.observation_health='UNKNOWN';api.s.markers.forEach(m=>{m.display_position=null;m.conversion.status='UNAVAILABLE'});
  api.s.track_availability='UNAVAILABLE';api.s.track_context=null;await c.show();await flush();
  assert.equal(c.view().mapReady,false);assert.deepEqual(c.view().markers,[]);assert.match(c.view().stationName,/取餐站/);
  assert.match(c.view().stationAddress,/测试地址/);assert.match(c.view().stage,/配送/);assert.doesNotMatch(JSON.stringify(c.view()),/暂停|设备离线/);c.destroy();
});
test('B-F25-stale missing static coordinates plus expired current position and UNKNOWN does not invent a station point or pause',async()=>{
  const {c,api}=harness();api.s.markers.forEach(m=>{m.display_position=null;m.conversion.status='UNAVAILABLE'});
  api.s.position_health='STALE';api.s.position_age_ms=15000;api.s.observation_health='UNKNOWN';
  await c.show();await flush();assert.deepEqual(c.view().markers.map(m=>m.id),[3]);assert.match(c.view().health,/更新延迟/);
  assert.match(c.view().markers[0].callout.content,/最后记录/);assert.match(c.view().stationName,/取餐站/);
  assert.doesNotMatch(JSON.stringify(c.view()),/暂停|设备离线/);c.destroy();
});
for(const resource of ['snapshot','order','track'])for(const completion of ['success','error']){
  test(`B-F17-${resource}-${completion} offline retirement covers every in-flight resource without resetting page budget`,async()=>{
    const {c,api,clock}=harness(),old=deferred(),saved=clone(api.s);api[resource+'Hook']=()=>old;
    const pending=c.show();await flush();c.networkChanged(false);const count=api.calls.length,budget=c.state.batchUsed;
    await clock.advance(9000);assert.equal(api.calls.length,count);assert.equal(c.state.network,'OFFLINE');
    api.snapshotHook=null;api.orderHook=null;api.trackHook=null;api.s.current_position.display_position.longitude=114.081;
    c.networkChanged(true);await flush();assert.equal(api.calls[count][0],'snapshot');
    const expected=clone(c.view());
    if(completion==='success')old.resolve(resource==='snapshot'?saved:resource==='order'?fixtureOrder(saved):fixtureTrack(saved));
    else old.reject(new ApiError(403,'DENIED'));
    await pending;await flush();assert.deepEqual(c.view(),expected);assert.equal(c.state.network,'ONLINE');
    assert.ok(c.state.batchUsed>=budget);c.destroy();
  });
}
test('B-F01-same-identity a token refresh or repeated identity notification cannot unlock a denied page',async()=>{
  await nativePage('delivery-map',async(p,runtime)=>{
    p.onLoad.call(p,{orderId:'fixture-flight'});p.onShow.call(p);await flush();let requests=0;
    runtime.api.snapshot=()=>{requests++;return {promise:Promise.reject(new ApiError(401,'DENIED')),cancel(){}}};
    await p.controller.refresh();await flush();const n=requests;
    runtime.session.setIdentity(runtime.session.identity);await p.controller.refresh();await p.controller.retryTrack();await flush();
    assert.equal(requests,n);assert.equal(p.controller.state.network,'DENIED');assert.equal(p.data.mapReady,false);
  });
});
for(const id of ['fixture-flight','fixture-arrived','fixture-station','fixture-missing'])test(`B-UI-offline-${id} fixture structure smoke check, not native preview acceptance`,async()=>{
  const clock=new FakeClock(),api=new FixtureApi(clock),c=new DeliveryController(id,api,clock,()=>{},
    {pollFallbackMs:2000,trackRefreshMs:10000,allowTestCoordinates:true});
  await c.show();await flush();assert.match(c.view().stationName,/取餐站/);
  if(id==='fixture-flight'){assert.ok(c.view().markers.some(m=>m.id===3));assert.ok(c.view().polyline.length);}
  if(id==='fixture-arrived')assert.equal(c.view().stage,'已到站，等待交接');
  if(id==='fixture-station'){assert.equal(c.view().historyExpanded,false);assert.deepEqual(c.view().markers.map(m=>m.id),[1]);assert.equal(c.state.follow,false);}
  if(id==='fixture-missing'){assert.equal(c.view().mapReady,false);assert.deepEqual(c.view().markers,[]);}
  c.destroy();
});
