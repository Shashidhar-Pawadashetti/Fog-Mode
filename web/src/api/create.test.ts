import { it, expect, vi, afterEach } from 'vitest'
import { requestFor, createTrip } from './create'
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
it('accepts the documented simulated alias only for mock',async () => {
  const trip = await mockService('AMBER').getState('t1')
  vi.stubGlobal('fetch',async () => Response.json(trip))
  const api = httpService('/trip-state/{tripId}')
  expect(await api.getState('mock')).toEqual(trip)
  await expect(api.getState('t2')).rejects.toThrow('mismatch')
})
it('rejects invalid creation responses',async () => {
  vi.stubGlobal('fetch',async () => Response.json({tripId:'x'}))
  await expect(createTrip('normal',10,20)).rejects.toThrow()
})
