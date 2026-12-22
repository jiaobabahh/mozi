// A small wx.request adapter lets the compiled page use the real local API.
// Force every request to the ephemeral listener, regardless of the project's build origin.
const assert=require('node:assert/strict');
const accounts=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const origin=process.argv[2];
assert.match(origin,/^https?:\/\/127\.0\.0\.1:\d+$/);
const requests=[];
const storage=new Map();
let template;
global.Page=value=>{template=value};
global.wx={
  login:opts=>opts.success({code:'isolated-test'}),
  getStorageSync:key=>structuredClone(storage.get(key)),
  setStorageSync:(key,value)=>storage.set(key,structuredClone(value)),
  removeStorageSync:key=>storage.delete(key),
  getDeviceInfo:()=>({platform:'devtools'}),
  getAccountInfoSync:()=>({miniProgram:{envVersion:'develop'}}),
  request(opt){
    const uri=new URL(opt.url);
    requests.push({opt,response:fetch(origin+uri.pathname+uri.search,{
      method:opt.method,headers:opt.header,body:JSON.stringify(opt.data)
    })});
    return {abort(){}};
  }
};
function makePage(wechat=origin.startsWith('https:')){
  const config=require('../build/miniprogram/services/fulfillment-config.js');
  Object.assign(config,{serviceOrigin:wechat?'https://trial.example.org':'',wechatEnabled:wechat});
  const script=require.resolve('../build/miniprogram/pages/fulfillment/index.js');
  delete require.cache[script];require(script);
  return {...template,data:structuredClone(template.data),setData(values){Object.assign(this.data,values)}};
}
async function automaticSession(p){
  p.onLoad();p.onShow();
  await new Promise(resolve=>setImmediate(resolve));
  const {portal,session}=await deliver();
  assert.equal(portal,'customer');
  assert.equal(requests[0].opt.header.Authorization,'Bearer '+session);
  await deliver();
}
async function endSession(p){
  p.onUnload();
  const logout=requests.shift();
  assert.equal(logout.opt.method,'DELETE');
  assert.equal((await logout.response).status,204);
  logout.opt.success({statusCode:204,data:null});
}
const tap=dataset=>({currentTarget:{dataset}});
async function deliver(drop=false){
  const {opt,response}=requests.shift();
  const res=await response;
  assert.equal(res.status,200);
  const data=await res.json();
  if(drop)opt.fail();else opt.success({statusCode:res.status,data});
  await new Promise(resolve=>setImmediate(resolve));
  return data;
}
async function api(who,path,body){
  const res=await fetch(origin+'/api/'+path,{
    headers:{Authorization:'Bearer '+accounts[who],'Content-Type':'application/json'},
    method:body?'POST':'GET',body:JSON.stringify(body)
  });
  assert.equal(res.status,200,path);
  return res.json();
}

async function checkOperations(id){
  const screen='workspace/dispatch?screen=operations&compact=true&days=7';
  const before=await api('调度员',screen);
  const {summary,archive}=before.operations;
  assert.equal(summary.orders,2);
  assert.equal(summary.cancelled,1);
  assert.equal(summary.arrived,1);
  assert.equal(summary.timed,1);
  assert.ok(summary.energy>0);
  assert.equal(archive[0].id,id);
  assert.equal(archive[0].points,(await api('运维观察员','orders/'+id+'/positions')).length);
  const sample=await api('运维观察员',screen+'&scenario=peak');
  assert.equal(sample.operations.forecast.samples,7);
  assert.ok(sample.operations.archive[0].sample.length>1);
  const body={waves:[2,0,0,0],devices:2,slots:2};
  const result=await api('调度员','dispatch/simulation',body);
  assert.deepEqual(result.cases.map(c=>c.frames[0].active),[1,2,2]);
  for(const [actor,demand,status] of [['顾客乙',body,403],['运维观察员',{...body,slots:0},422]]){
    const denied=await fetch(origin+'/api/dispatch/simulation',{method:'POST',body:JSON.stringify(demand),
      headers:{Authorization:'Bearer '+accounts[actor],'Content-Type':'application/json'}});
    assert.equal(denied.status,status);
  }
  const after=await api('运维观察员',screen);
  assert.deepEqual(after.operations.summary,summary);
  assert.deepEqual(after.policy,before.policy);
  console.log('PASS  运营报表、历史轨迹、午高峰示例、策略仿真、身份与参数校验');
}

