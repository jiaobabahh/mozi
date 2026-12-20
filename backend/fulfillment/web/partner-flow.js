const guidance = {
  pending:'核对餐品和目的站，接单后在「备餐中」确认出餐。',
  preparing:'餐品打包完毕再确认，调度台会收到待配送订单。',
  queued:'餐品已备好，等待调度分配运力。分配后可在「已派出」跟进。',
  out:'配送方负责接货和送达，站点接收后核验取餐码。',
  reserved:'预约到时自动转入「待接单」，届时再确认接单。',
  arrived:'核对订单号和餐品，逐单交接后由顾客出示取餐码。',
  ready:'逐单核验顾客出示的 6 位取餐码，核验成功后再交付餐品。',
  incoming:'配送方确认到站后，订单转入「待交接」。',
  finished:'按最近更新排序，可查看已结束的订单。'
};

export function queueGuide(model) {
  const active=model.tabs.find(t=>t.id===model.tab);
  // Totals are scoped to the account, never inferred from one page or merged trip rows.
  const next=model.tabs.find(t=>t.id!==active.id && t.id!=='finished' && t.count>0);
  let tip=guidance[active.id];
  if(model.role==='carrier'){
    const {assigned=0,transit=0,arrived=0}=model.stage_counts;
    tip=active.count
      ? '待接货 '+assigned+' 单　·　配送中 '+transit+' 单　·　等站点交接 '+arrived+' 单'
      : '保持设备在线并及时上报状态，调度分配后任务会自动出现。';
  }
  return {active,next,tip};
}

export function orderStep(order,role) {
  const {stage,actions,owner,station,pickup_reported:reported}=order;
  if(stage==='assigned' && role==='carrier' && !actions.includes('load')){
    return '核对设备状态';
  }
  if(stage==='ready' && role==='station'){
    return reported?'顾客已反馈领取，仍需核验':'请顾客出示取餐码';
  }
  if(actions.length){
    return {pending:'接单后开始备餐',preparing:'完成后交给调度',assigned:'接货后送往'+station,
      transit:'到站后等待交接',arrived:'交接后核验取餐码'}[stage];
  }
  return {reserved:'等待预约时间',queued:'等待'+owner+'分配',assigned:'等待'+owner+'接货',
    transit:owner+'配送中',arrived:'等待'+station+'交接',ready:'等待'+station+'核验',
    collected:'交付完成',cancelled:'订单已结束',rejected:'订单已结束'}[stage];
}

export function deviceGuide(device) {
  if(device.manually_offline) return '已主动下线，请先上线';
  if(device.charge_station) return device.charge_station+' · '+device.blocked+'，充电结束后请上报状态';
  if(device.blocked) return device.blocked+'，请核实后上报状态';
  if(!device.telemetry_fresh) return device.battery==null?'尚未上报完整状态':'设备状态已过期，请重新上报';
  if(!device.online) return '心跳已过期，请重新上线';
  return device.order_id?'执行中':'空闲';
}
