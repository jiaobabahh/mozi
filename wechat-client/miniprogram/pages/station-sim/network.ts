export type SitePoint = [number, number];
// Local schematic coordinates. Weights are distances in diagram units.
export const nodes: SitePoint[] = [[-18,3],[-18,-10],[-5,-10],[-5,15],[24,15],[24,2],[46,-10],[46,1],[-37,15],[-37,1]];
const links = [[0,1],[1,2],[0,8],[8,9],[8,3],[2,3],[3,4],[4,5],[2,6],[6,7],[5,7]];
export const stations = [{name:'中心站',node:5},{name:'东门站',node:7},{name:'西园站',node:9}];

export function distance(a:SitePoint,b:SitePoint):number {
  return Math.hypot(a[0]-b[0],a[1]-b[1]);
}

export function shortestRoute(destination:number):SitePoint[] {
  const costs=nodes.map(()=>Infinity), previous=nodes.map(()=>-1);
  const pending=new Set(nodes.map((_,i)=>i));
  costs[0]=0;
  while(pending.size){
    let current=-1;
    for(const i of pending)if(current<0 || costs[i]<costs[current])current=i;
    if(!Number.isFinite(costs[current]) || current===destination)break;
    pending.delete(current);
    for(const [a,b] of links){
      const next=a===current?b:b===current?a:-1;
      if(!pending.has(next))continue;
      const cost=costs[current]+distance(nodes[current],nodes[next]);
      if(cost<costs[next]){costs[next]=cost;previous[next]=current;}
    }
  }
  if(!Number.isFinite(costs[destination]))return [];
  const path:SitePoint[]=[];
  for(let i=destination;i>=0;i=previous[i])path.unshift(nodes[i]);
  return path;
}

export function sampleRoute(path:SitePoint[],fraction:number){
  if(fraction>=1)return {flown:path,planned:[],position:path[path.length-1]};
  const lengths=path.slice(1).map((p,i)=>distance(path[i],p));
  let remaining=lengths.reduce((sum,n)=>sum+n,0)*Math.min(1,Math.max(0,fraction));
  for(let i=0;i<lengths.length;i++){
    if(remaining<lengths[i]){
      const a=path[i],b=path[i+1],t=remaining/lengths[i];
      const position:SitePoint=[a[0]+(b[0]-a[0])*t,a[1]+(b[1]-a[1])*t];
      return {flown:[...path.slice(0,i+1),position],planned:[position,...path.slice(i+1)],position};
    }
    remaining-=lengths[i];
  }
  return {flown:path,planned:[],position:path[path.length-1]};
}
