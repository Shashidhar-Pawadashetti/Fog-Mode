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
  state: riskState,
  pMiss: z.number().min(0).max(1),
  dataAgeMin: z.number().nonnegative(),
  dataStale: z.boolean().optional(),
  // This release has no verified provider. Reject unsupported provenance.
  mode: z.literal('simulated'),
  riderProfile: z.enum(['normal', 'luggage', 'step-free']).optional(),
  interchange: z.object({ station: name, distanceKm: km }),
  leg1: z.object({
    train: name,
    delayMin: z.number(),
    etaEpoch: epoch,
    lastReportEpoch: epoch,
    positionKm: km,
    positionIsLive: z.literal(false),
  }),
  leg2: service.extend({ positionKm: km }),
  nextServices: z.array(service),
})

export type RiskState = z.infer<typeof riskState>
export type TripState = z.infer<typeof tripSchema>
export type NextService = z.infer<typeof service>
export type RiderProfile = 'normal' | 'luggage' | 'step-free'

export interface SimulatorRequests {
  delay: { tripId: string; addMinutes: number }
  freeze: { tripId: string; freeze: boolean }
  reset: { tripId: string }
}

export interface TripService {
  getState(tripId: string, signal?: AbortSignal): Promise<TripState>
  simulate<K extends keyof SimulatorRequests>(action: K, request: SimulatorRequests[K]): Promise<void>
}
