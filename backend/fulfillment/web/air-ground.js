import {el,button} from './workspace-ui.js?v=2';
import {WORLD,clamp} from './air-geometry.js';
import {attribution,createTileLoader,lowerDetail,tileSource,tileUrl} from './tile-source.js';

// CSS and the elevated geometry share the same camera. Keep geographic tiles
// on the z=0 plane so the map still works with ordinary, non-CORS tile servers.
export function createGround(host,tiles){
  const plane=el('div',null,'air-plane'),credit=el('div',null,'air-credit');
  const status=el('span'),provider=el('span');
  plane.setAttribute('aria-hidden','true');
  credit.append(status,provider);
  host.append(plane,credit);
  const loader=createTileLoader();
  let view,source,original,origin=null,images=new Map(),timer,dead=false;
  status.textContent=tiles?'加载底图':'坐标网格';
  if(tiles)tileSource(tiles).then(resolved=>{
    if(dead)return;
    if(!resolved){status.textContent='坐标网格';return}
    source=original=resolved;
    provider.append(attribution(source));
    update();
  });
  const retry=button('重试底图',()=>{source=original;loader.reset();clear();update()});
  function feedback(){
    if(dead)return;
    const all=[...images.values()];
    const loading=all.some(i=>i.dataset.tile==='loading');
    const failed=all.some(i=>i.dataset.tile==='error');
    if(failed&&!loading&&loader.disconnected){
      const fallback=lowerDetail(source,origin.z);
      if(fallback){
        source=fallback;
        loader.reset();
        update();
        return;
      }
    }
    if(!loading&&(failed||source.reduced)){
      const visible=all.some(i=>i.dataset.tile==='ready');
      provider.hidden=!visible;
      const note=!visible?'坐标网格':failed?'部分缺失':'简化底图';
      if(status.firstChild?.textContent!==note) status.replaceChildren(note,retry);
    }else{
      provider.hidden=false;
      status.textContent=loading?'加载底图':'';
    }
  }
  function clear(){
    loader.dispose();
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
    if(dead||!view||!source)return;
    const {ground,w,h,scale}=view;
    const corners=[ground(0,0),ground(w,0),ground(0,h),ground(w,h)];
    let z=clamp(Math.floor(Math.log2(WORLD*scale/256)),0,source.maxZoom),lo,hi,top,bottom,span;
    for(;z>=0;z--){
      const count=2**z;
      span=WORLD/count;
      const xs=corners.map(p=>clamp(Math.floor(p.x/span),0,count-1));
      const ys=corners.map(p=>clamp(Math.floor(p.y/span),0,count-1));
      lo=Math.min(...xs);hi=Math.max(...xs);top=Math.min(...ys);bottom=Math.max(...ys);
      if((hi-lo+1)*(bottom-top+1)<=24)break;
    }
    if(!origin||origin.span!==span)clear();
    origin={x:lo*span,y:top*span,span,z};
    place();
    const next=new Map();
    for(const [index,layer] of source.layers.entries()){
      for(let x=lo;x<=hi;x++)for(let y=top;y<=bottom;y++){
        const key=index+'/'+x+'/'+y;
        let image=images.get(key);
        if(!image){
          image=el('img');
          image.draggable=false;
          image.alt='';
          image.style.zIndex=String(index);
          image.dataset.tile='loading';
          loader.load(image,tileUrl(layer,x,y,z),source.checked,ok=>{
            image.dataset.tile=ok?'ready':'error';
            feedback();
          });
          plane.append(image);
        }
        image.style.left=(x-lo)*256+'px';
        image.style.top=(y-top)*256+'px';
        next.set(key,image);
      }
    }
    for(const [key,image] of images)if(!next.has(key)){
      loader.release(image);
      image.remove();
    }
    images=next;
    feedback();
  }
  return {
    render(camera){
      view=camera;
      if(!source)return;
      if(!origin)update();
      else{
        place();
        if(!timer)timer=setTimeout(update,280);
      }
    },
    dispose(){dead=true;clearTimeout(timer);clear();plane.remove();credit.remove()}
  };
}
