import test from 'node:test'
import assert from 'node:assert/strict'
import { platformRoute } from '../src/services/workspaceRoute.ts'
import { simulationFetch } from '../src/services/platformTransport.ts'

test('联合平台只接受合法的运行链接，其他地址回到城市选择', () => {
  const id='1f'.repeat(16)
  assert.deepEqual(platformRoute('#run='+id),{ page:'delivery', initialView:'delivery', entry:{ kind:'run', id } })
  for (const hash of ['#run=x','#run=../orders','#run='+id+'&role=dispatch','#run='+id+'xx','#not-a-page']) {
    assert.deepEqual(platformRoute(hash),{page:'cities'})
  }
  assert.deepEqual(platformRoute('#experiment'),{page:'experiment'})
  assert.deepEqual(platformRoute('#benchmark'),{page:'benchmark'})
  assert.equal(platformRoute('#delivery').entry.kind,'resume')
})

test('联合身份仅传给同源 API，独立模式保持原来的请求行为', async t => {
  const original = globalThis.fetch
  t.after(()=>{
    for (const key of ['document','window','sessionStorage']) delete globalThis[key]
    globalThis.fetch=original
  })
  const sent=[]
  globalThis.fetch=async (url,init)=>{sent.push({url,init});return new Response('{}')}
  await simulationFetch('/api/delivery/runs')
  assert.equal(sent[0].init.headers,undefined)
  globalThis.document={documentElement:{dataset:{platform:'sky'}}}
  globalThis.window={location:new URL('http://127.0.0.1:18081/sky')}
  globalThis.sessionStorage={getItem:key=>key==='mozi.web.session'?'ws.test':null}
  await simulationFetch('/api/delivery/runs',{headers:{'Content-Type':'application/json'},method:'POST'})
  assert.equal(sent[1].init.headers.get('Authorization'),'Bearer ws.test')
  assert.equal(sent[1].init.headers.get('Content-Type'),'application/json')
  assert.equal(sent[1].init.redirect,'error')
  for (const url of ['https://example.com/api/map','//example.com/api/test','/assets/main.js']) {
    assert.throws(()=>simulationFetch(url),/本机平台/)
  }
  assert.equal(sent.length,2)
})
