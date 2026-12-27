import assert from 'node:assert/strict'
import { checkLayout } from './platform-layout.mjs'

// Both status codes deliberately return the same valid, transparent PNG.
// A successful decode alone cannot distinguish it from a provider error tile.
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64')

export async function checkMapTiles(base,{page,capture}) {
  const tab=await page()
  await tab.setViewportSize({width:564,height:588})
  let status=403, requests=0, credentials=false
  const hosts=new Set()
  await tab.route(/^https:\/\/(?:t[0-7]\.tianditu\.gov\.cn|tile\.openstreetmap\.org)\//,async route=>{
    const request=route.request()
    const url=new URL(request.url())
    const headers=await request.allHeaders()
    credentials||=Boolean(headers.authorization||headers.cookie)
    hosts.add(url.hostname.replace(/^t\d\./,''))
    requests++
    if(status==='partial' && Number(url.searchParams.get('TILEMATRIX'))>10) return route.abort('connectionclosed')
    const httpStatus=status==='partial'?200:status
    await route.fulfill({status:httpStatus,contentType:'image/png',headers:{'access-control-allow-origin':'*'},body:png})
  })
  await tab.goto(base)
  await tab.locator('#air-host .air-model-layer').waitFor()
  await tab.locator('#air-host').getByRole('button',{name:'重试底图'}).waitFor()
  assert.ok(await tab.locator('.air-label.active').count()>0,'运行中心断网时保留三维预演')
  await tab.getByRole('button',{name:'打开导航'}).click()
  await tab.locator('[data-key="dispatch/overview"]').click()
  const air=tab.locator('#air-host')
  const retry=area=>area.getByRole('button',{name:'重试底图'})
  await retry(air).waitFor()
  await air.locator('.air-model-layer').waitFor()
  await tab.waitForFunction(()=>!document.querySelector('.air-plane [data-tile="loading"]'))
  assert.ok(requests>0)
  assert.equal(await air.locator('.air-plane img[src]').count(),0,'403 图片不得进入三维底图')
  assert.ok(await air.locator('.air-label').count()>0)
  await tab.locator('#air-host').scrollIntoViewIfNeeded()
  await checkLayout(tab,'实际小窗 564 × 588')
  await capture(tab,'ui-map-offline')
  async function checkReduced(area,selector) {
    if(!hosts.has('tianditu.gov.cn'))return
    const positions=()=>area.locator(selector).evaluateAll(list=>list.map(el=>{
      const {x,y}=el.getBoundingClientRect()
      return [x,y]
    }))
    const before=await positions()
    status='partial'
    await retry(area).click()
    await area.getByText('简化底图',{exact:false}).first().waitFor()
    assert.deepEqual(await positions(),before,'简化底图不能移动站点')
  }
  await checkReduced(air,'.air-label')
  status=200
  await retry(air).click()
  await air.locator('.air-plane img[data-tile="ready"]').first().waitFor({state:'attached'})
  await retry(air).waitFor({state:'hidden'})
  assert.ok(await air.locator('.air-plane img').first().evaluate(image=>image.naturalWidth===1))
  const labels=air.locator('.air-place-name')
  assert.equal(await labels.count(),0,'倾斜视角不应拉伸街道地名')
  const overhead=air.getByRole('button',{name:'切换俯视与倾斜视角'})
  await overhead.click()
  await overhead.filter({hasText:'倾斜'}).waitFor()
  if(hosts.has('tianditu.gov.cn'))await labels.first().waitFor({state:'visible'})
  const pins=()=>air.locator('.air-label').evaluateAll(nodes=>nodes.map(node=>node.style.transform))
  const positions=await pins()
  const toggle=air.getByRole('button',{name:'显示地理底图'})
  await toggle.click()
  await air.getByText('坐标网格',{exact:true}).waitFor()
  assert.equal(await air.locator('.air-plane img').count(),0)
  assert.deepEqual(await pins(),positions,'图层切换不应改变相机或点位')
  await toggle.click()
  await air.locator('.air-plane img[data-tile="ready"]').first().waitFor({state:'attached'})
  await overhead.click()
  await overhead.filter({hasText:'俯视'}).waitFor()
  await labels.first().waitFor({state:'detached'})
  status=403
  await tab.getByRole('group',{name:'配送视图'}).getByRole('button',{name:'地理地图'}).click()
  const geo=tab.locator('#street-map')
  await retry(geo).waitFor()
  assert.equal(await geo.locator('.leaflet-tile[src^="blob:"]').count(),0,'403 图片不得进入平面底图')
  assert.ok(await geo.locator('.geo-pin').count()>0)
  await checkReduced(geo,'.geo-pin')
  status=200
  await retry(geo).click()
  await geo.locator('img.leaflet-tile-loaded').first().waitFor({state:'attached'})
  await geo.locator('.tile-note').waitFor({state:'hidden'})
  assert.equal(credentials,false,'地图请求不携带调度会话')
  assert.equal(hosts.size,1,'二维和三维底图来源一致')
  console.log('PASS  调度地图拒绝 403 图片，保留点位，二维和三维视图均可重试恢复且未转发会话')
  await tab.close()
  await checkBlockedFallback(base,{page,capture})
}

