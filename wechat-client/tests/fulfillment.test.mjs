import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {readFileSync} from 'node:fs';

const require=createRequire(import.meta.url);
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function pageTest(run,storage=new Map(),serviceOrigin='',boot=null){
  const requests=[];
  globalThis.wx={
    getStorageSync:key=>structuredClone(storage.get(key)),
    setStorageSync:(key,value)=>storage.set(key,structuredClone(value)),
    removeStorageSync:key=>storage.delete(key),
    getDeviceInfo:()=>({platform:'devtools'}),getAccountInfoSync:()=>({miniProgram:{envVersion:'develop'}}),
    request(options){requests.push(options);return {abort(){}}}
  };
  let template;
  globalThis.Page=value=>{template=value};
  const path=require.resolve('../build/miniprogram/pages/fulfillment/index.js');
  const config=require('../build/miniprogram/services/fulfillment-config.js');
  const original={...config};
  Object.assign(config,{serviceOrigin,wechatEnabled:!!serviceOrigin});
  delete require.cache[path];require(path);
  const page={...template,data:structuredClone(template.data),setData(values){Object.assign(this.data,values)}};
  if(boot)boot(wx);
  page.onLoad();
  if(!boot)page.reset(); // Order tests inject an established test session after logout.
  page.onShow();
  try{await run(page,requests)}finally{page.onUnload();Object.assign(config,original);delete globalThis.wx;delete globalThis.Page}
}
const model=name=>({name,receipt_scope:(name==='甲'?'a':'b').repeat(24),products:[{id:'rice',price:2200,store:'禾田',name:'鸡肉饭'}],stations:['南门站'],orders:[]});
const ok=(req,data)=>req.success({statusCode:200,data});
const login=(p,key)=>{p.reset();p.key=key;void p.refresh()};

test('点餐页面没有访问码、身份选择或退出入口',()=>{
  const markup=readFileSync(new URL('../build/miniprogram/pages/fulfillment/index.wxml',import.meta.url),'utf8');
  assert.doesNotMatch(markup,/访问码|顾客甲|顾客乙|data-customer|bindtap="reset"|退出|微信登录|切换账号/);
  assert.match(markup,/今日菜单/);
});

test('开发者工具首次显示即进入顾客菜单，不输入凭据，不重复申请会话',async()=>{
  await pageTest(async(p,req)=>{
    p.onShow();
    assert.equal(req.length,1);
    assert.match(req[0].url,/^http:\/\/127\.0\.0\.1:\d+\/api\/local\/customer-session$/);
    assert.equal(req[0].header['X-Mozi-Miniprogram'],'1');
    assert.equal(req[0].header.Authorization,undefined);
    assert.deepEqual(req[0].data,{});
    ok(req[0],{portal:'customer',session:'ws.auto'});await tick();
    assert.equal(req[1].header.Authorization,'Bearer ws.auto');
    ok(req[1],model('甲'));await tick();
    assert.ok(p.data.signed&&!p.data.connecting);
    assert.equal(p.data.products.length,1);
    assert.doesNotMatch(JSON.stringify(p.data),/ws\.auto|keyInput/);
    p.reset();p.onHide();p.onShow();
    assert.equal(req.length,3);assert.equal(req[2].method,'DELETE');
    assert.ok(!p.data.signed&&!p.data.connecting);
    const next=p.enterCustomer();
    assert.deepEqual(req[3].data,{});
    ok(req[3],{portal:'customer',session:'ws.next'});await tick();
    ok(req[4],model('甲'));await next;
    assert.ok(p.data.signed);
  },new Map(),'',()=>{});
});

test('回到菜单时会话过期只自动重连一次，不显示访问码或重发订单',async()=>{
  await pageTest(async(p,req)=>{
    const expire=r=>r.success({statusCode:401,data:{detail:'请输入访问码'}});
    ok(req[0],{portal:'customer',session:'ws.first'});await tick();
    ok(req[1],model('甲'));await tick();
    p.onHide();p.onShow();
    expire(req[2]);await tick();
    assert.equal(req[3].method,'DELETE');
    assert.equal(req[4].url,req[0].url);
    assert.ok(p.data.connecting);
    ok(req[4],{portal:'customer',session:'ws.second'});await tick();
    expire(req[5]);await tick();
    assert.equal(req[6].method,'DELETE');
    assert.equal(req.length,7);
    assert.ok(!p.data.connecting&&!p.data.signed);
    assert.match(p.data.error,/重新加载/);
    assert.doesNotMatch(p.data.error,/访问码/);
    assert.ok(!req.some(r=>r.url.endsWith('/orders')));
  },new Map(),'',()=>{});
});

