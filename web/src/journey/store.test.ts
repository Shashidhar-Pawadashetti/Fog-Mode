import { beforeEach, expect, it, vi } from 'vitest'
import type { TripState } from '../api/contract'
import fixture from '../../mocks/clear.json'
import { useJourney } from './store'

const { getState } = vi.hoisted(() => ({ getState: vi.fn() }))
vi.mock('../api/service', () => ({ isMock: false, trips: { getState }, tripId: '', mockService: vi.fn() }))
const snapshot = { ...fixture, tripId: 'created-trip' } as TripState

beforeEach(() => {
  getState.mockReset()
  useJourney.setState({ trip: snapshot, loading: false, refreshing: false, refreshError: undefined })
})

it('starts without an example trip or an implicit API call', async () => {
  useJourney.setState({ trip: undefined })
  await useJourney.getState().load()
  await useJourney.getState().refresh()
  expect(getState).not.toHaveBeenCalled()
  expect(useJourney.getState().loading).toBe(false)
})

it('refreshes the current created trip by its actual ID', async () => {
  const updated = { ...snapshot, state: 'RED', pMiss: .95 }
  getState.mockResolvedValue(updated)
  await useJourney.getState().refresh()
  expect(getState).toHaveBeenCalledWith('created-trip')
  expect(useJourney.getState().trip).toEqual(updated)
})

it('keeps the last successful snapshot when the API is unavailable', async () => {
  getState.mockRejectedValue(new Error('offline'))
  await useJourney.getState().refresh()
  expect(useJourney.getState().trip).toEqual(snapshot)
  expect(useJourney.getState().refreshError).toContain('Refresh failed')
  expect(useJourney.getState().refreshing).toBe(false)
})

it('does not overwrite a trip created while a refresh is pending', async () => {
  let finish!: (trip: TripState) => void
  getState.mockReturnValue(new Promise<TripState>(resolve => { finish = resolve }))
  const refresh = useJourney.getState().refresh()
  const replacement = { ...snapshot, tripId: 'replacement' }
  useJourney.setState({ trip: replacement })
  finish(snapshot)
  await refresh
  expect(useJourney.getState().trip).toBe(replacement)
})
