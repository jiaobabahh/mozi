import {mercator,known,heightRuns,clamp,landingPose} from './air-geometry.js';
import {segments,mappable,heading} from './map-data.js';
import {drawNetwork} from './air-network.js';

const blue='#85bbff',mint='#52f2c8',amber='#ffbb65';

function path(ctx,points){
  ctx.beginPath();
  points.forEach((p,i)=>i?ctx.lineTo(p.x,p.y):ctx.moveTo(p.x,p.y));
}
function stroke(ctx,points,color,width,dash=[]){
  path(ctx,points);
  ctx.setLineDash(dash);
  ctx.strokeStyle=color;
  ctx.lineWidth=width;
  ctx.stroke();
  ctx.setLineDash([]);
}
function dot(ctx,p,r,fill,border,line=1){
  ctx.beginPath();
  ctx.arc(p.x,p.y,r,0,Math.PI*2);
  ctx.fillStyle=fill;
  ctx.fill();
  if(border){ctx.strokeStyle=border;ctx.lineWidth=line;ctx.stroke()}
}
function floor(view,p){
  const a=mercator(p);
  return view.point(a.x,a.y);
}

function grid(ctx,view){
  const {w,h,ground,point,scale}=view;
  const corners=[ground(0,0),ground(w,0),ground(0,h),ground(w,h)];
  const step=2**Math.round(Math.log2(56/scale));
  const xs=corners.map(p=>p.x),ys=corners.map(p=>p.y);
  const left=Math.floor(Math.min(...xs)/step),right=Math.ceil(Math.max(...xs)/step);
  const top=Math.floor(Math.min(...ys)/step),bottom=Math.ceil(Math.max(...ys)/step);
  const color=n=>view.hasMap?(n%4?'#a1d4eb09':'#a1d4eb1a'):(n%4?'#a1d4eb15':'#a1d4eb2d');
  for(let i=left;i<=right;i++)stroke(ctx,[point(i*step,top*step),point(i*step,bottom*step)],color(i),1);
  for(let i=top;i<=bottom;i++)stroke(ctx,[point(left*step,i*step),point(right*step,i*step)],color(i),1);
}

// Elevation curtains make the drop to each ground position visible. Plan and
// reported lines use different patterns even when the display is monochrome.
function ribbon(ctx,view,points,color,plan,guides){
  const ground=points.map(p=>floor(view,p)),high=points.map(view.position);
  if(guides&&high.length>1){
    const shade=ctx.createLinearGradient(0,Math.min(...high.map(p=>p.y)),0,Math.max(...ground.map(p=>p.y)));
    shade.addColorStop(0,color+'48');
    shade.addColorStop(1,color+'09');
    ctx.fillStyle=shade;
    path(ctx,high.concat(ground.slice().reverse()));
    ctx.fill();
    const stride=plan?Math.max(1,Math.round(high.length/6)):Math.max(1,Math.ceil(high.length/12));
    for(let i=0;i<high.length;i+=stride)stroke(ctx,[ground[i],high[i]],color+'65',1,[2,4]);
  }
  if(high.length>1){
    stroke(ctx,high,'#071c30b8',plan?5:7);
    ctx.shadowColor=color;
    ctx.shadowBlur=5;
    stroke(ctx,high,color,plan?3:4,plan?[9,6]:[]);
    ctx.shadowBlur=0;
  }
  if(!plan){
    const step=Math.max(1,Math.ceil(high.length/14));
    for(let i=0;i<high.length;i+=step)dot(ctx,high[i],2.65,'#123443',color,1.5);
  }
  return high;
}