test('进入顾客端失败可重试，非顾客会话被撤销且不读取业务数据',async()=>{
  await pageTest(async(p,req)=>{
    req[0].fail();await tick();
    assert.ok(!p.data.connecting&&p.data.error);
    const retry=p.enterCustomer();
    ok(req[1],{portal:'dispatch',session:'ws.wrong'});await retry;
    assert.equal(req[2].method,'DELETE');
    assert.equal(p.key,'');assert.equal(p.data.signed,false);
    assert.ok(!req.some(r=>r.url.includes('/workspace/')));
    assert.equal(req.length,3);
  },new Map(),'',()=>{});
});

test('真机未配置 HTTPS 时不得尝试本机试用身份',async()=>{
  await pageTest(async(p,req)=>{
    await tick();assert.equal(req.length,0);
    assert.match(p.data.error,/HTTPS/);
  },new Map(),'',wx=>{wx.getDeviceInfo=()=>({platform:'ios'})});
});

test('送达预估随订单更新，延误提示、过期与到站会结束倒计时',async()=>{
  await pageTest(async(p,req)=>{
    function view(eta,stage='transit'){
      return {...model('甲'),orders:[{id:'A',stage,amount:200,eta}]};
    }
    login(p,'customer-a');
    ok(req[0],view({state:'on_time',minutes:4,at:1780000000}));await tick();
    assert.match(p.data.orders[0].etaText,/4 分钟/);
    const update=async data=>{const task=p.refresh();ok(req.at(-1),data);await task};
    await update(view({state:'delayed',minutes:0,at:1780000000}));
    assert.match(p.data.orders[0].etaText,/延误/);
    assert.doesNotMatch(p.data.orders[0].etaText,/0 分钟/);
    await update(view({state:'stale',minutes:null,at:null}));
    assert.match(p.data.orders[0].etaText,/更新/);
    await update(view(undefined,'arrived'));
    assert.equal(p.data.orders[0].etaText,'');
  });
});

test('切换账号同步清空视图，旧请求迟到成功或拒绝均不能覆盖当前客户',async()=>{
  await pageTest(async(p,req)=>{
    login(p,'customer-a');ok(req[0],{...model('甲'),orders:[{id:'A',stage:'ready',amount:200,pickup_code:'A1'}]});await tick();
    assert.equal(p.data.orders[0].pickup_code,'A1');
    const old=p.refresh();const older=p.refresh();p.reset();login(p,'customer-b');
    assert.deepEqual(p.data.orders,[]);assert.ok(!('name' in p.data));assert.equal(p.key,'customer-b');
    assert.deepEqual(req.map(r=>r.header.Authorization),['Bearer customer-a','Bearer customer-a','Bearer customer-a','Bearer customer-b']);
    ok(req[2],model('甲'));req[1].success({statusCode:403,data:{detail:'旧拒绝'}});await Promise.all([old,older]);
    assert.equal(p.data.error,'');assert.equal(p.data.signed,false);
    ok(req[3],model('乙'));await tick();assert.match(p.storageKey,/:b{24}$/);assert.equal(p.data.signed,true);
  });
});

test('下单响应丢失后手动重试沿用请求编号，离开页面后迟到结果不会显示',async()=>{
  await pageTest(async(p,req)=>{
    login(p,'customer-a');ok(req[0],model('甲'));await tick();
    const event={currentTarget:{dataset:{}}},first=p.submit(event);
    req[1].fail();await first;assert.match(p.data.error,/重试/);
    const retry=p.submit(event);
    assert.equal(req[1].data.request_key,req[2].data.request_key);
    assert.equal(req[2].method,'POST');
    p.onHide();ok(req[2],{id:'only-order'});await retry;
    assert.equal(p.data.notice,'');assert.deepEqual(p.data.orders,[]);
    p.onShow();assert.equal(req[3].method,'GET');ok(req[3],model('甲'));await tick();
    assert.match(p.storageKey,/:a{24}$/);
  });
});

