import {el,button} from './workspace-ui.js?v=2';
import {approachScale,clamp,known,mercator,projection,WORLD,leadOffset,routeAt} from './air-geometry.js';
import {mappable} from './map-data.js';
import {createGround} from './air-ground.js';
import {drawScene} from './air-draw.js';

const textButton=(text,title,handler)=>{
  const b=button(text,handler);
  b.title=title;
  b.setAttribute('aria-label',title);
  return b;
};
function cameraFor(points,w,h){
  const camera={x:WORLD/2,y:WORLD/2,scale:1/30000,yaw:-10,tilt:54,boost:1};
  if(!points.length)return camera;
  let left=Infinity,right=-Infinity,top=Infinity,bottom=-Infinity,maxZ=0;
  for(const p of points){
    const {x,y}=mercator(p);
    left=Math.min(left,x);right=Math.max(right,x);
    top=Math.min(top,y);bottom=Math.max(bottom,y);
    if(known(p))maxZ=Math.max(maxZ,p.altitude_m);
  }
  camera.x=(left+right)/2;
  camera.y=(top+bottom)/2;
  // Reserve the right edge for the compass and zoom controls on small screens.
  const margin=w<480?41:76;
  camera.offset=w<480?-15:0;
  const fits=scale=>{
    const v=projection({...camera,scale},w,h);
    for(const fix of points){
      const {x,y}=mercator(fix);
      for(const z of [0,known(fix)?fix.altitude_m:0]){
        const p=v.point(x,y,z);
        if(p.depth<50||p.x<margin||p.x>w-72||p.y<(z?75:56)||p.y>h-66)return false;
      }
    }
    return true;
  };
  function fitScale(){
    let low=1e-7,high=.8;
    for(let i=0;i<28;i++){
      const mid=(low+high)/2;
      if(fits(mid))low=mid;else high=mid;
    }
    return low;
  }
  camera.scale=fitScale();
  const px=projection(camera,w,h).pixels;
  camera.boost=clamp(Math.round(h*.21/(Math.max(maxZ,80)*px)),1,18);
  // Compute the final zoom at the selected elevation scale. Reducing elevation
  // until a nearly edge-to-edge route fits can flatten it on narrow screens.
  if(camera.boost>1)camera.scale=fitScale();
  return camera;
}

