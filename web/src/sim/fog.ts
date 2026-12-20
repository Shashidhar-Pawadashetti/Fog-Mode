import type { FeatureCollection, LineString } from 'geojson'
import type { Track } from './track'
import type { Simulation, Train } from './simulation'

export const sequence = [0, 10, 20, 30, 45, 55, 65] as const
// Used by offline playback and older snapshots that lack the API's dataStale flag.
export const staleMinutes = 5

export function age(sim: Simulation, t: Train) {
  return Math.max(0, sim.epoch + sim.elapsed - t.observed.lastReportEpoch)
}

export function freshness(seconds: number, frozen: boolean) {
  return seconds >= staleMinutes * 60 ? 'Stale telemetry' : frozen ? 'Reports frozen' : 'Fresh telemetry'
}

// A visual travel envelope based on the simulated speed limit. Width is
// for legibility only. It has no probabilistic interpretation.
export function envelope(train: Train, seconds: number) {
  const { observed, run } = train
  const start = run.stops[0].km, end = run.stops.at(-1)!.km
  const reach = seconds * observed.limit / 3600
  const from = observed.positionKm
  const to = Math.max(Math.min(start,end), Math.min(Math.max(start,end), from + run.direction * reach))
  return { from, to, width: 5 + 21 * (1 - Math.exp(-seconds/420)) }
}

export function coneData(sim: Simulation, track: Track): FeatureCollection<LineString> {
  const features: FeatureCollection<LineString>['features'] = []
  for (const t of sim.trains) {
    if (!t.frozen) continue
    const {from,to,width} = envelope(t,age(sim,t))
    if (from === to) continue
    for (let i = 0; i < 12; i++) {
      const a = from + (to-from)*i/12, b = from + (to-from)*(i+1)/12
      features.push({ type:'Feature', properties: { width: 4+width*(i+1)/12 },
        geometry: { type:'LineString', coordinates:track.section(Math.min(a,b),Math.max(a,b)) } })
    }
  }
  return { type:'FeatureCollection', features }
}
