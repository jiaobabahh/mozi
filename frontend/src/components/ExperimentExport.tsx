import { useEffect, useRef, useState } from 'react'
import { fetchExperimentExport, saveExperimentFile } from '../services/experimentExport'

export function ExperimentExport({ runId, disabled }: { runId: string; disabled: boolean }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [cancelled, setCancelled] = useState(false)
  const request = useRef<AbortController | null>(null)
  useEffect(() => () => request.current?.abort(), [])
  const download = async (format: 'json' | 'zip') => {
    if (request.current) return
    const controller = new AbortController(); request.current = controller
    setBusy(true); setError(null); setSaved(null); setCancelled(false)
    try {
      const file = await fetchExperimentExport(runId, format, { signal: controller.signal })
      if (controller.signal.aborted) return
      saveExperimentFile(file); setSaved(file.filename)
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : '导出失败，请重试')
    } finally {
      if (request.current === controller && !controller.signal.aborted) { request.current = null; setBusy(false) }
    }
  }
  return <section aria-label="导出实验数据" className="delivery-history-export">
    <h3>导出实验数据</h3>
    <div className="delivery-runtime-actions">
      <button type="button" disabled={disabled || busy} onClick={() => void download('json')}>下载 JSON</button>
      <button type="button" disabled={disabled || busy} onClick={() => void download('zip')}>下载 CSV 数据包</button>
      {busy && <button type="button" onClick={() => {
        request.current?.abort(); request.current = null
        setBusy(false); setSaved(null); setCancelled(true)
      }}>取消导出</button>}
    </div>
    <p className="delivery-runtime-note">数据包包含 JSON、指标、订单、轨迹和事件 CSV，以及字段说明。只读导出所选实验的已存数据，保留历史缺口。</p>
    {busy && <p role="status" className="delivery-runtime-note">正在准备实验文件…</p>}
    {cancelled && <p role="status" className="delivery-runtime-note">导出已取消，未发起文件下载。</p>}
    {saved && <p role="status" className="delivery-runtime-note">已发起下载：<code>{saved}</code></p>}
    {error && <p role="alert" className="delivery-error">{error}</p>}
  </section>
}
