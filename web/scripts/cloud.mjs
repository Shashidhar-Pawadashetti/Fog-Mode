// Exercise the production UI with a local API stub. Never proxy test data to AWS.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { chromium } from 'playwright-core'
import { preview } from 'vite'

const server = await preview({ configFile: false, preview: { host: '127.0.0.1', port: 4176 } })
try {
  const browser = await chromium.launch({ channel: 'chrome', args: ['--enable-unsafe-swiftshader'] })
  try {
    const page = await browser.newPage()
    page.setDefaultTimeout(45000)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    const snapshot = JSON.parse(readFileSync('mocks/clear.json', 'utf8'))
    const requests = []
    let selected
    let state = 'CLEAR'
    let scenario = {}
    await page.route('**/api/**', async route => {
      const request = route.request()
      const path = new URL(request.url()).pathname
      requests.push({ path, body: request.postDataJSON() })
      if (path.endsWith('/create-trip')) {
        const { originId, interchangeId, destinationId } = request.postDataJSON()
        selected = { originId, interchangeId, destinationId }
      }
      const stale = request.method() === 'GET'
      await route.fulfill({
        json: { ...snapshot, route: selected, state,
          emailStatus: selected?.interchangeId === 'HWH' ? 'unavailable' : 'pending',
          ...(selected?.interchangeId === 'HWH' && {
            interchange: { station: 'Howrah Junction', distanceKm: 1300 }, nextServices: [],
          }), tripId: 'created-trip', dataAgeMin: stale ? 5 : 0, dataStale: stale, ...scenario },
      })
    })
    await page.goto(server.resolvedUrls.local[0] + '?tracksOnly', { waitUntil: 'domcontentloaded' })
    assert.equal(await page.locator('.feed').innerText(), 'Simulated · AWS')
    await page.getByText('Belagavi → Hubballi → Bengaluru', { exact: true }).waitFor()
    await page.getByRole('combobox', { name: 'Origin', exact: true }).fill('DWR')
    await page.getByRole('combobox', { name: 'Origin', exact: true }).press('Enter')
    await page.getByRole('combobox', { name: 'Destination', exact: true }).fill('HVR')
    await page.getByRole('combobox', { name: 'Destination', exact: true }).press('Enter')
    await page.getByRole('button', { name: 'Start monitoring' }).click()
    await page.getByText('Simulated snapshot').waitFor()
    assert.deepEqual(selected, { originId: 'DWR', interchangeId: 'UBL', destinationId: 'HVR' })
    await page.getByRole('button', { name: 'Plan another journey' }).click()
    requests.length = 0
    await page.locator('.custom-connection > summary').click()
    assert.equal(await page.locator('input[type=email]').count(), 0)
    assert.deepEqual(requests, [])
    await page.getByRole('button', { name: 'Create trip', exact: true }).click()
    await page.getByText('Simulated snapshot').waitFor()
    assert.equal(requests[0].path, '/api/create-trip')
    assert.equal(requests[0].body.email, undefined)
    assert.equal(await page.locator('.risk-stale').count(), 0)
    await page.getByRole('button', { name: 'Refresh', exact: true }).click()
    await page.locator('.risk[data-state="CLEAR"] .risk-stale').waitFor()
    assert.equal(requests[1].path, '/api/trip-state/created-trip')
    const refresh = page.getByRole('button', { name: 'Refresh', exact: true })
    state = 'RED'
    await refresh.click()
    await page.locator('.api-notice [data-risk="RED"]').waitFor()
    state = 'CLEAR'
    await refresh.click()
    await page.getByText('Connection risk recovered').waitFor()
    await page.getByLabel('Dismiss alert').click()
    // Exercise provider-shaped responses with the local stub, including a disruption.
    state = 'RED'
    scenario = {
      mode: 'live', source: 'live', pMiss: 0.98, riskAvailable: true, reportAvailable: true,
      feedStatus: 'onward_assumed',
      leg1: { ...snapshot.leg1, delayMin: 40 },
      leg2: { ...snapshot.leg2, platform: 'unknown', departureIsEstimate: false,
        departureAssumed: true, delayMin: 0, assumptionReason: 'not_started' },
      alternativesThrough: '2026-12-21',
      nextServices: [{ ...snapshot.nextServices[0], platform: 'unknown' },
        { train: '12348', depEpoch: Date.parse('2026-12-21T00:20:00+05:30')/1000, platform: '6' }],
    }
    await refresh.click()
    await page.getByText('Assumed on schedule · 0 min delay').waitFor()
    await page.getByText(/Searched through 2026-12-21 IST/).waitFor()
    await page.getByText(/12348 · 2026-12-21 00:20 · PL 6/).waitFor()
    await page.getByText(/Platform unknown/).waitFor()
    await page.getByText('Onward departure assumed on schedule').waitFor()
    const readSnapshot = page.getByRole('button', { name: 'Refresh snapshot' })
    scenario = { ...scenario, feedStatus: 'onward_cancelled', riskAvailable: false,
      pMiss: null, leg2: snapshot.leg2, nextServices: [] }
    await readSnapshot.click()
    await page.getByText(/The onward service is cancelled/).waitFor()
    assert.equal(await page.locator('.assumed, .api-notice [data-risk]').count(), 0)
    state = 'CLEAR'
    scenario = {}
    await readSnapshot.click()
    await page.getByLabel('Dismiss alert').click()
    const pick = async (name, query) => {
      const field = page.getByRole('combobox', { name, exact: true })
      await field.fill(query)
      await field.press('Enter')
    }
    await page.getByLabel('Show all India').click()
    await pick('Search stations', 'CSTM')
    assert.match(await page.locator('.detail').innerText(), /Maharashtra/)
    await page.getByRole('button', { name: 'From here', exact: true }).click()
    assert.match(await page.getByRole('combobox', { name: 'From', exact: true }).inputValue(), /CSMT/)
    await pick('From', 'NDLS')
    await pick('Change at', 'HWH')
    await pick('To', 'MAS')
    await page.getByRole('button', { name: 'Create trip', exact: true }).click()
    await page.getByText('NDLS → HWH → MAS').waitFor()
    assert.deepEqual(selected, { originId: 'NDLS', interchangeId: 'HWH', destinationId: 'MAS' })
    await page.getByLabel('Howrah connection risk').waitFor()
    await page.getByText(/Email needs operator approval/).waitFor()
    await page.getByText(/No timetable or later services/).waitFor()
    assert.equal(await page.locator('.api-pin').count(), 0)
    await page.setViewportSize({ width: 390, height: 844 })
    await page.getByLabel('Show all India').click()
    await pick('Search stations', 'SANG')
    assert.match(await page.locator('.detail').innerText(), /Mizoram/)
    assert.deepEqual(errors, [])
    console.log('Cloud UI passed with local API stub')
  } finally { await browser.close() }
} finally { await server.close() }
