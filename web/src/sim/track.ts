import { bearing, distance } from '@turf/turf'
import type { LineString } from 'geojson'
import type { Network } from '../rail'

export type Point = [number, number]
export type Direction = 1 | -1

// Index the OSM vertices once. Each subsequent lookup touches only one edge.
export class Track {
  private readonly km: number[] = [0]
  readonly length: number

  constructor(private readonly line: LineString, network?: Network) {
    const points = line.coordinates
    for (let i = 1; i < points.length; i++) {
      this.km.push(this.km[i-1] + distance(points[i-1], points[i]))
    }
    if (network) {
      const hub = network.stations.find(s => s.code === 'UBL')
      const geoHub = hub?.geometryKm
      const officialHub = hub?.km
      const geoEnd = this.km.at(-1)!
      if (geoHub == null || officialHub == null || geoHub <= 0 || geoHub >= geoEnd) throw Error('Invalid corridor calibration')
      for (let i = 0; i < this.km.length; i++) {
        const k = this.km[i]
        this.km[i] = k <= geoHub ? k * officialHub / geoHub : officialHub + (k - geoHub) * (network.totalKm - officialHub) / (geoEnd - geoHub)
      }
    }
    this.length = this.km.at(-1)!
    if (!this.length) throw Error('Empty corridor')
  }

  at(km: number): Point {
    const points = this.line.coordinates
    let lo = 0, hi = points.length - 1
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1
      if (this.km[mid] <= km) lo = mid
      else hi = mid
    }
    const fraction = (Math.max(0, Math.min(this.length, km)) - this.km[lo]) /
      (this.km[hi] - this.km[lo] || 1)
    const a = points[lo], b = points[hi]
    return [a[0] + (b[0]-a[0])*fraction, a[1] + (b[1]-a[1])*fraction]
  }

  section(start: number, end: number): Point[] {
    const points = [this.at(start)]
    for (let i=0; i<this.km.length && this.km[i]<end; i++) {
      if (this.km[i] > start) points.push(this.line.coordinates[i] as Point)
    }
    points.push(this.at(end))
    return points
  }

  heading(km: number, direction: Direction) {
    return bearing(this.at(km - direction * .045), this.at(km + direction * .045))
  }
}

export function turn(angle: number, target: number, seconds: number) {
  const delta = ((target - angle) % 360 + 540) % 360 - 180
  return angle + delta * (1 - Math.exp(-seconds / .12))
}
