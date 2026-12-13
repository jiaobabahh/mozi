import {button,el} from './workspace-ui.js?v=2';
import {mappable,segments} from './map-data.js';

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
  let timeout,layer,loaded=false,failures=0;
  function warn(){
    note.hidden=false;
    note.replaceChildren(el('span',loaded?'部分底图缺失':'底图暂不可用，已保留坐标'),
      button('重试底图',()=>{
        note.textContent='正在加载底图…';
        layer.redraw();
      }));
  }
  if(tiles){
    const source=tiles==='osm'?'https://tile.openstreetmap.org/{z}/{x}/{y}.png':tiles.url;
    const label=el('span',tiles.credit);
    const credit=tiles==='osm'
      ? '© <a target="_blank" rel="noopener" href="https://www.openstreetmap.org/copyright">OpenStreetMap 贡献者</a>'
      : label.innerHTML;
    L.control.attribution({prefix:false}).addTo(map);
    layer=L.tileLayer(source,{attribution:credit,maxZoom:19,keepBuffer:1,noWrap:true,updateWhenIdle:true});
    layer.on('loading',()=>{
      loaded=false;failures=0;
      clearTimeout(timeout);
      timeout=setTimeout(warn,9000);
    });
    layer.on('tileload',()=>{loaded=true;if(!failures)note.hidden=true});
    layer.on('tileerror',()=>{failures++});
    layer.on('load',()=>{
      clearTimeout(timeout);
      if(failures)warn();else note.hidden=true;
    });
    note.textContent='正在加载底图…';
    layer.addTo(map);
  }else note.textContent='坐标视图 · 在线底图已关闭';
  L.control.zoom({position:'bottomright',zoomInTitle:'放大',zoomOutTitle:'缩小'}).addTo(map);
  const resize=new ResizeObserver(()=>{
    if(host.clientWidth && host.clientHeight)map.invalidateSize({animate:false,pan:true});
  });
  resize.observe(host);
  function fit(points){
    const visible=points.filter(mappable);
    if(!visible.length){map.setView([0,0],2,{animate:false});return}
    const small=host.clientWidth<500;
    const compactOverview=small&&host.id==='street-map';
    map.fitBounds(L.latLngBounds(visible.map(coord)),{
      maxZoom:16,animate:false,paddingTopLeft:[small?47:68,58],paddingBottomRight:compactOverview?[82,94]:[small?52:72,62]
    });
  }
  return {map,fit,
    resize(){map.invalidateSize({animate:false})},
    destroy(){clearTimeout(timeout);resize.disconnect();layer?.off();map.remove();note.remove()}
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
