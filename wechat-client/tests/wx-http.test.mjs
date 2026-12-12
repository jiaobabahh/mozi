import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {flush,FakeClock,fixtureSnapshot,fixtureOrder,fixtureTrack,clone,ApiError,DeliveryController,page as trackPage} from './helpers.mjs';
const require=createRequire(import.meta.url);
const {HttpMapApi,allowedOrigin}=require('../build/miniprogram/services/http.js');
const origin='http://127.0.0.1:18080';
// These are arbitrary local test strings, never a server session or real wx.request evidence.
const sampleCredential=n=>'offline-only-'+n;
async function runtimeHarness(action){
  const previous={wx:globalThis.wx,Page:globalThis.Page};
  const calls=[],clipboard=[],network=new Set();let platform='devtools',env='develop';
  let respond=()=>{};
  globalThis.wx={getDeviceInfo:()=>({platform}),getAccountInfoSync:()=>({miniProgram:{envVersion:env}}),
    getClipboardData:options=>clipboard.push(options),
    request(options){const call={options,aborted:false};calls.push(call);respond(call);return {abort(){call.aborted=true}}},
    navigateTo(){},onNetworkStatusChange:fn=>network.add(fn),offNetworkStatusChange:fn=>network.delete(fn),
    createMapContext:()=>({includePoints(){}})};
  const module=require.resolve('../build/miniprogram/services/runtime.js');delete require.cache[module];
  const runtime=require(module),clock=new FakeClock();Object.assign(runtime.clock,{now:clock.now,setTimeout:clock.setTimeout,clearTimeout:clock.clearTimeout});
  async function inject(identity='customer-a',token=sampleCredential('a')){
    const promise=runtime.developmentBridge.importSessionFromClipboard(identity);const reader=clipboard.shift();
    assert.ok(reader,'clipboard read must be explicitly requested');reader.success({data:token});assert.equal(await promise,true);await flush();
  }
  function page(kind){let definition;globalThis.Page=x=>{definition=x};const f=require.resolve(`../build/miniprogram/pages/${kind}/index.js`);delete require.cache[f];require(f);
    return {...definition,data:clone(definition.data),patches:[],setData(patch){this.patches.push(clone(patch));Object.assign(this.data,patch)}}}
  try{await action({runtime,clock,calls,clipboard,inject,page,respond:fn=>{respond=fn},setPlatform:v=>{platform=v},setEnv:v=>{env=v}})}
  finally{runtime.lifecycle.set(false);globalThis.wx=previous.wx;globalThis.Page=previous.Page}
}

test('WXH01 origin permission accepts only HTTPS origins or the explicit exact loopback origin',()=>{
  assert.equal(allowedOrigin({baseUrl:'https://example.invalid'}),true);
  assert.equal(allowedOrigin({baseUrl:origin}),false);
  assert.equal(allowedOrigin({baseUrl:origin,allowLoopbackHttp:true}),true);
  for(const baseUrl of ['http://localhost:18080','http://127.0.0.2:18080','http://127.0.0.1:18081','http://127.0.0.1',
    'http://127.0.0.1:18080/','http://127.0.0.1:18080.evil','http://127.0.0.1:18080@evil.invalid','http://[::1]:18080',
    'http://2130706433:18080','http://127.1:18080','HTTP://127.0.0.1:18080','http://127.0.0.1:18080?x',
    'https://user:pass@example.invalid','https://example.invalid/path','https://example.invalid#x'])
    assert.equal(allowedOrigin({baseUrl,allowLoopbackHttp:true}),false,baseUrl);
});

test('WXH02 default FIXTURE, explicit devtools+develop gate, independent HTTP coordinate permission and fallback',async()=>{
  await runtimeHarness(async h=>{
    const b=h.runtime.developmentBridge;assert.equal(b.status().mode,'FIXTURE');await h.runtime.api.orders().promise;assert.equal(h.calls.length,0);
    h.setPlatform('android');assert.equal(b.enableLoopback(),false);h.setPlatform('devtools');h.setEnv('release');assert.equal(b.enableLoopback(),false);h.setEnv('develop');
    assert.equal(b.enableLoopback(),true);assert.equal(b.status().allowTestCoordinates,false);assert.equal(h.runtime.session.identity,null);
    assert.equal(b.authorizeTestCoordinates(true),true);assert.equal(b.status().allowTestCoordinates,true);
    await h.inject();assert.equal(h.runtime.session.identity,'customer-a');
    assert.equal(b.useFixture(),true);assert.equal(h.runtime.session.identity,'CLIENT_FIXTURE_USER');assert.equal(b.status().sessionConfigured,false);
    await h.runtime.api.orders().promise;assert.equal(h.calls.length,0);
  });
});

