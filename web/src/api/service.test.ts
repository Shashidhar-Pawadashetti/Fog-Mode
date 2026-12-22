import { afterEach, expect, it, vi } from 'vitest'
import { tripSchema } from './contract'
import { mockService, httpService } from './service'
import { sourceFor } from './source'

afterEach(() => vi.unstubAllGlobals())

it.each(['CLEAR', 'AMBER', 'RED'] as const)('loads a valid %s snapshot', async state => {
  const trip = await mockService(state).getState('t1')
  expect(trip.state).toBe(state)
  expect(trip.mode).toBe('simulated')
  expect(tripSchema.safeParse({ ...trip, pMiss: 1.1 }).success).toBe(false)
  expect(tripSchema.safeParse({ ...trip, leg1: {} }).success).toBe(false)
})

it('defaults to AWS in dev and production with explicit offline and integration modes', () => {
  expect(sourceFor('development')).toBe('cloud')
  expect(sourceFor('production')).toBe('cloud')
  expect(sourceFor('mock', 'cloud')).toBe('mock')
  expect(sourceFor('cloud', 'mock')).toBe('cloud')
  expect(sourceFor('integration')).toBe('integration')
  expect(sourceFor('development', 'http')).toBe('http')
  expect(sourceFor('development', 'mock')).toBe('mock')
  expect(() => sourceFor('development', 'typo')).toThrow()
})

it('keeps fixtures immutable and refuses to classify simulator changes', async () => {
  const api = mockService('CLEAR')
  const tripId = 't1'
  await expect(api.simulate('freeze', { tripId, freeze: true })).rejects.toThrow('read-only')
  await expect(api.simulate('delay', { tripId, addMinutes: 15 })).rejects.toThrow('read-only')
  expect((await api.getState(tripId)).state).toBe('CLEAR')
})

it('preserves backend staleness even for a Clear trip', async () => {
  const trip = await mockService('CLEAR').getState('x')
  expect(tripSchema.parse({ ...trip, dataStale: true }).dataStale).toBe(true)
  expect(tripSchema.safeParse({ ...trip, dataStale: 'false' }).success).toBe(false)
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
  expect(fetcher.mock.calls[0][1]).toMatchObject({ credentials: 'same-origin', cache: 'no-store', redirect: 'error' })
  const body = { tripId: 'a/b', addMinutes: 15 }
  await api.simulate('delay', body)
  expect(fetcher).toHaveBeenCalledWith('/api/sim/delay', expect.objectContaining({
    method: 'POST', body: JSON.stringify(body),
  }))
  await expect(api.getState('a/b')).rejects.toThrow('503')
  await expect(api.getState('a/b')).rejects.toThrow()
})

it('requires matching provider and simulation metadata', async () => {
  const t = await mockService('CLEAR').getState('t1')
  expect(tripSchema.safeParse({ ...t, mode: 'live' }).success).toBe(false)
  expect(tripSchema.safeParse({ ...t, source: 'live' }).success).toBe(false)
  expect(tripSchema.safeParse({ ...t, mode: 'hybrid', source: 'simulated' }).success).toBe(false)
  expect(tripSchema.safeParse({ ...t, mode: 'replay', source: 'live' }).success).toBe(false)
  expect(tripSchema.safeParse({ ...t, mode: 'live', source: 'live' }).success).toBe(true)
  expect(tripSchema.safeParse({ ...t, leg1: { ...t.leg1, positionIsLive: true } }).success).toBe(false)
  expect(tripSchema.safeParse({ ...t, riderProfile: 'invalid' }).success).toBe(false)
  expect(tripSchema.safeParse({ ...t, simulation: { frozen: false, patchy: true } }).success).toBe(true)
  expect(tripSchema.safeParse({ ...t, simulation: { frozen: 'no', patchy: false } }).success).toBe(false)
})

it('sends optional leg and patchy flags to the simulator endpoints', async () => {
  const api = httpService('/state/{tripId}', '/api')
  const fetcher = vi.fn().mockImplementation(async () => new Response(null, { status: 204 }))
  vi.stubGlobal('fetch', fetcher)
  await api.simulate('delay', { tripId: 't1', addMinutes: 15, leg: 'L2' })
  await api.simulate('freeze', { tripId: 't1', freeze: false, patchy: true })
  expect(fetcher).toHaveBeenNthCalledWith(1, '/api/sim/delay', expect.objectContaining({
    method: 'POST', body: JSON.stringify({ tripId: 't1', addMinutes: 15, leg: 'L2' }),
  }))
  expect(fetcher).toHaveBeenNthCalledWith(2, '/api/sim/freeze', expect.objectContaining({
    method: 'POST', body: JSON.stringify({ tripId: 't1', freeze: false, patchy: true }),
  }))
})