async function checkBatch(){
  const desk='workspace/dispatch?screen=coordination&compact=true';
  const {policy}=await api('调度员',desk);
  await api('调度员','dispatch/policy',{mode:'recommend',version:policy.version});
  await api('西区配送员','devices/D-02/report',{action:'online'});
  const state={action:'telemetry',longitude:114.0524,latitude:22.5475,battery:90,max_payload_g:1500,charging:false};
  await api('东区配送员','devices/D-01/report',state);
  await api('西区配送员','devices/D-02/report',{...state,battery:69,max_payload_g:400});
  const ids=[];
  for(const [product,merchant] of [['noodle','南街店员'],['rice','禾田店员']]){
    const {id}=await api('顾客乙','orders',{product,station:'海棠站',request_key:'batch-trial-'+product});
    ids.push(id);
    const path='orders/'+id+'/actions';
    await api(merchant,path,{action:'accept',version:1});
    await api(merchant,path,{action:'ready',version:2});
    if(product==='noodle')await api('调度员',path,{action:'priority',priority:2,version:3});
  }
  const sample=await api('运维观察员',desk+'&scenario=peak');
  assert.equal(sample.batch.token,null);
  const {batch}=await api('调度员',desk);
  assert.deepEqual(batch.matches.map(m=>m.device),['D-02','D-01']);
  assert.equal(batch.sequential,1);
  assert.equal((await api('调度员','dispatch/batch',{token:batch.token})).count,2);
  const after=await api('调度员',desk);
  assert.equal(after.batch.total,0);
  assert.equal(after.batch.stations.find(s=>s.id==='海棠站').load,2);
  for(const [index,carrier] of ['西区配送员','东区配送员'].entries()){
    const {order}=await api('顾客乙','orders/'+ids[index]+'/progress');
    assert.equal(order.stage,'assigned');
    assert.ok(order.eta.minutes>0);
    assert.ok(!('device' in order||'batch' in order));
    assert.equal((await api(carrier,'workspace/partner')).orders[0].id,ids[index]);
  }
  await checkAdvisor(ids);
  await checkFleet(ids);
}

async function checkFleet(previous){
  const desk='workspace/dispatch?screen=fleet';
  const plans=async(who='调度员',suffix='')=>(await api(who,desk+suffix)).fleet;
  for(const id of previous){
    const {order}=await api('顾客乙','orders/'+id+'/progress');
    await api('海棠站员','orders/'+id+'/actions',{action:'verify_pickup',version:order.version,pickup_code:order.pickup_code});
  }
  const status={action:'telemetry',latitude:22.5335,longitude:114.087,max_payload_g:1100,charging:false};
  await api('东区配送员','devices/D-01/report',{...status,battery:80});
  await api('西区配送员','devices/D-02/report',{action:'online'});
  await api('西区配送员','devices/D-02/report',{...status,battery:18});
  const pair=[];
  for(const who of ['顾客甲','顾客乙']){
    const {id}=await api(who,'orders',{product:'rice',station:'海棠站',request_key:'fleet-trial'});
    for(const [i,action] of ['accept','ready'].entries()){
      await api('禾田店员','orders/'+id+'/actions',{action,version:i+1});
    }
    pair.push(id);
  }
  assert.equal((await plans('调度员','&scenario=peak')).token,null);
  assert.equal((await plans('运维观察员')).token,null);
  const plan=await plans();
  assert.deepEqual([plan.baseline.served,plan.served,plan.runs,plan.transfers,plan.charges.length],[1,2,1,1,1]);
  const body={token:plan.token,objective:plan.objective};
  for(const who of ['运维观察员','海棠站员','顾客甲']){
    const denied=await fetch(origin+'/api/dispatch/fleet',{method:'POST',body:JSON.stringify(body),
      headers:{Authorization:'Bearer '+accounts[who],'Content-Type':'application/json'}});
    assert.equal(denied.status,403);
  }
  const result=await api('调度员','dispatch/fleet',body);
  assert.deepEqual(result,await api('调度员','dispatch/fleet',body));
  assert.equal((await api('西区配送员','workspace/partner')).devices[0].charge_station,'南门站');
  for(const action of ['load','arrive']){
    const {orders}=await api('东区配送员','workspace/partner');
    const {id,version,companion}=orders.find(o=>o.id===pair[0]);
    assert.equal(companion.id,pair[1]);
    await api('东区配送员','orders/'+id+'/actions',{action,version,companion});
  }
  for(const [i,who] of ['顾客甲','顾客乙'].entries()){
    const progress=await api(who,'orders/'+pair[i]+'/progress');
    assert.equal(progress.order.stage,'arrived');
    assert.ok(!JSON.stringify(progress).includes(pair[1-i]));
    assert.ok(!('device' in progress.order||'companion' in progress.order));
  }
  console.log('PASS  全局方案、合送、跨站支援、充电预约、权限与重试、接货到站和顾客隔离');
}

