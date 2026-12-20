import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { mockService } from '../api/service'
import { Simulation } from './simulation'
import { Track } from './track'
import { age, coneData, envelope, freshness } from './fog'

const network = JSON.parse(readFileSync('public/data/stations.json','utf8'))
const geometry = JSON.parse(readFileSync('public/data/corridor.geojson','utf8'))
const track = new Track(geometry, network)
const trip = await mockService('CLEAR').getState('t1')

it('flags stale telemetry at five minutes of silence', () => {
  expect(freshness(30, false)).toBe('Fresh telemetry')
  expect(freshness(299, true)).toBe('Reports frozen')
  expect(freshness(300, true)).toBe('Stale telemetry')
  expect(freshness(300, false)).toBe('Stale telemetry')
})

it.each([false,true])('expands along the OSM track, bounded to the active leg, reverse=%s', reverse => {
  const sim = new Simulation(network,trip)
  sim.reset(reverse)
  const index = reverse ? 1 : 0
  const train = sim.trains[index]
  sim.advance(600)
  sim.freeze(index,{tripId:'t1',freeze:true})
  const report = train.observed
  const a = envelope(train,age(sim,train))
  sim.advance(300)
  const b = envelope(train,age(sim,train))
  expect(b.from).toBe(a.from)
  expect(b.width).toBeGreaterThan(a.width)
  expect((b.to-a.to)*train.run.direction).toBeGreaterThan(0)
  expect(envelope(train,1e6).to).toBe(142)
  const lines = coneData(sim,track).features
  expect(lines.length).toBeGreaterThan(0)
  const vertices = lines.flatMap(l=>l.geometry.coordinates.slice(1,-1))
  expect(vertices.length).toBeGreaterThan(1)
  expect(vertices.every(p=>geometry.coordinates.includes(p))).toBe(true)
  expect(train.observed).toEqual(report)
  expect(freshness(age(sim,train),true)).toBe('Stale telemetry')
  sim.freeze(index,{tripId:'t1',freeze:false})
  expect(coneData(sim,track).features).toHaveLength(0)
  expect(freshness(age(sim,train),false)).toBe('Fresh telemetry')
  expect(sim.trip.state).toBe('CLEAR')
})
