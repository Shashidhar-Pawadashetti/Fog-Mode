import { it, expect, vi, afterEach } from 'vitest'
import { requestFor, createTrip, createLiveTrip } from './create'
import { httpService, mockService } from './service'
afterEach(() => {vi.unstubAllGlobals()})

it('builds an L1 to L2 request in epoch seconds', () => {
  expect(requestFor('step-free',100)).toEqual({
    leg1:{train:'L1',scheduledArrivalEpoch:700},
    leg2:{train:'L2',scheduledDepartureEpoch:1900,platform:'3'},
    riderProfile:'step-free',interchangeId:'UBL'
  })
})
it('rejects unsupported windows', () => {
  for (const [arrival,gap] of [[0,20],[1441,20],[10,0],[10,361],[2.5,5]])
    expect(() => requestFor('normal',100,arrival,gap)).toThrow()
})
it('includes only a valid optional recipient on trip creation', () => {
  expect(requestFor('normal',100,10,20,'   ')).not.toHaveProperty('email')
  expect(requestFor('normal',100,10,20,' rider+1@example.com ')).toHaveProperty('email','rider+1@example.com')
  expect(() => requestFor('normal',100,10,20,'invalid')).toThrow('email')
})
it('rejects every mismatched trip ID including the old simulated alias',async () => {
  const trip = await mockService('AMBER').getState('t1')
  vi.stubGlobal('fetch',async () => Response.json(trip))
  const api = httpService('/trip-state/{tripId}')
  await expect(api.getState('mock')).rejects.toThrow('mismatch')
  expect(await api.getState('t1')).toEqual(trip)
  await expect(api.getState('t2')).rejects.toThrow('mismatch')
})
it('rejects invalid creation responses',async () => {
  vi.stubGlobal('fetch',async () => Response.json({tripId:'x'}))
  await expect(createTrip('normal',10,20)).rejects.toThrow()
})

it('sends all three selected station codes and rejects duplicate stops', () => {
  const route = { originId: 'NDLS', interchangeId: 'HWH', destinationId: 'MAS' }
  expect(requestFor('normal',100,10,20,'',route)).toMatchObject(route)
  expect(() => requestFor('normal',100,10,20,'',{ ...route, originId: 'HWH' })).toThrow('different')
})

it('blocks email submission by default before making an API request', async () => {
  const fetcher = vi.fn()
  vi.stubGlobal('fetch', fetcher)
  await expect(createTrip('normal', 10, 20, 'rider@example.org')).rejects.toThrow('disabled')
  const route = {originId:'BGM', interchangeId:'UBL', destinationId:'SBC'}
  const date = '2026-12-01'
  const train = {train:'90001', name:'Fixture', journeyDate:date, scheduledDepartureEpoch:100, scheduledArrivalEpoch:200}
  await expect(createLiveTrip('live', route, 'normal', train, date, {...train, train:'90002'}, date,
    'rider@example.org')).rejects.toThrow('disabled')
  expect(fetcher).not.toHaveBeenCalled()
})
