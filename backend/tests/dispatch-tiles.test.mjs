import test from 'node:test'
import assert from 'node:assert/strict'
import { createTileLoader, lowerDetail, tileUrl, tileSource } from '../fulfillment/web/tile-source.js'
import { tiandituLayers } from '../../frontend/src/services/tileSources.ts'

test('base and label layers use identical Mercator coordinates and do not share parameters with the map key',()=>{
  const [base,label]=tiandituLayers('trial&extra=field')
  for(const layer of [base,label]){
    const url=new URL(tileUrl(layer,13,8,6))
    assert.equal(url.host,'t3.tianditu.gov.cn')
    assert.equal(url.searchParams.get('TILEMATRIX'),'6')
    assert.equal(url.searchParams.get('TILEROW'),'8')
    assert.equal(url.searchParams.get('TILECOL'),'13')
    assert.equal(url.searchParams.get('tk'),'trial&extra=field')
    assert.equal(url.searchParams.has('extra'),false)
  }
  assert.match(base.url,/\/vec_w\//)
  assert.match(label.url,/\/cva_w\//)
  assert.equal(base.maximumLevel,18)
})
test('explicitly disabled imagery and custom XYZ maps never turn on the platform provider',async()=>{
  assert.equal(await tileSource(null),null)
  const config={url:'https://maps.example.test/{z}/{x}/{y}.png',credit:'Test'}
  const source=await tileSource(config)
  assert.equal(source.checked,false)
  assert.equal(source.layers[0],config)
  assert.equal(tileUrl(config,3,4,5),'https://maps.example.test/5/3/4.png')
  assert.equal(lowerDetail(source,14),null)
})
test('street fallback is bounded and never stretches Chinese annotations over station pins',()=>{
  const source={layers:tiandituLayers('test'),maxZoom:18,cityLayers:true}
  const district=lowerDetail(source,14.25)
  const city=lowerDetail(district,14.25)
  assert.equal(district.maxZoom,12)
  assert.equal(city.maxZoom,10)
  assert.equal(lowerDetail(city,14.25),null)
  assert.equal(lowerDetail(source,9),null)
  assert.equal(city.layers.length,1)
  assert.equal(city.layers[0],source.layers[0])
  assert.equal(source.layers.length,2)
})
test('a denied PNG and an HTML status page cannot be rendered as images, retry re-enables the source',async t=>{
  const loader=createTileLoader()
  const fetch=t.mock.method(globalThis,'fetch',async()=>new Response('refused',{status:403,headers:{'content-type':'image/png'}}))
  const image={}
  const attempt=()=>new Promise(done=>loader.load(image,'https://maps.example.test/test',true,done))
  assert.equal(await attempt(),false)
  assert.equal(await attempt(),false)
  assert.equal(fetch.mock.callCount(),1)
  assert.equal(loader.disconnected,false)
  assert.equal(image.src,undefined)
  assert.equal(image.hidden,true)
  loader.reset()
  fetch.mock.mockImplementation(async()=>new Response('unavailable',{status:200,headers:{'content-type':'text/html'}}))
  assert.equal(await attempt(),false)
  assert.equal(fetch.mock.callCount(),2)
  assert.equal(image.src,undefined)
  loader.dispose()
})
test('rapid camera changes discard queued requests and keep network work bounded',async t=>{
  const fetch=t.mock.method(globalThis,'fetch',async()=>{throw new TypeError('offline')})
  const loader=createTileLoader()
  let done=0
  const images=Array.from({length:36},()=>({}))
  for(const image of images)loader.load(image,'https://maps.example.test/try',true,()=>{done++})
  assert.equal(fetch.mock.callCount(),6)
  loader.dispose()
  await Promise.resolve()
  assert.equal(fetch.mock.callCount(),6)
  assert.equal(done,0)
  assert.equal(loader.disconnected,false)
  await new Promise(resolve=>loader.load({},'https://maps.example.test/reset',true,resolve))
  assert.equal(loader.disconnected,true)
  loader.dispose()
})
test('disposing a scene aborts outstanding map requests and ignores late completions',async t=>{
  let complete
  const fetch=t.mock.method(globalThis,'fetch',()=>new Promise(resolve=>{complete=resolve}))
  const loader=createTileLoader(),image={}
  let notified=false
  loader.load(image,'https://maps.example.test/test',true,()=>{notified=true})
  const options=fetch.mock.calls[0].arguments[1]
  assert.equal(options.credentials,'omit')
  loader.dispose()
  assert.equal(options.signal.aborted,true)
  complete(new Response('late',{headers:{'content-type':'image/png'}}))
  await Promise.resolve()
  assert.equal(image.src,undefined)
  assert.equal(notified,false)
})