test('WXH03 clipboard import cannot revive a retired mode/session and exposes no credential value',async()=>{
  await runtimeHarness(async h=>{
    const b=h.runtime.developmentBridge;b.enableLoopback();const stale=b.importSessionFromClipboard('customer-a');
    const reader=h.clipboard.shift();b.useFixture();reader.success({data:sampleCredential('stale')});assert.equal(await stale,false);
    b.enableLoopback();await h.inject();assert.ok(!JSON.stringify(b.status()).includes(sampleCredential('a')));
    const old=b.importSessionFromClipboard('customer-a'),first=h.clipboard.shift();const fresh=b.importSessionFromClipboard('customer-b'),second=h.clipboard.shift();
    second.success({data:sampleCredential('b')});assert.equal(await fresh,true);first.success({data:sampleCredential('old')});assert.equal(await old,false);
    assert.equal(h.runtime.session.identity,'customer-b');b.clearSession();assert.equal(h.runtime.session.identity,null);
  });
});

test('WXH04 wx.request adapter forwards GET Authorization and sanitized errors; abort and synchronous failure are mapped',async()=>{
  await runtimeHarness(async h=>{
    h.runtime.developmentBridge.enableLoopback();await h.inject();
    const request=h.runtime.api.snapshot('order/a');assert.equal(h.calls.length,1);
    const q=h.calls[0];assert.equal(q.options.url,origin+'/api/v1/orders/order%2Fa/map-snapshot');assert.equal(q.options.method,'GET');
    assert.equal(q.options.header.Authorization,'Bearer '+sampleCredential('a'));assert.equal(q.options.header['Cache-Control'],'no-store');assert.equal(q.options.dataType,'json');
    assert.ok(!q.options.url.includes(sampleCredential('a')));request.cancel();assert.equal(q.aborted,true);
    q.options.success({statusCode:200,data:fixtureSnapshot('order/a')});assert.equal((await request.promise).order_id,'order/a');
    const invalid=h.runtime.api.snapshot('a');h.calls.at(-1).options.success({statusCode:200,data:'not-json-and-private'});
    await assert.rejects(invalid.promise,e=>e.code==='INVALID_RESPONSE'&&!e.message.includes('private'));
    const failed=h.runtime.api.snapshot('a');h.calls.at(-1).options.fail({errMsg:'sensitive-native-details'});
    await assert.rejects(failed.promise,e=>e.code==='NETWORK_UNAVAILABLE'&&!e.message.includes('sensitive'));
    h.respond(()=>{throw Error('private-transport-details')});await assert.rejects(h.runtime.api.snapshot('a').promise,e=>e.code==='NETWORK_UNAVAILABLE');
  });
});

for(const [status,code]of [[401,'SESSION_INVALID'],[403,'FORBIDDEN'],[404,'NOT_FOUND'],[422,'INVALID_CURSOR'],[422,'VALIDATION_ERROR'],[409,'TRACK_VISIBILITY_CHANGED'],[410,'TRACK_CURSOR_EXPIRED'],[307,'HTTP_ERROR']]){
  test(`WXH05-${status}-${code} response maps status/code without retrying or logging private body`,async()=>{
    await runtimeHarness(async h=>{
      h.runtime.developmentBridge.enableLoopback();await h.inject();const request=h.runtime.api.track('a',{limit:100,cursor:'opaque-cursor'});
      h.calls[0].options.success({statusCode:status,data:status===307?{}:{error:{code,message:'private-details'}}});
      await assert.rejects(request.promise,e=>e.status===status&&e.code===code&&!e.message.includes('private-details'));
      assert.equal(h.calls.length,1);assert.match(h.calls[0].options.url,/limit=100/);
    });
  });
}

