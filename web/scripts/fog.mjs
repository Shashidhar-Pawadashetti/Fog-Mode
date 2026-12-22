import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
import { mkdirSync } from 'node:fs'
mkdirSync('.cache',{recursive:true})
const preview = process.argv.includes('--preview')
  ? await (await import('vite')).preview({ mode: 'mock', preview: { host: '127.0.0.1', port: 4175, strictPort: true } })
  : null
const browser = await chromium.launch({ channel: 'chrome', headless: true, args: ['--enable-unsafe-swiftshader'] })
const errors = []
const recording=process.argv.includes('--record')
try {
  const page = await browser.newPage({ viewport:{width:1366,height:820},...(recording?{recordVideo:{dir:'.cache/video',size:{width:1366,height:820}}}:{}) })
  page.setDefaultTimeout(15000)
  page.on('pageerror',e=>errors.push(e.message))
  page.on('console',m=>{ if(m.type()==='error' || m.type()==='warning') console.log(m.type(),m.text().slice(0,260)) })
  page.on('requestfailed',r=>{if(!r.failure()?.errorText.includes('ABORTED')) console.log('Failed',r.url().slice(0,130))})
  const button = name => page.getByRole('button',{name,exact:true})
  await page.goto((preview && preview.resolvedUrls.local[0] + (process.argv.includes('--tracks-only') ? '?tracksOnly' : '')) || 'http://127.0.0.1:5173/')
  await button('Demo').click()
  const panel = page.locator('.demo')
  await panel.waitFor()
  await page.waitForTimeout(2000)
  await button('Hubballi connection risk').click()
  await page.locator('.hub-selected').waitFor()
  assert.match(await page.locator('.hub-selected').innerText(),/8%/)
  await button('Run automated demo · 65s').click()
  const start = Date.now()
  const shots = async name => page.screenshot({path:'.cache/fog-'+name+'.png'})
  let confirmed
  for (const at of [0,10,20,30,45,55,65]) {
    await page.locator('.demo[data-stage="'+at+'"]').waitFor({ timeout:21000 })
    const elapsed = (Date.now()-start)/1000
    assert.ok(Math.abs(elapsed-at)<3,'Stage at '+elapsed+'s instead of '+at)
    await page.waitForTimeout(at===65 ? 2000 : 1100)
    const state = at < 30 ? 'CLEAR' : at < 45 ? 'AMBER' : 'RED'
    const frozen = at >= 10 && at < 65
    assert.equal(await page.locator('.risk').count(),1)
    assert.equal(await page.locator('.risk').getAttribute('data-state'),state)
    assert.equal(await page.locator('.risk-title strong').innerText(),{CLEAR:'8%',AMBER:'42%',RED:'87%'}[state])
    assert.equal(await page.locator('.maplibregl-map').getAttribute('data-risk'),state)
    assert.equal(await page.locator('.last-fix').count(),Number(frozen))
    assert.equal(await page.locator('.train-pin.train-0').getAttribute('data-frozen'),String(frozen))
    const report = await page.locator('.demo-report').innerText()
    console.log(at,elapsed,state,report)
    if (frozen) {
      const stamp = report.match(/\d\d:\d\d:\d\d/)[0]
      confirmed ??= stamp
      assert.equal(stamp,confirmed)
    }
    if (at>=55) assert.match(await page.locator('.backup').innerText(),/L3.*PL 2/s)
    await shots(at)
  }
  await button('Hubballi connection risk').click()
  await page.locator('.hub-selected').waitFor()
  assert.match(await page.locator('.hub-selected').innerText(),/87%/)
  await button('Reset scenario').click()
  await button('Normal operation').click()
  if(recording){
    const video=page.video()
    await page.close()
    await video.saveAs('.cache/backup.webm')
    assert.deepEqual(errors,[])
    console.log('Recorded 65s demo')
  } else {
  await page.setViewportSize({width:390,height:844})
  await page.emulateMedia({ reducedMotion:'reduce' })
  await panel.getByRole('button',{name:'Normal operation'}).click()
  await panel.getByRole('button',{name:'Freeze telemetry'}).click()
  await panel.getByRole('button',{name:'Inject delay'}).click()
  assert.equal(await page.locator('.risk').getAttribute('data-state'),'CLEAR')
  await panel.getByLabel('Risk example').selectOption('AMBER')
  await page.waitForTimeout(2400)
  await shots('mobile')
  assert.equal(await page.locator('.risk').getAttribute('data-state'),'AMBER')
  assert.equal(await page.locator('.hub-ring').evaluate(el=>getComputedStyle(el,'::after').animationName),'none')
  await panel.getByRole('button',{name:'Resume telemetry'}).click()
  await button('Exit demo').click()
  await panel.waitFor({state:'detached'})
  assert.deepEqual(errors,[])
  console.log('Chrome demo passed')
  }
} finally {
  await browser.close()
  await preview?.close()
}
