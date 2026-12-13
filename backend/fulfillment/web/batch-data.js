export function canSubmit(model,token){
  const b=model.batch;
  return Boolean(token&&b?.scenario==='live'&&model.role==='dispatch'&&model.policy.mode==='recommend'&&
    b.token===token&&b.matches.length);
}

export function pressure(batch){
  return {
    pending:batch.total-batch.held-batch.matches.length,
    shortfall:batch.stations.reduce((n,s)=>n+s.gap,0),
    sites:batch.stations.filter(s=>s.gap>0).length
  };
}