function craft(ctx,view,job,color,model,p){
  const base=floor(view,job.last);
  if(p.depth<=0)return;
  ctx.save();
  ctx.translate(base.x,base.y);
  ctx.scale(1,.55);
  dot(ctx,{x:0,y:0},14,'#08192783',color+'99',1.3);
  ctx.restore();
  stroke(ctx,[p,base],color,1.3,[4,3]);
  dot(ctx,base,2.5,color);
  if(model){
    const {width,course}=model;
    const r=width*.54;
    if(model.point!==p&&!job.landing)stroke(ctx,[p,model.point],color,1.4,[3,3]);
    ctx.save();
    ctx.globalAlpha*=1-(job.landing||0);
    ctx.translate(model.point.x,model.point.y);
    dot(ctx,{x:0,y:0},r,color+'14',color+(job.stale?'be':'85'),1.25);
    if(course!=null){
      const a=(course+view.yaw)*Math.PI/180;
      ctx.rotate(Math.atan2(Math.sin(a),Math.cos(a)*Math.cos(view.tilt*Math.PI/180)));
      path(ctx,[{x:-5,y:-r+2},{x:0,y:-r-8},{x:5,y:-r+2}]);
      ctx.fillStyle=color;ctx.fill();
    }
    ctx.restore();
    return;
  }
  // Keep the vehicle symbol legible independent of area zoom. Rotor positions
  // and the nose are projected with the same bearing as the flight path.
  const yaw=job.stale?null:heading(job.points);
  const theta=(yaw??0)*Math.PI/180,fix=mercator(job.last);
  const size=clamp(1/Math.max(.1,p.ratio),.15,4)/view.scale;
  const location=(x,y)=>view.point(fix.x+(x*Math.cos(theta)-y*Math.sin(theta))*size,
    fix.y+(x*Math.sin(theta)+y*Math.cos(theta))*size,job.last.altitude_m??0);
  dot(ctx,p,23,color+'21',color+'6b');
  if(yaw!=null){
    const tip=location(0,-29),left=location(-5,-18),right=location(5,-18);
    path(ctx,[left,tip,right]);
    ctx.fillStyle=color;ctx.fill();
  }
  for(const dx of [-10,10])for(const dy of [-10,10]){
    const arm=location(dx,dy);
    stroke(ctx,[p,arm],'#09202e',5);
    stroke(ctx,[p,arm],'#f7fffe',2.4);
    dot(ctx,arm,5,'#102e40',color,1.8);
    dot(ctx,arm,1.8,'white');
  }
  dot(ctx,p,6,color,'#102e40',2);
  dot(ctx,p,2.5,'white');
}

// Models are cartographic symbols. Their base points use the exact same
// projection as the routes, while their screen size stays readable at city zoom.
function modelMarker(view,p,kind,zoom,muted=false){
  const station=kind==='station',compact=view.w<480||view.h<340;
  const size=station?(compact?59:89):muted?(compact?35:52):(compact?45:67);
  const max=Math.min(view.h*.44,view.w*.29,station?210:146);
  const width=Math.min(max,size*clamp(1+.34*Math.log2(zoom),.67,2.45)*clamp(p.ratio,.86,1.1));
  if(p.x < -width||p.x>view.w+width||p.y < -width||p.y>view.h+width)return null;
  return {kind,point:p,width,course:null};
}

function land(model,station,view,t){
  model.pad=station;
  const goal=landingPose(view,station);
  const mix=(a,b)=>a+(b-a)*t;
  const {point:p}=model;
  const depth=mix(p.depth,goal.point.depth);
  // Align the skids with the platform without changing the actual route.
  const lift=Math.sin(Math.PI*t)*station.width*.21;
  model.point={x:mix(p.x,goal.point.x),y:mix(p.y,goal.point.y)-lift,depth,ratio:view.distance/depth};
  model.width=mix(model.width,goal.width);
  model.course=mix(model.course??180,180);
}

// Draw only the synthetic obstacles in the current server plan. Their
// corners, roof and route vertices share the ground and altitude projection.
function obstacle(ctx,view,corners){
  if(corners.length<3)return;
  const base=corners.map(p=>floor(view,p)),roof=corners.map(view.position);
  if(roof.every(p=>p.depth<=0))return;
  ctx.fillStyle='#e9954036';
  for(let i=0;i<base.length;i++){
    const j=(i+1)%base.length;
    path(ctx,[base[i],base[j],roof[j],roof[i]]);
    ctx.fill();
    stroke(ctx,[base[i],roof[i]],'#ffb35a8f',1);
  }
  ctx.fillStyle='#ef9a424f';
  path(ctx,roof);
  ctx.fill();
  stroke(ctx,[...roof,roof[0]],'#ffba68dc',1.2);
}

