import { create } from 'zustand'
import type { RiderProfile, RiskState, TripState } from '../api/contract'
import { isMock, mockService, trips, tripId } from '../api/service'
import { useRail } from '../rail'
import type { Plan, Timing } from './plan'

interface JourneyState {
  trip?: TripState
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
  monitor: (plan: Plan) => void
  showTrain: (index: number | null) => void
}

let request = 0
export const useJourney = create<JourneyState>((set) => ({
  loading: true, rider: 'normal', reverse: false, active: null, view: 'journey', editing: false,
  collapsed: typeof window !== 'undefined' && window.innerWidth <= 760,
  async load(scenario) {
    const id = ++request
    set({ loading: true, error: undefined })
    try {
      const api = isMock && scenario ? mockService(scenario) : trips
      const trip = await api.getState(tripId)
      if (id === request) set({ trip, reverse: false, loading: false, timing: undefined, active: null })
    } catch {
      if (id === request) set({ error: 'Trip unavailable. Check your connection and API settings.', loading: false })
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
