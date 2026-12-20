import clear from '../../mocks/clear.json'
import amber from '../../mocks/amber.json'
import red from '../../mocks/red.json'
import { riskState, tripSchema, type RiskState, type TripService } from './contract'

// Only the service names and timing shape are used for planning, never display fixture risk in HTTP mode.
export const plannerSeed = tripSchema.parse(clear)
const fixtures = { CLEAR: clear, AMBER: amber, RED: red }

export function mockService(initial: RiskState): TripService {
  let scenario = initial
  return {
    async getState(tripId) {
      return tripSchema.parse({ ...fixtures[scenario], tripId })
    },
    // Deterministic demo snapshots only. Lambda owns thresholds and hysteresis.
    async simulate(action, request) {
      if (action === 'reset') scenario = 'CLEAR'
      if (action === 'delay' && 'addMinutes' in request && request.addMinutes > 0) {
        scenario = scenario === 'CLEAR' ? 'AMBER' : 'RED'
      }
      if (action === 'freeze' && 'freeze' in request && request.freeze && scenario === 'CLEAR') {
        scenario = 'AMBER'
      }
    },
  }
}

export async function checkedFetch(url: string, init: RequestInit) {
  const timeout = AbortSignal.timeout(10000)
  const signal = init.signal ? AbortSignal.any([init.signal, timeout]) : timeout
  const response = await fetch(url, { ...init, signal })
  if (!response.ok) throw new Error(`Trip API returned HTTP ${response.status}`)
  return response
}

export function httpService(template = '', base = ''): TripService {
  return {
    async getState(tripId, signal) {
      if (!template.includes('{tripId}')) throw new Error('Configure VITE_TRIP_STATE_URL with {tripId}')
      const url = template.replace('{tripId}', encodeURIComponent(tripId))
      const response = await checkedFetch(url, { signal })
      const trip = tripSchema.parse(await response.json())
      if (trip.tripId !== tripId && !(tripId === 'mock' && trip.tripId === 't1' && trip.mode === 'simulated')) throw new Error('Trip ID mismatch')
      return trip
    },
    async simulate(action, request) {
      if (!base && template.startsWith('http')) throw new Error('Configure VITE_API_BASE_URL')
      await checkedFetch(base.replace(/\/$/, '') + '/sim/' + action, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(request),
      })
    },
  }
}

const env = import.meta.env
export const integration = env.MODE === 'integration'
export const isMock = !integration && env.VITE_DATA_SOURCE !== 'http'
export const apiBase = integration ? '/api' : (env.VITE_API_BASE_URL || '').replace(/\/$/, '')
export const tripId = integration ? 'mock' : env.VITE_TRIP_ID || (isMock ? 't1' : '')
export const trips = isMock
  ? mockService(riskState.catch('CLEAR').parse(env.VITE_MOCK_STATE))
  : integration ? httpService('/api/trip-state/{tripId}', '/api') : httpService(env.VITE_TRIP_STATE_URL || apiBase + '/trip-state/{tripId}', apiBase)