export function drawScene(ctx,view,data,modelZoom=0,following=false,showNetwork=true){
  const {sites,jobs,selected,guides,showTrace,showPlan}=data;
  ctx.clearRect(0,0,view.w,view.h);
  ctx.lineJoin='round';ctx.lineCap='round';
  grid(ctx,view);
  if(showNetwork&&data.network)drawNetwork(ctx,view,data.network,data.edgeId);
  for(const corners of data.obstacles||[])obstacle(ctx,view,corners);
  const labels=[],targets=[],markers=[];
  const ordered=jobs.slice().sort((a,b)=>Number(a.id===selected)-Number(b.id===selected));
  for(const job of ordered){
    const color=job.stale?amber:mint;
    const target=points=>targets.push({id:job.id,points});
    ctx.globalAlpha=selected&&selected!==job.id ? .56 : 1;
    const parts=showTrace?segments(job.points):[];
    for(const part of parts){
      const base=part.map(p=>floor(view,p));
      target(base);
      stroke(ctx,base,color+'a6',1.6,[4,5]);
      for(let i=0;i<part.length;i++)if(!known(part[i]))dot(ctx,base[i],3.1,'#0b2638',color,1.5);
    }
    if(showPlan&&job.plan.length){
      const shade=job.stale?'#b0c2da':blue;
      const base=job.plan.map(p=>floor(view,p));
      if(guides){stroke(ctx,base,shade+'90',1.4,[3,4]);target(base)}
      target(ribbon(ctx,view,job.plan,shade,true,guides));
    }
    for(const part of parts)for(const run of heightRuns(part))target(ribbon(ctx,view,run,color,false,guides));
  }
  ctx.globalAlpha=1;
  for(const site of sites){
    if(!mappable(site))continue;
    const p=floor(view,site);
    const origin=site.field==='store',color=origin?mint:amber;
    if(p.depth<=0)continue;
    const model=site.field==='station'&&modelZoom?modelMarker(view,p,'station',modelZoom):null;
    if(model){
      model.site=site;
      const incoming=following&&jobs.find(j=>j.id===selected&&j.station===site.name);
      if(incoming?.landing){
        const close=Math.min(view.h*.68,view.w*.56,392);
        model.width+=(close-model.width)*incoming.landing;
      }
      markers.push(model);
      ctx.save();
      ctx.translate(p.x,p.y);
      ctx.scale(1,Math.cos(view.tilt*Math.PI/180)*.75);
      ctx.shadowColor='#061522';ctx.shadowBlur=9;
      dot(ctx,{x:0,y:0},model.width*.58,'#0419249c',color+'ad',1.4);
      ctx.restore();
      labels.push({key:site.field+'/'+site.name,point:p,text:site.name,kind:site.field,site,model});
      continue;
    }
    ctx.save();ctx.translate(p.x,p.y);ctx.scale(1,.58);
    dot(ctx,{x:0,y:0},15,'#0c273a8a',color+'94',1.3);
    dot(ctx,{x:0,y:0},9,color+'49',color,1.5);
    ctx.restore();
    dot(ctx,p,4,color,'#132e40',1.5);
    labels.push({key:site.field+'/'+site.name,point:p,text:site.name,kind:site.field,site});
  }
  for(const job of ordered){
    if(!mappable(job.last))continue;
    const p=view.position(job.last);
    if(p.depth<=0)continue;
    const muted=selected&&job.id!==selected;
    ctx.globalAlpha=muted ? .77 : 1;
    const model=modelZoom?modelMarker(view,p,'drone',modelZoom,muted):null;
    if(model){
      model.course=job.stale?null:heading(job.points);
      model.job=job;
      // Separate overlapping symbols near touchdown without shifting the
      // track endpoint or inventing a height for an unknown report.
      const destination=markers.find(m=>m.site&&m.site.name===job.station);
      if(destination&&job.landing){
        land(model,destination,view,job.landing);
      }else if(destination&&Math.abs(destination.point.x-p.x)<destination.width*.55+model.width*.35){
        const gap=destination.point.y-p.y;
        const top=destination.width*.52+model.width*.45;
        if(gap>=-model.width*.45&&gap<top){
          const fade=clamp((destination.width*.62+model.width*.35-Math.abs(destination.point.x-p.x))/(model.width*.45),0,1);
          model.point={...p,y:p.y-(top-gap)*fade};
        }
      }
      markers.push(model);
    }
    craft(ctx,view,job,job.stale?amber:'#ffd27a',model,p);
    targets.push({id:job.id,points:[p],radius:22});
    ctx.globalAlpha=1;
    labels.unshift({key:'device/'+job.id,point:model?.point||p,model,text:job.device,kind:job.stale?'expired':'device',
      active:!muted,job,detail:job.stationaryLabel||(known(job.last)?Number(job.last.altitude_m.toFixed(1))+' m':'高度未知')});
  }
  return {labels,targets,markers};
}