test('WXH06 runtime rechecks platform before transport and refuses loopback after environment change',async()=>{
  await runtimeHarness(async h=>{h.runtime.developmentBridge.enableLoopback();await h.inject();h.setPlatform('ios');
    await assert.rejects(h.runtime.api.orders().promise,e=>e.code==='ENDPOINT_NOT_ALLOWED');assert.equal(h.calls.length,0);
  });
});

for(const completion of ['success','denied','network']){
  test(`WXH07-${completion} list identity replacement retires old success/catch/finally over mocked platform transport`,async()=>{
    await runtimeHarness(async h=>{
      h.runtime.developmentBridge.enableLoopback();await h.inject();const page=h.page('orders');page.onLoad();page.onShow();await flush();
      const old=h.calls[0];await h.inject('customer-b',sampleCredential('b'));const fresh=h.calls.at(-1);
      const s=fixtureSnapshot('new-order');fresh.options.success({statusCode:200,data:{items:[fixtureOrder(s)],next_cursor:null}});await flush();
      const state=clone(page.data),patches=page.patches.length;
      if(completion==='success')old.options.success({statusCode:200,data:{items:[fixtureOrder(fixtureSnapshot('old-order'))],next_cursor:null}});
      else if(completion==='denied')old.options.success({statusCode:403,data:{error:{code:'FORBIDDEN'}}});else old.options.fail();await flush();
      assert.deepEqual(page.data,state);assert.equal(page.patches.length,patches);assert.equal(page.data.items[0].id,'new-order');assert.equal(page.denied,false);
      page.onUnload();
    });
  });
}

test('WXH08 list denial survives same-identity credential/policy changes and lifecycle; real identity resets',async()=>{
  await runtimeHarness(async h=>{
    const b=h.runtime.developmentBridge;b.enableLoopback();await h.inject();const page=h.page('orders');page.onLoad();page.onShow();
    h.calls[0].options.success({statusCode:401,data:{error:{code:'SESSION_INVALID'}}});await flush();assert.equal(page.denied,true);
    const n=h.calls.length;await h.inject('customer-a',sampleCredential('renewed'));b.authorizeTestCoordinates(true);b.enableLoopback();page.onHide();page.onShow();h.runtime.lifecycle.set(false);h.runtime.lifecycle.set(true);await flush();
    assert.equal(page.denied,true);assert.deepEqual(page.data.items,[]);assert.equal(h.calls.length,n);
    await h.inject('customer-b',sampleCredential('b'));assert.equal(page.denied,false);assert.equal(h.calls.length,n+1);page.onUnload();
  });
});

for(const completion of ['success','denied','network']){
  test(`WXH09-${completion} map same-identity credential rotation retires old callbacks and preserves page budget`,async()=>{
    await runtimeHarness(async h=>{
      h.runtime.developmentBridge.enableLoopback();await h.inject();const page=h.page('delivery-map');page.onLoad({orderId:'a'});page.onShow();await flush();
      const old=h.calls[0];page.controller.state.batchUsed=3;await h.inject('customer-a',sampleCredential('renewed'));const fresh=h.calls.at(-1);assert.notEqual(fresh,old);
      assert.equal(page.controller.state.batchUsed,3);assert.equal(page.controller.state.snapshot,null);
      fresh.options.success({statusCode:200,data:fixtureSnapshot('a',h.clock.now())});await flush();
      const patches=page.patches.length;
      if(completion==='success')old.options.success({statusCode:200,data:fixtureSnapshot('old-order',h.clock.now())});
      else if(completion==='denied')old.options.success({statusCode:403,data:{error:{code:'FORBIDDEN'}}});else old.options.fail();await flush();
      assert.equal(page.patches.length,patches);assert.equal(page.controller.state.snapshot.order_id,'a');assert.equal(page.controller.debug.denied,false);
      page.onUnload();assert.equal(h.clock.timers.size,0);
    });
  });
}

