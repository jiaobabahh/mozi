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
}
