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
  await page.goto(`http://127.0.0.1:${port}/`,{waitUntil:'domcontentloaded'})
  assert.equal(await page.locator('.feed').innerText(), 'Source: Local')
  assert.equal(await page.locator('.risk').count(), 0)
  const button = name => page.getByRole('button',{name,exact:true})
  async function step(name,state) {
    const response = page.waitForResponse(r=>r.url().includes(name==='Create local trip'?'/api/create-trip':'/api/trip-state/'))
    await button(name).click()
    const result = await (await response).json()
    console.log(name,result.state,result.pMiss,result.leg1.delayMin)
    assert.equal(result.state,state)
    await page.locator('.risk[data-state="'+state+'"]').first().waitFor()
    await page.locator('.local-api:not([disabled])').waitFor()
    return result
  }
  await step('Create local trip','CLEAR')
  await page.locator('.api-train').first().waitFor()
  assert.equal(await page.locator('.api-train').count(), 2)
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
