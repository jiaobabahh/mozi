export function mappable(p){
  return Number.isFinite(p?.latitude) && Math.abs(p.latitude)<=85.0511 &&
         Number.isFinite(p.longitude) && Math.abs(p.longitude)<=180;
}

export function coordinateState(points,stamp){
  const p=points.at(-1);
  if(!p)return 'empty';
  if(!mappable(p))return 'invalid';
  return stamp-p.at>300?'old':'fresh';
}

// Use the same break rules for marker interpolation and for drawing the line.
export function continuous(prev,p){
  return mappable(prev)&&mappable(p)&&p.device===prev.device&&p.leg===prev.leg&&
    p.at>=prev.at&&p.at-prev.at<=300&&Math.abs(p.longitude-prev.longitude)<=180;
}

export function segments(points){
  const sections=[];
  let prev=null;
  for(const p of points){
    if(!mappable(p)){prev=null;continue}
    if(!continuous(prev,p))sections.push([]);
    sections.at(-1).push(p);
    prev=p;
  }
  return sections;
}

// Freeze the exact set of reports while scrubbing. A rolling 200-point response can shift indices.
export function timeline(){
  let latest=[],frozen=null,index=0;
  return {
    update(points){latest=points},
    seek(i){frozen??=latest;index=Math.max(0,Math.min(i,frozen.length-1))},
    live(){frozen=null},
    get following(){return frozen===null},
    get points(){return frozen??latest},
    get index(){return frozen===null?latest.length-1:index}
  };
}
