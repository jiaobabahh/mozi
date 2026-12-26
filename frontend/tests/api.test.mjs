import assert from 'node:assert/strict'
import { test } from 'node:test'
import { requestJson } from '../src/services/api.ts'

test('JSON requests, failures and deadlines', async (t) => {
  const originalFetch = globalThis.fetch
  t.after(() => { globalThis.fetch = originalFetch })

  await t.test('preserves request body and parses successful JSON', async () => {
    globalThis.fetch = async (url, options) => {
      assert.equal(url, '/api/dispatch')
      assert.equal(options.body, '{"task":"demo"}')
      return new Response('{"status":"SUCCESS"}')
    }
    assert.deepEqual(await requestJson('/api/dispatch', {
      method: 'POST', body: '{"task":"demo"}',
    }), { status: 'SUCCESS' })
  })
  await t.test('preserves backend rejection details', async () => {
    globalThis.fetch = async () => new Response('{"detail":"机体电量不足"}', { status: 422 })
    await assert.rejects(requestJson('/api/dispatch'), /机体电量不足/)
  })
  await t.test('explains gateway failures without a JSON parsing error', async () => {
    globalThis.fetch = async () => new Response('<html>Bad gateway</html>', { status: 502 })
    await assert.rejects(requestJson('/api/missions'), /后端服务不可达（网关 502）/)
  })
  await t.test('keeps the raw status code for unexpected empty failures', async () => {
    globalThis.fetch = async () => new Response('', { status: 500 })
    await assert.rejects(requestJson('/api/missions'), /服务器返回 500/)
  })
  await t.test('translates network failures into an actionable hint', async () => {
    globalThis.fetch = async () => {
      throw new TypeError('Failed to fetch')
    }
    await assert.rejects(requestJson('/api/missions'), /无法连接后端服务：请确认 backend 已启动/)
  })
  await t.test('lost write replies are unconfirmed both before and after receiving headers', async () => {
    const disconnected = async () => { throw new TypeError('connection reset') }
    for (const fetch of [disconnected, async () => ({ ok: true, text: disconnected })]) {
      globalThis.fetch = fetch
      await assert.rejects(requestJson('/api/delivery/scenes/import', { method: 'POST' }), /操作结果尚未确认/)
    }
  })
  await t.test('rejects invalid successful response bodies', async () => {
    globalThis.fetch = async () => new Response('not JSON')
    await assert.rejects(requestJson('/api/missions'), /无效数据/)
  })
  await t.test('times out body reads and does not retry mutations', async () => {
    let calls = 0
    globalThis.fetch = async (_url, { signal }) => {
      calls++
      return {
        ok: true,
        text: () => new Promise((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(signal.reason), { once: true })
        }),
      }
    }
    await assert.rejects(requestJson('/api/dispatch', { method: 'POST' }, 20), /确认结果后再操作/)
    assert.equal(calls, 1)
  })
  await t.test('propagates caller cancellation', async () => {
    const controller = new AbortController()
    globalThis.fetch = async (_url, { signal }) => new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(signal.reason), { once: true })
    })
    const pending = requestJson('/api/missions', { signal: controller.signal })
    controller.abort()
    await assert.rejects(pending, { name: 'AbortError' })
  })
})