async function checkAdvisor([light,heavy]){
  const desk='workspace/dispatch?screen=advisor';
  const finish=async id=>{
    for(const [who,action] of [['东区配送员','load'],['东区配送员','arrive'],['海棠站员','handover']]){
      const view=await api(who,'workspace/partner');
      const row=view.orders.find(o=>o.id===id);
      await api(who,'orders/'+id+'/actions',{action,version:row.version});
    }
  };
  await finish(heavy);
  await api('西区配送员','devices/D-02/report',{action:'offline'});
  const trial=await api('调度员',desk+'&scenario=peak');
  assert.equal(trial.advisor.selected.token,null);
  assert.equal(trial.advisor.selected.preview.remaining,2);
  const observed=await api('运维观察员',desk);
  assert.equal(observed.advisor.selected.token,null);
  const row=observed.advisor.cases.find(c=>c.order_id===light);
  const {selected}= (await api('调度员',desk+'&focus='+row.id)).advisor;
  assert.equal(selected.target,'D-01');
  const body={issue:selected.id,token:selected.token,decision:'approve',reason:'原配送方确认尚未接货'};
  for(const who of ['运维观察员','顾客乙','东区配送员']){
    const denied=await fetch(origin+'/api/dispatch/review',{method:'POST',body:JSON.stringify(body),
      headers:{Authorization:'Bearer '+accounts[who],'Content-Type':'application/json'}});
    assert.equal(denied.status,403);
  }
  const receipt=await api('调度员','dispatch/review',body);
  assert.deepEqual(receipt,await api('调度员','dispatch/review',body));
  assert.equal((await api('东区配送员','workspace/partner')).devices[0].order_id,light);
  const progress=await api('顾客乙','orders/'+light+'/progress');
  assert.ok(!JSON.stringify(progress).includes(body.reason));
  assert.ok(progress.order.eta.minutes>0);
  const audit=async()=>(await api('运维观察员',desk+'&archive=true')).advisor.report;
  assert.equal((await audit()).arrived,0);
  await finish(light);
  const report=await audit();
  assert.deepEqual([report.total,report.approved,report.resolved,report.arrived],[1,1,1,1]);
  console.log('PASS  异常演练、改派审批、权限与重复提交、顾客信息隔离、到站复盘');
}

async function checkPortal(){
  const page=await (await fetch(origin+'/')).text();
  const login=source=>fetch(origin+'/api/local/session',{
    method:'POST',headers:{'Content-Type':'application/json',Origin:source},body:JSON.stringify({name:'调度员'})
  });
  const mini=(headers,body={})=>fetch(origin+'/api/local/customer-session',{
    method:'POST',headers:{'Content-Type':'application/json',...headers},body:JSON.stringify(body)
  });
  const marker={'X-Mozi-Miniprogram':'1'};
  if(origin.startsWith('https://')){
    assert.match(page,/id="login"/);
    assert.equal((await mini(marker)).status,404);
    assert.equal((await login(origin)).status,404);
    assert.equal((await fetch(origin+'/api/local/roles')).status,404);
    return;
  }
  assert.doesNotMatch(page,/访问码|type="password"/);
  assert.match(page,/local\.js/);
  assert.equal((await mini({})).status,403);
  assert.equal((await mini({...marker,Origin:'https://example.org'})).status,403);
  assert.equal((await mini(marker,{name:'调度员'})).status,422);
  assert.equal((await login('https://example.org')).status,403);
  const response=await login(origin);
  assert.equal(response.status,200);
  assert.equal(response.headers.get('cache-control'),'no-store');
  const {portal,session}=await response.json();
  assert.equal(portal,'dispatch');
  assert.ok(session.startsWith('ws.'));
  const headers={Authorization:'Bearer '+session};
  assert.equal((await fetch(origin+'/api/workspace/dispatch?compact=true',{headers})).status,200);
  assert.equal((await fetch(origin+'/api/session',{method:'DELETE',headers})).status,204);
  assert.equal((await fetch(origin+'/api/session',{headers})).status,401);
}

