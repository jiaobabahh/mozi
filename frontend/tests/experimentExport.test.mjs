import assert from 'node:assert/strict'
import { test } from 'node:test'
import { fetchExperimentExport, experimentExportUrl } from '../src/services/experimentExport.ts'

const runId = '0123456789abcdef0123456789abcdef'
const valid = (body = '{"schema_version":1}') => new Response(body, { headers: {
  'content-type': 'application/json', 'x-experiment-id': runId,
} })

test('export URLs are bound to a safe selected ID and only use read-only historical GETs', async () => {
  let request
  const data = await fetchExperimentExport(runId, 'json', { fetcher: async (url, options) => { request = [url, options]; return valid() } })
  assert.equal(request[0], `/api/delivery/history/${runId}/export?format=json`)
  assert.equal(request[1].method, 'GET')
  assert.equal(data.filename, `mozi-experiment-${runId}.json`)
  assert.equal(await data.blob.text(), '{"schema_version":1}')
  assert.equal(experimentExportUrl(runId, 'zip'), `/api/delivery/history/${runId}/export?format=zip`)
  for (const id of ['../other', 'bad.id', '中文', 'x'.repeat(101), 'bad\r\nname', 'run\n']) assert.throws(() => experimentExportUrl(id, 'json'))
  assert.throws(() => experimentExportUrl(runId, 'csv'))
})

test('a response with a different experiment ID or file type cannot be downloaded', async () => {
  for (const headers of [{ 'content-type': 'application/json', 'x-experiment-id': 'OTHER' },
    { 'content-type': 'text/html', 'x-experiment-id': runId }]) {
    await assert.rejects(() => fetchExperimentExport(runId, 'json', { fetcher: async () => new Response('wrong', { headers }) }))
  }
})

test('server limits and missing archives produce useful download errors', async () => {
  for (const status of [404, 413, 429]) await assert.rejects(() => fetchExperimentExport(runId, 'json', {
    fetcher: async () => new Response(JSON.stringify({ detail: `导出错误 ${status}` }), { status }),
  }), new RegExp(`导出错误 ${status}`))
})

test('streamed and declared oversized downloads are bounded and cancelled', async () => {
  for (const response of [new Response('123456', { headers: { 'content-type': 'application/json', 'x-experiment-id': runId, 'content-length': '100' } }), valid('123456')]) {
    await assert.rejects(() => fetchExperimentExport(runId, 'json', { fetcher: async () => response, maxBytes: 5 }), /大小/)
  }
})

test('cancelled downloads and timeouts do not accept late results', async () => {
  const cancelled = new AbortController(); cancelled.abort()
  await assert.rejects(() => fetchExperimentExport(runId, 'json', { signal: cancelled.signal, fetcher: async () => valid() }))
  await assert.rejects(() => fetchExperimentExport(runId, 'json', { timeoutMs: 5,
    fetcher: (_url, { signal }) => new Promise((_resolve, reject) => signal.addEventListener('abort', () => reject(signal.reason))),
  }), /超时/)
})

test('cancelling while reading the body rejects without a file and a new download can proceed', async () => {
  const control = new AbortController()
  let reading
  const started = new Promise(resolve => { reading = resolve })
  const pending = fetchExperimentExport(runId, 'json', { signal: control.signal,
    fetcher: async (_url, { signal }) => new Response(new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('{'))
        signal.addEventListener('abort', () => controller.error(signal.reason), { once: true })
        reading()
      },
    }), { headers: { 'content-type': 'application/json', 'x-experiment-id': runId } }),
  })
  await started
  control.abort()
  await assert.rejects(pending, { name: 'AbortError' })
  const next = await fetchExperimentExport(runId, 'json', { fetcher: async () => valid() })
  assert.equal(await next.blob.text(), '{"schema_version":1}')
})