test('成功回执在后台到达，回到页面后可以再下一份同样的餐',async()=>{
  await pageTest(async(p,req)=>{
    login(p,'a'); ok(req[0],model('甲')); await tick();
    const event={currentTarget:{dataset:{}}}, first=p.submit(event);
    p.onHide(); ok(req[1],{id:'first'}); await first;
    assert.equal(p.data.notice,'');
    p.onShow(); ok(req[2],{...model('甲'),orders:[{id:'first',stage:'pending',amount:2200}]}); await tick();
    const second=p.submit(event);
    assert.notEqual(req[1].data.request_key,req[3].data.request_key);
    ok(req[3],{id:'second'}); await tick();
    ok(req[4],model('甲')); await second;
    assert.match(p.data.notice,/second/);
  });
});

const event=dataset=>({currentTarget:{dataset}});
const purchaseEvent=event({});
test('展开预约后，选齐日期和时间才能提交，收起预约恢复立即下单',async()=>{
  await pageTest(async(p,req)=>{
    login(p,'a');ok(req[0],model('甲'));await tick();
    p.select(event({field:'schedule'}));
    assert.equal(p.data.scheduleOpen,true);
    await p.submit(purchaseEvent);
    assert.equal(req.length,1);assert.match(p.data.error,/日期和时间/);
    p.select({...event({field:'date'}),detail:{value:'2099-12-15'}});
    await p.submit(purchaseEvent);assert.equal(req.length,1);
    p.select({...event({field:'time'}),detail:{value:'13:00'}});
    p.clearDate();assert.equal(p.data.scheduleOpen,false);assert.equal(p.data.time,'');
    const post=p.submit(purchaseEvent);
    assert.equal(req[1].data.scheduled,null);
    ok(req[1],{id:'right-now'});await tick();ok(req[2],model('甲'));await post;
  });
});
const menu=()=>({...model('甲'),products:[
  {id:'noodle',name:'时蔬拌面',store:'南街面馆',price:1800},
  {id:'rice',name:'香菇鸡肉饭',store:'禾田厨房',price:2200}
],stations:['南门站','海棠站']});
test('已选餐品下架且站点停用时，不代选其他餐品和站点，重选后可继续',async()=>{
  await pageTest(async(p,req)=>{
    login(p,'a');ok(req[0],menu());await tick();
    const remaining=menu();remaining.products.shift();remaining.stations.shift();
    const refresh=p.refresh();ok(req[1],remaining);await refresh;
    assert.equal(p.data.product,-1);assert.equal(p.data.station,-1);
    await p.submit(purchaseEvent);assert.equal(req.length,2);
    p.select(event({field:'product',id:'rice'}));
    p.select({...event({field:'station'}),detail:{value:0}});
    assert.equal(p.data.error,'');
    const submit=p.submit(purchaseEvent);
    assert.equal(req[2].data.station,'海棠站');assert.equal(req[2].data.product,'rice');
    ok(req[2],{id:'M-reselect'});await tick();ok(req[3],remaining);await submit;
  });
});
test('点击餐品卡后切换站点，后台调序及重新进入页面均保留原选择与金额',async()=>{
  await pageTest(async(p,req)=>{
    login(p,'a');ok(req[0],menu());await tick();
    p.select(event({field:'product',id:'rice'}));
    p.select({...event({field:'station'}),detail:{value:'1'}});
    assert.equal(p.data.products[p.data.product].priceText,'¥22.00');
    const reversed=menu();reversed.products.reverse();reversed.stations.reverse();
    const refresh=p.refresh();ok(req[1],reversed);await refresh;
    assert.equal(p.data.products[p.data.product].id,'rice');
    assert.equal(p.data.stations[p.data.station],'海棠站');
    p.onHide();p.onShow();ok(req[2],menu());await tick();
    const submit=p.submit(purchaseEvent);
    assert.equal(req[3].data.product,'rice');assert.equal(req[3].data.station,'海棠站');
    ok(req[3],{id:'M-lunch'});await tick();ok(req[4],menu());await submit;
  });
});
const order={id:'M001',store:'禾田',station:'南门站',amount:2200,stage:'ready',version:6,pickup_code:'x'};

