import assert from 'node:assert/strict'

// Check rendered text on the actual opaque panel below it. This deliberately
// targets structural labels and the light panels, not changing map imagery.
export async function checkLayout(tab, name) {
  const errors = await tab.evaluate(async () => {
    // A layout measurement must describe the settled control, not a partially
    // transparent frame between the selected and unselected states.
    await Promise.allSettled(document.getAnimations()
      .filter(a=>a instanceof CSSTransition && a.playState==='running')
      .map(a=>a.finished))
    const failures = []
    const bar = document.querySelector('#mozi-bar')
    const content = document.querySelector('#root > main, body > main')
    const heading = bar.querySelector('.mz-top')
    if (bar.querySelectorAll('[aria-current=page]').length !== 1) failures.push('应只有一个当前页面')
    if (document.documentElement.scrollWidth > innerWidth + 1 ||
        content.getBoundingClientRect().right > innerWidth + 1 ||
        heading.scrollWidth > heading.clientWidth + 1) {
      failures.push('横向溢出 '+JSON.stringify({window:innerWidth,document:document.documentElement.scrollWidth,
        content:content.getBoundingClientRect().right,heading:heading.scrollWidth,available:heading.clientWidth,
        items:Array.from(heading.children,item=>[item.className,Math.round(item.getBoundingClientRect().width)])}))
    }
    if (document.querySelector('#mozi-bar :is(.mozi-role,[href*="?roles"])') ||
        heading.innerText.includes('调度员')) failures.push('平台顶栏不应显示身份切换')
    function visible(el) {
      return el && el.getClientRects().length && getComputedStyle(el).visibility === 'visible'
    }
    function color(rgb) {
      return rgb.match(/[\d.]+/g).map(Number)
    }
    function luminance([r,g,b]) {
      const linear = v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4
      return .2126 * linear(r/255) + .7152 * linear(g/255) + .0722 * linear(b/255)
    }
    const labels = [
      '.mz-area', '#mz-side [aria-current] .mz-text', '.mz-command-title', '#ai-command-title', '.ai-local-badge',
      '.fleet-title strong', '.fleet-sector', '.overview-task-detail > strong', '.benchmark-algorithm',
      '.benchmark-rate > label', '.delivery-sidebar h2', '.wb-sidebar h2', '.china-panel-heading h2',
      '.delivery-overview dt', '.mz-map-head h2', '#network-title', '#map-mode [aria-pressed=true]',
    ]
    for (const selector of labels) {
      const label = document.querySelector(selector)
      if (!visible(label)) continue
      const text = getComputedStyle(label)
      let bg
      for (let at=label; at; at=at.parentElement) {
        const fill = color(getComputedStyle(at).backgroundColor)
        if (fill.length === 3 || fill[3] >= .98) { bg=fill; break }
      }
      if (!bg) continue
      const [a,b] = [luminance(bg), luminance(color(text.color))].sort((x,y)=>x-y)
      const ratio = (b+.05)/(a+.05)
      if (ratio < (parseFloat(text.fontSize) >= 24 ? 3 : 4.5)) {
        failures.push(selector+' 对比度 '+ratio.toFixed(2)+' 前景 '+text.color+' 背景 '+bg)
      }
    }
    const pairs = [
      ['.benchmark-rate select','.benchmark-rate .benchmark-axis'],
      ['.expert-mobile-tabs','.map-toolbar'],
      ['.expert-mobile-tabs','.left-rail'],
      ['.map-toolbar','.left-rail'],
      ['.map-toolbar','.task-dock'],
      ['.scenario-dock.is-collapsed','.map-basemap-status'],
      ['.mz-map-expand','.mz-map-modes'],
      ['.platform-air .air-camera','.platform-air .air-credit'],
      ['.platform-air .air-camera','.platform-live-info'],
      ['#air-wide','#map-mode'],
      ['#mozi-bar .mz-area','#mozi-bar .mz-search'],
      ['#mozi-bar .mz-scopes','#mozi-bar .mozi-context button'],
      ['#mozi-bar .mz-scopes','#mozi-bar .mz-search'],
      ['#mozi-bar .mozi-context button','#mozi-bar .mz-search'],
    ]
    for (const [left,right] of pairs) {
      const a=document.querySelector(left), b=document.querySelector(right)
      if (!visible(a) || !visible(b)) continue
      if (a.closest('dialog:modal') !== b.closest('dialog:modal')) continue
      const x=a.getBoundingClientRect(), y=b.getBoundingClientRect()
      if (Math.min(x.bottom,y.bottom)-Math.max(x.top,y.top)>1 && Math.min(x.right,y.right)-Math.max(x.left,y.left)>1) {
        failures.push(left+' 与 '+right+' 重叠')
      }
    }
    const modal = document.querySelector('dialog.mz-dialog[open]')
    if (modal && (modal.scrollWidth > modal.clientWidth+1 ||
        modal.firstElementChild.getBoundingClientRect().width < modal.clientWidth-2)) failures.push('弹窗内容宽度与窗口不一致')
    return failures
  })
  assert.deepEqual(errors, [], name+' '+errors.join(' / '))
}

export async function checkExpanded(tab, selector) {
  const region=tab.locator(selector)
  const toggle=name=>region.getByRole('button',{name,exact:true})
  await toggle('展开地图').click()
  await toggle('收起地图').waitFor()
  const fills = await region.evaluate(el=>{
    const rect=el.getBoundingClientRect()
    return Math.abs(rect.left)<2 && Math.abs(rect.top)<2 && Math.abs(rect.width-innerWidth)<2 && Math.abs(rect.height-innerHeight)<2
  })
  assert.ok(fills,selector+' 展开后应填满视口')
  for (const key of ['Shift+Tab','Tab']) {
    await tab.keyboard.press(key)
    const escaped = await region.evaluate(el=>{
      if (el.contains(document.activeElement)) return null
      return [document.activeElement.tagName, document.activeElement.className,
        ...[...document.querySelectorAll('dialog[open],[role="dialog"][aria-modal=true]:not(#mz-side)')].map(n=>n.className)]
    })
    assert.equal(escaped,null,selector+' '+key+' 展开后焦点应留在地图 '+JSON.stringify(escaped))
  }
  await tab.keyboard.press('Escape')
  await toggle('展开地图').waitFor()
  assert.ok(await toggle('展开地图').evaluate(el=>el===document.activeElement),selector+' 收起后应恢复按钮焦点')
}
