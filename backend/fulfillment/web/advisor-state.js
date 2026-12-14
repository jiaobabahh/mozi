export function canReview(model,original,connected){
  const current=model?.advisor?.selected;
  return Boolean(connected&&model?.screen==='advisor'&&model.role==='dispatch'&&
    model.advisor.scenario==='live'&&original?.token&&current?.id===original.id&&current.token===original.token);
}

export function outcome(row){
  if(row.decision==='decline')return '已驳回';
  if(row.action==='follow')return row.resolved_at==null?'跟进中':'原异常已解除';
  if(row.diverted)return '后续已改派';
  return row.actual==null?'等待到站':'已到站';
}