test('回执丢失后主动核对，由服务端回执确定已下单，再下新单使用新编号',async()=>{
  await pageTest(async(p,req)=>{
    login(p,'a');ok(req[0],model('甲'));await tick();
    const first=p.submit(purchaseEvent);req[1].fail();await first;
    assert.equal(p.data.uncertain,true);
    const check=p.refresh();
    assert.equal(new URL(req[2].url).searchParams.get('pending_key'),req[1].data.request_key);
    ok(req[2],{...model('甲'),receipt:'M001',orders:[order]});await check;
    assert.equal(p.data.uncertain,false);assert.match(p.data.notice,/M001/);
    const next=p.submit(purchaseEvent);
    assert.notEqual(req[1].data.request_key,req[3].data.request_key);
    ok(req[3],{id:'M002'});await tick();ok(req[4],model('甲'));await next;
  });
});

test('历史和进行中分别分页，空标签给出对应提示，旧页的响应不能覆盖新页',async()=>{
  await pageTest(async(p,req)=>{
    login(p,'a');ok(req[0],{...model('甲'),orders:[order],total:11,page:1,page_size:10});await tick();
    assert.equal(p.data.pages,2);
    p.turn(event({step:1}));assert.match(req[1].url,/page=2/);
    p.filter(event({tab:'history'}));assert.match(req[2].url,/phase=finished/);
    ok(req[2],{...model('甲'),total:0,page:1,page_size:10});await tick();
    ok(req[1],{...model('甲'),orders:[order]});await tick();
    assert.deepEqual(p.data.orders,[]);assert.match(p.data.emptyText,/暂无历史订单/);
    p.filter(event({tab:'current'}));ok(req[3],model('甲'));await tick();
    assert.match(p.data.emptyText,/暂无进行中/);
  });
});

test('详情按单加载配送手记，反馈与撤回等待核验，页面隐藏立即清除取餐码',async()=>{
  await pageTest(async(p,req)=>{
    login(p,'a');ok(req[0],{...model('甲'),orders:[order]});await tick();
    const row=event({id:'M001'});
    p.openOrder(row);assert.match(req[1].url,/orders\/M001\/progress$/);
    const milestones=[{at:1780000000,label:'已下单'}];
    ok(req[1],{order,milestones});await tick();
    assert.match(p.data.detail.next,/取餐码/);assert.equal(p.data.journal[0].label,'已下单');
    const report=p.submit(row);assert.deepEqual(req[2].data,{action:'collect',version:6});
    ok(req[2],{});await tick();ok(req[3],{order:{...order,version:7,pickup_reported:true},milestones});await report;
    assert.match(p.data.detail.next,/核验/);
    const undo=p.submit(row);assert.deepEqual(req[4].data,{action:'undo_collect',version:7});
    ok(req[4],{});await tick();ok(req[5],{order,milestones});await undo;
    p.onHide();assert.equal(p.data.detail,null);assert.deepEqual(p.data.journal,[]);
    p.onShow();assert.match(req[6].url,/orders\/M001\/progress$/);
    p.reset();login(p,'b');
    ok(req[6],{order,milestones});ok(req[7],model('乙'));await tick();
    assert.equal(p.data.detail,null);assert.match(p.storageKey,/:b{24}$/);
  });
});


test('重新显示时先查到空回执，迟到成功后点旧的重试按钮不能重复下单',async()=>{
  await pageTest(async(p,req)=>{
    login(p,'a');ok(req[0],model('甲'));await tick();
    const first=p.submit(purchaseEvent);p.onHide();p.onShow();
    ok(req[2],{...model('甲'),receipt:null});await tick();
    assert.equal(p.data.uncertain,true);
    ok(req[1],{id:'M001'});await first;
    const retry=p.submit(purchaseEvent);
    assert.equal(req[3].method,'GET');
    ok(req[3],{...model('甲'),orders:[order]});await retry;
    assert.equal(p.data.uncertain,false);
    assert.equal(req.filter(r=>r.method==='POST').length,1);
  });
});

