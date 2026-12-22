import { title, type Network } from '../rail'
import type { TripState } from '../api/contract'
import type { Plan } from '../journey/plan'
import type { Direction } from './track'

export interface Stop {
  name: string
  km: number
  arrival: number
  departure: number
  dwell: number
}
export interface Run {
  id: string
  name: string
  direction: Direction
  stops: Stop[]
  limit: number
}
export interface Motion {
  positionKm: number
  speed: number // metres per second
  next: number
  leaveAt: number
  holdUntil: number
  arrivedAt: number | null
  departedAt: number | null
  limit: number // km/h
}

const acceleration = .45, braking = .65 // m/s²
const timetableSpeed = 85 / 3.6

// Travel time for acceleration, cruise and braking to rest, including
// short segments where the train never reaches the cruise speed.
function travel(metres: number, speed: number, cap: number) {
  const peak = Math.sqrt((2 * metres + speed ** 2 / acceleration) / (1 / acceleration + 1 / braking))
  const v = Math.min(cap, peak)
  if (v <= 0) return 0
  const ramp = v >= speed ? acceleration : -braking
  const cruise = metres - (v*v - speed*speed)/(2*ramp) - v*v/(2*braking)
  return (v-speed)/ramp + Math.max(0, cruise)/v + v/braking
}

export const inbound = ['BGM','LD','DWR','UBL']
export const outbound = ['UBL','HVR','DVG','RRB','ASK','TK','YPR','SBC']

export function schedule(network: Network, trip: TripState, reverse = false, plan?: Plan): Run[] {
  const byCode = new Map(network.stations.map(s => [s.code, s]))
  if (byCode.get('UBL')?.km !== trip.interchange.distanceKm) throw Error('Interchange distance mismatch')
  const routes = [
    { id: trip.leg1.train, name: 'Malaprabha', codes: inbound.slice(plan ? inbound.indexOf(plan.origin) : 0), limit: 105 },
    { id: trip.leg2.train, name: 'Tungabhadra', codes: outbound.slice(0, plan ? outbound.indexOf(plan.destination)+1 : undefined), limit: 115 },
  ]
  const connection = Math.max(0, trip.leg2.depEpoch - (trip.leg1.etaEpoch ?? trip.leg2.depEpoch) + (trip.leg1.delayMin ?? 0) * 60)
  const runs: Run[] = []
  let start = 0
  for (const route of reverse ? [...routes].reverse() : routes) {
    const stops: Stop[] = []
    for (const code of reverse ? route.codes.reverse() : route.codes) {
      const station = byCode.get(code)
      if (station?.km == null) throw Error('Missing stop ' + code)
      const prev = stops.at(-1)
      const arrival = prev ? prev.departure + Math.ceil(travel(Math.abs(prev.km - station.km)*1000, 0, timetableSpeed)) : start
      const dwell = !prev || stops.length === route.codes.length-1 ? 0 : code === 'DVG' ? 180 : 120
      stops.push({ name: title(station), km: station.km, arrival, departure: arrival + dwell, dwell })
    }
    start = stops.at(-1)!.arrival + connection
    runs.push({ id: route.id, name: route.name, stops, limit: route.limit, direction: reverse ? -1 : 1 })
  }
  return reverse ? runs.reverse() : runs
}

export function initial(run: Run): Motion {
  return { positionKm: run.stops[0].km, speed: 0, next: 1, leaveAt: run.stops[0].departure,
    holdUntil: 0, arrivedAt: null, departedAt: null, limit: run.limit }
}

export function delay(run: Run, m: Motion, now: number) {
  const stop = run.stops[m.next]
  if (m.arrivedAt != null) return Math.max(0, m.arrivedAt - stop.arrival)
  const remaining = Math.abs(stop.km - m.positionKm)*1000
  return Math.max(0, Math.max(now, m.leaveAt, m.holdUntil) +
    travel(remaining, m.speed, timetableSpeed) - stop.arrival)
}

export function eta(run: Run, m: Motion, now: number) {
  if (m.arrivedAt != null) return m.arrivedAt
  const stop = run.stops[m.next]
  const remaining = Math.abs(stop.km - m.positionKm)*1000
  const fastest = Math.max(now, m.leaveAt, m.holdUntil) + travel(remaining, m.speed, m.limit/3.6)
  return Math.max(stop.arrival, fastest)
}

// A short physics step, never larger than 250 ms of simulated time.
export function move(run: Run, m: Motion, now: number, dt: number) {
  if (m.arrivedAt != null || now < m.leaveAt) return
  const stop = run.stops[m.next]
  const remaining = Math.abs(stop.km - m.positionKm)*1000
  if (m.departedAt == null && now >= m.holdUntil) m.departedAt = now
  const late = delay(run, m, now)
  const cruise = Math.min(m.limit/3.6, timetableSpeed + late * .06)
  const safe = Math.sqrt(2 * braking * remaining)
  const target = now < m.holdUntil ? 0 : Math.min(safe, cruise)
  const speed = Math.max(m.speed - braking*dt, Math.min(target, m.speed + acceleration*dt))
  const advance = (speed + m.speed)*dt/2
  if (advance < remaining) {
    m.speed = speed
    m.positionKm += run.direction * advance/1000
    return
  }
  m.positionKm = stop.km
  m.speed = 0
  if (m.next === run.stops.length-1) {
    m.arrivedAt = now + dt
  } else {
    m.next++
    m.leaveAt = Math.max(stop.departure, now + dt + stop.dwell)
  }
}
