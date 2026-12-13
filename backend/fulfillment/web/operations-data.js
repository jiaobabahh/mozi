export function outlook({forecast,sites}){
  const waves=forecast.slots.map(slot=>slot.need);
  const index=waves.indexOf(Math.max(...waves));
  const total=waves.reduce((a,b)=>a+b,0);
  const volume=site=>site.demand[index]+(index===0?site.backlog:0);
  const top=sites.reduce((best,s)=>!best||volume(s)>volume(best)?s:best,null);
  return {waves,total,index,site:top&&volume(top)?top.id:null,canImport:total>0&&total<=80};
}

export function rate(n,total){
  return total?(100*n/total).toFixed(1)+'%':'—';
}