test('WXH10 map denial and INVALID_CURSOR stop locks survive credential/coordinate refresh',async()=>{
  await runtimeHarness(async h=>{
    const b=h.runtime.developmentBridge;b.enableLoopback();await h.inject();const page=h.page('delivery-map');page.onLoad({orderId:'a'});page.onShow();
    h.calls[0].options.success({statusCode:403,data:{error:{code:'FORBIDDEN'}}});await flush();assert.equal(page.controller.debug.denied,true);
    const n=h.calls.length;await h.inject('customer-a',sampleCredential('renewed'));b.authorizeTestCoordinates(true);h.runtime.lifecycle.set(false);h.runtime.lifecycle.set(true);await h.clock.advance(30000);
    assert.equal(h.calls.length,n);assert.equal(page.controller.state.network,'DENIED');assert.deepEqual(page.data.markers,[]);assert.deepEqual(page.data.polyline,[]);
    await h.inject('customer-b',sampleCredential('b'));assert.equal(page.controller.debug.denied,false);assert.equal(h.calls.length,n+1);page.onUnload();
    const {c,api}=await import('./helpers.mjs').then(x=>x.harness());api.trackHook=()=>({promise:Promise.reject(new ApiError(422,'INVALID_CURSOR')),cancel(){}});
    await c.show();await flush();assert.equal(c.state.autoDisabled,true);const used=c.state.batchUsed;await c.invalidateAuthorization();await flush();
    assert.equal(c.state.autoDisabled,true);assert.equal(c.debug.invalidCursorUsed,true);assert.equal(c.state.batchUsed,used);c.destroy();
  });
});

test('WXH11 credential refresh after station-only never restores aircraft following or uncleared history',async()=>{
  const {harness,result}=await import('./helpers.mjs');const {c,api,clock}=harness();
  const s=api.s;s.tracking_mode='STATION_ONLY';s.execution_id=null;s.execution_stream_id=null;s.execution_generation=null;s.current_position=null;
  s.track_availability='UNAVAILABLE';await c.show();await flush();assert.equal(c.state.follow,false);assert.deepEqual(c.view().markers.map(x=>x.id),[1]);
  await c.invalidateAuthorization();await flush();assert.equal(c.state.follow,false);assert.equal(c.state.snapshot.tracking_mode,'STATION_ONLY');assert.deepEqual(c.view().markers.map(x=>x.id),[1]);assert.deepEqual(c.view().polyline,[]);c.destroy();assert.equal(clock.timers.size,0);
});

test('WXH12 HTTP page chain stops at three limit=100 calls; snapshot polls and credential rotation grant no new budget',async()=>{
  await runtimeHarness(async h=>{
    h.runtime.developmentBridge.enableLoopback();await h.inject();let tracks=0;const s=fixtureSnapshot('a',h.clock.now());
    h.respond(({options:o})=>{let data;
      if(o.url.includes('/map-track')){assert.match(o.url,/limit=100/);data=trackPage(s,++tracks,1,true)}
      else data=o.url.endsWith('/map-snapshot')?s:fixtureOrder(s);
      o.success({statusCode:200,data:clone(data)});
    });
    const page=h.page('delivery-map');page.onLoad({orderId:'a'});page.onShow();await flush();
    assert.equal(tracks,3);assert.equal(page.controller.state.batchUsed,3);assert.equal(page.controller.state.window.items.length,3);
    await page.controller.refresh();await h.inject('customer-a',sampleCredential('renewed'));await flush();
    assert.equal(tracks,3);assert.equal(page.controller.state.batchUsed,3);assert.equal(page.controller.state.window,null);
    page.more();await flush();assert.equal(tracks,6);page.onUnload();
  });
});

for(const code of ['INVALID_CURSOR','VALIDATION_ERROR']){
  test(`WXH13-${code} HTTP errors obey automatic rebuild allowance across token and coordinate changes`,async()=>{
    await runtimeHarness(async h=>{
      h.runtime.developmentBridge.enableLoopback();await h.inject();const s=fixtureSnapshot('a',h.clock.now());let tracks=0;
      h.respond(({options:o})=>{
        if(o.url.includes('/map-track')){tracks++;o.success({statusCode:422,data:{error:{code}}})}
        else o.success({statusCode:200,data:clone(o.url.endsWith('/map-snapshot')?s:fixtureOrder(s))});
      });
      const page=h.page('delivery-map');page.onLoad({orderId:'a'});page.onShow();await flush();assert.equal(tracks,code==='INVALID_CURSOR'?2:1);
      assert.equal(page.controller.state.autoDisabled,true);const budget=page.controller.state.batchUsed;
      await h.inject('customer-a',sampleCredential('renewed'));h.runtime.developmentBridge.authorizeTestCoordinates(true);await h.clock.advance(10000);
      assert.equal(page.controller.state.autoDisabled,true);assert.equal(page.controller.state.batchUsed,budget);assert.equal(tracks,code==='INVALID_CURSOR'?2:1);page.onUnload();
    });
  });
}