test('预约请求超时后重试使用原始时间与编号，即使重试时已过预约时间',async()=>{
  await pageTest(async(p,req)=>{
    login(p,'a');ok(req[0],model('甲'));await tick();
    p.setData({date:'2036-12-15',time:'12:00'});
    const original=Date.now;
    try{
      Date.now=()=>new Date('2036/12/15 11:59:59').getTime();
      const first=p.submit(purchaseEvent);req[1].fail();await first;
      Date.now=()=>new Date('2036/12/15 12:00:01').getTime();
      const retry=p.submit(purchaseEvent);
      assert.deepEqual(req[2].data,req[1].data);
      ok(req[2],{id:'scheduled'});await tick();ok(req[3],model('甲'));await retry;
      assert.equal(p.data.date,'');
    }finally{Date.now=original}
  });
});

test('未配置服务域名的真机环境不能把客户请求发往回环地址',async()=>{
  await pageTest(async(p,req)=>{
    globalThis.wx.getDeviceInfo=()=>({platform:'android'});
    login(p,'a');await tick();
    assert.equal(req.length,0);assert.match(p.data.error,/HTTPS/);
  });
});

test('关闭小程序后只恢复本人未确认的请求，先核对并且不自动重新下单',async()=>{
  const storage=new Map();
  let sent;
  await pageTest(async(p,req)=>{
    login(p,'private-a');ok(req[0],model('甲'));await tick();
    const first=p.submit(purchaseEvent);sent=req[1].data;
    assert.equal(storage.size,1);
    assert.deepEqual([...storage.values()][0],sent);
    assert.doesNotMatch(JSON.stringify([...storage]),/private-a|甲|pickup_code/);
    req[1].fail();await first;
  },storage);
  await pageTest(async(p,req)=>{
    login(p,'private-b');ok(req[0],model('乙'));await tick();
    assert.equal(req.length,1);assert.equal(p.data.uncertain,false);
    p.reset();login(p,'private-a');ok(req[1],model('甲'));await tick();
    assert.equal(req[2].method,'GET');
    assert.equal(new URL(req[2].url).searchParams.get('pending_key'),sent.request_key);
    ok(req[2],{...model('甲'),receipt:'M-TWO'});await tick();
    assert.equal(storage.size,0);assert.equal(p.data.uncertain,false);
    assert.match(p.data.notice,/M-TWO/);
    assert.equal(req.filter(r=>r.method==='POST').length,0);
  },storage);
});

test('重启后尚无回执时展示原餐品和站点，显式重试只发送原请求',async()=>{
  const storage=new Map();let sent;
  await pageTest(async(p,req)=>{
    login(p,'a');ok(req[0],model('甲'));await tick();
    const first=p.submit(purchaseEvent);sent=req[1].data;
    req[1].fail();await first;p.reset();
  },storage);
  await pageTest(async(p,req)=>{
    login(p,'a');ok(req[0],model('甲'));await tick();
    ok(req[1],{...model('甲'),receipt:null});await tick();
    assert.match(p.data.pendingText,/鸡肉饭.*南门站/);
    const retry=p.submit(purchaseEvent);assert.deepEqual(req[2].data,sent);
    ok(req[2],{id:'M001'});await tick();ok(req[3],model('甲'));await retry;
    assert.equal(storage.size,0);
  },storage);
});

test('存储空间不足时不发送无法恢复的下单请求，仍能查看订单',async()=>{
  await pageTest(async(p,req)=>{
    login(p,'a');ok(req[0],{...model('甲'),orders:[order]});await tick();
    wx.setStorageSync=()=>{throw Error('quota')};
    const result=p.submit(purchaseEvent);
    assert.equal(req.length,1);
    await result;assert.match(p.data.error,/存储/);
    assert.equal(p.data.orders[0].id,'M001');
  });
});


test('损坏的记录不自动提交，只允许核对后清除本账号的损坏项，读取异常不会清理',async()=>{
  const storage=new Map([['unrelated','保留']]);
  await pageTest(async(p,req)=>{
    login(p,'a');ok(req[0],model('甲'));await tick();
    const first=p.submit(purchaseEvent);req[1].fail();await first;
  },storage);
  const slot=[...storage.keys()].find(k=>k!=='unrelated');
  storage.set(slot,{request_key:'incomplete'});
  await pageTest(async(p,req)=>{
    const read=wx.getStorageSync;
    wx.getStorageSync=()=>{throw Error('temporary')};
    login(p,'a');ok(req[0],model('甲'));await tick();
    assert.equal(p.data.corrupt,false);
    assert.equal(storage.size,2);
    wx.getStorageSync=read;
    const retry=p.refresh();ok(req[1],model('甲'));await retry;
    assert.equal(p.data.corrupt,true);
    p.clearCorrupt();
    ok(req[2],model('甲'));await tick();
    assert.equal(p.data.storageError,'');
    assert.deepEqual([...storage.keys()],['unrelated']);
    assert.ok(req.every(r=>r.method==='GET'));
  },storage);
});

