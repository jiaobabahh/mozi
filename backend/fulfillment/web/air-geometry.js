// Web Mercator metres, x east, y south, height above the local reference plane.
export const WORLD=2*Math.PI*6378137;
const rad=Math.PI/180;
export const clamp=(v,min,max)=>Math.max(min,Math.min(v,max));
export const known=p=>Number.isFinite(p?.altitude_m)&&p.altitude_m>=0;
export function mercator(p){
  return {x:WORLD*(.5+p.longitude/360),y:WORLD*(.5-Math.asinh(Math.tan(p.latitude*rad))/(2*Math.PI))};
}

export function projection(camera,w,h){
  const {x,y,scale,tilt,yaw,boost}=camera;
  const cos=Math.cos(yaw*rad),sin=Math.sin(yaw*rad),ct=Math.cos(tilt*rad),st=Math.sin(tilt*rad);
  const ox=w*.5+(camera.offset||0),oy=h*(.50+.09*st)+(camera.lift||0),distance=Math.max(w*1.12,h*2.5);
  const pixels=scale*Math.cosh(2*Math.PI*(.5-y/WORLD));
  function point(east,south,altitude=0){
    const dx=(east-x)*scale,dy=(south-y)*scale,z=altitude*pixels*boost;
    const u=cos*dx-sin*dy,v=sin*dx+cos*dy;
    const depth=distance-v*st-z*ct;
    const ratio=distance/Math.max(1,depth);
    return {x:ox+u*ratio,y:oy+(v*ct-z*st)*ratio,depth,ratio};
  }
  function position(p){
    const a=mercator(p);
    return point(a.x,a.y,known(p)?p.altitude_m:0);
  }
  // Inverse perspective on z=0. Used for panning and choosing visible tiles.
  function ground(left,top){
    const v=(top-oy)*distance/(ct*distance+st*(top-oy));
    const u=(left-ox)*(distance-st*v)/distance;
    return {x:x+(cos*u+sin*v)/scale,y:y+(cos*v-sin*u)/scale};
  }
  const transform='perspective('+distance+'px) rotateX('+tilt+'deg) rotateZ('+yaw+'deg)';
  return {point,position,ground,transform,pixels,ox,oy,scale,x,y,w,h,yaw,tilt,distance};
}

const samePoint=(a,b)=>a&&b&&Math.abs(a.latitude-b.latitude)<1e-6&&Math.abs(a.longitude-b.longitude)<1e-6;

// A short remaining route should still occupy a useful part of the screen.
// These limits apply to display zoom only, never to distance or ETA.
export function approachScale(base,fix,plan,w,h){
  if(!samePoint(fix,plan[0])||plan.length<2)return base;
  let length=0,prev=mercator(fix);
  for(const p of plan){
    const next=mercator(p);
    length+=Math.hypot(next.x-prev.x,next.y-prev.y);
    prev=next;
  }
  const target=Math.min(w*.45,h*.85)/Math.max(1,length);
  return clamp(target,base,Math.max(base,Math.min(base*3,.8)));
}

// Frame the next stretch of the known plan, without moving the reported fix.
// Use ground bearings so ascent and descent never steer the camera.
export function leadOffset(view,fix,plan){
  if(!samePoint(fix,plan[0]))return {offset:0,lift:0};
  const {w,h,ox,oy}=view;
  let x=ox,y=oy,budget=Math.min(w*.55,h*.95);
  for(const p of plan){
    const m=mercator(p),next=view.point(m.x,m.y);
    if(next.depth<=0)break;
    const dx=next.x-x,dy=next.y-y,len=Math.hypot(dx,dy);
    if(!len)continue;
    const t=Math.min(1,budget/len);
    x+=dx*t;y+=dy*t;
    budget-=len;
    if(budget<=0)break;
  }
  const height=view.position(fix).y;
  const right=Math.min(w*.21,Math.max(0,w-80-ox));
  return {
    offset:clamp((ox-x)*.46,-w*.21,right),
    lift:clamp((oy-y)*.48,Math.max(-h*.17,Math.min(0,97-height)),Math.min(h*.18,h-58-oy))
  };
}

// Targets come from independently drawn strokes. Never bridge gaps, including
// across different deployments of the same vehicle.
export function routeAt(targets,x,y,slop=9){
  let id=null,best=slop*slop;
  for(const line of targets){
    const {points,radius=0}=line;
    for(let i=0;i<points.length;i++){
      const a=points[i-1]||points[i],b=points[i];
      if(a.depth<=0||b.depth<=0)continue;
      const dx=b.x-a.x,dy=b.y-a.y;
      const t=clamp(((x-a.x)*dx+(y-a.y)*dy)/(dx*dx+dy*dy||1),0,1);
      const d=(x-a.x-t*dx)**2+(y-a.y-t*dy)**2;
      if(d<=best||d<=radius*radius){
        best=d<=radius*radius?-1:d;
        id=line.id;
      }
    }
  }
  return id;
}