for(const [status,code]of [[409,'TRACK_VISIBILITY_CHANGED'],[410,'TRACK_CURSOR_EXPIRED']]){
  for(const baselineResult of ['success','failure']){
    test(`WXH14-${status}-${baselineResult} established old drawing clears before held baseline and never mixes recovery points`,async t=>{
      await runtimeHarness(async h=>{
        h.runtime.developmentBridge.enableLoopback();h.runtime.developmentBridge.authorizeTestCoordinates(true);await h.inject();
        const s=fixtureSnapshot('a',h.clock.now()),fresh=clone(s);fresh.track_context='new-window-context';
        const oldPage=trackPage(s,1,2,true),newPage=trackPage(fresh,10,2,true);
        oldPage.items.forEach((x,i)=>{x.display_position.longitude=115.101+i/1000});
        newPage.items.forEach((x,i)=>{x.display_position.longitude=116.201+i/1000});
        const sequence=[],trace=[];let snapshots=0,tracks=0,oldContinuation,newBaseline,newTrack,page;
        const points=lines=>lines.flatMap(line=>line.points.map(point=>point.longitude));
        function record(stage){trace.push({stage,request_order:[...sequence],batch_used:page.controller.state.batchUsed,
          window_longitudes:page.controller.state.window?.items.map(x=>x.display_position.longitude)??null,
          controller_polyline:points(page.controller.view().polyline),rendered_polyline:points(page.data.polyline)});}
        h.respond(({options:o})=>{
          const category=o.url.includes('/map-track')?'TRACK':o.url.endsWith('/map-snapshot')?'SNAPSHOT':'ORDER';sequence.push(category);
          if(category==='TRACK'){
            assert.match(o.url,/limit=100/);tracks++;
            if(tracks===1)o.success({statusCode:200,data:clone(oldPage)});else if(tracks===2)oldContinuation=o;else newTrack=o;
          }else if(category==='SNAPSHOT'){
            snapshots++;if(snapshots===2)newBaseline=o;else o.success({statusCode:200,data:clone(snapshots===1?s:fresh)});
          }else o.success({statusCode:200,data:fixtureOrder(s)});
        });
        page=h.page('delivery-map');
        try{
          page.onLoad({orderId:'a'});page.onShow();await flush();record('OLD_WINDOW_ESTABLISHED');
          assert.deepEqual(sequence,['SNAPSHOT','ORDER','TRACK','TRACK']);assert.deepEqual(points(page.data.polyline),[115.101,115.102]);
          assert.equal(page.controller.state.window.items.length,2);assert.ok(oldContinuation);
          oldContinuation.success({statusCode:status,data:{error:{code}}});await flush();record('ERROR_BASELINE_HELD');
          assert.deepEqual(sequence,['SNAPSHOT','ORDER','TRACK','TRACK','SNAPSHOT']);assert.ok(newBaseline);assert.equal(tracks,2);
          assert.equal(page.controller.state.window,null);assert.deepEqual(page.controller.view().polyline,[]);
          assert.deepEqual(page.data.polyline,[],'rendered old polyline must clear while baseline promise is pending');
          await h.clock.advance(100);record('STILL_WAITING_FOR_BASELINE');assert.equal(tracks,2);assert.deepEqual(page.data.polyline,[]);
          if(baselineResult==='failure'){
            newBaseline.fail();await flush();record('BASELINE_FAILED');assert.equal(tracks,2);
            assert.equal(page.controller.state.window,null);assert.deepEqual(page.data.polyline,[]);
            await h.clock.advance(100);record('AFTER_BASELINE_FAILURE');assert.equal(tracks,2);assert.deepEqual(page.data.polyline,[]);
          }else{
            newBaseline.success({statusCode:200,data:clone(fresh)});await flush();record('FRESH_BASELINE_THEN_NEW_TRACK_PENDING');
            assert.deepEqual(sequence,['SNAPSHOT','ORDER','TRACK','TRACK','SNAPSHOT','TRACK']);assert.ok(newTrack);
            assert.equal(page.controller.state.batchUsed,3);assert.equal(page.controller.state.window,null);assert.deepEqual(page.data.polyline,[]);
            newTrack.success({statusCode:200,data:clone(newPage)});await flush();record('NEW_WINDOW_COMMITTED');
            assert.deepEqual(page.controller.state.window.items.map(x=>x.display_position.longitude),[116.201,116.202]);
            assert.deepEqual(points(page.data.polyline),[116.201,116.202]);assert.ok(!points(page.data.polyline).some(x=>x<116));
            assert.equal(page.controller.state.batchUsed,3);assert.equal(tracks,3);assert.equal(page.controller.state.window.hasMore,true);
            await page.controller.refresh();await flush();record('ORDINARY_REFRESH_BUDGET_UNCHANGED');assert.equal(tracks,3);assert.equal(page.controller.state.batchUsed,3);
          }
        }finally{t.diagnostic('WXH14_TRACE '+JSON.stringify({status,baselineResult,trace}));page.onUnload();}
      });
    });
  }
}

