import { readFileSync } from 'node:fs'
import { along, distance, length, lineString, pointToLineDistance } from '@turf/turf'
import { expect, it } from 'vitest'
import { mockService } from './api/service'
import { keyStops, type Network } from './rail'
import type { LineString, MultiLineString } from 'geojson'

const read = (file: string) => JSON.parse(readFileSync('public/data/' + file, 'utf8'))
const { stations, totalKm, geometryTotalKm }: Network = read('stations.json')
const corridor: LineString = read('corridor.geojson')
const tracks: MultiLineString = read('tracks.geojson')
const stops = stations.filter(s => s.km != null).sort((a,b) => a.km! - b.km!)

it('follows continuous OSM track segments through to the projected terminal', () => {
  const edges = new Set<string>()
  const neighbors = new Map<string, number[][]>()
  for (const way of tracks.coordinates) {
    for (let i = 1; i < way.length; i++) {
      const a = way[i - 1], b = way[i]
      edges.add(a + '/' + b)
      edges.add(b + '/' + a)
      for (const [p,q] of [[a,b],[b,a]]) {
        const key = p.join()
        if (!neighbors.has(key)) neighbors.set(key, [])
        neighbors.get(key)!.push(q)
      }
    }
  }
  const points = corridor.coordinates
  for (let i = 1; i < points.length - 1; i++) {
    expect(edges.has(points[i-1] + '/' + points[i])).toBe(true)
  }
  const prev = points.at(-2)!
  expect(neighbors.get(prev.join())?.some(p =>
    pointToLineDistance(points.at(-1)!, lineString([prev,p])) < .001)).toBe(true)
  expect(length(lineString(points))).toBeCloseTo(geometryTotalKm, 3)
})

it('places each station at its reported distance from Belagavi', () => {
  expect(stops.map(s => s.code).filter(c => keyStops.includes(c))).toEqual(keyStops)
  expect(stops[0].km).toBe(0)
  expect(stops.at(-1)?.km).toBe(totalKm)
  for (const station of stops) {
    expect(distance(station.point, along(corridor, station.geometryKm!))).toBeLessThan(.002)
  }
})

it('matches the mock interchange to Hubballi', async () => {
  const hub = stops.find(s => s.code === 'UBL')!
  for (const state of ['CLEAR','AMBER','RED'] as const) {
    const t = await mockService(state).getState('t1')
    expect(t.interchange.distanceKm).toBe(hub.km)
    expect(t.leg2.positionKm).toBe(hub.km)
    expect(t.leg1.positionKm).toBeLessThan(hub.km!)
  }
})

it('keeps timetable anchors separate from the simulated geometry contract', () => {
  const backend = JSON.parse(readFileSync('../backend/contract/trip-state.example.json', 'utf8'))
  expect(stops.filter(s => ['BGM','UBL','SBC'].includes(s.code)).map(s => s.km)).toEqual([0,142,611])
  expect(backend.interchange.distanceKm).toBe(stops.find(s => s.code === 'UBL')?.geometryKm)
  expect(backend.leg2.positionKm).toBe(backend.interchange.distanceKm)
  expect(backend.leg2.destinationDistanceKm).toBe(geometryTotalKm)
  expect(stops.find(s => s.code === 'UBL')?.geometryKm).toBe(142.107)
  expect(geometryTotalKm).toBe(611.694)
})
