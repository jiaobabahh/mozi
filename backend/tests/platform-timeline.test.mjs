import test from 'node:test';
import assert from 'node:assert/strict';
import {clock,tracksFor,frameFor} from '../platform_web/timeline.js';
import {segments} from '../fulfillment/web/map-data.js';

function leg(drone_id, num, start, target=114.06) {
  const row=(t,lon)=>({time:start+t, lon, lat:22.55, alt:120});
  return {drone_id,id:'任务-0'+num,start,pickup_at:start+420,depart_at:start+450,
    delivered_at:start+870,return_at:start+900,
    timeline:[row(0,114.08),row(420,target),row(450,target),row(870,114.08),row(900,114.08)]};
}
const routes=[{store:'甲',station:'南'},{store:'乙',station:'北'},{store:'丙',station:'西'}];

test('按设备合并连续任务，每架机只显示一个位置，任务编号决定关联路线',()=>{
  const list=tracksFor({jobs:[leg('A',2,1200),leg('B',3,0),leg('A',1,0)]},routes);
  assert.deepEqual(list.map(t=>t.id),['A','B']);
  assert.equal(frameFor(list[0],0).route.store,'甲');
  assert.equal(frameFor(list[0],1030).phase,'等待出发');
  assert.equal(frameFor(list[0],1300).route.store,'乙');
  assert.equal(frameFor(list[1],700).route.store,'丙');
  assert.equal(frameFor(list[1],1111).plan.length,0);
});

test('仿真轨迹按时标插值，长航段不中断，取货停留不产生位移',()=>{
  const [track]=tracksFor({jobs:[leg('A',1,0)]},routes);
  const midway=frameFor(track,210);
  assert.ok(Math.abs(midway.last.longitude-114.07)<1e-7);
  assert.equal(midway.last.altitude_m,120);
  assert.equal(midway.points.at(-1),midway.plan[0]);
  assert.equal(frameFor(track,435).last.longitude,114.06);
  assert.equal(frameFor(track,435).phase,'取货中');
  assert.equal(segments(frameFor(track,900).points).length,1);
  assert.equal(clock(7322.8),'122:02');
});

test('外加任务使用自己的任务标识，不按列表索引覆盖原单',()=>{
  const job={...leg('A',1,0),id:'追加任务'};
  const [track]=tracksFor({jobs:[job]},[...routes,{task:job.id,store:'丁',station:'东'}]);
  assert.equal(frameFor(track,70).station,'东');
});
