import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';

const require=createRequire(import.meta.url);
const config=require('../build/miniprogram/services/fulfillment-config.js');
const {customer,FulfillmentError}=require('../build/miniprogram/services/fulfillment.js');
const {menuView,progressView}=require('../build/miniprogram/core/fulfillment.js');

function platform(t){
  const original={...config};
  const calls=[],logins=[];
  Object.assign(config,{serviceOrigin:'',localPort:19118,wechatEnabled:false});
  globalThis.wx={
    getDeviceInfo:()=>({platform:'devtools'}),
    getAccountInfoSync:()=>({miniProgram:{envVersion:'develop'}}),
    login:options=>logins.push(options),
    request(options){
      calls.push(options);
      return {abort(){}};
    }
  };
  t.after(()=>{Object.assign(config,original);delete globalThis.wx});
  return {calls,logins};
}

test('同一模块按每次登录的配置区分本机试用与 HTTPS，回执按域名隔离',async t=>{
  const {calls,logins}=platform(t);
  const scope='a'.repeat(24),localKey=customer.receiptKey(scope);
  const local=customer.openSession(()=>true);
  assert.equal(calls[0].url,'http://127.0.0.1:19118/api/local/customer-session');
  assert.equal(calls[0].header['X-Mozi-Miniprogram'],'1');
  calls[0].success({statusCode:200,data:{portal:'customer',session:'ws.local'}});
  assert.equal(await local,'ws.local');
  assert.equal(logins.length,0);
  config.serviceOrigin='https://delivery.example.org';
  assert.notEqual(customer.receiptKey(scope),localKey);
  const remote=customer.openSession(()=>true);
  logins[0].success({code:'temporary'});
  await Promise.resolve();
  assert.equal(calls[1].url,'https://delivery.example.org/api/session/wechat');
  assert.deepEqual(calls[1].data,{code:'temporary'});
  assert.deepEqual(calls[1].header,{'Content-Type':'application/json'});
  calls[1].success({statusCode:200,data:{portal:'customer',session:'ws.remote'}});
  assert.equal(await remote,'ws.remote');
});

test('正式版与无服务域名的真机在领取微信临时凭证前停止，过期页面不交换临时凭证',async t=>{
  const {calls,logins}=platform(t);
  wx.getAccountInfoSync=()=>({miniProgram:{envVersion:'release'}});
  await assert.rejects(customer.openSession(()=>true),/HTTPS/);
  wx.getDeviceInfo=()=>({platform:'android'});
  config.wechatEnabled=true;
  await assert.rejects(customer.openSession(()=>true),/HTTPS/);
  assert.equal(logins.length,0);
  config.serviceOrigin='https://delivery.example.org';
  let active=true;
  const attempt=customer.openSession(()=>active);
  active=false;
  logins[0].success({code:'expired'});
  assert.equal(await attempt,undefined);
  assert.equal(calls.length,0);
});

test('订单和回执编号作为独立参数传递，冲突保留状态，网络错误不重放写入',async t=>{
  const {calls}=platform(t);
  const key='ws.customer',id='M #1&2';
  const intent={request_key:'request&key=1',product:'rice',station:'南门站',scheduled:null};
  const load=customer.workspace(key,true,3,intent);
  assert.equal(calls[0].method,'GET');
  assert.deepEqual(Object.fromEntries(new URL(calls[0].url).searchParams),
    {phase:'finished',page:'3',pending_key:intent.request_key});
  calls[0].success({statusCode:200,data:{}});
  await load;
  const cancel=customer.change(key,id,'cancel',9);
  assert.equal(new URL(calls[1].url).pathname,'/api/orders/'+encodeURIComponent(id)+'/actions');
  assert.deepEqual(calls[1].data,{action:'cancel',version:9});
  calls[1].success({statusCode:409,data:{detail:'订单已更新'}});
  await assert.rejects(cancel,e=>e instanceof FulfillmentError&&e.status===409&&e.message==='订单已更新');
  const order=customer.purchase(key,intent);
  assert.deepEqual(calls[2].data,intent);
  calls[2].fail({errMsg:'internal transport error'});
  await assert.rejects(order,/连接配送服务失败/);
  assert.equal(calls.length,3);
  assert.ok(calls.every(r=>r.header.Authorization==='Bearer '+key&&r.timeout===8000));
});

test('顾客列表和详情使用相同订单映射，取消确认仅对原版本生效，手记倒序不改原记录',()=>{
  const order={id:'A',version:2,stage:'pending',amount:1920,actions:['cancel']};
  const milestones=[{label:'下单',at:1000},{label:'已通知商家',at:1020}];
  const menu=menuView({orders:[order],products:[],stations:[],receipt_scope:'private'},
    {productId:null,stationId:null,history:false});
  const progress=progressView({order,milestones,support_kinds:['complaint']},1);
  assert.deepEqual(menu.orders[0],progress.detail);
  assert.equal(menu.orders[0].price,'19.20');
  assert.equal('receipt_scope' in menu,false);
  assert.equal(progress.canComplain,true);
  assert.equal(progress.canRefund,false);
  assert.equal(progress.cancelVersion,0);
  assert.equal(progressView({order,milestones},2).cancelVersion,2);
  assert.equal(progress.journal[0].label,'已通知商家');
  assert.equal(milestones[0].label,'下单');
});
