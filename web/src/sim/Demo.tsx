import { useEffect, useRef, useState } from 'react'
import { Play, Radio, RotateCcw, WifiOff, X } from 'lucide-react'
import type { Map } from 'maplibre-gl'
import { mockService, tripId } from '../api/service'
import type { RiskState } from '../api/contract'
import { useJourney } from '../journey/store'
import { useRail } from '../rail'
import { Risk } from '../journey/JourneyPanel'
import { simulationTiming, time } from '../journey/plan'
import type { Simulation } from './simulation'
import type { Track } from './track'
import { age, freshness, sequence } from './fog'

const stages = ['Normal operation','Telemetry frozen','Uncertainty expanding','Delay injected','Delay increased','Later services','Reports resumed']

export function Demo({ sim, map, track, refresh }: {
  sim: Simulation; map: Map; track: Track; refresh: () => void
}) {
  const trip = useJourney(s => s.demo)!
  const [stage,setStage] = useState(0)
  const [running,setRunning] = useState(false)
  const [later,setLater] = useState(false)
  const timers = useRef<number[]>([])
  const version = useRef(0)
  const train = sim.trains[0]
  const seconds = Math.floor(age(sim,train))
  const report = time(train.observed.lastReportEpoch,true)

  function cancel() {
    timers.current.forEach(window.clearTimeout)
    timers.current = []
    version.current++
  }
  function stop() { cancel(); setRunning(false) }

  async function snapshot(state: RiskState) {
    const n = version.current
    const demo = await mockService(state).getState(tripId)
    if (n === version.current && useJourney.getState().demo) useJourney.setState({demo})
  }

  function frameRoute() {
    const mobile = map.getContainer().clientWidth <= 760
    const a = track.at(80), b = track.at(146)
    map.fitBounds([a,b], { padding:mobile
      ? { left:48, right:95, top: Math.min(278,map.getContainer().clientHeight*.45), bottom:120 }
      : { left:405, right:210, top:150, bottom:170 }, duration:700, maxZoom:11 })
  }

  function reset(play: boolean) {
    stop()
    sim.reset()
    sim.advance(sim.trains[0].run.stops.at(-1)!.arrival - 2400)
    sim.playing = play
    useJourney.setState({active:null})
    useRail.setState({ selected:null })
    setStage(0)
    setLater(false)
    void snapshot('CLEAR')
    frameRoute()
    refresh()
  }

  function freeze(value: boolean) {
    sim.freeze(0, {tripId,freeze:value})
    refresh()
  }

  function inject(addMinutes: number) {
    sim.inject(0, {tripId, addMinutes})
    refresh()
  }

  function play() {
    reset(true)
    setRunning(true)
    timers.current = sequence.slice(1).map((at,i) => window.setTimeout(() => {
      setStage(i+1)
      if (at === 10) freeze(true)
      // The track envelope grows continuously with the simulation clock.
      if (at === 20) frameRoute()
      // Scripted examples only. Manual changes to train timing never classify risk.
      if (at === 30) { inject(18); void snapshot('AMBER') }
      if (at === 45) { inject(19); void snapshot('RED') }
      if (at === 55) setLater(true)
      if (at === 65) { freeze(false); setRunning(false) }
    }, at*1000))
  }

  useEffect(() => {
    // Map fitting for the ordinary corridor finishes in the parent's effect.
    const frame = requestAnimationFrame(() => reset(true))
    const manual = (e: Event) => {
      if ((e.target as Element).closest('.playback button,.train-card .action,.train-card input')) stop()
    }
    document.addEventListener('click',manual,true)
    return () => {
      cancelAnimationFrame(frame)
      cancel()
      document.removeEventListener('click',manual,true)
    }
  }, [sim])

  function exit() {
    stop()
    useJourney.setState({demo:undefined,active:null})
    useRail.getState().select(null)
  }

  const timing = simulationTiming(sim)
  return <section className="panel demo" aria-label="Demo mode" data-running={running} data-stage={sequence[stage]}>
    <div className="demo-title"><span>Offline example</span><small>{running ? sequence[stage]+'s · ' : ''}{stages[stage]}</small>
      <button aria-label="Exit demo" onClick={exit}><X size={16}/></button></div>
    <Risk trip={trip} compact/>
    <div className="demo-report" data-frozen={train.frozen}>
      <strong>{freshness(seconds,train.frozen)}</strong>
      <span>L1 · {report} · {seconds}s ago</span>
    </div>
    {train.frozen && <p className="cone-note">● Last report · Faded train and track glow show a simulated estimate. Range is illustrative.</p>}
    {later && <div className="backup" aria-label="Alternative services">
      <b>Hubballi → Bengaluru · Simulated</b>
      {trip.nextServices.map(s => <span key={s.train}>{s.train} · {time(timing.scheduledOut + s.depEpoch - trip.leg2.depEpoch)} · PL {s.platform}</span>)}
    </div>}
    <div className="demo-actions">
      <button onClick={() => reset(true)}>Normal operation</button>
      <button onClick={() => { stop(); inject(18); setStage(3) }}>Inject delay</button>
      <button onClick={() => { stop(); freeze(!train.frozen); setStage(train.frozen ? 1 : 6) }}>
        {train.frozen ? <Radio size={14}/> : <WifiOff size={14}/>}{train.frozen ? 'Resume telemetry' : 'Freeze telemetry'}</button>
      <button onClick={() => reset(false)}><RotateCcw size={13}/>Reset scenario</button>
    </div>
    {!running && <label className="scenario">Risk example
      <select value={trip.state} onChange={e => {
        const state = e.target.value as RiskState
        void snapshot(state)
        setLater(state === 'RED')
      }}>
        <option value="CLEAR">Clear</option><option value="AMBER">Amber</option><option value="RED">Red</option>
      </select>
    </label>}
    <button className="demo-play" onClick={running ? stop : play}><Play size={14}/>{running ? 'Stop automated demo' : 'Run automated demo · 65s'}</button>
  </section>
}
