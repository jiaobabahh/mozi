import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

const source=await readFile(new URL('../fulfillment/web/partner-flow.js',import.meta.url),'utf8');
const {queueGuide,orderStep,deviceGuide}=await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));

test('两个工作台按服务端时间展示等候时长，过夜不再显示四位分钟数',async()=>{
  const ui=await readFile(new URL('../fulfillment/web/workspace-ui.js',import.meta.url),'utf8');
  const {waitTime}=await import('data:text/javascript;base64,'+Buffer.from(ui).toString('base64'));
  assert.equal(waitTime(5,9),'刚刚');
  assert.equal(waitTime(3600,1),'59 分钟');
  assert.equal(waitTime(3600,0),'1 小时');
  assert.equal(waitTime(1025*60,0),'17 小时 5 分');
  assert.equal(waitTime(49*3600,0),'2 天 1 小时');
});

test('商家空分类优先引导处理其他队列，历史数量不作为待办',()=>{
  const model={role:'merchant',tab:'pending',tabs:[
    {id:'pending',count:0},{id:'preparing',count:2},{id:'finished',count:12}
  ]};
  assert.equal(queueGuide(model).next.id,'preparing');
  model.tabs[1].count=0;
  assert.equal(queueGuide(model).next,undefined);
  assert.match(orderStep({stage:'queued',actions:[],owner:'调度值班'},'merchant'),/等待调度值班分配/);
});

test('配送概览按全队列订单统计，合送和分页不改变数量',()=>{
  const model={role:'carrier',tab:'all',tabs:[{id:'all',count:12}],
    stage_counts:{assigned:10,transit:2},orders:[{id:'A',companion:{id:'B'}},{id:'B',companion:{id:'A'}}]};
  const {tip,active}=queueGuide(model);
  assert.equal(active.count,12);
  assert.match(tip,/待接货 10 单.*配送中 2 单.*等站点交接 0 单/);
});

test('接货指引服从服务端可执行动作，到站后等待站点逐单交接',()=>{
  const order={station:'海棠站',stage:'assigned',actions:[]};
  assert.equal(orderStep(order,'carrier'),'核对设备状态');
  assert.match(orderStep({...order,actions:['load']},'carrier'),/接货后送往海棠站/);
  assert.equal(orderStep({...order,stage:'arrived'},'carrier'),'等待海棠站交接');
  assert.match(orderStep({...order,stage:'arrived',actions:['handover']},'station'),/交接后核验/);
});

test('顾客已反馈领取仍需站点核验，商家只跟进进度',()=>{
  const order={stage:'ready',actions:['verify_pickup'],station:'海棠站'};
  assert.match(orderStep(order,'station'),/顾客出示取餐码/);
  assert.match(orderStep({...order,pickup_reported:true},'station'),/仍需核验/);
  assert.equal(orderStep({...order,actions:[]},'merchant'),'等待海棠站核验');
});

test('主动下线、等待充电、状态过期和设备执行中有不同的下一步',()=>{
  const d={online:true,telemetry_fresh:true,order_id:'A',battery:85};
  assert.match(deviceGuide({...d,online:false,manually_offline:true}),/请先上线/);
  assert.match(deviceGuide({...d,charge_station:'海棠站',blocked:'充电排队中'}),/海棠站.*充电排队中/);
  assert.match(deviceGuide({...d,blocked:'电量低于 20%'}),/电量低于 20%/);
  assert.match(deviceGuide({...d,telemetry_fresh:false}),/过期/);
  assert.equal(deviceGuide(d),'执行中');
});
