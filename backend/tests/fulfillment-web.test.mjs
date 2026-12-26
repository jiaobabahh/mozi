import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {drawScene} from '../fulfillment/web/air-draw.js';

const data=await readFile(new URL('../fulfillment/web/map-data.js',import.meta.url),'utf8');
const {activeTrips,resolveTrip,continuous,segments,coordinateState,timeline,heading,sampleRoute,positionAge,trackEvents}=
  await import('data:text/javascript;base64,'+Buffer.from(data).toString('base64'));

test('地图按设备报告运力数量，合送订单都可追踪',()=>{
  const orders=[{id:'A',device:'D-01'},{id:'B',device:'D-01'},{id:'C',device:'D-02'}];
  assert.deepEqual(activeTrips(orders).map(t=>t.ids),[['A','B'],['C']]);
  assert.deepEqual(activeTrips(orders.slice(1)).map(t=>t.ids),[['B'],['C']]);
});

test('地图可通过合送子单定位整趟，刷新或排序后仍保留指定订单的详情',()=>{
  const a={id:'A',device:'D-01'},b={id:'B',device:'D-01'},c={id:'C',device:'D-02'};
  const jobs=activeTrips([a,b,c]),target={orderId:'B',device:'D-01'};
  assert.equal(resolveTrip(jobs,target),jobs[0]);
  assert.equal(resolveTrip(jobs,{orderId:'B'}),jobs[0]);
  assert.equal(resolveTrip(jobs,{device:'D-02'}),jobs[1]);
  for(const orders of [[a,b,c],[c,b,a],[b,c]]){
    const selected=resolveTrip(activeTrips(orders,target.orderId),target);
    assert.equal(selected.order,b);
    assert.deepEqual(selected.ids,orders.filter(o=>o.device==='D-01').map(o=>o.id));
  }
});

