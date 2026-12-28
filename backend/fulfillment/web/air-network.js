import {mercator} from './air-geometry.js';
import {mappable} from './map-data.js';

// The network is a shared horizontal footprint for all flight levels. Real
// paths retain their own altitude, timestamps and hit targets in air-draw.
const cache=new WeakMap();
export function networkGeometry(network){
  if(!network?.nodes?.length||!network.edges?.length)return null;
  const previous=cache.get(network);
  if(previous&&previous.revision===network.revision)return previous;
  const nodes=[],edges=[],index=new Map(),closed=new Set(network.closed);
  for(const {id,kind,lon,lat} of network.nodes){
    const geo={longitude:lon,latitude:lat};
    if(!mappable(geo)||index.has(id))continue;
    index.set(id,nodes.length);
    nodes.push({...geo,...mercator(geo),junction:kind==='junction'});
  }
  for(const edge of network.edges){
    const a=index.get(edge.a),b=index.get(edge.b);
    if(a==null||b==null||a===b)continue;
    edges.push({a,b,id:edge.id,closed:edge.closed||closed.has(edge.id)});
  }
  if(!edges.length)return null;
  const geometry={revision:network.revision,nodes,edges};
  cache.set(network,geometry);
  return geometry;
}

// Clip before stroking. At street zoom an endpoint can fall behind the
// camera, and an unclipped dotted stroke could be millions of pixels long.
function clip(a,b,view){
  if(a.visible&&b.visible)return [a,b];
  if(a.depth<1&&b.depth<1)return null;
  const {ox,oy,w,h}=view;
  const plane=p=>{
    const z=p.depth,s=Math.max(1,z);
    const x=(p.x-ox)*s+ox*z,y=(p.y-oy)*s+oy*z;
    return [x,w*z-x,y,h*z-y,z-1];
  };
  const start=plane(a),end=plane(b);
  let lo=0,hi=1;
  for(let i=0;i<5;i++){
    const u=start[i],v=end[i];
    if(u<0&&v<0)return null;
    if(u<0)lo=Math.max(lo,u/(u-v));
    if(v<0)hi=Math.min(hi,u/(u-v));
    if(lo>hi)return null;
  }
  const point=t=>{
    const z=a.depth+(b.depth-a.depth)*t;
    return {x:(start[0]+(end[0]-start[0])*t)/z,y:(start[2]+(end[2]-start[2])*t)/z};
  };
  return [point(lo),point(hi)];
}

export function drawNetwork(ctx,view,network,selected){
  const geometry=networkGeometry(network);
  if(!geometry)return;
  const points=geometry.nodes.map(({x,y})=>{
    const p=view.point(x,y);
    p.visible=p.depth>=1&&p.x>=0&&p.y>=0&&p.x<=view.w&&p.y<=view.h;
    return p;
  });
  const alerts=[];
  ctx.save();
  ctx.beginPath();
  for(const edge of geometry.edges){
    const segment=clip(points[edge.a],points[edge.b],view);
    if(!segment)continue;
    const [a,b]=segment;
    if(edge.closed||edge.id===selected){
      alerts.push({a,b,edge});
      continue;
    }
    ctx.moveTo(a.x,a.y);
    ctx.lineTo(b.x,b.y);
  }
  ctx.lineWidth=1.4;
  ctx.strokeStyle=view.hasMap?'#9be1f398':'#8cd4ea75';
  ctx.stroke();
  ctx.beginPath();
  for(const [i,p] of points.entries()){
    if(!p.visible||!geometry.nodes[i].junction)continue;
    ctx.moveTo(p.x+2.4,p.y);
    ctx.arc(p.x,p.y,2.4,0,Math.PI*2);
  }
  ctx.fillStyle='#97d8ecbd';
  ctx.fill();
  // A closed link stays dashed even while it is selected for reopening.
  for(const {a,b,edge} of alerts){
    const color=edge.closed?'#ff8068':'#ffd25e';
    ctx.beginPath();ctx.moveTo(a.x,a.y);ctx.lineTo(b.x,b.y);
    ctx.lineWidth=5;ctx.strokeStyle='#071a2ac9';ctx.stroke();
    ctx.setLineDash(edge.closed?[7,5]:[]);
    ctx.lineWidth=3;ctx.strokeStyle=color;ctx.stroke();
    ctx.setLineDash([]);
    const x=(a.x+b.x)/2,y=(a.y+b.y)/2;
    if(edge.closed){
      ctx.beginPath();ctx.arc(x,y,6,0,Math.PI*2);
      ctx.fillStyle='#381d24';ctx.fill();
      ctx.moveTo(x-3,y);ctx.lineTo(x+3,y);ctx.lineWidth=2;ctx.stroke();
    }
    if(edge.id===selected){
      ctx.font='bold 12px "Segoe UI",sans-serif';ctx.textAlign='center';
      ctx.lineWidth=4;ctx.strokeStyle='#071a2a';ctx.fillStyle=color;
      ctx.strokeText(edge.id,x,y-10);ctx.fillText(edge.id,x,y-10);
    }
  }
  ctx.restore();
}
