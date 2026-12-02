import assert from 'node:assert/strict'
import { test } from 'node:test'
import { cargoLabel, recoveryLabel, isDeliverySnapshot, undeliveredOrderCount } from '../src/services/deliveryRuntime.ts'
import { prepareReplay, readReplay } from '../src/services/historyReplay.ts'

test('unknown and onboard goods explicitly prohibit station-style recovery', () => {
  assert.match(cargoLabel({state:'UNKNOWN'}), /禁止自动重派/)
  assert.match(cargoLabel({state:'ON_DRONE',holder_drone_id:'D01'}), /D01/)
  assert.match(cargoLabel(), /旧记录/)
  assert.match(recoveryLabel({recovery_status:'UNRECOVERABLE',recovery_reason:'已携带'}), /已携带/)
})
test('recovery waiting and new assignee are distinct from final order failure', () => {
  assert.match(recoveryLabel({recovery_status:'WAITING'}), /等待健康飞机/)
  assert.match(recoveryLabel({recovery_status:'REASSIGNED',attempt_count:2,drone_id:'D03'}), /D03/)
})
test('recovered admitted order in waiting queue is counted once in the overview', () => {
  assert.equal(undeliveredOrderCount({orders:[{id:'A',accepted:true,state:'等待调度',dispatch_status:'WAITING'},
    {id:'B',accepted:false,state:'等待调度',dispatch_status:'WAITING'},
    {id:'C',accepted:true,state:'已失败',outcome:'FAILED'},
    {id:'D',accepted:true,state:'已送达'}]}),2)
})
test('legacy snapshots work but invalid recovery protocol is not accepted', () => {
  const base={id:'R',state:'RUNNING',revision:1,orders:[],drones:[]}
  assert.equal(isDeliverySnapshot(base),true)
  const recovery={version:'uncollected-recovery-v1',max_reassignments:2,attempt_count:3}
  assert.equal(isDeliverySnapshot({...base,recovery}),true)
  assert.equal(isDeliverySnapshot({...base,recovery:{...recovery,max_reassignments:99}}),false)
})
test('attempt discontinuity keeps historical position and order reassignment at recorded checkpoint', () => {
  const drone=(attempt,lon)=>({id:'D',position:{lon,lat:22,alt:120},battery:90,phase:'前往取货',order_id:'O',attempt_id:attempt})
  const frame=(seq,time,attempt,lon)=>({seq,time,state:'RUNNING',speed:1,kind:'key',event_sequence:seq,
    metrics:{delivered:0},drones:[drone(attempt,lon)],order_changes:[{id:'O',accepted:true,state:'前往取货',current_attempt_id:attempt}]})
  const archive=prepareReplay({recording:{sample_interval_seconds:5},faults:[]},[frame(1,0,'A1',114),frame(2,5,'A2',114.0001)],[])
  for(let i=0;i<3;i++){
    assert.equal(readReplay(archive,3).drones[0].position.lon,114)
    assert.equal(readReplay(archive,3).orders[0].current_attempt_id,'A1')
    assert.equal(readReplay(archive,5).orders[0].current_attempt_id,'A2')
  }
})
