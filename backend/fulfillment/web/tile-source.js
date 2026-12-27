import {blockedMapTile} from './tile-guard.js';

// Dispatch, replay and the 3D ground share a single source and error policy.
// Custom XYZ services can be non-CORS and must retain their configured URL.
export async function tileSource(tiles) {
  // A live server from before map_tiles was added can still supply the
  // dispatch configuration via its compact, order-free incident response.
  // Explicit null means offline and must never trigger this compatibility read.
  if (tiles === 'dispatch') {
    try {
      const {sessionToken,requestJson}=await import('./session.js?v=4');
      const token=sessionToken();
      if(!token)return null;
      const result=await requestJson('/api/workspace/dispatch?screen=incidents&compact=true&status=open',{
        cache:'no-store',headers:{Authorization:'Bearer '+token},
      });
      tiles=result.map_tiles;
    } catch { return null; }
  }
  if (!tiles) return null;
  if (tiles !== 'osm') return {layers:[tiles], maxZoom:19, checked:false};
  if (document.documentElement.dataset.platform) {
    try {
      const {layers} = await import('/sky-assets/dispatch-map.js');
      if (layers?.length) return {layers,maxZoom:layers[0].maximumLevel,checked:true,cityLayers:true};
    } catch {
      // A mixed-version deployment may not have published its map module yet.
      // Keep the local reference grid instead of silently contacting another service.
      return null;
    }
  }
  return {
    layers:[{url:'https://tile.openstreetmap.org/{z}/{x}/{y}.png',credit:'© OpenStreetMap 贡献者'}],
    attributionUrl:'https://www.openstreetmap.org/copyright',maxZoom:19,checked:true,
  };
}

// When street tiles are missing from the browser cache and the network is
// down, use a consistent city layer. Never magnify its text over the pins.
// Camera, overlays and hit testing keep the originally requested zoom.
export function lowerDetail(source,zoom) {
  if(!source?.cityLayers)return null;
  const level=Math.min(source.maxZoom,Math.round(zoom));
  if(level<=10)return null;
  const maxZoom=level>12?12:10;
  return {...source,layers:source.layers.slice(0,1),maxZoom,reduced:true};
}

export function attribution(source) {
  const label=document.createElement(source.attributionUrl?'a':'span');
  label.textContent=source.layers[0].credit;
  if(source.attributionUrl) Object.assign(label,{
    href:source.attributionUrl,target:'_blank',rel:'noopener noreferrer',
  });
  return label;
}

export function tileUrl(layer,x,y,z) {
  const hosts=layer.subdomains;
  // Match Cesium's subdomain selection so a tile has one cache key across views.
  const domain=hosts?.length?hosts[(x+y+z)%hosts.length]:'';
  return layer.url.replace('{s}',domain).replace('{x}',x).replace('{y}',y).replace('{z}',z);
}

// An HTTP error can have a perfectly decodable PNG body. Do not let an <img>
// render it. Keep access failures latched until the user explicitly retries.
export function createTileLoader() {
  const pending=new Map(),waiting=new Set();
  let blocked=false,networkFailed=false,active=0;
  function advance(){
    while(active<6&&waiting.size){
      const task=waiting.values().next().value;
      waiting.delete(task);
      task.start();
    }
  }
  function release(image) {
    const task=pending.get(image);
    if(!task)return;
    pending.delete(image);
    image.onload=image.onerror=null;
    clearTimeout(task.timer);
    waiting.delete(task);
    if(task.request){
      task.request.abort();
      active--;
      if(waiting.size)queueMicrotask(advance);
    }
    if(task.objectUrl) URL.revokeObjectURL(task.objectUrl);
  }
  function load(image,url,checked,done) {
    release(image);
    const osm=checked&&url.startsWith('https://tile.openstreetmap.org/');
    const task={};
    pending.set(image,task);
    const finish=ok=>{
      if(pending.get(image)!==task)return;
      release(image);
      image.hidden=!ok;
      done(ok);
    };
    // Keep a rejected tile out of the DOM paint even for one frame.
    if(osm)image.hidden=true;
    image.onload=()=>{
      if(osm&&blockedMapTile(image)){
        blocked=true;
        image.removeAttribute('src');
        finish(false);
      }else finish(true);
    };
    image.onerror=()=>finish(false);
    task.timer=setTimeout(()=>finish(false),9000);
    if(!checked){ image.src=url; return; }
    task.start=async()=>{
      if(blocked){ queueMicrotask(()=>finish(false));return }
      task.request=new AbortController();
      active++;
      try{
        const response=await fetch(url,{
          signal:task.request.signal,credentials:'omit',
          referrerPolicy:osm?'origin':'same-origin',
        });
        if(pending.get(image)!==task)return;
        if([401,403,429].includes(response.status)) blocked=true;
        if(!response.ok||!response.headers.get('content-type')?.startsWith('image/')){
          finish(false);
          return;
        }
        const blob=await response.blob();
        if(pending.get(image)!==task)return;
        task.objectUrl=URL.createObjectURL(blob);
        image.src=task.objectUrl;
      }catch{
        if(!task.request.signal.aborted)networkFailed=true;
        finish(false);
      }
    };
    waiting.add(task);
    advance();
  }
  return {
    load,release,
    get disconnected(){return networkFailed&&!blocked},
    reset(){blocked=false;networkFailed=false},
    dispose(){for(const img of pending.keys())release(img)},
  };
}
