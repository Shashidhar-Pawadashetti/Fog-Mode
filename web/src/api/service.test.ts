import { afterEach, expect, it, vi } from 'vitest'
import { tripSchema } from './contract'
import { mockService, httpService } from './service'

afterEach(() => vi.unstubAllGlobals())

it.each(['CLEAR', 'AMBER', 'RED'] as const)('loads a valid %s snapshot', async state => {
  const trip = await mockService(state).getState('t1')
  expect(trip.state).toBe(state)
  expect(trip.mode).toBe('simulated')
  expect(tripSchema.safeParse({ ...trip, pMiss: 1.1 }).success).toBe(false)
  expect(tripSchema.safeParse({ ...trip, leg1: {} }).success).toBe(false)
})

it('steps through sample scenarios and resets', async () => {
  const api = mockService('CLEAR')
  const tripId = 't1'
  await api.simulate('freeze', { tripId, freeze: true })
  expect((await api.getState(tripId)).state).toBe('AMBER')
  await api.simulate('delay', { tripId, addMinutes: 15 })
  expect((await api.getState(tripId)).state).toBe('RED')
  await api.simulate('reset', { tripId })
  expect((await api.getState(tripId)).state).toBe('CLEAR')
})

it('encodes the trip ID, sends simulator fields and rejects failed or malformed responses', async () => {
  const api = httpService('/state/{tripId}', '/api/')
  const trip = await mockService('AMBER').getState('a/b')
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json(trip))
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ state: 'CLEAR' }))
  vi.stubGlobal('fetch', fetcher)
  expect(await api.getState('a/b')).toEqual(trip)
  expect(fetcher.mock.calls[0][0]).toBe('/state/a%2Fb')
  const body = { tripId: 'a/b', addMinutes: 15 }
  await api.simulate('delay', body)
  expect(fetcher).toHaveBeenCalledWith('/api/sim/delay', expect.objectContaining({
    method: 'POST', body: JSON.stringify(body),
  }))
  await expect(api.getState('a/b')).rejects.toThrow('503')
  await expect(api.getState('a/b')).rejects.toThrow()
})
