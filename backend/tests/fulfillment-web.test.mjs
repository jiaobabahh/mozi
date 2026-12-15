import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

test('地图按设备报告运力数量，合送订单都可追踪',async()=>{
  const js=await readFile(new URL('../fulfillment/web/map-data.js',import.meta.url),'utf8');
  const {activeTrips}=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'));
  const orders=[{id:'A',device:'D-01'},{id:'B',device:'D-01'},{id:'C',device:'D-02'}];
  assert.deepEqual(activeTrips(orders).map(t=>t.ids),[['A','B'],['C']]);
  assert.deepEqual(activeTrips(orders.slice(1)).map(t=>t.ids),[['B'],['C']]);
});

test('配送员对同趟两单只需操作一次，跨页和拆单后仍可找到每一份餐品',async()=>{
  const js=await readFile(new URL('../fulfillment/web/fleet-state.js',import.meta.url),'utf8');
  const {carrierTickets}=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'));
  const a={id:'A',companion:{id:'B'},item:'香菇鸡肉饭',actions:['load']};
  const b={id:'B',companion:{id:'A'},item:'时蔬饭',actions:['load']};
  const c={id:'C',actions:['load']};
  const tickets=carrierTickets([a,c,b]);
  assert.equal(tickets.length,2);
  assert.equal(tickets[0].secondItem,'时蔬饭');
  assert.deepEqual(tickets[1],c);
  assert.deepEqual(carrierTickets([b]),[b]);
  assert.equal(carrierTickets([{...a,companion:null},{...b,companion:null}]).length,2);
});

test('全局调度确认绑定当前角色、实时队列、优化目标和有效快照',async()=>{
  const js=await readFile(new URL('../fulfillment/web/fleet-state.js',import.meta.url),'utf8');
  const {canCommit}=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'));
  const plan={token:'preview',scenario:'live',objective:'economy'};
  const model={screen:'fleet',role:'dispatch',policy:{mode:'recommend'},fleet:plan};
  assert.ok(canCommit(model,plan,true));
  assert.ok(!canCommit(model,plan,false));
  for(const fields of [{screen:'tasks'},{role:'observer'},{policy:{mode:'auto'}},
    ...[{scenario:'peak'},{objective:'speed'},{token:'another'},{token:null}].map(f=>({fleet:{...plan,...f}}))]){
    assert.ok(!canCommit({...model,...fields},plan,true));
  }
});

test('调度助手只能复核当前业务建议，断线、切换用户、演练和过期方案不可提交',async()=>{
  const js=await readFile(new URL('../fulfillment/web/advisor-state.js',import.meta.url),'utf8');
  const {canReview,outcome}=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'));
  const selected={id:3,token:'a'};
  const model={screen:'advisor',role:'dispatch',advisor:{scenario:'live',selected}};
  assert.equal(canReview(model,selected,true),true);
  assert.equal(canReview(model,selected,false),false);
  assert.equal(canReview({...model,role:'observer'},selected,true),false);
  assert.equal(canReview({...model,advisor:{scenario:'peak',selected}},selected,true),false);
  for(const other of [{id:3,token:'b'},{id:5,token:'a'},{id:3,token:null}]){
    assert.equal(canReview(model,other,true),false);
  }
  const row={decision:'approve',action:'reassign',resolved_at:12,actual:null};
  assert.equal(outcome(row),'等待到站');
  assert.equal(outcome({...row,actual:0}),'已到站');
  assert.equal(outcome({...row,diverted:1}),'后续已改派');
  assert.equal(outcome({...row,decision:'decline'}),'已驳回');
  assert.equal(outcome({...row,action:'follow'}),'原异常已解除');
});