async function check(){
  await checkPortal();
  let p=makePage();
  try{
    await automaticSession(p);
    assert.ok(p.data.signed);
    p.select(tap({field:'product',id:'rice'}));
    p.select({currentTarget:{dataset:{field:'station'}},detail:{value:p.data.stations.indexOf('海棠站')}});
    const first=p.submit(tap({}));
    p.onHide();const {id}=await deliver();await first;
    p.onShow();await deliver();
    assert.equal(p.data.orders[0].id,id);
    const second=p.submit(tap({})),other=await deliver(true);
    await second;
    assert.notEqual(other.id,id);
    assert.equal(p.data.uncertain,true);
    await endSession(p);
    assert.equal(storage.size,1);
    // Inject another account only in this harness to verify receipt isolation.
    p=makePage();p.onLoad();p.key=accounts['顾客乙'];p.onShow();await deliver();
    assert.equal(p.data.orders.length,0);
    assert.equal(p.data.uncertain,false);
    assert.equal(requests.length,0);
    p.onUnload();
    p=makePage();await automaticSession(p);
    assert.equal(requests[0].opt.method,'GET');
    await deliver();
    assert.equal(storage.size,0);
    assert.equal(p.data.uncertain,false);
    assert.ok(p.data.notice.includes(other.id));
    assert.equal(p.data.orders.length,2);
    p.filter(tap({tab:'history'}));await deliver();
    assert.equal(p.data.emptyText,'暂无历史订单');
    p.filter(tap({tab:'current'}));await deliver();
    p.openOrder(tap({id}));await deliver();
    assert.equal(p.data.detail.stage,'pending');
    const act=async(who,action,extra={})=>{
      const view=await api(who,'workspace/'+(who==='调度员'?'dispatch':'partner'));
      const row=view.orders.find(o=>o.id===id);
      assert.ok(row.actions.includes(action),action);
      assert.ok(!row.pickup_code);
      await api(who,'orders/'+id+'/actions',{action,version:row.version,...extra});
    };
    await act('禾田店员','accept');
    await act('禾田店员','ready');
    const state={action:'telemetry',longitude:114.0524,latitude:22.5475,battery:86,max_payload_g:1000,charging:false};
    const fleet=()=>api('调度员','workspace/dispatch?screen=resources&compact=true');
    await api('西区配送员','devices/D-02/report',{...state,battery:14});
    const booked=await api('调度员','dispatch/charging',{action:'enqueue',device:'D-02',version:(await fleet()).energy.version});
    assert.equal((await fleet()).energy.sites.find(s=>s.id===booked.station).used,1);
    await api('西区配送员','devices/D-02/report',state);
    assert.ok((await fleet()).energy.sites.every(s=>s.used===0));
    await api('东区配送员','devices/D-01/report',{...state,longitude:114.065});
    const plan=await api('调度员','orders/'+id+'/candidates');
    assert.equal(plan.policy.mode,'recommend');
    assert.equal(plan.recommended,'D-02');
    await act('调度员','assign',{device:plan.recommended,recommended:true,policy_version:plan.policy.version});
    await act('调度员','takeover');
    await api('调度员','dispatch/policy',{mode:'auto',version:plan.policy.version});
    await api('西区配送员','devices/D-02/report',{action:'offline'});
    assert.equal((await api('西区配送员','workspace/partner')).devices[0].order_id,id);
    await act('调度员','resume');
    assert.equal((await api('东区配送员','workspace/partner')).devices[0].order_id,id);
    assert.ok((await api('运维观察员','dispatch/decisions')).some(e=>e.order_id===id&&e.detail.includes('自动改派')));
    await act('东区配送员','load');
    await api('东区配送员','devices/D-01/report',{action:'position',order_id:id,longitude:114.074,latitude:22.5479,altitude_m:65.5});
    const overview=await api('运维观察员','workspace/dispatch?screen=overview&compact=true');
    assert.equal(overview.tracks[id].at(-1).altitude_m,65.5);
    const example=await api('运维观察员','dispatch/route-example');
    assert.equal(example.flights.length,2);
    const preview=await api('调度员','dispatch/preview?oid='+id);
    assert.equal(preview.alternatives.length,3);
    assert.ok(preview.from_fix);
    await api('调度员','orders/'+id+'/route',{version:preview.version,goal:'energy',closed:'express'});
    const chosen=(await fleet()).orders.find(o=>o.id===id).flight;
    assert.equal(chosen.goal,'energy');
    assert.equal(chosen.closed,'express');
    const flightRefresh=p.refresh();await deliver();await flightRefresh;
    assert.match(p.data.detail.etaText,/分钟/);
    assert.ok(!('flight' in p.data.detail));
    assert.ok(!('altitude_m' in p.data.detail));
    const points=await api('调度员','orders/'+id+'/positions');
    assert.deepEqual(points.map(p=>p.altitude_m),[65.5]);
    await act('东区配送员','arrive');
    await act('海棠站员','handover');
    const update=p.refresh();await deliver();await update;
    assert.equal(p.data.detail.stage,'ready');
    assert.equal(p.data.journal.length,8);
    assert.ok(!JSON.stringify(p.data).includes('自动改派'));
    const feedback=p.submit(tap({id}));await deliver();await deliver();await feedback;
    assert.ok(p.data.detail.pickup_reported);
    const load=async()=>(await api('调度员','workspace/dispatch')).stations.find(s=>s.id==='海棠站').load;
    assert.equal(await load(),1);
    await act('海棠站员','verify_pickup',{pickup_code:p.data.detail.pickup_code});
    const done=p.refresh();await deliver();await done;
    assert.equal(await load(),0);
    assert.equal(p.data.detail.stage,'collected');
    assert.ok(!p.data.detail.pickup_code);
    p.chooseSupport(tap({kind:'refund'}));p.inputSupport({detail:{value:'希望核对餐品'}});
    const submit=p.submit(tap({id,action:'support'}));const incident=await deliver();await deliver();await submit;
    assert.equal(p.data.support.length,1);
    await api('调度员','incidents/'+incident.id+'/notes',{note:'内部核对'});
    await api('调度员','incidents/'+incident.id+'/reply',{reply:'已联系商家处理'});
    const check=p.refresh();await deliver();await check;
    assert.equal(p.data.support[0].reply,'已联系商家处理');
    assert.ok(!JSON.stringify(p.data).includes('内部核对'));
    assert.equal(p.data.detail.stage,'collected');
    p.back();await deliver();
    assert.equal(p.data.orders.length,1);
    p.openOrder(tap({id:other.id}));await deliver();p.askCancel();
    const cancel=p.submit(tap({id:other.id,action:'cancel'}));await deliver();await deliver();await cancel;
    assert.equal(p.data.detail.stage,'cancelled');
    p.back();await deliver();
    p.filter(tap({tab:'history'}));await deliver();
    assert.deepEqual(p.data.orders.map(o=>o.id).sort(),[id,other.id].sort());
    await endSession(p);
    p=makePage(true);await automaticSession(p);
    assert.ok(p.data.signed);assert.equal(p.data.orders.length,0);
    await endSession(p);
    assert.equal(requests.length,0);
    await checkOperations(id);
    await checkBatch();
    console.log('PASS  丢回执恢复、充电预约与释放、智能推荐、人工接管、自动改派、坐标上报、航线推演与改线、顾客到站预估、取餐核验、售后答复、取消归档、微信登录模拟与注销、批量派单与三端核对');
  }finally{p.onUnload()}
}
check().catch(error=>{console.error(error);process.exitCode=1});
