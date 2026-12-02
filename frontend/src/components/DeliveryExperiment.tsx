import type { DeliveryPlan } from '../services/deliveryPlayback'

const minutes = (seconds: number | null) => seconds === null ? '—' : `${(seconds / 60).toFixed(2)} 分钟`

export function DeliveryExperiment({ plan }: { plan: DeliveryPlan }) {
  const rows = [['完整往返航程优先', plan.optimized], ['就近取货派单', plan.baseline]] as const
  const maxDistance = Math.max(...rows.map(([, strategy]) => strategy.total_distance_m), 1)
  const axisMax = Math.ceil(maxDistance / 10000) * 10000
  const saved = plan.baseline.total_distance_m - plan.optimized.total_distance_m
  const download = () => {
    const csv = '\ufeff策略,可执行订单,未派出,往返航程公里,平均预计送达分钟\n' + rows.map(([name, row]) =>
      [name, row.jobs.length, row.rejected.length, (row.total_distance_m / 1000).toFixed(4), row.average_delivery_seconds === null ? '' : (row.average_delivery_seconds / 60).toFixed(4)].join(',')).join('\n')
    const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
    const link = document.createElement('a'); link.href = url; link.download = '配送算法对比.csv'; link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  return <section className="delivery-experiment" aria-label="配送算法实验结果">
    <header><div><h2>{plan.city_name} · 本组规划结果</h2><p>两组共享订单、机队与约束</p></div>
      <span className="workspace-badge">合成仿真</span></header>
    <div className="experiment-table-scroll"><table>
      <caption>当前场景的规划结果，尚未代表实际配送完成</caption>
      <thead><tr><th scope="col">派单策略</th><th scope="col">可执行订单</th><th scope="col">未派出</th><th scope="col">往返航程</th><th scope="col">平均预计送达</th></tr></thead>
      <tbody>{rows.map(([name, row]) => <tr key={name}><th scope="row">{name}</th><td>{row.jobs.length}</td><td>{row.rejected.length}</td>
        <td>{(row.total_distance_m / 1000).toFixed(2)} 公里</td><td>{minutes(row.average_delivery_seconds)}</td></tr>)}</tbody>
    </table></div>
    <div className="experiment-distance-chart" role="img" aria-label={`完整往返航程优先 ${(plan.optimized.total_distance_m / 1000).toFixed(2)} 公里；就近取货派单 ${(plan.baseline.total_distance_m / 1000).toFixed(2)} 公里；柱状图从零开始`}>
      <h3>往返航程对比</h3><p>包含取货、送货和返站</p>
      {rows.map(([name, row]) => <div className="experiment-bar-row" key={name}><span>{name}</span>
        <div className="experiment-bar-track"><i style={{ width: `${row.total_distance_m / axisMax * 100}%` }} /></div>
        <strong>{(row.total_distance_m / 1000).toFixed(2)} <small>公里</small></strong></div>)}
      <div className="experiment-axis"><span>0</span><span>{(axisMax / 1000).toFixed(0)} 公里</span></div>
    </div>
    <footer><p>当前场景减少往返航程 {(saved / 1000).toFixed(2)} 公里。距离优先可能增加等待时间；需同时检查可执行订单和未派出数量。</p>
      <button type="button" onClick={download}>导出本组对比 CSV</button></footer>
  </section>
}
