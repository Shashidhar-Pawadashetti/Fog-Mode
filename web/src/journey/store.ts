import { create } from 'zustand'
import { demoRoute, type RiderProfile, type RiskState, type TripRoute, type TripState } from '../api/contract'
import { isMock, mockService, trips, tripId } from '../api/service'
import { useRail } from '../rail'
import type { Plan, Timing } from './plan'

interface JourneyState {
  trip?: TripState
  routeDraft?: TripRoute
  chooseStation: (field: keyof TripRoute, code: string) => void
  demo?: TripState
  error?: string
  loading: boolean
  plan?: Plan
  rider: RiderProfile
  timing?: Timing
  active: number | null
  view: 'journey' | 'corridor'
  reverse: boolean
  editing: boolean
  collapsed: boolean
  load: (scenario?: RiskState) => Promise<void>
  refresh: () => Promise<void>
  refreshing: boolean
  refreshError?: string
  monitor: (plan: Plan) => void
  showTrain: (index: number | null) => void
}

let request = 0
export const useJourney = create<JourneyState>((set, get) => ({
  loading: true, refreshing: false, rider: 'normal', reverse: false, active: null, view: 'journey', editing: false,
  collapsed: typeof window !== 'undefined' && window.innerWidth <= 760,
  chooseStation(field, code) {
    const route = get().routeDraft ?? get().trip?.route ?? demoRoute
    set({ routeDraft: { ...route, [field]: code }, view: 'journey', collapsed: false })
    useRail.getState().select(null)
  },
  async load(scenario) {
    const id = ++request
    set({ loading: true, error: undefined })
    if (!tripId) {
      set({ loading: false })
      return
    }
    try {
      const api = isMock && scenario ? mockService(scenario) : trips
      const trip = await api.getState(tripId)
      if (id === request) set({ trip, reverse: false, loading: false, timing: undefined, active: null })
    } catch {
      if (id === request) set({ error: 'Trip unavailable. Check your connection and API settings.', loading: false })
    }
  },
  async refresh() {
    const previous = get().trip
    if (isMock || !previous || get().loading || get().refreshing) return
    set({ refreshing: true })
    try {
      const trip = await trips.getState(previous.tripId)
      // Ignore a response for a trip that was replaced or mutated mid-request.
      if (get().trip === previous) set({ trip, refreshError: undefined })
    } catch {
      if (get().trip === previous) set({ refreshError: 'Refresh failed. Showing the last received snapshot.' })
    } finally {
      set({ refreshing: false })
    }
  },
  monitor(plan) {
    set({ plan, rider: plan.profile, reverse: false, timing: undefined, editing: false, collapsed: false, active: null })
    useRail.getState().select(null)
  },
  showTrain(active) {
    set({ active })
  },
}))