test('运力提示优先最早的峰值，积压只计一次，缺少历史不伪造零需求',async()=>{
  const js=await readFile(new URL('../fulfillment/web/operations-data.js',import.meta.url),'utf8');
  const {outlook,rate}=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'));
  const forecast={samples:4,backlog:2,available:4,slots:[4,6,6,3].map(need=>({need,gap:Math.max(need-4,0)}))};
  const sites=[{id:'甲',backlog:2,demand:[0,1,6,3]},{id:'乙',backlog:0,demand:[2,5,0,0]}];
  const peak=outlook({forecast,sites});
  assert.equal(peak.site,'乙');
  assert.equal(peak.index,1);
  assert.equal(peak.total,19);
  assert.deepEqual(peak.waves,[4,6,6,3]);
  assert.equal(peak.canImport,true);
  forecast.slots[2].need=100;
  assert.equal(outlook({forecast,sites}).canImport,false);
  forecast.samples=0;
  forecast.slots.forEach(s=>s.need=0);
  assert.equal(outlook({forecast,sites:[]}).canImport,false);
  assert.equal(rate(0,0),'—');
  assert.equal(rate(2,3),'66.7%');
});

test('协同确认仅允许实时推荐方案，角色、队列或策略变化后不能继续提交',async()=>{
  const js=await readFile(new URL('../fulfillment/web/batch-data.js',import.meta.url),'utf8');
  const {canSubmit,pressure}=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'));
  const model={role:'dispatch',policy:{mode:'recommend'},batch:{scenario:'live',token:'a',matches:[{}],total:4,held:1,stations:[{gap:2},{gap:0}]}};
  assert.equal(canSubmit(model,'a'),true);
  assert.equal(canSubmit(model,'b'),false);
  assert.equal(canSubmit({...model,role:'observer'},'a'),false);
  assert.equal(canSubmit({...model,policy:{mode:'auto'}},'a'),false);
  for(const change of [{scenario:'peak'},{matches:[]},{token:null}]){
    assert.equal(canSubmit({...model,batch:{...model.batch,...change}},'a'),false);
  }
  assert.deepEqual(pressure(model.batch),{pending:2,shortfall:2,sites:1});
});

const code=await readFile(new URL('../fulfillment/web/session.js',import.meta.url),'utf8');
const session=await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'));
const data=await readFile(new URL('../fulfillment/web/map-data.js',import.meta.url),'utf8');
const {continuous,segments,coordinateState,timeline,heading,sampleRoute}=await import('data:text/javascript;base64,'+Buffer.from(data).toString('base64'));

test('独立推演按路段进度插值，切换电量不污染方案，结束时与后端估算一致',()=>{
  const row={seconds:300,cost_pct:18,path:[{longitude:0,latitude:0},{longitude:.01,latitude:0},{longitude:.01,latitude:.02}]};
  const halfway=sampleRoute(row,150,86);
  assert.equal(halfway.left,150);
  assert.equal(halfway.battery,77);
  assert.equal(halfway.longitude,.01);
  assert.ok(Math.abs(halfway.latitude-.005)<1e-7);
  const end=sampleRoute(row,400,23);
  assert.equal(end.left,0);
  assert.equal(end.battery,5);
  assert.equal(end.latitude,.02);
  assert.equal(sampleRoute(row,-1,86).battery,86);
  assert.equal(row.cost_pct,18);
});

test('设备方向取最近连续的上报位置，改派和断档时不猜方向',()=>{
  const a={longitude:114,latitude:22,at:1,device:'A'};
  const b={...a,longitude:114.001,at:2};
  assert.equal(heading([a,b]),90);
  assert.equal(heading([a,b,b]),90);
  assert.equal(heading([b,a]),null);
  assert.equal(heading([a,{...b,device:'B'}]),null);
  assert.equal(heading([a,{...b,at:302}]),null);
  assert.equal(heading([a,{...a,latitude:21.99}]),180);
});

