import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { mockService } from '../api/service'
import { Simulation } from '../sim/simulation'
import { alternatives, defaultPlan, isoDate, simulationTiming, time, transfer, validate } from './plan'

const network = JSON.parse(readFileSync('public/data/stations.json','utf8'))
const trip = await mockService('CLEAR').getState('t1')
const plan = defaultPlan(trip)

it('validates scheduled stops, service pair, travel date and time', () => {
  expect(validate(plan,network,trip)).toBe('')
  for (const bad of [
    { origin:'MYS' }, { via:'DWR' }, { destination:'BGM' }, { first:'L2' }, { second:'L4' },
    { date:'2000-01-01' }, { date:'2099-02-31' }, { time:'' }, { time:'28:00' },
  ]) expect(validate({ ...plan,...bad },network,trip)).not.toBe('')
  expect(validate(plan,{ ...network, stations:[] },trip)).not.toBe('')
})

it('trims the trains to passenger stops and preserves the interchange across midnight', () => {
  const selected = { ...plan, origin:'DWR', destination:'HVR', time:'23:57' }
  expect(validate(selected,network,trip)).toBe('')
  const sim = new Simulation(network,trip,selected)
  const [a,b] = sim.trains
  expect(a.run.stops.map(s=>s.name)).toEqual(['Dharwad','Hubballi'])
  expect(b.run.stops.map(s=>s.name)).toEqual(['Hubballi','Haveri'])
  expect(a.run.stops.at(-1)?.km).toBe(142.107)
  expect(time(sim.epoch)).toBe('23:57')
  expect(isoDate(simulationTiming(sim).scheduledIn)).not.toBe(plan.date)
})

it.each([['CLEAR',.08,30],['AMBER',.42,12],['RED',.87,-7]] as const)(
  'keeps the %s fixture unchanged as the rider changes', async (state,p,minutes) => {
    const snapshot = await mockService(state).getState('t1')
    const sim = new Simulation(network,snapshot,plan)
    const timing = simulationTiming(sim)
    expect(transfer(timing,'normal').margin).toBeCloseTo(minutes-10,1)
    expect(transfer(timing,'luggage').margin).toBeCloseTo(minutes-15,1)
    expect(transfer(timing,'step-free').margin).toBeCloseTo(minutes-20,1)
    expect(sim.trip.pMiss).toBe(p)
    expect(sim.trip.state).toBe(state)
  })

it('keeps the report fixed, updates the margin after resumed telemetry and resets', () => {
  const sim = new Simulation(network,trip,plan)
  const before = simulationTiming(sim)
  sim.freeze(0,{ tripId:'t1',freeze:true })
  sim.inject(0,{ tripId:'t1',addMinutes:13 })
  sim.advance(180)
  const frozen = simulationTiming(sim)
  expect(frozen.reported).toBe(before.reported)
  expect(frozen.frozen).toBe(true)
  sim.freeze(0,{ tripId:'t1',freeze:false })
  const late = simulationTiming(sim)
  expect(late.reported).toBe(late.now)
  expect(transfer(late,'normal').margin).toBeCloseTo(7,1)
  sim.inject(1,{ tripId:'t1',addMinutes:8 })
  expect(transfer(simulationTiming(sim),'normal').margin).toBeCloseTo(15,1)
  sim.reset()
  expect(simulationTiming(sim)).toEqual(before)
})

it('uses the actual L2 departure after leaving and counts down a transfer at the platform', () => {
  const sim = new Simulation(network,trip,plan)
  sim.advance(sim.departure-300)
  expect(transfer(simulationTiming(sim),'normal').available).toBeCloseTo(5,2)
  sim.advance(600)
  expect(simulationTiming(sim).departed).toBe(true)
  expect(simulationTiming(sim).estimatedOut).toBe(simulationTiming(sim).scheduledOut)
})

it('maps alternatives to the chosen date and hides departures that have passed', () => {
  const sim = new Simulation(network,trip,plan)
  const timing = simulationTiming(sim)
  const duration = timing.end-timing.scheduledOut
  const list = alternatives(trip,timing,duration)
  expect(list.map(s=>s.train)).toEqual(['L3','L4'])
  expect(list[0].extra).toBe(50)
  expect(list[0].arrival-list[0].departure).toBe(duration)
  expect(alternatives(trip,{...timing,now:list[1].departure},duration)).toEqual([])
  expect(alternatives({...trip,nextServices:[]},timing,duration)).toEqual([])
})
