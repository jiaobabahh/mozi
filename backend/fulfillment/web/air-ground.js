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
  let config,revision=0,enabled=true;
  const toggle=button('底图',()=>{
    enabled=!enabled;
    toggle.setAttribute('aria-pressed',String(enabled));
    if(enabled)update();
    else{clear();provider.hidden=true;status.textContent='坐标网格'}
  });
  toggle.setAttribute('aria-label','显示地理底图');
  toggle.setAttribute('aria-pressed','true');
  toggle.title='显示地理底图，俯视时查看街道地名';
  function configure(value){
    const key=JSON.stringify(value??null);
    if(key===config)return;
    config=key;
    const ticket=++revision;
    clear();
    source=original=null;
    loader.reset();
    toggle.hidden=true;
    provider.replaceChildren();
    status.textContent=value&&enabled?'加载底图':'坐标网格';
    if(value)tileSource(value).then(resolved=>{
      if(dead||ticket!==revision)return;
      if(!resolved){status.textContent='坐标网格';return}
      source=original=resolved;
      toggle.hidden=false;
      provider.hidden=!enabled;
      provider.append(attribution(source));
      update();
    });
  }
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
    clearTimeout(timer);
    timer=null;
    loader.dispose();
    images.clear();
    plane.replaceChildren();
    origin=null;
  }
  // Cva names are pixels, not upright labels. Keep just the street geometry
  // on an oblique plane, and restore place names in a readable overhead view.
  function showNames(){
    return view.tilt<=25 && Math.cos(view.yaw*Math.PI/180)>.85;
  }
  function place(){
    if(!origin)return;
    const ratio=origin.span*view.scale/256;
    // Never stretch stale tile text through a rapid multi-level zoom.
    plane.hidden=ratio>2.5 && view.scale>origin.scale*1.6;
    plane.classList.toggle('air-names',showNames() && ratio<=2.5);
    plane.style.left=view.ox+'px';
    plane.style.top=view.oy+'px';
    plane.style.transform=view.transform+' translate('+((origin.x-view.x)*view.scale)+'px,'+
      ((origin.y-view.y)*view.scale)+'px) scale('+ratio+')';
  }
  function update(){
    clearTimeout(timer);
    timer=null;
    if(dead||!view||!source||!enabled)return;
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
    origin={x:lo*span,y:top*span,span,z,scale};
    place();
    const next=new Map();
    for(const [index,layer] of source.layers.entries()){
      if(index>0 && !plane.classList.contains('air-names'))continue;
      for(let x=lo;x<=hi;x++)for(let y=top;y<=bottom;y++){
        const key=index+'/'+x+'/'+y;
        let image=images.get(key);
        if(!image){
          image=el('img');
          image.draggable=false;
          image.alt='';
          image.style.zIndex=String(index);
          if(index>0)image.className='air-place-name';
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
  configure(tiles);
  return {
    toggle,configure,
    get visible(){return enabled && !!source && !plane.hidden && !provider.hidden},
    render(camera){
      view=camera;
      if(!source||!enabled)return;
      if(!origin)update();
      else{
        place();
        if(!timer)timer=setTimeout(update,280);
      }
    },
    dispose(){dead=true;clear();plane.remove();credit.remove();toggle.remove()}
  };
}
