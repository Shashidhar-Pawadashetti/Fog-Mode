import {chromium} from 'playwright-core'
import assert from 'node:assert/strict'
const browser=await chromium.launch({channel:'chrome',args:['--enable-unsafe-swiftshader']})
try {
  const size={width:1366,height:820}
  const p=await browser.newPage({viewport:size,recordVideo:{dir:'.cache/video',size}})
  const button=name=>p.getByRole('button',{name,exact:true})
  const wait=ms=>p.waitForTimeout(ms)
  await p.goto('http://127.0.0.1:5174/',{waitUntil:'domcontentloaded'})
  await p.locator('.api-pin[data-cone="12"]').waitFor()
  await wait(2500)
  await button('Create local trip').click()
  const state=async s=>{
    await p.locator('.risk[data-state='+s+']').waitFor()
    await p.locator('.local-api:not([disabled])').waitFor()
  }
  await state('CLEAR')
  await p.locator('.history').waitFor()
  await wait(3000)
  await p.locator('.compare').scrollIntoViewIfNeeded()
  await wait(2500)
  await button('+12 min').click()
  await p.locator('.local-api:not([disabled])').waitFor()
  await wait(4000)
  await button('New reading').click()
  await state('AMBER')
  await wait(4500)
  await button('+15 min').click()
  await state('RED')
  await wait(4500)
  await p.locator('.j-content').evaluate(el=>el.scrollTo({top:0,behavior:'smooth'}))
  await wait(3500)
  assert.equal(await p.locator('.api-notice [data-risk=RED]').count(),1)
  const video=p.video()
  await p.close()
  await video.saveAs('.cache/api.webm')
  console.log('API video saved')
} finally {await browser.close()}