for(const completion of ['success','failure']){
  test(`WXH15-${completion} background retires transport; resume first snapshot owns state and timers`,async()=>{
    await runtimeHarness(async h=>{
      h.runtime.developmentBridge.enableLoopback();await h.inject();const page=h.page('delivery-map');page.onLoad({orderId:'a'});page.onShow();const old=h.calls[0];
      h.runtime.lifecycle.set(false);assert.equal(h.clock.timers.size,0);const count=h.calls.length;await h.clock.advance(30000);assert.equal(h.calls.length,count);
      h.runtime.lifecycle.set(true);const current=h.calls.at(-1);assert.notEqual(old,current);assert.ok(current.options.url.endsWith('/map-snapshot'));
      current.options.success({statusCode:200,data:fixtureSnapshot('a',h.clock.now())});await flush();const patches=page.patches.length;
      if(completion==='success')old.options.success({statusCode:200,data:fixtureSnapshot('old',h.clock.now())});else old.options.fail();await flush();
      assert.equal(page.patches.length,patches);assert.equal(page.controller.state.snapshot.order_id,'a');page.onUnload();assert.equal(h.clock.timers.size,0);
    });
  });
}

for(const casing of ['X-MOZI-Request-ID','x-mozi-request-id','x-MoZi-ReQuEsT-iD']){
  test(`WXH16-${casing} request IDs are fresh and response echo is read case-insensitively`,async()=>{
    await runtimeHarness(async h=>{
      h.runtime.developmentBridge.enableLoopback();await h.inject();h.runtime.developmentBridge.clearRequestRecords();
      const ids=[];
      for(let i=0;i<2;i++){
        const request=h.runtime.api.track('private-order-label',{context:'private-context',cursor:'private-cursor',limit:100});
        const call=h.calls.at(-1),id=call.options.header['X-MOZI-Request-ID'];ids.push(id);
        assert.match(id,/^mozi-[0-9a-f]{32}-[0-9a-z]+$/);assert.ok(!id.includes('private'));assert.ok(!id.includes('customer'));
        assert.ok(!id.includes(sampleCredential('a')));
        call.options.success({statusCode:200,data:fixtureTrack(fixtureSnapshot()),header:{[casing]:id}});await request.promise;
      }
      assert.equal(new Set(ids).size,2);const records=h.runtime.developmentBridge.requestRecords();
      assert.deepEqual(records.map(x=>x.outcome),['STARTED','SUCCESS','STARTED','SUCCESS']);
      const done=records.filter(x=>x.outcome==='SUCCESS');assert.ok(done.every(x=>x.correlation==='MATCHED'&&x.interface_kind==='TRACK'&&x.status===200));
      assert.deepEqual(done.map(x=>x.request_id),ids);
      for(const forbidden of ['private-order-label','private-context','private-cursor',sampleCredential('a'),'Authorization','display_position'])
        assert.ok(!JSON.stringify(records).includes(forbidden));
      assert.deepEqual(Object.keys(records[0]).sort(),['cancel_requested','correlation','interface_kind','outcome','request_id','status']);
    });
  });
}

