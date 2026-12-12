import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const require=createRequire(import.meta.url);
const {stations,nodes,shortestRoute,sampleRoute}=require('../build/miniprogram/pages/station-sim/network');
let template;
global.Page=options=>{template=options};
require('../build/miniprogram/pages/station-sim/index');
delete global.Page;
for(const [index,station] of stations.entries()){
  test(station.name+' route ends exactly at the receiving station',()=>{
    const path=shortestRoute(station.node);
    assert.deepEqual(sampleRoute(path,0).position,nodes[0]);
    assert.deepEqual(sampleRoute(path,1),{flown:path,planned:[],position:nodes[station.node]});
    const page={...template,data:{...template.data},setData(fields){Object.assign(this.data,fields)}};
    page.configure(index);
    page.action();
    page.stop();
    assert.equal(page.data.phase,'flying');
    page.last-=page.duration+1;
    page.tick();
    assert.equal(page.data.phase,'arrived');
    assert.equal(page.data.percent,100);
    page.action();
    assert.equal(page.data.phase,'received');
    page.action();
    assert.equal(page.data.phase,'ready');
  });
}
