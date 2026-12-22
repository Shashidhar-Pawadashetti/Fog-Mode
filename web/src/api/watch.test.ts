import { it,expect,vi,afterEach } from 'vitest'
import { command,follow,refresh,stop,useWatch } from './watch'
import { trips,TripApiError } from './service'
import { useJourney } from '../journey/store'
import { record,thresholds,type Trace } from './watch'
import { tripSchema } from './contract'
import clear from '../../mocks/clear.json'
import { positions,spread } from '../sim/projection'
import { Track } from '../sim/track'
const t=tripSchema.parse(clear)
it('tracks first observations independently with strict greater-than rule',()=>{
  const first=record({samples:[]},{...t,leg1:{...t.leg1,delayMin:10}},'normal',1)
  expect(first.baseline).toBeUndefined()
  const second=record(first,{...t,state:'AMBER',leg1:{...t.leg1,delayMin:11}},'normal',2)
  expect(second.notice?.state).toBe('AMBER')
  expect(second.baseline).toBe(2)
  const same=record({...second,notice:undefined},{...t,state:'AMBER'},'normal',3)
  expect(same.notice).toBeUndefined()
  const red=record(same,{...t,state:'RED'},'normal',4)
  expect(red.notice?.state).toBe('RED')
  expect(red.fog).toBe(2)
  const eased=record(red,{...t,state:'AMBER'},'normal',5)
  expect(eased.notice).toMatchObject({ previousState:'RED', state:'AMBER' })
  const clear=record(eased,t,'normal',6)
  expect(clear.notice).toMatchObject({ previousState:'AMBER', state:'CLEAR' })
  expect(record({...clear,notice:undefined},t,'normal',7).notice).toBeUndefined()
  expect(record(red,t,'normal').notice?.previousState).toBe('RED')
  expect(record({samples:[]},t,'normal').notice).toBeUndefined()
})
it('bounds history and respects profile thresholds',()=>{
  let s:Trace={samples:[]}
  for(let i=1;i<=150;i++)s=record(s,{...t,leg1:{...t.leg1,delayMin:20}},'step-free',i)
  expect(s.samples).toHaveLength(120)
  expect(s.baseline).toBeUndefined()
  expect(thresholds).toEqual({normal:[25,60],luggage:[22,55],'step-free':[20,50]})
})
it('maps legacy seed distances and preserves OSM coordinates',()=>{
  const legacy={...t,interchange:{...t.interchange,distanceKm:71},leg1:{...t.leg1,positionKm:35.5},leg2:{...t.leg2,positionKm:71}}
  expect(positions(legacy,142.107,611.694)).toEqual([71.0535,142.107])
  expect(positions({...legacy,interchange:{...t.interchange,distanceKm:142.107}},142.107,611.694)[0]).toBe(35.5)
})
it('grows uncertainty on the track, clears fresh readings and caps at the hub',()=>{
  const track=new Track({type:'LineString',coordinates:[[0,0],[1,0],[2,0]]})
  const sample={...t,leg1:{...t.leg1,positionKm:0}}
  expect(spread({...sample,dataAgeMin:0},100,track).features).toHaveLength(0)
  const path=spread({...sample,dataAgeMin:120},100,track)
  expect(path.features.at(-1)?.geometry.coordinates.at(-1)).toEqual(track.at(100))
})

afterEach(() => {
  stop()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

it.each([401, 403, 404])('clears inaccessible trips and stops polling after HTTP %i', async status => {
  vi.useFakeTimers()
  const read = vi.spyOn(trips, 'getState').mockRejectedValue(new TripApiError(status))
  follow({ ...t, riderProfile: 'luggage' })
  expect(useJourney.getState().rider).toBe('luggage')
  await refresh()
  expect(useJourney.getState().trip).toBeUndefined()
  expect(useWatch.getState().trace.samples).toHaveLength(0)
  expect(useWatch.getState().problem).toContain('access lost')
  await vi.advanceTimersByTimeAsync(10000)
  expect(read).toHaveBeenCalledTimes(1)
})

it('keeps the last snapshot during transient errors and recovers', async () => {
  vi.useFakeTimers()
  vi.spyOn(trips, 'getState').mockRejectedValueOnce(new TripApiError(503)).mockResolvedValue(t)
  follow(t)
  await refresh()
  expect(useJourney.getState().trip).toEqual(t)
  expect(useWatch.getState().problem).toContain('last reading')
  await vi.advanceTimersByTimeAsync(4000)
  expect(useWatch.getState().problem).toBe('')
})

it('shows an immediate Red warning when the first inbound report arrives before the onward train starts', () => {
  const pending = tripSchema.parse({ ...t, mode: 'live', source: 'live', riskAvailable: false, pMiss: null })
  const initial = record({ samples: [] }, pending, 'normal')
  expect(initial.samples).toHaveLength(0)
  const red = tripSchema.parse({ ...t, mode: 'live', source: 'live', riskAvailable: true, state: 'RED', pMiss: 1,
    leg2: { ...t.leg2, departureAssumed: true, delayMin: 0, assumptionReason: 'not_started' } })
  const alerted = record(initial, red, 'normal')
  expect(alerted.notice?.state).toBe('RED')
  expect(alerted.notice?.leg2).toMatchObject({ departureAssumed: true, delayMin: 0, assumptionReason: 'not_started' })
  const outage = record(alerted, pending, 'normal')
  expect(outage.notice).toBeUndefined()
  expect(record(outage, red, 'normal').notice).toBeUndefined()
})

it('sends L2 delay, toggles patchy independently of freeze, syncs simulation state and resets', async () => {
  vi.useFakeTimers()
  const simSpy = vi.spyOn(trips, 'simulate').mockResolvedValue()
  const readSpy = vi.spyOn(trips, 'getState')
    .mockResolvedValueOnce({ ...t, simulation: { frozen: false, patchy: true } })
    .mockResolvedValueOnce({ ...t, simulation: { frozen: true, patchy: true } })
    .mockResolvedValueOnce({ ...t, leg2: { ...t.leg2, delayMin: 15 }, simulation: { frozen: true, patchy: true } })
    .mockResolvedValueOnce({ ...t, leg2: { ...t.leg2, delayMin: 0 }, simulation: { frozen: false, patchy: false } })
  follow({ ...t, simulation: { frozen: false, patchy: false } })
  await command('patchy')
  expect(simSpy).toHaveBeenNthCalledWith(1, 'freeze', { tripId: t.tripId, freeze: false, patchy: true })
  expect(useWatch.getState()).toMatchObject({ frozen: false, patchy: true })
  await command('freeze')
  expect(simSpy).toHaveBeenNthCalledWith(2, 'freeze', { tripId: t.tripId, freeze: true })
  expect(useWatch.getState()).toMatchObject({ frozen: true, patchy: true })
  await command('delay', 15, 'L2')
  expect(simSpy).toHaveBeenNthCalledWith(3, 'delay', { tripId: t.tripId, addMinutes: 15, leg: 'L2' })
  await command('reset')
  expect(simSpy).toHaveBeenNthCalledWith(4, 'reset', { tripId: t.tripId })
  expect(useWatch.getState()).toMatchObject({ frozen: false, patchy: false })
  expect(readSpy).toHaveBeenCalledTimes(4)
})
