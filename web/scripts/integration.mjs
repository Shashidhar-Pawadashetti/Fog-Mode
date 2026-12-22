import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
const browser = await chromium.launch({channel:'chrome',args:['--enable-unsafe-swiftshader']})
try {
  const page = await browser.newPage({viewport:{width:1366,height:820}})
  page.setDefaultTimeout(45000)
  page.setDefaultNavigationTimeout(90000)
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  page.on('response',r => { if (r.url().includes('/api/') && !r.ok()) errors.push(r.url()) })
  const port = Number(process.env.INTEGRATION_PORT || 5174)
  await page.goto(`http://127.0.0.1:${port}/?tracksOnly`,{waitUntil:'domcontentloaded'})
  assert.equal(await page.locator('.feed').innerText(), 'Simulated · Local')
  await page.getByRole('button', {name:'Plan another journey'}).click()
  await page.locator('.custom-connection > summary').click()
  assert.equal(await page.locator('.risk').count(), 0)
  const button = name => page.getByRole('button',{name,exact:true})
  async function step(name,state) {
    // An automatic poll may finish while Playwright waits for the button.
    const create = name === 'Create local trip'
    let ready = name === 'Refresh'
    const response = page.waitForResponse(r => {
      if (create) return r.url().endsWith('/api/create-trip')
      if (r.url().includes('/api/sim/')) ready = true
      return ready && r.url().includes('/api/trip-state/')
    })
    await button(name).click()
    const result = await (await response).json()
    console.log(name,result.state,result.pMiss,result.leg1.delayMin)
    assert.equal(result.state,state)
    await page.locator('.risk[data-state="'+state+'"]').first().waitFor()
    await page.locator('.local-api:not([disabled])').waitFor()
    return result
  }
  await step('Create local trip','CLEAR')
  await page.locator('.api-pin').first().waitFor()
  assert.equal(await page.locator('.api-pin').count(), 2)
  await step('+12 min','CLEAR')
  await step('New reading','CLEAR')
  await page.waitForTimeout(61000)
  await step('New reading','AMBER')
  await step('+15 min','RED')
  await step('Refresh','RED')
  await step('Reset','CLEAR')
  await step('Freeze','CLEAR')
  assert.equal((await step('+12 min','CLEAR')).leg1.delayMin,0)
  assert.equal((await step('Resume','CLEAR')).leg1.delayMin,12)
  await step('Reset','CLEAR')
  assert.deepEqual(errors,[])
} finally { await browser.close() }
