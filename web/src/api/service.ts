import clear from '../../mocks/clear.json'
import amber from '../../mocks/amber.json'
import red from '../../mocks/red.json'
import { riskState, tripSchema, type RiskState, type TripService } from './contract'
import { sourceFor } from './source'

// Only the service names and timing shape are used for planning, never display fixture risk in HTTP mode.
export const plannerSeed = tripSchema.parse(clear)
const fixtures = { CLEAR: clear, AMBER: amber, RED: red }

export function mockService(scenario: RiskState): TripService {
  return {
    async getState(tripId) {
      return tripSchema.parse({ ...fixtures[scenario], tripId })
    },
    async simulate() {
      throw new Error('Fixtures are read-only. Use a backend to evaluate simulator changes.')
    },
  }
}

export class TripApiError extends Error {
  constructor(readonly status: number) {
    super(`Trip API returned HTTP ${status}`)
  }
}

export async function checkedFetch(url: string, init: RequestInit, timeoutMs = 10000) {
  const timeout = AbortSignal.timeout(timeoutMs)
  const signal = init.signal ? AbortSignal.any([init.signal, timeout]) : timeout
  const response = await fetch(url, { ...init, signal, cache: 'no-store', credentials: 'same-origin', redirect: 'error' })
  if (!response.ok) throw new TripApiError(response.status)
  return response
}

export function httpService(template = '', base = ''): TripService {
  return {
    async getState(tripId, signal) {
      if (!template.includes('{tripId}')) throw new Error('Configure VITE_TRIP_STATE_URL with {tripId}')
      const url = template.replace('{tripId}', encodeURIComponent(tripId))
      const response = await checkedFetch(url, { signal })
      const trip = tripSchema.parse(await response.json())
      if (trip.tripId !== tripId) throw new Error('Trip ID mismatch')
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

const source = sourceFor(import.meta.env.MODE, import.meta.env.VITE_DATA_SOURCE)
export const sourceLabel = { cloud: 'AWS', integration: 'Local', mock: 'Mock', http: 'HTTP' }[source]
export const emailAlerts = source === 'cloud' && import.meta.env.VITE_ENABLE_EMAIL_ALERTS === 'true'
export const integration = source === 'integration'
export const isMock = source === 'mock'
const loopback = integration || source === 'cloud'
export const apiBase = loopback ? '/api' : import.meta.env.VITE_API_BASE_URL
export const apiControls = !isMock && !!apiBase
export const tripId = import.meta.env.VITE_TRIP_ID?.trim() || (integration && import.meta.env.VITE_ENABLE_LIVE !== 'true' ? 'mock' : isMock ? 'fixture' : '')
export const trips = isMock
  ? mockService(riskState.catch('CLEAR').parse(import.meta.env.VITE_MOCK_STATE))
  : httpService(loopback ? '/api/trip-state/{tripId}'
    : import.meta.env.VITE_TRIP_STATE_URL || (apiBase ? apiBase.replace(/\/$/, '') + '/trip-state/{tripId}' : ''), apiBase)
