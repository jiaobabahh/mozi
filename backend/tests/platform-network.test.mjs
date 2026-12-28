import test from 'node:test';
import assert from 'node:assert/strict';
import {drawScene} from '../fulfillment/web/air-draw.js';
import {drawNetwork,networkGeometry} from '../fulfillment/web/air-network.js';
import {mercator,projection} from '../fulfillment/web/air-geometry.js';
import {obstaclesFor,poolLabel} from '../platform_web/timeline.js';

function fixture(){
  return {
    revision:1,closed:['E2'],layers:[120,160,200],
    nodes:[
      {id:'A',kind:'base',lon:114.04,lat:22.54},
      {id:'B',kind:'junction',lon:114.05,lat:22.54},
      {id:'C',kind:'dropoff',lon:114.06,lat:22.54}
    ],
    edges:[{id:'E1',a:'A',b:'B'},{id:'E2',a:'B',b:'C'}]
  };
}
const camera={...mercator({longitude:114.05,latitude:22.54}),scale:.18,tilt:54,yaw:-10,boost:4};
function context(){
  let points=[],dash=[];
  return {
    lines:[],text:[],circles:[],
    clearRect(){},save(){},restore(){},fill(){},
    beginPath(){points=[]},
    arc(x,y,r){this.circles.push([x,y,r])},
    moveTo(x,y){points.push({x,y})},
    lineTo(x,y){points.push({x,y})},
    setLineDash(d){dash=d},
    stroke(){this.lines.push({points,dash})},
    strokeText(){},fillText(t){this.text.push(t)}
  };
}

test('航网只复制地理坐标并缓存，按修订号刷新封闭状态，忽略无效边',()=>{
  const network=fixture();
  network.nodes.push({id:'X',lon:NaN,lat:22.6});
  network.edges.push({id:'E3',a:'X',b:'B'},{id:'E4',a:'B',b:'B'});
  const shape=networkGeometry(network);
  assert.equal(shape.nodes.length,3);
  assert.equal(shape.edges.length,2);
  assert.equal(shape.edges[1].closed,true);
  assert.equal(networkGeometry(network),shape);
  assert.equal(network.nodes[0].x,undefined);
  network.revision++;
  network.closed=[];
  network.edges[0].closed=true;
  const updated=networkGeometry(network);
  assert.notEqual(updated,shape);
  assert.deepEqual(updated.edges.map(e=>e.closed),[true,false]);
  assert.equal(networkGeometry(null),null);
});

test('同站同时交付没有虚构先后次序，异站仍显示逐单交付顺序',()=>{
  const job={manifest:[{id:'A',delivered_at:30},{id:'B',delivered_at:30}]};
  assert.equal(poolLabel(job,'B'),'同站合送 2 单');
  job.manifest[1].delivered_at=60;
  assert.equal(poolLabel(job,'B'),'合送 2/2');
  assert.equal(poolLabel({id:'A'},'A'),'');
});

test('航网与站点共享投影，红色封闭虚线和所选航段可见，不截获航线点击',()=>{
  const network=fixture();
  for(const [tilt,yaw] of [[0,0],[54,-10],[64,126]]){
    const view=projection({...camera,tilt,yaw},860,540),ctx=context();
    const data={sites:[],jobs:[],network,edgeId:'E2'};
    const drawn=drawScene(ctx,view,data);
    const closed=ctx.lines.find(line=>line.dash.length>0);
    const {x,y}=view.position({longitude:114.06,latitude:22.54});
    assert.deepEqual(closed.points[1],{x,y});
    assert.deepEqual(ctx.text,['E2']);
    assert.deepEqual(drawn.targets,[]);
    assert.deepEqual(drawn.markers,[]);
    const hidden=context();
    drawScene(hidden,view,data,0,false,false);
    const legacy=context();
    drawScene(legacy,view,{jobs:[],sites:[]});
    assert.deepEqual(hidden.lines,legacy.lines);
    assert.equal(hidden.text.length,0);
  }
});

test('关闭航网仍保留模拟障碍的真实顶高和轮廓，旧预演没有障碍字段也能绘制',()=>{
  const view=projection(camera,860,540),ctx=context();
  const corners=[{lon:114.049,lat:22.541},{lon:114.051,lat:22.541},
    {lon:114.051,lat:22.539},{lon:114.049,lat:22.539}];
  const obstacles=obstaclesFor({obstacles:[{corners,height_m:320}]});
  assert.deepEqual(obstaclesFor({}),[]);
  assert.deepEqual(obstacles[0][0],{longitude:114.049,latitude:22.541,altitude_m:320});
  drawScene(ctx,view,{sites:[],jobs:[],network:fixture(),obstacles},0,false,false);
  const roof=ctx.lines.at(-1);
  assert.equal(roof.points.length,5);
  const {x,y}=view.position(obstacles[0][0]);
  assert.deepEqual(roof.points[0],{x,y});
});

test('街道缩放下穿越视口与相机后方的航段先裁剪，避免超长虚线与无穷坐标',()=>{
  const network=fixture();
  network.nodes[0].lat=22.62;
  network.nodes[2].lat=22.46;
  for(const yaw of [0,75,180,253]){
    const view=projection({...camera,scale:2.5,tilt:65,yaw},600,360),ctx=context();
    drawNetwork(ctx,view,network,'E1');
    assert.deepEqual(ctx.text,['E1']);
    const closed=ctx.lines.find(line=>line.dash.length);
    assert.ok(closed);
    for(const {x,y} of closed.points){
      assert.ok(x>=-1e-6&&x<=view.w+1e-6);
      assert.ok(y>=-1e-6&&y<=view.h+1e-6);
    }
  }
});
