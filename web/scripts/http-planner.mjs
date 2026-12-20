import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { createServer } from 'vite'
process.env.VITE_DATA_SOURCE='http'
process.env.VITE_TRIP_ID=''
process.env.VITE_API_BASE_URL='/api'
process.env.VITE_TRIP_STATE_URL=''
const server=await createServer({server:{host:'127.0.0.1',port:5176,strictPort:true,
  proxy:{'/api':{target:'http://127.0.0.1:3001',changeOrigin:true,rewrite:p=>p.slice(4)}}}})
await server.listen()
const browser=await chromium.launch({channel:'chrome',args:['--enable-unsafe-swiftshader']})
try {
  const page=await browser.newPage({viewport:{width:390,height:844}})
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.goto('http://127.0.0.1:5176/?tracksOnly',{waitUntil:'domcontentloaded'})
  const button=name=>page.getByRole('button',{name,exact:true})
  await page.locator('.j-head').click()
  await page.route('**/api/create-trip',r=>r.fulfill({status:503}),{times:1})
  await button('Start monitoring').click()
  await button('Retry').click()
  await page.locator('.history').waitFor()
  await page.locator('.api-pin[data-fix=estimated]').waitFor()
  const poll=()=>page.waitForResponse(r=>r.url().includes('/trip-state/')&&r.ok())
  const trip=await (await poll()).json()
  await page.route('**/api/trip-state/*',r=>r.fulfill({json:{...trip,leg1:{...trip.leg1,positionIsLive:true,positionKm:35.5},dataAgeMin:0}}),{times:1})
  await button('Refresh').click()
  const marker=page.locator('.api-pin[data-fix=live]')
  await marker.waitFor()
  assert.equal(await marker.getAttribute('data-cone'),'0')
  const expected=Math.min(142,35.5*142/trip.interchange.distanceKm)
  assert.ok(Math.abs(Number(await marker.getAttribute('data-km'))-expected)<.01)
  await page.waitForTimeout(1200)
  assert.ok((await marker.boundingBox()).x>=0)
  assert.deepEqual(errors,[])
  console.log('HTTP planner, retry, polling and injected fresh position passed')
} finally {await browser.close();await server.close()}