for(const scenario of ['missing','mismatch','invalid','duplicate']){
  test(`WXH17-${scenario} echo is explicitly unlinked and echoed private values are never recorded`,async()=>{
    await runtimeHarness(async h=>{
      h.runtime.developmentBridge.enableLoopback();await h.inject();h.runtime.developmentBridge.clearRequestRecords();
      const request=h.runtime.api.snapshot('private-order');const o=h.calls[0].options,id=o.header['X-MOZI-Request-ID'];
      const header=scenario==='missing'?undefined:scenario==='mismatch'?{'X-MOZI-Request-ID':'private-echo-value'}:
        scenario==='invalid'?{'X-MOZI-Request-ID':['private-echo-value']}:{'X-MOZI-Request-ID':id,'x-mozi-request-id':'private-echo-value'};
      o.success({statusCode:200,data:fixtureSnapshot(),header});await request.promise;
      const event=h.runtime.developmentBridge.requestRecords().at(-1);
      assert.equal(event.correlation,scenario==='missing'?'UNLINKED_MISSING':scenario==='mismatch'?'UNLINKED_MISMATCH':'UNLINKED_INVALID');
      assert.equal(event.request_id,id);assert.equal(event.interface_kind,'SNAPSHOT');assert.ok(!JSON.stringify(event).includes('private-echo-value'));
    });
  });
}

test('WXH18 HTTP failure response keeps status and correlation separate from business acceptance',async()=>{
  await runtimeHarness(async h=>{
    h.runtime.developmentBridge.enableLoopback();await h.inject();h.runtime.developmentBridge.clearRequestRecords();
    const request=h.runtime.api.order('private-order'),o=h.calls[0].options;
    o.success({statusCode:403,data:{error:{code:'FORBIDDEN',message:'private-body'}},header:{'x-mozi-request-id':o.header['X-MOZI-Request-ID']}});
    await assert.rejects(request.promise,e=>e.status===403);
    assert.deepEqual(h.runtime.developmentBridge.requestRecords().at(-1),{request_id:o.header['X-MOZI-Request-ID'],interface_kind:'ORDER',
      status:403,outcome:'SUCCESS',correlation:'MATCHED',cancel_requested:false});
    assert.ok(!JSON.stringify(h.runtime.developmentBridge.requestRecords()).includes('private-body'));
  });
});

for(const completion of ['abort','network-after-cancel','late-success','abort-throws']){
  test(`WXH19-${completion} cancel request and actual callback outcome remain distinguishable`,async()=>{
    await runtimeHarness(async h=>{
      h.runtime.developmentBridge.enableLoopback();await h.inject();h.runtime.developmentBridge.clearRequestRecords();
      const {createWxTransport}=require('../build/miniprogram/services/wx-transport.js');
      const original=wx.request;
      if(completion==='abort-throws')wx.request=options=>{const call={options};h.calls.push(call);return {abort(){throw Error('private-abort-error')}}};
      const transport=createWxTransport(()=>true),request=transport.get(origin+'/api/v1/orders',{Authorization:'Bearer '+sampleCredential('a')});
      const o=h.calls.at(-1).options,settled=request.promise.catch(e=>e);request.cancel();request.cancel();
      const pending=h.runtime.developmentBridge.requestRecords();assert.equal(pending.filter(x=>x.outcome==='CANCEL_REQUESTED').length,1);
      assert.ok(!pending.some(x=>x.outcome==='CANCELLED'));
      if(completion==='late-success'||completion==='abort-throws'){
        o.success({statusCode:200,data:{private:'private-body'},header:{'X-MOZI-Request-ID':o.header['X-MOZI-Request-ID']}});
        assert.equal((await settled).statusCode,200);assert.equal(h.runtime.developmentBridge.requestRecords().at(-1).outcome,'SUCCESS_AFTER_CANCEL');
      }else{
        o.fail({errMsg:completion==='abort'?'request:fail abort':'private-network-error'});await settled;
        assert.equal(h.runtime.developmentBridge.requestRecords().at(-1).outcome,completion==='abort'?'CANCELLED':'FAILURE_AFTER_CANCEL');
        o.success({statusCode:200,data:{private:'private-body'}});assert.equal(h.runtime.developmentBridge.requestRecords().at(-1).outcome,'LATE_SUCCESS');
      }
      const records=h.runtime.developmentBridge.requestRecords();assert.ok(records.filter(x=>x.outcome!=='STARTED').every(x=>x.cancel_requested));
      assert.ok(!JSON.stringify(records).includes('private-'));assert.ok(!JSON.stringify(records).includes(sampleCredential('a')));wx.request=original;
    });
  });
}