// Each input belongs to a single continuous leg. Never invent missing telemetry.
export function heightRuns(points){
  const runs=[];
  let run;
  for(const p of points){
    if(!known(p)){run=null;continue}
    if(!run){run=[];runs.push(run)}
    run.push(p);
  }
  return runs;
}

export function between(a,b,t){
  const mix=k=>a[k]+(b[k]-a[k])*t;
  return {latitude:mix('latitude'),longitude:mix('longitude'),
    altitude_m:known(a)&&known(b)?mix('altitude_m'):null};
}

// A display-only profile on the existing horizontal path. Never save it as a fix.
export function planProfile(path,start=0,cruise=80){
  if(path.length<2)return [];
  const distances=[0];
  for(let i=1;i<path.length;i++){
    const a=mercator(path[i-1]),b=mercator(path[i]);
    distances.push(distances.at(-1)+Math.hypot(a.x-b.x,a.y-b.y));
  }
  const total=distances.at(-1);
  if(!total)return [];
  const smooth=x=>x*x*(3-2*x);
  const points=[];
  for(let i=1;i<path.length;i++){
    const length=distances[i]-distances[i-1],n=Math.max(1,Math.ceil(48*length/total));
    for(let j=points.length?1:0;j<=n;j++){
      const t=clamp((distances[i-1]+length*j/n)/total,0,1);
      const altitude_m=t<.24?start+(cruise-start)*smooth(t/.24):t>.76?cruise*smooth((1-t)/.24):cruise;
      points.push({...between(path[i-1],path[i],j/n),altitude_m});
    }
  }
  return points;
}

// The planner can prepend a leg to the shop. Its delivery leg starts on the ground.
export function remainingProfile(path,last,pickup){
  if(path.length<2)return [];
  const start=samePoint(path[0],last)&&known(last)?last.altitude_m:0;
  if(path.length>2&&samePoint(path[1],pickup)){
    return [...planProfile(path.slice(0,2),start,55),...planProfile(path.slice(1)).slice(1)];
  }
  return planProfile(path,start);
}

export function exampleTrack(flight,index,epoch){
  const profile=planProfile(flight.path,0,index?105:80);
  const sample=profile.map((p,i)=>{
    const t=i/(profile.length-1),arc=Math.sin(Math.PI*t);
    return {...p,device:flight.device,at:epoch+Math.round(t*flight.seconds),
      latitude:p.latitude+.00065*arc*Math.sin(5*Math.PI*t),
      altitude_m:p.altitude_m*(1+.08*Math.sin(4*Math.PI*t))};
  });
  return {...flight,id:flight.device,profile,sample};
}

export function exampleAt(flight,fraction){
  const {sample,profile}=flight;
  const index=clamp(fraction,0,1)*(sample.length-1),i=Math.floor(index);
  const points=sample.slice(0,i+1);
  if(index>i)points.push({...sample[i],...between(sample[i],sample[i+1],index-i)});
  const last=points.at(-1);
  const plan=index===sample.length-1?[]:[last,...profile.slice(i+1)];
  // This display transition belongs to the example only, never to live fixes.
  const t=clamp((fraction-.81)/.19,0,1);
  return {...flight,points,plan,last,landing:t*t*(3-2*t)};
}

// Centre of the D-01 with its skids on H1. Measurements are relative to
// the centre of the plaza base in the Haitang GLB, in metres.
export function landingPose(view,station){
  const {yaw,tilt,ox,oy,distance}=view,p=station.point;
  const scale=station.width/(5.036*p.ratio);
  const east=-.855*scale,south=-.214*scale,up=(.217+1.949+.266)*scale;
  const u=Math.cos(yaw*rad)*east-Math.sin(yaw*rad)*south;
  const v=Math.sin(yaw*rad)*east+Math.cos(yaw*rad)*south;
  const depth=p.depth-v*Math.sin(tilt*rad)-up*Math.cos(tilt*rad);
  const ratio=distance/depth;
  const x=ox+((p.x-ox)/p.ratio+u)*ratio;
  const y=oy+((p.y-oy)/p.ratio+v*Math.cos(tilt*rad)-up*Math.sin(tilt*rad))*ratio;
  return {point:{x,y,depth,ratio},width:1.185*scale*ratio};
}
