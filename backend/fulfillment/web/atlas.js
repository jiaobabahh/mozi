import {button,el} from './workspace-ui.js?v=2';
import {mappable,segments} from './map-data.js';
import {attribution,createTileLoader,lowerDetail,tileSource,tileUrl} from './tile-source.js';

const coord=p=>[p.latitude,p.longitude];

export function droneIcon(angle){
  const beacon=el('span',null,'beacon');
  beacon.innerHTML='<svg aria-hidden="true" viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2.1"><path d="M8 8L24 24M8 24L24 8"/><circle cx="8" cy="8" r="4.4"/><circle cx="24" cy="8" r="4.4"/><circle cx="8" cy="24" r="4.4"/><circle cx="24" cy="24" r="4.4"/><rect x="13" y="10" width="6" height="12" rx="3" fill="currentColor"/></svg>';
  if(angle!=null){
    beacon.classList.add('moving');
    beacon.style.transform='rotate('+angle+'deg)';
  }
  return beacon;
}

export function createAtlas(host,tiles){
  const L=window.L;
  const reduced=window.matchMedia('(prefers-reduced-motion: reduce)');
  const map=L.map(host,{zoomControl:false,attributionControl:false,minZoom:2,maxZoom:19,zoomSnap:.25,
    scrollWheelZoom:false,zoomAnimation:!reduced.matches,worldCopyJump:false});
  L.control.scale({imperial:false,position:'bottomleft',maxWidth:85}).addTo(map);
  const note=el('div','','tile-note');
  note.setAttribute('role','status');
  host.append(note);
  L.DomEvent.disableClickPropagation(note);
  const loader=createTileLoader(),layers=[],pending=new Set(),failed=new Set();
  let destroyed=false,current,original;
  const retry=button('重试底图',()=>install(original));
  function feedback(){
    if(destroyed||pending.size)return;
    if(failed.size&&loader.disconnected){
      const fallback=lowerDetail(current,map.getZoom());
      if(fallback){install(fallback);return}
    }
    note.hidden=!failed.size&&!current.reduced;
    if(!note.hidden)note.replaceChildren(el('span',!failed.size?'已使用简化底图':
      host.querySelector('.leaflet-tile-loaded')?'部分底图缺失':'底图暂不可用，已保留坐标'),retry);
  }
  function install(source){
    current=source;
    loader.dispose();
    loader.reset();
    for(const layer of layers)layer.remove();
    layers.length=0;
    failed.clear();
    pending.clear();
    note.hidden=false;
    note.textContent='正在加载底图…';
    for(const [index,config] of source.layers.entries()){
      const layer=L.tileLayer(config.url,{
        attribution:index===0?attribution(source).outerHTML:'',
        maxZoom:19,maxNativeZoom:source.maxZoom,keepBuffer:1,noWrap:true,updateWhenIdle:true,
        ...(config.subdomains?{subdomains:config.subdomains}:{}),
      });
      layer.createTile=function(coords,done){
        const image=el('img');
        image.alt='';
        image.draggable=false;
        loader.load(image,tileUrl(config,coords.x,coords.y,coords.z),source.checked,ok=>{
          if(!ok)failed.add(image);
          done(ok?null:new Error('底图不可用'),image);
        });
        return image;
      };
      layer.on('tileunload',({tile})=>{
        loader.release(tile);
        if(failed.delete(tile))queueMicrotask(feedback);
      });
      layer.on('loading',()=>pending.add(layer));
      layer.on('load',()=>{pending.delete(layer);queueMicrotask(feedback)});
      layers.push(layer);
      layer.addTo(map);
    }
  }
  note.textContent=tiles?'正在加载底图…':'坐标视图 · 在线底图已关闭';
  if(tiles){
    L.control.attribution({prefix:false}).addTo(map);
    tileSource(tiles).then(source=>{
      if(destroyed)return;
      if(!source){note.textContent='底图暂不可用，已保留坐标';return}
      original=source;
      install(source);
    });
  }
  L.control.zoom({position:'bottomright',zoomInTitle:'放大',zoomOutTitle:'缩小'}).addTo(map);
  const resize=new ResizeObserver(()=>{
    if(host.clientWidth && host.clientHeight)map.invalidateSize({animate:false,pan:true});
  });
  resize.observe(host);
  function fit(points){
    const visible=points.filter(mappable);
    if(!visible.length){map.setView([0,0],2,{animate:false});return}
    const small=host.clientWidth<500;
    const compactOverview=host.id==='street-map'&&host.clientWidth<680;
    map.fitBounds(L.latLngBounds(visible.map(coord)),{
      maxZoom:16,animate:false,paddingTopLeft:[small?47:68,68],paddingBottomRight:compactOverview?[82,114]:[small?52:72,76]
    });
  }
  return {map,fit,
    resize(){map.invalidateSize({animate:false})},
    destroy(){
      destroyed=true;
      resize.disconnect();
      loader.dispose();
      for(const layer of layers)layer.off();
      map.remove();
      note.remove();
    }
  };
}

export function drawPath(group,points,stale=false,muted=false){
  const L=window.L,color=stale?'#be6721':'#007e70';
  const options={interactive:false,lineJoin:'round',lineCap:'round',opacity:muted ? .28 : 1};
  for(const part of segments(points)){
    const line=part.map(coord);
    if(part.length>1){
      L.polyline(line,{...options,weight:7,color:'#fff'}).addTo(group);
      L.polyline(line,{...options,weight:4,color,dashArray:stale?'6 6':null}).addTo(group);
    }
    for(const pt of line){
      L.circleMarker(pt,{...options,radius:3,weight:2,color,fillColor:'#fff',fillOpacity:options.opacity}).addTo(group);
    }
  }
}

export function stampText(at){
  return new Date(at*1000).toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'});
}
