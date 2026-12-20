import type { TripState, SimulatorRequests } from '../api/contract'
import { startEpoch, type Plan } from '../journey/plan'
import type { Network } from '../rail'
import { initial, move, schedule, type Motion, type Run } from './motion'

export const rates = [1, 10, 30, 60] as const
const intervals = [7, 14, 5, 11, 9]
export interface Observation extends Motion {
  lastReportEpoch: number
}

export class Train {
  readonly actual: Motion
  observed: Observation
  estimate: Motion
  frozen = false
  private sequence = 0
  private reportAt: number
  private correction = 0

  constructor(readonly run: Run, private readonly epoch: number) {
    this.actual = initial(run)
    this.estimate = { ...this.actual }
    this.observed = { ...this.actual, lastReportEpoch: epoch }
    this.reportAt = intervals[0]
  }

  get positionKm() {
    const a = this.run.stops[0].km, b = this.run.stops.at(-1)!.km
    return Math.max(Math.min(a,b), Math.min(Math.max(a,b), this.estimate.positionKm + this.correction))
  }

  // Keep the observation immutable between reports. Late and out-of-order
  // packets must not roll back the estimate or its freshness timestamp.
  receive(report: Observation, now: number) {
    const stamp = report.lastReportEpoch - this.epoch
    if (this.frozen || stamp - now > .000001 || report.lastReportEpoch <= this.observed.lastReportEpoch) return false
    const previous = this.positionKm
    this.observed = { ...report }
    this.estimate = { ...report }
    for (let t = stamp; t < now; t += .25) move(this.run, this.estimate, t, Math.min(.25, now-t))
    this.correction = previous - this.estimate.positionKm
    return true
  }

  publish(now: number) {
    if (this.frozen) return
    const stamp = this.epoch + now
    if (stamp === this.observed.lastReportEpoch) {
      // A control changed the simulation at the current clock tick.
      this.observed = { ...this.actual, lastReportEpoch: stamp }
      this.estimate = { ...this.actual }
    } else this.receive({ ...this.actual, lastReportEpoch: stamp }, now)
    this.reportAt = now + intervals[++this.sequence % intervals.length]
  }

  step(now: number, dt: number) {
    move(this.run, this.actual, now, dt)
    move(this.run, this.estimate, now, dt)
    if (!this.frozen && now + dt >= this.reportAt) this.publish(now + dt)
  }

  smooth(seconds: number) {
    this.correction *= Math.exp(-seconds / .35)
    if (Math.abs(this.correction) < .00001) this.correction = 0
  }
}

export class Simulation {
  elapsed = 0
  playing = true
  rate: typeof rates[number] = 30
  reverse = false
  trains: Train[]
  readonly epoch: number

  constructor(private readonly network: Network, readonly trip: TripState, readonly plan?: Plan) {
    // Illustrative 08:00 IST start on the fixture's service date.
    this.epoch = plan ? startEpoch(plan) : Math.floor(((trip.leg1.etaEpoch ?? 0) + 19800) / 86400)*86400 + 9000
    this.trains = this.createTrains()
  }

  private createTrains() {
    const trains = schedule(this.network, this.trip, this.reverse, this.plan).map(run => new Train(run, this.epoch))
    if (this.plan && !this.reverse && (this.trip.leg1.delayMin ?? 0) > 0) {
      trains[0].actual.holdUntil = (this.trip.leg1.delayMin ?? 0) * 60
      trains[0].publish(0)
    }
    return trains
  }

  get departure() {
    return Math.max(...this.trains.map(t => t.run.stops[0].departure))
  }

  get complete() {
    return this.trains.every(t => t.actual.arrivedAt != null && t.estimate.arrivedAt != null)
  }

  reset(reverse = false) {
    this.elapsed = 0
    this.reverse = reverse
    this.playing = false
    this.rate = 30
    this.trains = this.createTrains()
  }

  tick(realSeconds: number) {
    if (!this.playing || realSeconds <= 0) return
    this.advance(realSeconds * this.rate)
    for (const train of this.trains) train.smooth(realSeconds)
  }

  advance(seconds: number) {
    const until = this.elapsed + seconds
    while (this.elapsed < until && !this.complete) {
      const dt = Math.min(.25, until - this.elapsed)
      for (const t of this.trains) t.step(this.elapsed, dt)
      this.elapsed += dt
    }
    if (this.complete) this.playing = false
  }

  inject(index: number, request: SimulatorRequests['delay']) {
    const t = this.trains[index]
    if (request.tripId !== this.trip.tripId || t.actual.arrivedAt != null ||
      !Number.isFinite(request.addMinutes) || request.addMinutes <= 0) return
    t.actual.holdUntil = Math.max(this.elapsed, t.actual.leaveAt, t.actual.holdUntil) + request.addMinutes*60
    t.publish(this.elapsed)
  }

  freeze(index: number, request: SimulatorRequests['freeze']) {
    if (request.tripId !== this.trip.tripId) return
    const t = this.trains[index]
    t.frozen = request.freeze
    if (!t.frozen) t.publish(this.elapsed)
  }

  limit(index: number, kmh: number) {
    if (!Number.isFinite(kmh)) return
    const t = this.trains[index]
    t.actual.limit = Math.min(130, Math.max(30, kmh))
    t.publish(this.elapsed)
  }
}