export function createAirScene(host,tiles,{select,site,manual,overview,changeView}={}){
  const canvas=el('canvas',null,'air-surface'),ctx=canvas.getContext('2d');
  const stage=el('div',null,'air-stage'),pins=el('div',null,'air-pins');
  const ground=createGround(stage,tiles);
  const tools=el('div',null,'air-camera'),ruler=el('span',null,'air-ruler');
  const stats=el('div',null,'air-instruments');
  const compass=textButton('','朝北',()=>{camera.yaw=0;draw()});
  const arrow=el('span','N');
  compass.className='air-compass';
  compass.append(arrow);
  const magnify=textButton('＋','放大三维地图',()=>zoom(1.25));
  const reduce=textButton('−','缩小三维地图',()=>zoom(.8));
  const top=textButton('俯视','切换俯视与倾斜视角',()=>{
    camera.tilt=camera.tilt===0?54:0;
    draw();
  });
  const reset=textButton('全图','全图复位',()=>overview?overview():fit());
  const height=button('',()=>{realScale=!realScale;draw()});
  height.title='切换真实比例和高度增强';
  tools.append(compass,magnify,reduce,top,reset);
  stats.append(ruler,height);
  canvas.tabIndex=0;
  canvas.setAttribute('aria-label','三维地图，拖动或方向键旋转，滚轮或加减键缩放，按住 Shift 拖动平移，Home 恢复全图');
  canvas.title=(select?'点击航线聚焦 · ':'')+'拖动旋转 · 滚轮缩放 · Shift 拖动平移';
  stage.append(canvas,pins,tools,stats);
  host.append(stage);
  const controls=new Map();
  let camera,view,data,fitPoints=[],frame=0,disposed=false,visible=true,realScale=false,following=null;
  let W=0,H=0,pan=null,targets=[],tap=null,autoScale=null;
  function fit(points=fitPoints){
    camera=cameraFor(points,W,H);
    following=null;pan=null;autoScale=null;
    draw();
  }
  function setData(next,{fitAll=false,follow=null,extent,smooth=false}={}){
    data=next;
    fitPoints=(extent||[...data.sites,...data.jobs.flatMap(j=>[...j.points,...j.plan])]).filter(mappable);
    if(!camera||fitAll)fit();
    if(!following&&mappable(follow))autoScale=camera.scale;
    if(!smooth||!following||!mappable(follow))pan=null;
    else if((follow.latitude!==following.latitude||follow.longitude!==following.longitude)&&
      !matchMedia('(prefers-reduced-motion: reduce)').matches){
      pan={x:camera.x,y:camera.y,scale:camera.scale,start:performance.now()};
    }
    following=mappable(follow)?follow:null;
    draw();
  }
  function zoom(factor){
    autoScale=null;
    camera.scale=clamp(camera.scale*factor,1e-6,2.5);
    draw();
  }
  function draw(){
    if(!disposed&&visible&&!frame&&data&&W&&H)frame=requestAnimationFrame(paint);
  }
  function labelBoxes(labels){
    const keep=new Set(),boxes=labels.map(({point,job})=>{
      const r=job?18:8;
      return {x:point.x-r,y:point.y-r,w:r*2,h:r*2};
    });
    const compact=W<480;
    for(const l of labels){
      const {x,y}=l.point;
      if(x<0||x>W||y<0||y>H)continue;
      let node=controls.get(l.key);
      const clickable=l.job?select:site;
      if(!node){
        node=clickable?button('',()=>{}):el('span');
        controls.set(l.key,node);
        pins.append(node);
      }
      const tag=l.site?(l.kind==='station'?'收':'发'):l.detail;
      const signature=[l.text,tag,l.kind,l.active].join('|');
      if(node.dataset.value!==signature){
        node.dataset.value=signature;
        node.className='air-label '+l.kind+(l.active?' active':'');
        const title=el('strong',l.text),small=el('span',tag);
        if(l.job)node.replaceChildren(title,small);else node.replaceChildren(small,title);
        node.title=l.text+' '+tag;
        if(clickable)node.setAttribute('aria-label',(l.job?'定位设备 ':l.kind==='station'?'查看取餐站 ':'查看门店 ')+l.text);
      }
      if(clickable)node.onclick=()=>l.job?select(l.job.id):site(l.site);
      const w=node.offsetWidth,h=node.offsetHeight;
      const center=x-w/2;
      const candidates=l.job?[[center,y-h-23],[x+23,y-h/2],[x-w-23,y-h/2],[center,y+22]]:
        [[center,y+13],[center,y-h-13],[x+16,y-h/2],[x-w-16,y-h/2]];
      for(let [a,b] of candidates){
        a=clamp(a,5,W-w-(b<246?50:6));
        if(b<(compact?39:43)||b+h>H-36||a+w>W-49&&b<246)continue;
        if(boxes.some(r=>r.x<a+w+3&&r.x+r.w>a-3&&r.y<b+h+4&&r.y+r.h>b-4))continue;
        node.style.transform='translate('+Math.round(a)+'px,'+Math.round(b)+'px)';
        boxes.push({x:a,y:b,w,h});
        keep.add(l.key);
        break;
      }
    }
    for(const [k,n] of controls)if(!keep.has(k)){n.remove();controls.delete(k)}
  }
  function paint(time){
    frame=0;
    if(!visible||disposed||!camera||!W||!H)return;
    // Animate the camera only. The vehicle and polyline always end at the latest report.
    const plan=following&&data.showPlan?data.jobs.find(j=>j.id===data.selected)?.plan||[]:[];
    if(following){
      const to=mercator(following);
      const scale=autoScale&&plan.length?approachScale(autoScale,following,plan,W,H):camera.scale;
      if(pan){
        const left=clamp(1-(time-pan.start)/480,0,1)**3;
        camera.x=to.x+(pan.x-to.x)*left;
        camera.y=to.y+(pan.y-to.y)*left;
        if(autoScale)camera.scale=scale+(pan.scale-scale)*left;
        if(left)draw();else pan=null;
      }else Object.assign(camera,to,{scale});
    }
    let boost=realScale?1:camera.boost;
    if(following){
      const peak=Math.max(following.altitude_m||0,...plan.map(p=>p.altitude_m||0));
      const z=projection(camera,W,H).pixels*peak;
      const maxHeight=H*.28;
      if(z>0)boost=Math.min(boost,Math.max(1,maxHeight/z));
      const actual=projection(camera,W,H).pixels*(following.altitude_m||0);
      if(actual>maxHeight)camera.scale=Math.max(1e-7,camera.scale*maxHeight/actual);
    }
    const pose={...camera,boost};
    if(following){
      const centered=projection({...pose,...mercator(following),offset:0,lift:0},W,H);
      Object.assign(pose,leadOffset(centered,following,plan));
    }
    view=projection(pose,W,H);
    ground.render(view);
    const drawing=drawScene(ctx,view,data);
    targets=drawing.targets;
    labelBoxes(drawing.labels);
    arrow.style.transform='rotate('+camera.yaw+'deg)';
    top.textContent=camera.tilt===0?'倾斜':'俯视';
    height.textContent='高度 ×'+Number(boost.toFixed(1));
    height.setAttribute('aria-pressed',String(realScale));
    const meters=10**Math.floor(Math.log10(72/view.pixels));
    const unit=meters*[5,2,1].find(n=>n*meters*view.pixels<=72);
    ruler.textContent=unit>=1000?unit/1000+' km':Number(unit.toFixed(1))+' m';
    ruler.style.width=Math.round(unit*view.pixels)+'px';
    const bearing=Math.round((360+camera.yaw%360)%360);
    changeView?.(Math.round(camera.tilt),bearing);
  }
  function resize(){
    W=stage.clientWidth;H=stage.clientHeight;
    if(!W||!H)return;
    const dpr=Math.min(2,devicePixelRatio||1);
    canvas.width=Math.round(W*dpr);canvas.height=Math.round(H*dpr);
    ctx.setTransform(dpr,0,0,dpr,0,0);
    if(!following)fit();
    else{
      // Reframe the watched trip when the map changes size, retaining orientation.
      const target=cameraFor(fitPoints,W,H);
      if(autoScale)camera.scale=autoScale=target.scale;
      camera.boost=target.boost;
      pan=null;
      draw();
    }
  }
  const pointers=new Map();
  function hit(e){
    const bounds=canvas.getBoundingClientRect();
    return routeAt(targets,e.clientX-bounds.left,e.clientY-bounds.top,e.pointerType==='touch'?16:9);
  }
  canvas.oncontextmenu=e=>e.preventDefault();
  canvas.onpointerdown=e=>{
    if(!view)return;
    canvas.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId,e);
    tap=select&&pointers.size===1&&e.button===0&&!e.shiftKey?{x:e.clientX,y:e.clientY,id:hit(e)}:null;
    canvas.classList.add('dragging');
  };
  canvas.onpointermove=e=>{
    const last=pointers.get(e.pointerId);
    if(!view)return;
    if(!last){
      if(select&&e.pointerType==='mouse')canvas.classList.toggle('selectable',hit(e)!=null);
      return;
    }
    if(tap&&Math.hypot(e.clientX-tap.x,e.clientY-tap.y)<5)return;
    tap=null;
    pointers.set(e.pointerId,e);
    const dx=e.clientX-last.clientX,dy=e.clientY-last.clientY;
    const other=[...pointers.values()].find(p=>p.pointerId!==e.pointerId);
    if(other||e.shiftKey||e.buttons===2){
      const ratio=other ? .5 : 1;
      const from=view.ground(view.ox,view.oy),to=view.ground(view.ox+dx*ratio,view.oy+dy*ratio);
      if(following){
        camera.offset=view.ox-W/2;
        camera.lift=view.oy-H*(.5+.09*Math.sin(camera.tilt*Math.PI/180));
        following=null;pan=null;
        manual?.();
      }
      camera.x=clamp(camera.x+from.x-to.x,0,WORLD);
      camera.y=clamp(camera.y+from.y-to.y,0,WORLD);
      if(other){
        const distance=p=>Math.hypot(other.clientX-p.clientX,other.clientY-p.clientY);
        zoom(clamp(distance(e)/Math.max(1,distance(last)),.8,1.25));
      }
    }else{
      camera.yaw=(camera.yaw+dx*.37)%360;
      camera.tilt=clamp(camera.tilt-dy*.26,0,68);
    }
    draw();
  };
  canvas.onlostpointercapture=canvas.onpointercancel=canvas.onpointerup=e=>{
    pointers.delete(e.pointerId);
    if(!pointers.size)canvas.classList.remove('dragging');
    const picked=tap;tap=null;
    if(e.type==='pointerup'&&picked?.id!=null&&Math.hypot(e.clientX-picked.x,e.clientY-picked.y)<5)
      select(picked.id);
  };
  canvas.onwheel=e=>{
    e.preventDefault();
    zoom(Math.exp(-clamp(e.deltaY,-120,120)*.002));
  };
  canvas.onkeydown=e=>{
    switch(e.key){
      case 'Home':reset.click();break;
      case 'ArrowLeft':camera.yaw-=10;break;
      case 'ArrowRight':camera.yaw+=10;break;
      case 'ArrowUp':camera.tilt=clamp(camera.tilt+5,0,68);break;
      case 'ArrowDown':camera.tilt=clamp(camera.tilt-5,0,68);break;
      case '+':case '=':zoom(1.25);break;
      case '-':zoom(.8);break;
      default:return;
    }
    e.preventDefault();
    draw();
  };
  const observer=new ResizeObserver(resize);
  observer.observe(stage);
  resize();
  return {setData,fit,show(on){
    visible=on;
    if(!on){pan=null;tap=null;pointers.clear();canvas.classList.remove('dragging','selectable')}
    if(on)draw();
  },dispose(){
    disposed=true;
    cancelAnimationFrame(frame);
    observer.disconnect();
    ground.dispose();
    controls.clear();stage.remove();
  }};
}
