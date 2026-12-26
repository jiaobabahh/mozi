import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Download, Pause, Play, Radio, Upload, X } from 'lucide-react'
import { feedback } from '../services/interactionFeedback'
import { telemetryStore, type PlaybackState } from '../services/telemetryStore'

export function TelemetryReplayControls() {
  const [open, setOpen] = useState(false)
  const [state, setState] = useState<PlaybackState>(() => telemetryStore.getPlaybackState())
  const [error, setError] = useState<string | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)
  const dialogRef = useRef<HTMLDialogElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)

  useLayoutEffect(() => {
    const dialog = dialogRef.current
    if (!open || !dialog) return
    const trigger = triggerRef.current
    dialog.showModal()
    return () => {
      dialog.close()
      trigger?.focus({ preventScroll: true })
    }
  }, [open])

  useEffect(() => telemetryStore.subscribePlayback(setState), [])

  const download = () => {
    try {
      const url = URL.createObjectURL(new Blob([telemetryStore.exportRecording()], {
        type: 'application/json',
      }))
      const link = document.createElement('a')
      link.href = url
      link.download = `mozi-telemetry-${new Date().toISOString().replace(/[:.]/g, '-')}.json`
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
      setError(null)
      feedback('success')
    } catch (cause) {
      feedback('error')
      setError(cause instanceof Error ? cause.message : '导出失败')
    }
  }

  const importFile = async (file: File | undefined) => {
    if (!file) return
    try {
      if (file.size > 20 * 1024 * 1024) throw new Error('录制文件不能超过 20 MB')
      telemetryStore.loadRecording(await file.text())
      setError(null)
      feedback('success')
    } catch (cause) {
      feedback('error')
      setError(cause instanceof Error ? cause.message : '文件读取失败')
    } finally {
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  return (
    <div className="telemetry-workbench">
      <button className={`telemetry-workbench-trigger ${state.mode !== 'live' ? 'is-active' : ''}`}
        type="button" aria-haspopup="dialog" aria-expanded={open} aria-controls="telemetry-workbench-panel"
        ref={triggerRef} title="录制与回放"
        onClick={() => setOpen((current) => !current)}>
        <Radio size={14} />
        {state.mode === 'recording' ? '录制中' : state.mode === 'replay' ? '正在回放' : '录制与回放'}
      </button>
      {open && (
        <dialog ref={dialogRef} className="telemetry-replay-controls" id="telemetry-workbench-panel" aria-label="遥测录制与回放"
          onCancel={event => { event.preventDefault(); setOpen(false) }}
          onClick={(event) => { if (event.target === event.currentTarget) {
            const rect = event.currentTarget.getBoundingClientRect()
            if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) setOpen(false)
          } }}>
          <div className="telemetry-replay-heading">
            <strong>{state.mode === 'replay' ? '历史遥测回放' : '遥测工作台'}</strong>
            <span>{state.mode === 'recording' ? `${state.count} 帧已录制`
              : state.mode === 'replay' ? `${state.position + 1} / ${state.count} 帧` : '录制当前机队状态'}</span>
            <button type="button" className="telemetry-replay-close" aria-label="关闭遥测工作台" onClick={() => setOpen(false)}><X size={16} /></button>
          </div>
          <div className="telemetry-replay-actions">
            {state.mode === 'recording' ? (
              <button type="button" onClick={() => telemetryStore.stopRecording()}>停止录制</button>
            ) : state.mode === 'live' ? (
              <button type="button" onClick={() => telemetryStore.startRecording()}>开始录制</button>
            ) : (
              <>
                <button type="button" onClick={() => state.playing
                  ? telemetryStore.pauseReplay() : telemetryStore.playReplay()}>
                  {state.playing ? <Pause size={13} /> : <Play size={13} />}
                  {state.playing ? '暂停' : '播放'}
                </button>
                <button type="button" onClick={() => telemetryStore.exitReplay()}>返回实时</button>
              </>
            )}
            <button type="button" onClick={download} disabled={state.count === 0} title="下载录制文件">
              <Download size={13} /> 导出
            </button>
            <button type="button" onClick={() => fileInput.current?.click()} title="导入录制文件">
              <Upload size={13} /> 导入
            </button>
          </div>
          {state.mode === 'replay' && (
            <input aria-label="回放进度" type="range" min="0" max={state.count - 1}
              value={state.position} onChange={(event) => telemetryStore.seekReplay(Number(event.target.value))} />
          )}
          <p>录制文件仅包含遥测与事件，用于复盘演示。</p>
          {error && <span className="telemetry-replay-error" role="alert">{error}</span>}
        </dialog>
      )}
      <input ref={fileInput} type="file" accept=".json,application/json" hidden
        onChange={(event) => void importFile(event.target.files?.[0])} />
    </div>
  )
}
