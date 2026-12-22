import { z } from 'zod'
import type { RiderProfile, TripRoute } from './contract'
import { apiBase, checkedFetch, emailAlerts } from './service'
import { tripSchema } from './contract'

export class InvalidTrip extends Error {}

export function requestFor(profile: RiderProfile, now: number, arrivalMin = 10, gapMin = 20, email = '', route?: TripRoute) {
  if (![now, arrivalMin, gapMin].every(Number.isInteger) ||
      arrivalMin < 1 || arrivalMin > 1440 || gapMin < 1 || gapMin > 360)
    throw new InvalidTrip('Check arrival and transfer minutes.')
  if (route && new Set([route.originId, route.interchangeId, route.destinationId]).size !== 3)
    throw new InvalidTrip('Choose three different stations.')
  const arrival = now + arrivalMin * 60
  const recipient = email.trim()
  if (recipient && !z.email().max(254).safeParse(recipient).success)
    throw new InvalidTrip('Enter a valid email address or leave it blank.')
  return {
    ...(recipient && { email: recipient }),
    leg1: { train: 'L1', scheduledArrivalEpoch: arrival },
    leg2: { train: 'L2', scheduledDepartureEpoch: arrival + gapMin * 60, platform: '3' },
    ...(route ?? { interchangeId: 'UBL' }), riderProfile: profile,
  }
}

export async function createTrip(profile: RiderProfile, arrival: number, gap: number, email = '', route?: TripRoute) {
  if (!apiBase) throw Error('Configure VITE_API_BASE_URL')
  return submit(requestFor(profile, Math.floor(Date.now()/1000), arrival, gap, email, route))
}

export async function submit(payload: ReturnType<typeof requestFor>) {
  if (!apiBase) throw Error('Configure VITE_API_BASE_URL')
  if (payload.email && !emailAlerts) throw Error('Email alerts are disabled')
  const response = await checkedFetch(apiBase.replace(/\/$/, '') + '/create-trip', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return tripSchema.parse(await response.json())
}

export const trainOption = z.object({
  train: z.string(), name: z.string(), journeyDate: z.string(),
  scheduledDepartureEpoch: z.number(), scheduledArrivalEpoch: z.number(),
})
export type TrainOption = z.infer<typeof trainOption>

export async function searchTrains(from: string, to: string, date: string) {
  if (!apiBase) throw Error('Configure VITE_API_BASE_URL')
  const response = await checkedFetch(apiBase.replace(/\/$/, '') + '/planner/trains', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({from, to, date}),
  })
  return z.object({trains: z.array(trainOption)}).parse(await response.json()).trains
}

export async function createLiveTrip(mode: 'live'|'hybrid'|'replay', route: TripRoute, profile: RiderProfile,
  first: TrainOption, firstDate: string, second: TrainOption, secondDate: string, email: string) {
  if (!apiBase) throw Error('Configure VITE_API_BASE_URL')
  if (mode === 'live' && email.trim() && !emailAlerts) throw Error('Email alerts are disabled')
  const leg = (option: TrainOption, boardingDate: string) => ({
    train: option.train, journeyDate: option.journeyDate, boardingDate,
  })
  const response = await checkedFetch(apiBase.replace(/\/$/, '') + '/create-trip', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({mode, ...route, riderProfile: profile, leg1: leg(first, firstDate),
      leg2: leg(second, secondDate), ...(mode === 'live' && email.trim() ? {email:email.trim()} : {})}),
  }, 30000) // The planner verifies both schedules and searches for later departures.
  return tripSchema.parse(await response.json())
}
