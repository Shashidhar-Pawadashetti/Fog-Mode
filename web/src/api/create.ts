import type { RiderProfile } from './contract'
import { checkedFetch, apiBase } from './service'
import { tripSchema } from './contract'

export function requestFor(profile: RiderProfile, now: number, arrivalMin = 10, gapMin = 20) {
  if (![now, arrivalMin, gapMin].every(Number.isInteger) ||
      arrivalMin < 1 || arrivalMin > 1440 || gapMin < 1 || gapMin > 360)
    throw new Error('Check arrival and transfer minutes.')
  const arrival = now + arrivalMin * 60
  return {
    leg1: { train: 'L1', scheduledArrivalEpoch: arrival },
    leg2: { train: 'L2', scheduledDepartureEpoch: arrival + gapMin * 60, platform: '3' },
    interchangeId: 'UBL', riderProfile: profile,
  }
}

export async function createTrip(profile: RiderProfile, arrival: number, gap: number) {
  return submit(requestFor(profile, Math.floor(Date.now()/1000), arrival, gap))
}

export async function submit(payload: ReturnType<typeof requestFor>) {
  const response = await checkedFetch(apiBase+'/create-trip', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return tripSchema.parse(await response.json())
}
