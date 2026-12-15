export function canCommit(model,plan,connected){
  return !!(connected && model?.screen==='fleet' && model.role==='dispatch' && model.policy.mode==='recommend'
    && plan?.token && plan.scenario==='live' && model.fleet?.scenario==='live'
    && model.fleet.objective===plan.objective && model.fleet.token===plan.token);
}

export function carrierTickets(orders){
  const visible=new Map(orders.map(o=>[o.id,o])),paired=new Set(),tickets=[];
  for(const order of orders){
    if(paired.has(order.id))continue;
    const other=visible.get(order.companion?.id);
    if(other?.companion?.id===order.id){
      paired.add(other.id);
      tickets.push({...order,secondItem:other.item,secondHint:other.hint,
        actions:order.actions.filter(action=>other.actions.includes(action))});
    }else tickets.push(order);
  }
  return tickets;
}
