import type { RiderProfile, TripState } from '../api/contract'
import type { Network } from '../rail'
import { delay, inbound, outbound, type Run } from '../sim/motion'
import type { Simulation } from '../sim/simulation'

export const profiles = {
  normal: { label: 'Normal', walk: 6, buffer: 4, note: 'Allow time to find the next platform.' },
  luggage: { label: 'Luggage', walk: 10, buffer: 5, note: 'Bags can slow you down on stairs and bridges.' },
  'step-free': { label: 'Step-free', walk: 14, buffer: 6, note: 'Allow extra time for lifts and accessible routes.' },
}
export interface Plan {
  origin: string
  via: string
  destination: string
  first: string
  second: string
  date: string
  time: string
  profile: RiderProfile
}

export const isoDate = (epoch: number) => new Date((epoch+19800)*1000).toISOString().slice(0,10)
export const today = () => isoDate(Date.now()/1000)
export const startEpoch = (p: Plan) => Date.parse(p.date+'T'+p.time+':00+05:30')/1000
export function time(epoch: number, seconds = false) {
  return new Date((Math.floor(epoch)+19800)*1000).toISOString().slice(11,seconds ? 19 : 16)
}
export function defaultPlan(trip: TripState): Plan {
  return { origin: 'BGM', via: 'UBL', destination: 'SBC', first: trip.leg1.train,
    second: trip.leg2.train, date: today(), time: '08:00', profile: 'normal' }
}
export function validate(plan: Plan, network: Network, trip: TripState) {
  const { origin, via, destination, date, first, second } = plan
  if (!inbound.slice(0,-1).includes(origin) || via !== 'UBL' || !outbound.slice(1).includes(destination))
    return 'Choose an L1 origin and an L2 destination via Hubballi.'
  if (![origin, via, destination].every(code => network.stations.some(s => s.code === code && s.km != null)))
    return 'A selected station is missing from the corridor.'
  if (first !== trip.leg1.train || second !== trip.leg2.train || first === second)
    return 'Choose the two services that connect at Hubballi.'
  if (!Number.isFinite(startEpoch(plan)) || isoDate(startEpoch(plan)) !== date || date < today())
    return 'Choose today or a future date and a valid departure time.'
  if (!Object.hasOwn(profiles,plan.profile)) return 'Choose a rider profile.'
  return ''
}

export interface Timing {
  now: number
  start: number
  scheduledIn: number
  estimatedIn: number
  scheduledOut: number
  estimatedOut: number
  end: number
  reported: number
  secondReported: number
  secondFrozen: boolean
  secondDelay: number
  frozen: boolean
  departed: boolean
}

export function simulationTiming(sim: Simulation): Timing {
  const [a,b] = sim.trains
  const now = sim.elapsed
  const origin = sim.epoch
  const scheduledIn = origin + a.run.stops.at(-1)!.arrival
  const scheduledOut = origin + b.run.stops[0].departure
  const estimatedOut = origin + (b.estimate.departedAt ?? Math.max(b.estimate.leaveAt,b.estimate.holdUntil))
  return {
    now: origin+now, start: origin + (a.estimate.departedAt ?? Math.max(a.estimate.leaveAt,a.estimate.holdUntil)),
    scheduledIn, estimatedIn: scheduledIn + delay(a.run,a.estimate,now),
    scheduledOut, estimatedOut, end: origin + b.run.stops.at(-1)!.arrival + delay(b.run,b.estimate,now),
    secondReported: b.observed.lastReportEpoch, secondFrozen: b.frozen,
    secondDelay: delay(b.run,b.estimate,now),
    reported: a.observed.lastReportEpoch, frozen: a.frozen, departed: b.estimate.departedAt != null,
  }
}

export function fixtureTiming(plan: Plan, runs: Run[], trip: TripState): Timing {
  const now = startEpoch(plan)
  const scheduledIn = now + runs[0].stops.at(-1)!.arrival
  const scheduledOut = now + runs[1].stops[0].departure
  return { now, start: now, scheduledIn, estimatedIn: scheduledIn + (trip.leg1.delayMin ?? 0)*60,
    scheduledOut, estimatedOut: scheduledOut, end: now + runs[1].stops.at(-1)!.arrival,
    secondReported: now, secondFrozen: false, secondDelay: 0, reported: now, frozen: false, departed: false }
}

export function transfer(t: Timing, profile: RiderProfile) {
  const { walk, buffer } = profiles[profile]
  const available = (t.estimatedOut - Math.max(t.estimatedIn,t.now))/60
  const required = walk + buffer
  return { available, required, margin: available - required }
}

const names: Record<string,string> = { L3: 'Sharavathi', L4: 'Hemavathi' }
export function alternatives(trip: TripState, t: Timing, duration: number) {
  return trip.nextServices.map(service => {
    const departure = t.scheduledOut + service.depEpoch - trip.leg2.depEpoch
    return { ...service, name: names[service.train] || 'Onward service', departure,
      arrival: departure + duration, extra: (departure - t.estimatedOut)/60 }
  }).filter(s => s.departure > t.now && s.departure >= t.estimatedIn)
    .sort((a,b) => a.departure-b.departure)
}
