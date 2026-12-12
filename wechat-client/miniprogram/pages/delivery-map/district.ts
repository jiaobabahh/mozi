type Point = [number, number, number];
type Face = {vertices:Point[]; color:string; floors?:number};

export type DistrictPlace = 'store' | 'pickup';
export interface DistrictCamera { perspective:boolean; yaw:number; zoom:number; focus:DistrictPlace|null; selected:DistrictPlace }
export interface DistrictSurface { node:NativeCanvas; width:number; height:number }
export type DistrictPins = Record<DistrictPlace,{left:number;top:number}>;
export const districtPinWidth=76;
export const districtPinHeight=40;

const spots = {store:{x:-18,z:3,height:11},pickup:{x:24,z:2,height:9}};
const buildings = [
  [-55,19,13,13,20,0],[-39,22,14,13,29,1],[-22,24,13,12,35,2],[-6,24,13,13,29,0],
  [11,21,15,14,25,1],[30,22,15,14,32,2],[49,20,12,13,22,0],
  [-54,1,14,13,15,1],[-37,1,13,14,21,0],[-18,3,17,16,11,3],[4,3,13,12,12,1],
  [24,2,12,11,9,4],[46,1,13,14,21,2],[-50,-22,13,15,12,2],[-31,-23,13,15,9,0],
  [34,-22,13,12,9,0],[50,-24,15,12,15,1],[-46,42,17,13,36,1],[-26,42,17,13,41,0],
  [-6,42,16,13,37,2],[13,42,15,13,41,0],[32,42,15,13,34,1],[52,41,13,13,25,2],
];
const colors = [
  ['#6E9E95','#305457','#244148'],['#8FA392','#4C6662','#344C50'],['#6F9CAA','#315366','#253F51'],
  ['#82DCBE','#318C7D','#205A5A'],['#F1BF76','#AC7849','#7B573C'],
];

function rectangle(x:number,z:number,w:number,d:number,y=0):Point[] {
  return [[x-w/2,y,z-d/2],[x+w/2,y,z-d/2],[x+w/2,y,z+d/2],[x-w/2,y,z+d/2]];
}

type GroundPoint = [number,number];
interface SimFlight {flown:GroundPoint[];planned:GroundPoint[];position:GroundPoint;name:string}