test('微信登录只提交临时凭证，使用服务器会话，退出即清除并撤销会话',async()=>{
  await pageTest(async(p,req)=>{
    await tick();
    assert.deepEqual(req[0].data,{code:'temporary'});
    assert.equal(req[0].header.Authorization,undefined);
    assert.equal(req[0].url,'https://trial.example.org/api/session/wechat');
    ok(req[0],{portal:'customer',session:'ws.test'});await tick();
    assert.equal(req[1].header.Authorization,'Bearer ws.test');
    assert.ok(req[1].url.startsWith('https://trial.example.org/api/'));
    ok(req[1],model('甲'));await tick();
    assert.equal(p.data.signed,true);
    assert.doesNotMatch(JSON.stringify(p.data),/temporary|ws\.test/);
    p.reset();assert.equal(p.key,'');assert.equal(req[2].method,'DELETE');
    ok(req[2],{});
  },new Map(),'https://trial.example.org',wx=>{
    wx.getDeviceInfo=()=>({platform:'android'});
    wx.login=opts=>opts.success({code:'temporary'});
  });
});

test('迟到的微信登录不能替换后续登录，旧会话会被注销',async()=>{
  await pageTest(async(p,req)=>{
    wx.login=opts=>opts.success({code:'temporary'});
    const attempt=p.enterCustomer();await tick();
    p.reset();login(p,'new');ok(req[1],model('乙'));await tick();
    ok(req[0],{portal:'customer',session:'ws.old'});await attempt;
    assert.match(p.storageKey,/:b{24}$/);assert.equal(p.key,'new');
    assert.equal(req[2].method,'DELETE');assert.equal(req[2].header.Authorization,'Bearer ws.old');
    ok(req[2],{});
  },new Map(),'https://trial.example.org');
});

test('取消订单需要二次确认，成功后详情归档且不能重复取消',async()=>{
  await pageTest(async(p,req)=>{
    const o={id:'M702',stage:'pending',version:1,amount:2200,actions:['cancel']};
    login(p,'a');ok(req[0],{...model('甲'),orders:[o]});await tick();
    p.openOrder(event({id:o.id}));ok(req[1],{order:o,milestones:[]});await tick();
    p.askCancel();assert.equal(p.data.cancelVersion,1);assert.equal(req.length,2);
    const done=p.submit(event({id:o.id,action:'cancel'}));
    assert.deepEqual(req[2].data,{action:'cancel',version:1});
    ok(req[2],{id:o.id});await tick();
    ok(req[3],{order:{...o,stage:'cancelled',version:2,actions:[]},milestones:[]});await done;
    assert.equal(p.data.detail.canCancel,false);
    assert.equal(p.data.cancelVersion,0);
  });
});

test('售后表单在刷新时保留，回执丢失后重试沿用编号，公开答复可见',async()=>{
  await pageTest(async(p,req)=>{
    const row={id:order.id,action:'support'};
    const current={order,milestones:[],support:[],support_kinds:['refund','complaint']};
    login(p,'a');ok(req[0],{...model('甲'),orders:[order]});await tick();
    p.openOrder(event(row));ok(req[1],current);await tick();
    p.chooseSupport(event({kind:'refund'}));p.inputSupport({detail:{value:'包装破损'}});
    const refresh=p.refresh();ok(req[2],current);await refresh;
    assert.equal(p.data.supportText,'包装破损');
    const save=p.submit(event(row));req[3].fail();await save;
    const retry=p.submit(event(row));
    assert.deepEqual(req[3].data,req[4].data);assert.equal(req[4].data.kind,'refund');
    assert.match(req[4].url,/orders\/M001\/support$/);
    ok(req[4],{id:1});await tick();
    ok(req[5],{...current,support_kinds:[],support:[{id:1,label:'退款申请',opened:123,reply:'已联系门店'}]});await retry;
    assert.equal(p.data.support[0].reply,'已联系门店');assert.equal(p.data.supportText,'');
  });
});
