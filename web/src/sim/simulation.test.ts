import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { along, distance, lineString } from '@turf/turf'
import { mockService } from '../api/service'
import { Simulation, rates } from './simulation'
import { Track, turn } from './track'
import { delay, eta } from './motion'

const network = JSON.parse(readFileSync('public/data/stations.json','utf8'))
const line = JSON.parse(readFileSync('public/data/corridor.geojson','utf8'))
const track = new Track(line, network)
const trip = await mockService('CLEAR').getState('t1')
const start = () => new Simulation(network, trip)

describe('corridor alignment', () => {
  it('samples the OSM line in both directions with bearings at bends and bounds', () => {
    for (const km of [0, 13.5, 51.205, 106, 142, 350, 501, 611]) {
      expect(distance(along(lineString(line.coordinates), km <= 142 ? km * 142.107 / 142 : 142.107 + (km - 142) * (611.694 - 142.107) / 469), track.at(km))).toBeLessThan(.002)
      expect(Math.abs(track.heading(km, 1) - track.heading(km,-1))).toBeCloseTo(180,1)
    }
    expect(track.at(-4)).toEqual(track.at(0))
    expect(track.at(700)).toEqual(track.at(track.length))
    expect(turn(179, -179, .1)).toBeGreaterThan(179)
    expect(turn(179, -179, .1)).toBeLessThan(181)
  })

  it.each([false,true])('stays within each leg and terminates exactly, reverse=%s', reverse => {
    const sim = start()
    sim.reset(reverse)
    const first = sim.trains[reverse ? 1 : 0]
    const second = sim.trains[reverse ? 0 : 1]
    sim.advance(180)
    expect((first.actual.positionKm - first.run.stops[0].km)*first.run.direction).toBeGreaterThan(0)
    expect(second.actual.positionKm).toBe(142)
    sim.advance(sim.departure - sim.elapsed)
    expect(first.actual.positionKm).toBe(142)
    expect(second.actual.positionKm).toBe(142)
    sim.advance(600)
    expect((second.actual.positionKm - 142)*second.run.direction).toBeGreaterThan(0)
    sim.advance(100000)
    expect(sim.complete).toBe(true)
    expect(second.actual.positionKm).toBe(reverse ? 0 : 611)
    expect(second.actual.speed).toBe(0)
    expect(second.positionKm).toBe(second.actual.positionKm)
  })
})

it('accelerates to a configurable limit and brakes for a scheduled dwell', () => {
  const sim = start()
  const t = sim.trains[0]
  sim.advance(10)
  expect(t.actual.speed).toBeCloseTo(4.5)
  sim.limit(0,60)
  sim.advance(100)
  expect(t.actual.speed*3.6).toBeCloseTo(60)
  const predicted = eta(t.run,t.actual,sim.elapsed)
  sim.advance(predicted - sim.elapsed - 10)
  expect(t.actual.speed*3.6).toBeLessThan(35)
  sim.advance(15)
  expect(t.actual.positionKm).toBe(51.205)
  expect(t.actual.speed).toBe(0)
  sim.advance(100)
  expect(t.actual.positionKm).toBe(51.205)
  sim.advance(30)
  expect(t.actual.positionKm).toBeGreaterThan(51.205)
})

it('accumulates and recovers delay without instantaneous braking', () => {
  const sim = start()
  const t = sim.trains[0]
  sim.advance(200)
  const v = t.actual.speed
  for (const addMinutes of [3,2]) sim.inject(0,{ tripId:'t1',addMinutes })
  expect(t.actual.holdUntil).toBe(500)
  sim.advance(1)
  expect(t.actual.speed).toBeCloseTo(v-.65)
  sim.advance(299)
  expect(t.actual.speed).toBe(0)
  const lag = delay(t.run,t.actual,sim.elapsed)
  expect(lag).toBeGreaterThan(280)
  sim.advance(900)
  expect(delay(t.run,t.actual,sim.elapsed)).toBeLessThan(lag)
  expect(t.actual.speed*3.6).toBeLessThanOrEqual(105.01)
})

it('keeps observations fixed during a freeze and reconciles after resume', () => {
  const sim = start()
  const t = sim.trains[0]
  sim.advance(180)
  const report = t.observed
  sim.freeze(0,{ tripId:'t1', freeze:true })
  sim.inject(0,{ tripId:'t1', addMinutes:4 })
  sim.advance(120)
  expect(t.observed).toEqual(report)
  expect(t.estimate.positionKm).toBeGreaterThan(t.actual.positionKm)
  const previous = t.positionKm
  sim.freeze(0,{ tripId:'t1', freeze:false })
  expect(t.observed.lastReportEpoch).toBe(sim.epoch+300)
  expect(t.positionKm).toBeCloseTo(previous)
  sim.tick(4)
  expect(t.positionKm).toBeCloseTo(t.actual.positionKm,3)
  expect(t.receive(report,sim.elapsed)).toBe(false)
})

it('handles irregular reports, rejects future packets and extrapolates a delayed sample', () => {
  const sim = start()
  const t = sim.trains[0]
  sim.advance(8)
  expect(t.observed.lastReportEpoch).toBe(sim.epoch+7)
  sim.advance(14)
  expect(t.observed.lastReportEpoch).toBe(sim.epoch+21)
  const delayed = { ...t.actual, lastReportEpoch:sim.epoch+22 }
  sim.advance(3)
  expect(t.receive(delayed,sim.elapsed)).toBe(true)
  expect(t.estimate.positionKm).toBeCloseTo(t.actual.positionKm)
  expect(t.receive({ ...delayed, lastReportEpoch:sim.epoch+50 },sim.elapsed)).toBe(false)
})

it.each(rates)('advances at %ix, pauses and resets all trains', rate => {
  const sim = start()
  sim.rate = rate
  sim.tick(2)
  expect(sim.elapsed).toBe(rate*2)
  sim.playing = false
  const before = sim.trains[0].positionKm
  sim.tick(10)
  expect(sim.trains[0].positionKm).toBe(before)
  sim.reset()
  expect(sim.elapsed).toBe(0)
  expect(sim.trains.map(t => t.positionKm)).toEqual([0,142])
  expect(sim.playing).toBe(false)
})
