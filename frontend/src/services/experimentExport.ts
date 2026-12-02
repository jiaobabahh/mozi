type ExportFormat = 'json' | 'zip'
const MAX_BYTES = 32 * 1024 * 1024

export function experimentExportUrl(runId: string, format: ExportFormat) {
  if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$/.test(runId) || !['json', 'zip'].includes(format)) throw new Error('实验 ID 或导出格式无效')
  return `/api/delivery/history/${encodeURIComponent(runId)}/export?format=${format}`
}

async function readBounded(response: Response, limit: number) {
  const declared = response.headers.get('content-length')
  if (declared !== null && (!/^\d+$/.test(declared) || Number(declared) > limit)) {
    await response.body?.cancel()
    throw new Error('导出文件超过下载大小上限')
  }
  if (!response.body) throw new Error('导出文件为空')
  const reader = response.body.getReader(), chunks: ArrayBuffer[] = []
  let size = 0
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > limit) { await reader.cancel(); throw new Error('导出文件超过下载大小上限') }
      chunks.push(new Uint8Array(value).buffer)
    }
  } finally { reader.releaseLock() }
  return chunks
}

export async function fetchExperimentExport(runId: string, format: ExportFormat, options: {
  signal?: AbortSignal; fetcher?: typeof fetch; timeoutMs?: number; maxBytes?: number
} = {}) {
  const url = experimentExportUrl(runId, format)
  options.signal?.throwIfAborted()
  const controller = new AbortController()
  const abort = () => controller.abort(options.signal?.reason)
  options.signal?.addEventListener('abort', abort, { once: true })
  let timedOut = false
  const timeout = setTimeout(() => { timedOut = true; controller.abort() }, options.timeoutMs ?? 60000)
  try {
    const response = await (options.fetcher ?? fetch)(url, { method: 'GET', signal: controller.signal, credentials: 'same-origin', redirect: 'error' })
    controller.signal.throwIfAborted()
    if (!response.ok) {
      const chunks = await readBounded(response, 65536)
      let message = `导出失败（${response.status}），请稍后重试`
      try { const error = JSON.parse(await new Blob(chunks).text()); if (typeof error.detail === 'string') message = error.detail } catch { /* Preserve HTTP failure. */ }
      throw new Error(message)
    }
    const type = format === 'json' ? 'application/json' : 'application/zip'
    if (response.headers.get('x-experiment-id') !== runId || response.headers.get('content-type')?.split(';')[0].trim() !== type) {
      await response.body?.cancel()
      throw new Error('下载文件与所选实验或格式不一致，已取消')
    }
    const chunks = await readBounded(response, Math.min(MAX_BYTES, options.maxBytes ?? MAX_BYTES))
    controller.signal.throwIfAborted()
    return { blob: new Blob(chunks, { type }), filename: `mozi-experiment-${runId}.${format}` }
  } catch (cause) {
    controller.abort()
    if (timedOut) throw new Error('导出超时，请稍后重试')
    if (cause instanceof TypeError) throw new Error('无法下载实验数据，请检查后端连接后重试')
    throw cause
  } finally {
    clearTimeout(timeout)
    options.signal?.removeEventListener('abort', abort)
  }
}

export function saveExperimentFile(file: { blob: Blob; filename: string }) {
  const url = URL.createObjectURL(file.blob), anchor = document.createElement('a')
  anchor.href = url; anchor.download = file.filename
  document.body.appendChild(anchor)
  try { anchor.click() } finally { anchor.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000) }
}