test('WXH20 synchronous dispatch throw and asynchronous fail never retain raw error details',async()=>{
  await runtimeHarness(async h=>{
    h.runtime.developmentBridge.enableLoopback();await h.inject();h.runtime.developmentBridge.clearRequestRecords();
    h.respond(()=>{throw Error('private-native-error')});await assert.rejects(h.runtime.api.orders().promise,e=>e.code==='NETWORK_UNAVAILABLE');
    assert.equal(h.runtime.developmentBridge.requestRecords().at(-1).outcome,'THREW');
    h.respond(()=>{});const request=h.runtime.api.orders();h.calls.at(-1).options.fail({errMsg:'private-native-error'});await assert.rejects(request.promise);
    const last=h.runtime.developmentBridge.requestRecords().at(-1);assert.equal(last.outcome,'FAILURE');assert.equal(last.correlation,'NO_RESPONSE');assert.equal(last.status,null);
    assert.ok(!JSON.stringify(h.runtime.developmentBridge.requestRecords()).includes('private-native-error'));
  });
});

test('WXH21 caller IDs cannot override new IDs; bounded dev audit excludes non-dev runtime and rejected dispatch',async()=>{
  await runtimeHarness(async h=>{
    h.runtime.developmentBridge.clearRequestRecords();const {createWxTransport}=require('../build/miniprogram/services/wx-transport.js');
    const transport=createWxTransport(()=>true);h.respond(({options:o})=>o.success({statusCode:200,data:{private:'private-body'},header:{'x-mozi-request-id':o.header['X-MOZI-Request-ID']}}));
    const random=Math.random;let beforeClear;
    try{
      Math.random=()=>0;
      const ids=new Set();for(let i=0;i<260;i++){
        await transport.get(origin+'/api/v1/orders',{'x-mozi-request-id':'private-caller-id','X-MOZI-Request-ID':'private-caller-id'}).promise;
        const headers=h.calls.at(-1).options.header;assert.equal(Object.keys(headers).filter(x=>x.toLowerCase()==='x-mozi-request-id').length,1);
        const id=headers['X-MOZI-Request-ID'];assert.ok(!ids.has(id));ids.add(id);
      }
      const records=h.runtime.developmentBridge.requestRecords();assert.equal(records.length,500);beforeClear=h.calls.at(-1).options.header['X-MOZI-Request-ID'];
      assert.deepEqual(h.runtime.developmentBridge.requestRecordStatus(),{retained_events:500,dropped_events:20,capacity:500});
      records[0].request_id='mutated';assert.notEqual(h.runtime.developmentBridge.requestRecords()[0].request_id,'mutated');
      h.runtime.developmentBridge.clearRequestRecords();await transport.get(origin+'/api/v1/orders',{}).promise;
      assert.deepEqual(h.runtime.developmentBridge.requestRecordStatus(),{retained_events:2,dropped_events:0,capacity:500});
      assert.notEqual(h.calls.at(-1).options.header['X-MOZI-Request-ID'],beforeClear);
    }finally{Math.random=random}
    const n=h.calls.length,records=h.runtime.developmentBridge.requestRecords().length;
    await assert.rejects(createWxTransport(()=>false).get(origin+'/api/v1/orders',{}).promise);assert.equal(h.calls.length,n);assert.equal(h.runtime.developmentBridge.requestRecords().length,records);
    h.runtime.developmentBridge.clearRequestRecords();h.setPlatform('ios');await transport.get('https://example.invalid/api/v1/orders',{}).promise;
    h.setPlatform('devtools');assert.deepEqual(h.runtime.developmentBridge.requestRecords(),[]);
  });
});