test('刷新推荐不代替人工选择，失效设备或新模式必须重新确认',async()=>{
  const js=await readFile(new URL('../fulfillment/web/dispatch-choice.js',import.meta.url),'utf8');
  const {chooseDevice}=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'));
  const plan={policy:{version:1},recommended:'D-01',devices:[{id:'D-01',selectable:true},{id:'D-02',selectable:true}]};
  const next={...plan,recommended:'D-02'};
  const first=chooseDevice(plan);
  assert.equal(first.id,'D-01');
  assert.equal(chooseDevice(next,first).id,null);
  const picked=chooseDevice(plan,first,'D-02');
  assert.equal(chooseDevice(plan,picked).id,'D-02');
  assert.equal(chooseDevice({...plan,policy:{version:2}},picked).id,null);
  assert.equal(chooseDevice({...plan,devices:[]},picked).id,null);
  assert.equal(chooseDevice({...plan,recommended:null}).id,null);
});

test('位置断档、改派、跨越日期变更线以及无效经纬度不画连续轨迹',()=>{
  const point={latitude:22,longitude:114,device:'D',at:101};
  const track=[point,{...point,longitude:115},{...point,leg:7},{...point,leg:7,device:'B'},
    {...point,leg:7,device:'B',at:402},{...point,leg:7,device:'B',at:403,longitude:-179},
    {...point,latitude:91},point];
  assert.deepEqual(segments(track).map(s=>s.length),[2,1,1,1,1,1]);
  assert.equal(continuous(track[0],track[1]),true);
  assert.equal(continuous(track[1],track[2]),false);
  assert.equal(continuous(null,track[0]),false);
  assert.equal(coordinateState([],401),'empty');
  assert.equal(coordinateState([point],401),'fresh');
  assert.equal(coordinateState([point],402),'old');
  assert.equal(coordinateState([{...point,latitude:89}],401),'invalid');
});

test('拖动历史回放时不跳到新上报点，返回最新后再跟随快照',()=>{
  const points=[1,2,3].map(at=>({device:'A',latitude:22,longitude:114,at}));
  const play=timeline();
  play.update(points);assert.equal(play.index,2);
  play.seek(1);play.update([...points,{...points[0],at:4}]);
  assert.equal(play.index,1);assert.equal(play.points.length,3);
  play.live();assert.equal(play.index,3);assert.equal(play.points.length,4);
});
const storage=new Map();
globalThis.sessionStorage={getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)};
globalThis.location={replace(){}};

test('本机试用身份仅在当前会话内标记，切回正式入口和退出后均清除',()=>{
  session.remember('trial',true);
  assert.equal(session.isTrial(),true);
  assert.equal(session.sessionToken(),'trial');
  session.remember('regular');
  assert.equal(session.isTrial(),false);
  session.remember('trial',true);
  session.forget();
  assert.equal(session.isTrial(),false);
  assert.equal(storage.size,0);
});

test('断网注销立即清除本机会话并明确告知远端未确认',async()=>{
  session.remember('temporary');
  globalThis.fetch=async()=>{throw new TypeError('offline')};
  const result=session.signOut();
  assert.equal(await result,false);
  assert.equal(storage.size,0);
});

test('注销请求挂起时本机先退出，旧请求返回不能擦除新的登录',async()=>{
  let finish;
  session.remember('previous');
  globalThis.fetch=()=>new Promise(resolve=>{finish=resolve});
  const result=session.signOut();
  assert.equal(storage.size,0);
  session.remember('next');
  finish(new Response(null,{status:204}));
  assert.equal(await result,true);
  assert.equal(session.sessionToken(),'next');
  session.forget();
});

test('代理错误页不会丢掉登录已过期的响应状态',async()=>{
  globalThis.fetch=async()=>new Response('<html>expired</html>',{status:401});
  await assert.rejects(session.sessionRequest('GET','temp'),e=>e.status===401&&!e.message.includes('html'));
});

test('工作台请求挂起会中止并提供明确提示，后续刷新仍然可用',async()=>{
  globalThis.fetch=(_,options)=>new Promise((_,reject)=>{
    options.signal?.addEventListener('abort',()=>reject(new Error('aborted')));
  });
  await assert.rejects(session.requestJson('/api/demo',{},15),/超时/);
  globalThis.fetch=async()=>Response.json({ready:true});
  assert.deepEqual(await session.requestJson('/api/demo',{},50),{ready:true});
});
