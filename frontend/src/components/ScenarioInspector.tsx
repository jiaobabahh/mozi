import { useState } from 'react'
import { chargingSlots, MAX_DELIVERY_DRONES, targetPosition, type ScenarioDocument, type ScenarioTarget } from '../services/scenarioWorkbench'

interface Props {
  document: ScenarioDocument; selected: ScenarioTarget | null; disabled: boolean
  category: 'station' | 'drone' | 'order' | 'obstacle'
  onCategory: (category: Props['category']) => void
  onChange: (doc: ScenarioDocument) => void; onSelect: (target: ScenarioTarget) => void
  onPlace: (target: ScenarioTarget) => void; onError: (error: string) => void
}
const nextId = (prefix: string, items: { id: string }[]) => {
  let number = items.length + 1
  while (items.some(item => item.id === `${prefix}-${number}`)) number++
  return `${prefix}-${number}`
}
function Numeric({ label, value, onChange, min, max }: { label: string; value: number; onChange: (value: number) => void; min?: number; max?: number }) {
  return <label>{label}<input type="number" step="any" min={min} max={max} value={Number.isFinite(value) ? value : ''} onChange={event => onChange(event.target.value === '' ? Number.NaN : Number(event.target.value))} /></label>
}

export function ScenarioInspector(props: Props) {
  const { document: doc, selected, category } = props
  const [droneId, setDroneId] = useState('')
  const station = category === 'station' && selected?.kind === 'station' ? doc.stations.find(item => item.id === selected.id) : null
  const obstacle = category === 'obstacle' && selected?.kind === 'obstacle' ? doc.obstacles.find(item => item.id === selected.id) : null
  const order = category === 'order' && selected && ['pickup', 'dropoff'].includes(selected.kind) ? doc.orders.find(item => item.id === selected.id) : null
  const drone = doc.drones.find(item => item.id === droneId) ?? doc.drones[0]
  const edit = (apply: (next: ScenarioDocument) => void) => { const next = structuredClone(doc); apply(next); props.onChange(next) }
  const position = selected ? targetPosition(doc, selected) : null
  const select = (target: ScenarioTarget) => props.onSelect(target)
  const add = () => {
    if (category === 'station') {
      if (doc.stations.length >= 8) { props.onError('最多 8 个站点'); return }
      const id = nextId('站点', doc.stations)
      edit(next => next.stations.push({ id, name: id, x: -3000, y: 1500 })); select({ kind: 'station', id })
    } else if (category === 'drone') {
      if (doc.drones.length >= MAX_DELIVERY_DRONES) { props.onError(`最多 ${MAX_DELIVERY_DRONES} 架飞机`); return }
      const id = nextId('配送机', doc.drones)
      edit(next => next.drones.push({ id, station_id: doc.stations[0].id, speed_mps: 14, capacity_kg: 3, battery_percent: 100 })); setDroneId(id)
    } else if (category === 'order') {
      if (doc.orders.length >= 200) { props.onError('最多 200 单'); return }
      const id = nextId('订单', doc.orders), home = doc.stations[0]
      edit(next => next.orders.push({ id, pickup: [home.x + 100, home.y + 100], dropoff: [home.x + 300, home.y + 500], payload_kg: 1, deadline_minutes: 60 }))
      select({ kind: 'pickup', id })
    } else {
      if (doc.obstacles.length >= 16) { props.onError('最多 16 个矩形障碍'); return }
      const id = nextId('障碍', doc.obstacles)
      edit(next => next.obstacles.push({ id, x: 2000, y: -1000, half_x: 150, half_y: 150 })); select({ kind: 'obstacle', id })
    }
  }
  const remove = () => {
    if (category === 'drone') {
      if (doc.drones.length <= 1) { props.onError('至少保留一架飞机'); return }
      edit(next => { next.drones = next.drones.filter(item => item.id !== drone.id) }); return
    }
    if (!selected) return
    if (station) {
      if (doc.stations.length <= 1) { props.onError('至少保留一个站点'); return }
      if (doc.drones.some(item => item.station_id === station.id)) { props.onError('该站点仍有飞机，请先在机队中重新分配所属站点'); return }
      edit(next => { next.stations = next.stations.filter(item => item.id !== station.id) })
    } else if (obstacle) edit(next => { next.obstacles = next.obstacles.filter(item => item.id !== obstacle.id) })
    else if (order) edit(next => { next.orders = next.orders.filter(item => item.id !== order.id) })
  }
  const setPosition = (axis: 0 | 1, value: number) => edit(next => {
    if (station) { const item = next.stations.find(item => item.id === station.id)!; if (axis === 0) item.x = value; else item.y = value }
    else if (obstacle) { const item = next.obstacles.find(item => item.id === obstacle.id)!; if (axis === 0) item.x = value; else item.y = value }
    else if (order && selected && (selected.kind === 'pickup' || selected.kind === 'dropoff')) next.orders.find(item => item.id === order.id)![selected.kind][axis] = value
  })
  return <fieldset disabled={props.disabled} className="wb-inspector">
    <nav className="wb-tabs" aria-label="场景对象分类">{([['station', '站点'], ['drone', '机队'], ['order', '订单'], ['obstacle', '障碍']] as const).map(([key, label]) =>
      <button type="button" key={key} aria-pressed={category === key} onClick={() => props.onCategory(key)}>{label}</button>)}</nav>
    <div className="wb-actions"><button type="button" onClick={add}>新增{category === 'station' ? '站点' : category === 'drone' ? '飞机' : category === 'order' ? '订单' : '障碍'}</button>
      <button type="button" onClick={remove} disabled={category !== 'drone' && !station && !obstacle && !order}>删除{category === 'order' ? '此订单' : '选中对象'}</button></div>
    <div className="wb-object-list" aria-label="场景对象列表">
      {category === 'station' && doc.stations.map(item => <button type="button" key={item.id} aria-pressed={station?.id === item.id} onClick={() => select({ kind: 'station', id: item.id })}>{item.name}</button>)}
      {category === 'drone' && doc.drones.map(item => <button type="button" key={item.id} aria-pressed={drone?.id === item.id} onClick={() => setDroneId(item.id)}>{item.id}</button>)}
      {category === 'order' && doc.orders.map(item => <button type="button" key={item.id} aria-pressed={order?.id === item.id} onClick={() => select({ kind: 'pickup', id: item.id })}>{item.id} · {item.payload_kg} kg</button>)}
      {category === 'obstacle' && doc.obstacles.map(item => <button type="button" key={item.id} aria-pressed={obstacle?.id === item.id} onClick={() => select({ kind: 'obstacle', id: item.id })}>{item.id}</button>)}
    </div>
    {category !== 'drone' && (station || order || obstacle) && <section className="wb-object-fields"><h2>{station?.name ?? order?.id ?? obstacle?.id}</h2>
      {station && <label>站点名称<input value={station.name} maxLength={80} onChange={event => edit(next => { next.stations.find(item => item.id === station.id)!.name = event.target.value })} /></label>}
      {station && <label>共享充电位<select value={chargingSlots(station)} onChange={event => edit(next => {
        next.stations.find(item => item.id === station.id)!.charging_slots = Number(event.target.value)
      })}>{Array.from({length: 16}, (_, i) => <option key={i} value={i + 1}>{i + 1} 个</option>)}</select></label>}
      {order && <div className="wb-actions"><button type="button" aria-pressed={selected?.kind === 'pickup'} onClick={() => select({ kind: 'pickup', id: order.id })}>取货点</button>
        <button type="button" aria-pressed={selected?.kind === 'dropoff'} onClick={() => select({ kind: 'dropoff', id: order.id })}>送货点</button></div>}
      {position && <div className="delivery-fields"><Numeric label="东向位置（米）" value={position[0]} onChange={value => setPosition(0, value)} min={-10000} max={10000} />
        <Numeric label="北向位置（米）" value={position[1]} onChange={value => setPosition(1, value)} min={-10000} max={10000} /></div>}
      {selected && <button type="button" onClick={() => props.onPlace(selected)}>在地图上重新选点</button>}
      {obstacle && <><p>拖动矩形整体移动；拖动白色边角调整大小。</p><div className="delivery-fields">
        <Numeric label="东西半边长（米）" value={obstacle.half_x} min={10} max={2000} onChange={value => edit(next => { next.obstacles.find(item => item.id === obstacle.id)!.half_x = value })} />
        <Numeric label="南北半边长（米）" value={obstacle.half_y} min={10} max={2000} onChange={value => edit(next => { next.obstacles.find(item => item.id === obstacle.id)!.half_y = value })} /></div></>}
      {order && <><Numeric label="货物重量（千克）" value={order.payload_kg} min={.1} max={100} onChange={value => edit(next => { next.orders.find(item => item.id === order.id)!.payload_kg = value })} />
        <Numeric label="送达时限（分钟）" value={order.deadline_minutes} min={1} max={1440} onChange={value => edit(next => { next.orders.find(item => item.id === order.id)!.deadline_minutes = value })} /></>}
    </section>}
    {category === 'drone' && drone && <section className="wb-object-fields"><h2>{drone.id}</h2><label>所属站点<select value={drone.station_id} onChange={event => edit(next => { next.drones.find(item => item.id === drone.id)!.station_id = event.target.value })}>
      {doc.stations.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
      <Numeric label="飞行速度（米/秒）" value={drone.speed_mps} min={1} max={50} onChange={value => edit(next => { next.drones.find(item => item.id === drone.id)!.speed_mps = value })} />
      <Numeric label="最大载重（千克）" value={drone.capacity_kg} min={.1} max={100} onChange={value => edit(next => { next.drones.find(item => item.id === drone.id)!.capacity_kg = value })} />
      <Numeric label="初始电量（%）" value={drone.battery_percent} min={0} max={100} onChange={value => edit(next => { next.drones.find(item => item.id === drone.id)!.battery_percent = value })} />
      <p>每架飞机使用独立固定高度层，仅用于仿真，不代表多机安全验证。</p></section>}
  </fieldset>
}
