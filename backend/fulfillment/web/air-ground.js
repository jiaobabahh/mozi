import {el,button} from './workspace-ui.js?v=2';
import {WORLD,clamp} from './air-geometry.js';

// CSS and the elevated geometry share the same camera. Keep geographic tiles
// on the z=0 plane so the map still works with ordinary, non-CORS tile servers.
export function createGround(host,tiles){
  const plane=el('div',null,'air-plane'),credit=el('div',null,'air-credit');
  const status=el('span'),provider=el('span');
  plane.setAttribute('aria-hidden','true');
  credit.append(status,provider);
  host.append(plane,credit);
  if(!tiles){
    status.textContent='坐标网格';
    return {render(){},dispose(){plane.remove();credit.remove()}};
  }
  const template=tiles==='osm'?'https://tile.openstreetmap.org/{z}/{x}/{y}.png':tiles.url;
  if(tiles==='osm'){
    const a=el('a','© OpenStreetMap 贡献者');
    Object.assign(a,{href:'https://www.openstreetmap.org/copyright',target:'_blank',rel:'noopener'});
    provider.append(a);
  }else provider.textContent=tiles.credit;
  let view,origin=null,images=new Map(),timer,timeout,dead=false;
  function feedback(){
    if(dead)return;
    const all=[...images.values()];
    if(all.some(i=>i.dataset.error)){
      status.replaceChildren(button('重试底图',()=>{clear();update()}));
    }else if(all.every(i=>i.complete&&i.naturalWidth)){
      status.replaceChildren();
      clearTimeout(timeout);
    }
  }
  function clear(){
    clearTimeout(timeout);
    for(const image of images.values())image.onload=image.onerror=null;
    images.clear();
    plane.replaceChildren();
    origin=null;
  }
  function place(){
    if(!origin)return;
    plane.style.left=view.ox+'px';
    plane.style.top=view.oy+'px';
    plane.style.transform=view.transform+' translate('+((origin.x-view.x)*view.scale)+'px,'+
      ((origin.y-view.y)*view.scale)+'px) scale('+(origin.span*view.scale/256)+')';
  }
  function update(){
    timer=null;
    if(dead||!view)return;
    const {ground,w,h,scale}=view;
    const corners=[ground(0,0),ground(w,0),ground(0,h),ground(w,h)];
    let z=clamp(Math.floor(Math.log2(WORLD*scale/256)),0,19),lo,hi,top,bottom,span;
    for(;z>=0;z--){
      const count=2**z;
      span=WORLD/count;
      const xs=corners.map(p=>clamp(Math.floor(p.x/span),0,count-1));
      const ys=corners.map(p=>clamp(Math.floor(p.y/span),0,count-1));
      lo=Math.min(...xs);hi=Math.max(...xs);top=Math.min(...ys);bottom=Math.max(...ys);
      if((hi-lo+1)*(bottom-top+1)<=24)break;
    }
    if(!origin||origin.span!==span)clear();
    origin={x:lo*span,y:top*span,span};
    place();
    const next=new Map();
    let added=false;
    for(let x=lo;x<=hi;x++)for(let y=top;y<=bottom;y++){
      const key=x+'/'+y;
      let image=images.get(key);
      if(!image){
        added=true;
        image=el('img');
        image.draggable=false;
        image.alt='';
        image.onload=feedback;
        image.onerror=()=>{image.dataset.error='1';image.hidden=true;feedback()};
        image.src=template.replace('{x}',x).replace('{y}',y).replace('{z}',z);
        plane.append(image);
      }
      image.style.left=(x-lo)*256+'px';
      image.style.top=(y-top)*256+'px';
      next.set(key,image);
    }
    for(const [key,image] of images)if(!next.has(key)){
      image.onload=image.onerror=null;
      image.remove();
    }
    images=next;
    if(added){
      clearTimeout(timeout);
      status.textContent='加载底图';
      timeout=setTimeout(()=>status.replaceChildren(button('重试底图',()=>{clear();update()})),9000);
    }
    feedback();
  }
  return {
    render(camera){
      view=camera;
      if(!origin)update();
      else{
        place();
        if(!timer)timer=setTimeout(update,280);
      }
    },
    dispose(){dead=true;clearTimeout(timer);clear();plane.remove();credit.remove()}
  };
}
