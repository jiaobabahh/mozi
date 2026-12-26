import test from 'node:test'
import assert from 'node:assert/strict'
import { currentPage, destinations, searchPages } from '../platform_web/destinations.js'
import { icon } from '../platform_web/icons.js'

test('the platform rail and finder use the same local routes and complete icon set',()=>{
  assert.deepEqual(destinations.filter(item=>item.target).map(item=>item.href),['/','/dispatch','/sky'])
  assert.equal(new Set(destinations.map(item=>item.href)).size,destinations.length)
  for (const item of destinations) {
    const url=new URL(item.href,'http://localhost')
    assert.equal(url.origin,'http://localhost')
    assert.equal(url.search,'')
    assert.equal(currentPage(item.area,url.hash),item)
    assert.ok(searchPages(item.label).includes(item))
    assert.doesNotMatch(icon(item.icon),/undefined/)
  }
})
test('a linked run stays in live delivery, unknown hashes fall back within their workspace',()=>{
  const run='a98f0123456789abcddeed0011223344'
  assert.equal(currentPage('sky','#run='+run).key,'sky/delivery')
  for(const token of ['#run=','#!','##overview','#run='+run+'x','#tasks']) {
    assert.equal(currentPage('sky',token).key,'sky/cities')
  }
  assert.equal(currentPage('dispatch','#run='+run).key,'dispatch/overview')
  assert.equal(currentPage('hub','#overview').key,'hub/home')
})
test('finder searches Chinese, English and combined terms, including both secondary desk pages',()=>{
  assert.equal(searchPages('   ').length, destinations.length)
  assert.deepEqual(searchPages('  sKyMind   历史回放 ').map(item=>item.key),['sky/delivery'])
  assert.deepEqual(searchPages('订单').map(item=>item.key),['hub/home','dispatch/tasks'])
  assert.deepEqual(searchPages('跨站').map(item=>item.page),['fleet'])
  assert.deepEqual(searchPages('调度 研判').map(item=>item.page),['advisor'])
  assert.deepEqual(searchPages('<script>'),[])
})