test('地图拒绝空目标、歧义目标和已改派或已解除的订单设备组合',()=>{
  const a={id:'A',device:'D-01'},b={id:'B',device:'D-02'};
  const jobs=activeTrips([a,b]);
  for(const target of [null,{}, {orderId:'B',device:'D-01'}, {orderId:'C',device:'D-02'},
    {orderId:'B',device:'D-03'}, {device:'D-03'}]){
    assert.equal(resolveTrip(jobs,target),null);
  }
  const selected={orderId:'B',device:'D-02'};
  assert.equal(resolveTrip(activeTrips([a,{...b,device:'D-01'},{id:'C',device:'D-02'}]),selected),null);
  assert.equal(resolveTrip(activeTrips([a,{...b,device:null}]),{orderId:'B'}),null);
  assert.equal(resolveTrip([...jobs,...jobs],selected),null);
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

const spatial=await readFile(new URL('../fulfillment/web/air-geometry.js',import.meta.url),'utf8');
const air=await import('data:text/javascript;base64,'+Buffer.from(spatial).toString('base64'));

function mapFrame(view,sites,jobs,zoom=1,follow=false){
  const noop=()=>{};
  const ctx={beginPath:noop,moveTo:noop,lineTo:noop,setLineDash:noop,stroke:noop,fill:noop,
    arc:noop,clearRect:noop,translate:noop,rotate:noop,save:noop,restore:noop,scale:noop};
  return drawScene(ctx,view,{jobs,sites,selected:jobs[0]?.id},zoom,follow);
}

test('三维模型与地面和轨迹用同一投影，门店及无坐标设备不生成模型',()=>{
  const store={field:'store',name:'门店',latitude:22.54,longitude:114.05};
  const station={...store,field:'station',name:'取餐站',longitude:114.075};
  const start={...store,device:'D-01',at:120};
  const last={...start,longitude:114.062,altitude_m:80,at:130};
  const trip={id:'A',device:'D-01',points:[start,last],last,plan:[],station:station.name};
  const jobs=[trip,{...trip,id:'B',last:null}],sites=[station,store];
  for(const [tilt,yaw] of [[0,0],[54,-10],[66,130]]){
    const view=air.projection({...air.mercator(last),scale:.13,tilt,yaw,boost:6,lift:23,offset:56},900,450);
    const {markers,targets}=mapFrame(view,sites,jobs);
    assert.deepEqual(markers.map(m=>m.kind),['station','drone']);
    assert.deepEqual(markers[0].point,view.position(station));
    assert.deepEqual(markers[1].point,view.position(last));
    assert.equal(markers[1].course,90);
    assert.deepEqual(targets[0].points,[markers[1].point]);
    assert.equal(mapFrame(view,sites,jobs,0).markers.length,0);
    assert.equal(mapFrame(view,[],[{...trip,stale:true}]).markers[0].course,null);
    assert.equal(mapFrame(view,[],[{...trip,last:{...last,altitude_m:null}}]).labels[0].detail,'高度未知');
  }
});

test('只有航线演示对准 H1，跟随拉近不会修改轨迹或改变实时上报',()=>{
  const station={field:'station',name:'海棠站',latitude:22.54,longitude:114.08};
  const track=air.exampleTrack({device:'S-01',station:station.name,seconds:400,
    path:[{latitude:22.54,longitude:114.05},station]},0,100);
  const arrival=air.exampleAt(track,1);
  assert.equal(arrival.landing,1);
  assert.equal(air.exampleAt(track,.6).landing,0);
  const end=structuredClone(arrival.last);
  for(const [yaw,tilt] of [[0,0],[-10,54],[110,60]]){
    const view=air.projection({...air.mercator(station),scale:.2,tilt,yaw,boost:5},800,420);
    const [pad,drone]=mapFrame(view,[station],[arrival],1,true).markers;
    const goal=air.landingPose(view,pad);
    assert.ok(Math.hypot(drone.point.x-goal.point.x,drone.point.y-goal.point.y)<1e-6);
    assert.ok(drone.width<pad.width*.3);
    const live=mapFrame(view,[station],[{...arrival,landing:undefined}],1,true);
    assert.equal(live.markers[1].pad,undefined);
    assert.ok(live.markers[0].width<pad.width);
    assert.deepEqual(live.targets[0].points[0],view.position(end));
    assert.deepEqual(arrival.last,end);
  }
});

test('同屏航线选择按可见线段距离判断，保留断点、设备和前景的优先级',()=>{
  const line=(id,start,end,y)=>({id,points:[{x:start,y},{x:end,y}]});
  const lines=[line('S-01',0,45,50),line('S-01',80,102,50),line('S-02',0,45,60)];
  assert.equal(air.routeAt(lines,20,48),'S-01');
  assert.equal(air.routeAt(lines,20,56),'S-02');
  assert.equal(air.routeAt(lines,20,55),'S-02');
  assert.equal(air.routeAt(lines,63,50),null);
  assert.equal(air.routeAt(lines,20,73),null);
  assert.equal(air.routeAt(lines,20,73,16),'S-02');
  assert.equal(air.routeAt([...lines,{id:'S-01',radius:22,points:[{x:19,y:50}]}],20,60),'S-01');
  assert.equal(air.routeAt([{id:'hidden',points:[{x:20,y:60,depth:-4}]}],20,60),null);
  assert.equal(air.routeAt([],0,0),null);
});

test('跟随镜头留出前路，旋转时方向随地面变化，缺计划或起点不匹配时回到设备中心',()=>{
  const fix={latitude:22.54,longitude:114.06,altitude_m:65};
  const end={...fix,longitude:114.09};
  const pose={...air.mercator(fix),scale:.18,tilt:54,yaw:0,boost:4};
  const centered=air.projection(pose,800,420);
  const plan=air.planProfile([fix,end],65);
  const ahead=air.leadOffset(centered,fix,plan);
  assert.ok(ahead.offset<0&&ahead.offset>=-168);
  assert.ok(Math.abs(ahead.lift)<1e-6);
  assert.ok(air.leadOffset(air.projection({...pose,yaw:180},800,420),fix,plan).offset>0);
  assert.deepEqual(air.leadOffset(centered,fix,[]),{offset:0,lift:0});
  assert.deepEqual(air.leadOffset(centered,fix,[end]),{offset:0,lift:0});
  for(const yaw of [0,55,100,210,300]){
    const camera={...pose,yaw};
    const bias=air.leadOffset(air.projection(camera,280,315),fix,plan);
    const view=air.projection({...camera,...bias},280,315);
    const p=view.position(fix);
    assert.ok(p.x>=60&&p.x<=205&&p.y>=96&&p.y<=257);
    const base=view.point(camera.x,camera.y);
    const ground=view.ground(base.x,base.y);
    assert.ok(Math.hypot(ground.x-camera.x,ground.y-camera.y)<1e-6);
  }
});

test('跟随末段根据剩余计划放大，倍率有上限，不能把无关航线当作当前前路',()=>{
  const fix={latitude:22.54,longitude:114.06};
  const scale=lon=>air.approachScale(.18,fix,[fix,{...fix,longitude:lon}],720,400);
  assert.equal(scale(114.1),.18);
  assert.ok(scale(114.07)>.18&&scale(114.07)<.54);
  assert.equal(scale(114.060001),.54);
  assert.equal(air.approachScale(.18,fix,[],720,400),.18);
  assert.equal(air.approachScale(.18,fix,[{...fix,latitude:23},fix],720,400),.18);
});

test('轨迹断点使用回放下标，连续缺高只提示首点，改派与长间隔不跨段',()=>{
  const a={latitude:22.54,longitude:114.06,device:'D-01',at:10,altitude_m:0};
  const b={...a,at:310,altitude_m:null};
  const c={...b,at:311};
  const d={...a,at:612};
  const e={...d,leg:2};
  const f={...e,device:'D-02'};
  const points=[a,b,c,d,e,f];
  assert.deepEqual(trackEvents(points,air.known),[
    {index:1,label:'高度缺失'},{index:3,label:'上报间隔超过 5 分钟'},
    {index:4,label:'派单变更'},{index:5,label:'设备变更'}]);
  assert.deepEqual(trackEvents([b,c],air.known),[]);
  assert.deepEqual(segments(points).map(s=>s.length),[3,1,1,1]);
});

test('位置时效以上报时间和服务端时钟为准，不随浏览器时钟漂移',()=>{
  const fix={at:510};
  assert.equal(positionAge(fix,509),'0 秒前');
  assert.equal(positionAge(fix,541),'31 秒前');
  assert.equal(positionAge(fix,815),'5 分前');
  assert.equal(positionAge(fix,4100),'59 分前');
  assert.equal(positionAge(fix,4110),'1 小时前');
  assert.equal(positionAge(null,600),'暂无');
});

test('三维视图中地面和地图共用墨卡托坐标，旋转、倾斜后仍能反算地面点',()=>{
  const center=air.mercator({latitude:0,longitude:0});
  assert.equal(center.x,air.WORLD/2);
  assert.equal(center.y,air.WORLD/2);
  for(const tilt of [0,45,65]){
    const view=air.projection({...center,scale:.25,tilt,yaw:35,boost:4},900,520);
    const a=view.point(center.x,center.y,0);
    const b=view.point(center.x,center.y,80);
    if(tilt)assert.ok(b.y<a.y);
    else assert.equal(b.y,a.y);
    const pos=view.point(center.x+200,center.y-600,0);
    const ground=view.ground(pos.x,pos.y);
    assert.ok(Math.abs(ground.x-center.x-200)<1e-5&&Math.abs(ground.y-center.y+600)<1e-5);
  }
});

test('计划起降使用示意高度，上报点缺高时保留地面投影并且不拼接虚构爬升',()=>{
  const path=[{latitude:22,longitude:114},{latitude:22.01,longitude:114.02},{latitude:22.01,longitude:114.04}];
  const profile=air.planProfile(path,42);
  assert.equal(profile[0].altitude_m,42);
  assert.equal(profile.at(-1).altitude_m,0);
  assert.ok(profile.some(p=>p.altitude_m===80));
  assert.ok(path.every(p=>!air.known(p)));
  assert.ok(!air.known({altitude_m:null}));
  const mixed=[{...path[0],altitude_m:10},path[1],{...path[2],altitude_m:60}];
  assert.deepEqual(air.heightRuns(mixed).map(s=>s.length),[1,1]);
  assert.ok(air.known({altitude_m:0}));
});

test('接货航段在门店落地，重算计划只在相同经纬度沿用当前的离地高度',()=>{
  const fix={latitude:22,longitude:114,altitude_m:35};
  const pickup={latitude:22.01,longitude:114.01},station={latitude:22.03,longitude:114.04};
  const trace=air.remainingProfile([fix,pickup,station],fix,pickup);
  assert.equal(trace[0].altitude_m,35);
  assert.ok(trace.some(p=>p.longitude===pickup.longitude&&p.altitude_m===0));
  assert.equal(trace.at(-1).altitude_m,0);
  assert.equal(air.remainingProfile([pickup,station],fix)[0].altitude_m,0);
  assert.deepEqual(air.remainingProfile([],fix),[]);
  assert.equal(air.between(fix,pickup,.5).altitude_m,null);
});

test('演示回放只展示游标之前的轨迹，计划与游标相接，拖回起点不残留上一帧',()=>{
  const flight={device:'S-01',seconds:540,path:[{latitude:22,longitude:114},{latitude:22,longitude:114.04}]};
  const route=air.exampleTrack(flight,0,100);
  const mid=air.exampleAt(route,.433);
  assert.ok(mid.points.length<route.sample.length);
  assert.equal(mid.last,mid.plan[0]);
  assert.ok(mid.last.altitude_m>0);
  assert.ok(mid.points.every((p,i)=>!i||continuous(mid.points[i-1],p)));
  const end=air.exampleAt(route,2);
  assert.equal(end.last.at,640);
  assert.equal(end.last.altitude_m,0);
  assert.equal(end.plan.length,0);
  assert.equal(air.exampleAt(route,0).points.length,1);
  assert.ok(flight.path.every(p=>!air.known(p)));
});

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