async function checkBlockedFallback(base,{page,capture}) {
  const tab=await page()
  await tab.goto(base)
  await tab.locator('.air-stage .air-label').first().waitFor()
  // A denied tile can be an HTTP 200 image. Synthesize its diagonal warning
  // stripe locally, without contacting a live provider or embedding its tile.
  const blocked=Buffer.from(await tab.evaluate(()=>{
    const canvas=document.createElement('canvas')
    canvas.width=canvas.height=256
    const ctx=canvas.getContext('2d')
    ctx.fillStyle='white'
    ctx.fillRect(0,0,256,256)
    for(let x=4;x<16;x++)for(let y=4;y<252;y++){
      ctx.fillStyle=(y-x)&16?'#ff0':'#000'
      ctx.fillRect(x,y,1,1)
    }
    ctx.fillStyle='black'
    ctx.fillText('Access blocked',30,70)
    return canvas.toDataURL().split(',')[1]
  }),'base64')
  const tiles={contentType:'image/png',headers:{'access-control-allow-origin':'*'},body:blocked}
  let attempts=0
  await tab.route(/^https:\/\/t[0-7]\.tianditu\.gov\.cn\//,r=>r.fulfill({...tiles,status:429}))
  await tab.route('https://tile.openstreetmap.org/**',r=>{
    attempts++
    return r.fulfill({...tiles,status:200})
  })
  // Force the no-token configuration for the desk only. Verify the shared
  // guard on ordinary images as well as the ImageBitmaps used by Cesium.
  await tab.route('**/sky-assets/dispatch-map.js',r=>r.fulfill({
    contentType:'application/javascript',body:'export const layers=null;'
  }))
  await tab.reload()
  await tab.locator('#air-host').getByRole('button',{name:'重试底图'}).waitFor()
  assert.ok(attempts>0)
  assert.equal(await tab.locator('.air-plane img[src]').count(),0)
  assert.ok(await tab.locator('.air-label.active').count()>0)
  attempts=0
  await tab.goto(base+'/sky#delivery')
  await tab.locator('.delivery-map-stage [data-basemap="offline"]').waitFor()
  assert.ok(attempts>0,'应检查 HTTP 200 的拒绝图片')
  await tab.getByRole('button',{name:'展开地图'}).click()
  const canvas=tab.locator('.delivery-map-stage canvas').first()
  await canvas.hover()
  for(let i=0;i<6;i++)await tab.mouse.wheel(0,-220)
  await tab.locator('.delivery-map-stage .map-basemap-status[data-state="offline"]').waitFor()
  await tab.locator('.delivery-map-empty').filter({hasText:'场景中心'}).waitFor()
  await capture(tab,'ui-map-rejected')
  console.log('PASS  SkyMind 限流后拦截伪成功的拒绝图块，展开和缩放时保留场景中心')
  await tab.close()
}