export function drawDistrict(surface:DistrictSurface,camera:DistrictCamera,flight?:SimFlight):DistrictPins {
  const {node,width,height}=surface;
  const dpi=Math.min(2,wx.getWindowInfo().pixelRatio||1);
  if(node.width!==Math.round(width*dpi)||node.height!==Math.round(height*dpi)){
    node.width=Math.round(width*dpi);
    node.height=Math.round(height*dpi);
  }
  const ctx=node.getContext('2d');
  ctx.setTransform(dpi,0,0,dpi,0,0);

  const pitch=camera.perspective ? .59 : Math.PI/2;
  const angle=camera.perspective?camera.yaw:0;
  const focalX=camera.focus?spots[camera.focus].x*.45:0;
  const unit=Math.min(width/104,height/92)*camera.zoom*(camera.focus?1.1:1);
  const cos=Math.cos(angle),sin=Math.sin(angle),pitchCos=Math.cos(pitch),pitchSin=Math.sin(pitch);
  function project([x,y,z]:Point):Point{
    const u=(x-focalX)*cos+z*sin;
    const v=-(x-focalX)*sin+z*cos;
    const depth=166+v*pitchCos-y*pitchSin;
    const scale=camera.perspective?unit*166/Math.max(48,depth):unit;
    return [width*.5+u*scale,height*.59-(y*pitchCos+v*pitchSin)*scale,depth];
  }
  function path(vertices:Point[]) {
    ctx.beginPath();
    vertices.forEach((vertex,index)=>{
      const [x,y]=project(vertex);
      if(index===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);
    });
  }
  function polygon(vertices:Point[],color:string,stroke='#A9C8C559'){
    path(vertices);
    ctx.closePath();
    ctx.fillStyle=color;
    ctx.fill();
    ctx.strokeStyle=stroke;
    ctx.lineWidth=.6;
    ctx.stroke();
  }
  function dashedLine(vertices:Point[]){
    path(vertices);
    ctx.strokeStyle='#A0B4A595';
    ctx.lineWidth=1;
    ctx.setLineDash([4,6]);
    ctx.stroke();
    ctx.setLineDash([]);
  }

  ctx.fillStyle='#102D32';
  ctx.fillRect(0,0,width,height);
  for(const [x,z,w,d] of [[-36,3,58,19],[24,3,55,19],[-3,31,114,32],[-33,-21,54,22],[43,-21,40,22]]){
    polygon(rectangle(x,z,w,d),'#294C42');
  }
  polygon(rectangle(0,-10,160,7,.01),'#2B424A');
  polygon(rectangle(0,15,154,4,.02),'#304950');
  polygon(rectangle(-5,-8,4,130,.03),'#304950');
  polygon(rectangle(-4,-24,28,14,.04),'#64856C');
  dashedLine([[-74,.05,-10],[74,.05,-10]]);
  dashedLine([[-74,.05,15],[74,.05,15]]);
  for(let stripe=0;stripe<6;stripe++)polygon(rectangle(-16+stripe*1.2,-10,.45,5,.06),'#B1C5AB');
  const faces:Face[]=[];
  for(const [x,z,w,d,h,type] of buildings){
    if(camera.perspective){
      polygon(rectangle(x+h*.09,z+h*.06,w+h*.12,d+h*.08),'#162F38','#162F38');
    }
    const roof=rectangle(x,z,w,d,h);
    if(camera.perspective){
      const base=rectangle(x,z,w,d);
      for(let side=0;side<4;side++){
        const next=(side+1)%4;
        faces.push({vertices:[base[side],base[next],roof[next],roof[side]],color:colors[type][side%2+1],floors:Math.min(7,Math.floor(h/4))});
      }
    }
    faces.push({vertices:roof,color:colors[type][0]});
  }
  const depth=({vertices}:Face)=>vertices.reduce((sum,point)=>sum+project(point)[2],0)/vertices.length;
  faces.sort((a,b)=>depth(b)-depth(a));
  for(const {vertices,color,floors} of faces){
    polygon(vertices,color);
    if(!floors)continue;
    const [a,b,top]=vertices;
    const dx=(b[0]-a[0])*.13,dz=(b[2]-a[2])*.13;
    ctx.strokeStyle='#9BD9BE80';
    ctx.lineWidth=.7;
    for(let floor=1;floor<=floors;floor++){
      const y=top[1]*floor/(floors+1);
      path([[a[0]+dx,y,a[2]+dz],[b[0]-dx,y,b[2]-dz]]);
      ctx.stroke();
    }
  }

  let firstPin:{left:number;top:number}|undefined;
  function label(place:DistrictPlace){
    const target=flight?.planned[flight.planned.length-1] ?? flight?.position;
    const {x,z,height:buildingHeight}=place==='pickup'&&target
      ? {x:target[0],z:target[1],height:12} : spots[place];
    const [left,top]=project([x,camera.perspective?buildingHeight:0,z]);
    const safeX=Math.max(43,Math.min(width-43,left));
    let safeY=Math.max(86,Math.min(height-16,top));
    if(firstPin && Math.abs(safeX-firstPin.left)<districtPinWidth+6 && Math.abs(safeY-firstPin.top)<districtPinHeight+8){
      const offset=districtPinHeight+10;
      safeY=firstPin.top+offset<=height-16?firstPin.top+offset:firstPin.top-offset;
    }
    ctx.beginPath();ctx.moveTo(left,top);ctx.lineTo(safeX,safeY-6);
    ctx.strokeStyle='#FFF5D5';ctx.lineWidth=1.5;ctx.stroke();
    if(place==='store')firstPin={left:safeX,top:safeY};
    const rectX=safeX-districtPinWidth/2,rectY=safeY-districtPinHeight;
    ctx.fillStyle=camera.selected===place?'#FFF5D5':'#203A4A';
    ctx.fillRect(rectX-2,rectY-2,districtPinWidth+4,districtPinHeight+4);
    ctx.fillStyle=place==='store'?'#A9E2D1':'#FFC367';
    ctx.fillRect(rectX,rectY,districtPinWidth,districtPinHeight);
    ctx.fillStyle='#152C43';
    ctx.font='bold 13px sans-serif';
    ctx.textAlign='center';
    ctx.textBaseline='middle';
    ctx.fillText(place==='store'?'店 · 出餐':flight?.name??'取 · 到站',safeX,rectY+districtPinHeight/2);
    ctx.beginPath();
    ctx.moveTo(safeX-5,safeY);
    ctx.lineTo(safeX+5,safeY);
    ctx.lineTo(safeX,safeY+6);
    ctx.closePath();
    ctx.fill();
    return {left:safeX,top:safeY};
  }
  if(flight){
    function corridor(points:GroundPoint[],planned:boolean){
      if(points.length<2)return;
      path(points.map(([x,z]):Point=>[x,25,z]));
      ctx.setLineDash(planned?[5,5]:[]);
      ctx.strokeStyle='#173844';ctx.lineWidth=6;ctx.stroke();
      ctx.strokeStyle=planned?'#FFE7A3':'#6DF4CF';ctx.lineWidth=3;ctx.stroke();
      ctx.setLineDash([]);
    }
    corridor(flight.planned,true);
    corridor(flight.flown,false);
  }
  ctx.fillStyle='#152C43';
  ctx.fillRect(12,12,camera.perspective?151:128,26);
  ctx.fillStyle='#E1F2E9';
  ctx.font='12px sans-serif';
  ctx.textAlign='left';
  ctx.textBaseline='middle';
  ctx.fillText(flight?'园区模拟航线':camera.perspective?'园区示意图 · 拖动旋转':'园区示意图 · 俯视',22,25);
  const pins={store:label('store'),pickup:label('pickup')};
  if(flight){
    const [x,z]=flight.position;
    const [left,top]=project([x,25,z]);
    ctx.fillStyle='#173844';ctx.fillRect(left-5,top-5,10,10);
    ctx.fillStyle='#FFFFFF';ctx.fillRect(left-3,top-3,6,6);
  }
  return pins;
}
