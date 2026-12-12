import {el,time} from './workspace-ui.js?v=2';

function svg(tag,attrs) {
  const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
  for (const [key,value] of Object.entries(attrs)) node.setAttribute(key,String(value));
  return node;
}

export function renderTrack(host,points) {
  if (!points.length) {
    host.replaceChildren(el('p','本单暂无坐标。只有心跳或位置更新时间时，无法绘制轨迹。','detail-line'));
    return;
  }
  const last=points.at(-1), first=points[0];
  const graph=svg('svg',{viewBox:'0 0 360 196',class:'position-track',role:'img',
    'aria-label':'按上报顺序连接的相对位置图，北向上，共 '+points.length+' 个点'});
  for(let x=20;x<=340;x+=32)graph.append(svg('path',{d:'M'+x+' 0v196',stroke:'#294b4d'}));
  for(let y=2;y<=195;y+=32)graph.append(svg('path',{d:'M0 '+y+'h360',stroke:'#294b4d'}));
  const xy=points.map(p=>({
    x:((p.longitude-first.longitude+540)%360-180)*Math.cos(first.latitude*Math.PI/180),
    y:first.latitude-p.latitude
  }));
  const xs=xy.map(p=>p.x),ys=xy.map(p=>p.y);
  const left=Math.min(...xs),right=Math.max(...xs),top=Math.min(...ys),bottom=Math.max(...ys);
  const scale=Math.min(290/Math.max(1e-8,right-left),130/Math.max(1e-8,bottom-top));
  const line=xy.map(p=>[180+(p.x-(left+right)/2)*scale,98+(p.y-(top+bottom)/2)*scale]);
  line.forEach(([cx,cy],i)=>{
    if(i && points[i-1].device===points[i].device){
      graph.append(svg('line',{x1:line[i-1][0],y1:line[i-1][1],x2:cx,y2:cy,stroke:'#90e4c9','stroke-width':3}));
    }
    const latest=i===points.length-1;
    graph.append(svg('circle',{cx,cy,r:latest?6:i?3:5,fill:latest?'#ffd181':'#99e3d3',stroke:'#112e31'}));
  });
  host.replaceChildren(
    el('p','相对位置 · 北向上 · 最近 '+points.length+' 个上报点','muted'),graph,
    el('strong',last.device+' · '+time(last.at)),
    el('p','经度 '+last.longitude.toFixed(6)+'　纬度 '+last.latitude.toFixed(6),'detail-line'),
    el('small','橙色为最近一次上报。连线表示上报顺序，点与点之间的实际路径未知。','muted')
  );
}
