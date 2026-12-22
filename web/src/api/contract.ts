import { z } from 'zod'

const name = z.string().trim().min(1)
const epoch = z.number().int().nonnegative().max(253402300799)
const km = z.number().nonnegative()
export const riskState = z.enum(['CLEAR', 'AMBER', 'RED'])
const service = z.object({ train: name, depEpoch: epoch, platform: name })

const route = z.object({ originId: name, interchangeId: name, destinationId: name })
export type TripRoute = z.infer<typeof route>
export const demoRoute: TripRoute = { originId: 'BGM', interchangeId: 'UBL', destinationId: 'SBC' }
export function customRoute(value?: TripRoute) {
  return !!value && (value.originId !== demoRoute.originId || value.interchangeId !== demoRoute.interchangeId ||
    value.destinationId !== demoRoute.destinationId)
}

export const tripSchema = z.object({
  tripId: name,
  route: route.optional(),
  emailStatus: z.enum(['pending', 'subscribed', 'unavailable']).optional(),
  state: riskState,
  pMiss: z.number().min(0).max(1).nullable(),
  source: z.enum(['simulated','live']).optional(),
  riskAvailable: z.boolean().optional(),
  reportAvailable: z.boolean().optional(),
  feedStatus: z.string().optional(),
  alternativesThrough: z.iso.date().nullable().optional(),
  dataAgeMin: z.number().nonnegative().nullable(),
  dataStale: z.boolean().optional(),
  riderProfile: z.enum(['normal', 'luggage', 'step-free']).optional(),
  mode: z.enum(['simulated', 'live', 'hybrid', 'replay']),
  interchange: z.object({ station: name, distanceKm: km }),
  leg1: z.object({
    train: name,
    delayMin: z.number().nullable(),
    scheduledArrivalEpoch: epoch.optional(),
    overlayDelayMin: z.number().optional(),
    etaEpoch: epoch.nullable(),
    lastReportEpoch: epoch.nullable(),
    positionKm: km.nullable(),
    positionIsLive: z.boolean(),
  }),
  leg2: service.extend({
    destinationDistanceKm: km.optional(),
    positionKm: km.nullable(),
    delayMin: z.number().nullable().optional(),
    departureIsEstimate: z.boolean().optional(),
    departureAssumed: z.boolean().optional(),
    assumptionReason: z.enum(['not_started', 'no_report']).nullable().optional(),
  }),
  simulation: z.object({ frozen: z.boolean(), patchy: z.boolean() }).optional(),
  nextServices: z.array(service),
}).refine(t => {
  if (t.mode === 'live' || t.mode === 'hybrid') return t.source === 'live'
  if (t.source === 'live' || t.leg1.positionIsLive) return false
  // Replay can be waiting for its first synthetic report.
  return t.mode === 'replay' || (t.pMiss !== null && t.dataAgeMin !== null &&
    t.leg1.delayMin !== null && t.leg1.etaEpoch !== null && t.leg1.lastReportEpoch !== null &&
    t.leg1.positionKm !== null && t.leg2.positionKm !== null)
}, 'Inconsistent feed or simulation data')

export type RiskState = z.infer<typeof riskState>
export type TripState = z.infer<typeof tripSchema>
export type NextService = z.infer<typeof service>
export type RiderProfile = 'normal' | 'luggage' | 'step-free'

export interface SimulatorRequests {
  delay: { tripId: string; addMinutes: number; leg?: 'L1' | 'L2' }
  freeze: { tripId: string; freeze: boolean; patchy?: boolean }
  reset: { tripId: string }
}

export interface TripService {
  getState(tripId: string, signal?: AbortSignal): Promise<TripState>
  simulate<K extends keyof SimulatorRequests>(action: K, request: SimulatorRequests[K]): Promise<void>
}
