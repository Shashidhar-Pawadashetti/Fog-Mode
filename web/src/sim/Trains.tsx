import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Marker, type Map } from 'maplibre-gl'
import { ArrowRightLeft, Crosshair, Pause, Play, Radio, WifiOff, RotateCcw, SkipForward, TrainFront, X } from 'lucide-react'
import { mockService, tripId } from '../api/service'
import { useJourney } from '../journey/store'
import { simulationTiming, time } from '../journey/plan'
import { useRail, type Network } from '../rail'
import { Track, turn } from './track'
import { delay, eta } from './motion'
import { rates, Simulation } from './simulation'
import { Demo } from './Demo'
import { age, freshness } from './fog'
import { useUncertainty } from './uncertainty'
import './trains.css'


const duration = (s: number) => Math.floor(s / 60) + 'm ' + Math.floor(s % 60) + 's'

interface Scene {
  sim: Simulation
  track: Track
  markers: Marker[]
}

export function Trains({ map, network }: { map: Map, network: Network }) {
  const trip = useJourney(s => s.trip)
  const demo = useJourney(s => !!s.demo)
  const plan = useJourney(s => s.demo ? undefined : s.plan)
  const [scene, setScene] = useState<Scene>()
  const [error, setError] = useState(false)
  useEffect(() => {
    if (!trip) return
    setError(false)
    setScene(undefined)
    const controller = new AbortController()
    const markers: Marker[] = []
    const signal = controller.signal
    Promise.all([fetch('/data/corridor.geojson', { signal }).then(r => r.json()),
      demo ? mockService('CLEAR').getState(tripId) : trip,
    ]).then(([line,source]) => {
      if (signal.aborted) return
      const track = new Track(line, network)
      const sim = new Simulation(network, source, plan)
      for (const train of sim.trains) {
        const element = document.createElement('div')
        element.className = 'vehicle'
        element.addEventListener('click', e => e.stopPropagation(), { signal })
        markers.push(new Marker({ element, subpixelPositioning: true })
          .setLngLat(track.at(train.positionKm)).addTo(map))
      }
      setScene({ sim, track, markers })
    }).catch(() => { if (!signal.aborted) setError(true) })
    return () => {
      controller.abort()
      for (const marker of markers) marker.remove()
    }
  }, [map, network, trip, plan, demo])
  if (error) return <div className="panel map-warning">Train simulation unavailable</div>
  return scene && <Playback key={String(demo)} map={map} scene={scene} demo={demo}/>
}

function networkAnchors(sim: Simulation) {
  return sim.trains.flatMap(t => [t.run.stops[0].km, t.run.stops.at(-1)!.km])
}

function Playback({ map, scene, demo }: { map: Map, scene: Scene, demo: boolean }) {
  const [revision, setRevision] = useState(0)
  const { sim, markers, track } = scene
  useUncertainty(map,sim,track)
  const selected = useJourney(s => s.active)
  const setSelected = useJourney(s => s.showTrain)
  const clock = (s: number) => time(sim.epoch + s,true)
  const [follow, setFollow] = useState<number | null>(null)
  const [minutes, setMinutes] = useState('5')
  const [, redraw] = useState(0)
  const tracking = useRef<number | null>(null)
  const refresh = () => {
    if (sim.plan) useJourney.setState({ timing: simulationTiming(sim), reverse: sim.reverse })
    redraw(n => n + 1)
  }
  const station = useRail(s => s.selected)
  const focus = useRail(s => s.focus)

  function stopFollowing() {
    if (tracking.current != null) {
      map.stop()
      map.setPadding({ top: 0, bottom: 0, left: 0, right: 0 })
    }
    tracking.current = null
    setFollow(null)
  }

  function select(index: number | null) {
    stopFollowing()
    if (index != null && useRail.getState().selected) useRail.setState({ selected: null })
    if (index != null && window.matchMedia('(max-width: 760px)').matches) {
      const pos = markers[index].getLngLat()
      const h = map.getContainer().clientHeight
      if (map.project(pos).y > h * .4) map.easeTo({ center: pos, offset: [0, -h * .28], duration: 400 })
    }
    setSelected(index)
  }

  useEffect(() => {
    if (tracking.current !== selected) stopFollowing()
  }, [selected])

  useEffect(() => {
    stopFollowing()
    setSelected(null)
  }, [focus])

  useEffect(() => {
    refresh()
    const interrupt = () => stopFollowing()
    map.on('dragstart', interrupt)
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { interrupt(); setSelected(null) }
    }
    window.addEventListener('keydown', onKey)
    let last = performance.now(), updated = last, frame = 0
    const angles = [NaN, NaN], positions = [NaN, NaN], targets = [0, 0]
    const anchorPoints = networkAnchors(sim)
    let zoom = NaN, reverse = sim.reverse
    let wasPlaying = sim.playing
    function animate(now: number) {
      const dt = Math.max(0, (now-last)/1000)
      last = now
      if (sim.playing) sim.tick(dt)
      for (const [i, train] of sim.trains.entries()) {
        const km = train.positionKm
        const marker = markers[i]
        if (km !== positions[i] || zoom !== map.getZoom() || sim.reverse !== reverse) {
          const point = track.at(km)
          marker.setLngLat(point)
          positions[i] = km
          targets[i] = track.heading(km, train.run.direction)
          const pixelsPerKm = 512 * 2**map.getZoom() / 38800
          const nearStation = anchorPoints.some(k => Math.abs(km-k)*pixelsPerKm < 34)
          marker.getElement().classList.toggle('on-line', !nearStation)
          marker.getElement().classList.toggle('label-left', km > track.length - 45)
        }
        const target = targets[i]
        const angle = Number.isFinite(angles[i]) ? turn(angles[i], target, dt) : target
        if (!Number.isFinite(angles[i]) || Math.abs(angle - angles[i]) > .001) {
          marker.getElement().style.setProperty('--heading', angle + 'deg')
          angles[i] = angle
        }
        if (tracking.current === i && !map.isMoving() && !map.isZooming()) {
          const point = marker.getLngLat()
          if (map.getCenter().distanceTo(point) > .5) map.setCenter(point)
        }
      }
      reverse = sim.reverse
      zoom = map.getZoom()
      if ((sim.playing && now - updated >= 200) || wasPlaying !== sim.playing) {
        updated = now
        refresh()
      }
      wasPlaying = sim.playing
      frame = requestAnimationFrame(animate)
    }
    frame = requestAnimationFrame(animate)
    return () => {
      if (tracking.current != null) {
        map.stop()
        map.setPadding({ top: 0, bottom: 0, left: 0, right: 0 })
      }
      cancelAnimationFrame(frame)
      map.off('dragstart', interrupt)
      window.removeEventListener('keydown', onKey)
    }
  }, [scene, map, sim, track, markers])

  function reset(reverse = false) {
    select(null)
    if (demo && !reverse) setRevision(n => n+1)
    sim.reset(reverse)
    setMinutes('5')
    useRail.getState().select(null)
    refresh()
  }

  function followTrain(i: number) {
    if (follow === i) { stopFollowing(); return }
    tracking.current = i
    setFollow(i)
    const mobile = map.getContainer().clientWidth <= 760
    const bottom = mobile ? Math.min(410, map.getContainer().clientHeight * .6) : 0
    const right = !mobile && map.getContainer().clientWidth <= 900 ? 270 : 0
    map.flyTo({ padding: { top: 0, left: 0, right, bottom }, center: markers[i].getLngLat(), zoom: 12, duration: 850 })
  }

  const i = selected ?? 0
  const train = sim.trains[i]
  const { run, estimate: m, observed } = train
  const now = sim.elapsed
  const late = delay(run, m, now)
  const waiting = now < m.leaveAt
  const holding = m.holdUntil > now
  const finished = m.arrivedAt != null
  const status = finished ? 'Arrived' : holding && !m.speed ? 'Held' : waiting ? (m.next === 1 ? 'Scheduled' : 'At station') : holding ? 'Braking' : 'En route'
  const report = observed.lastReportEpoch - sim.epoch
  const stop = run.stops[m.next]
  const canInject = Number.isInteger(+minutes) && +minutes > 0 && +minutes <= 120

  return <>
    {demo && <Demo key={revision} map={map} sim={sim} track={track} refresh={refresh}/>}
    {sim.trains.map((t, n) => createPortal(
      <button className={'train-pin train-' + n} aria-pressed={selected === n}
        data-frozen={t.frozen} aria-label={'Train ' + t.run.id + ' ' + t.run.name} onClick={() => select(n)}>
        <span className="train-symbol"><TrainFront size={16}/><i/></span>
        <span className="train-label"><strong>{t.run.id}</strong>{t.run.name}{t.frozen && <small>Simulated estimate</small>}</span>
      </button>, markers[n].getElement(), t.run.id))}
    {selected != null && !station && <section className={'panel train-card train-' + i} aria-label="Train information">
      <div className="flex items-center gap-3">
        <span className="badge"><TrainFront size={20}/></span>
        <div className="flex-1">
          <h3>{run.id} · {run.name}</h3>
          <p className="sub">{run.stops[0].name} → {run.stops.at(-1)!.name}</p>
        </div>
        <button className="square" aria-label="Close train" onClick={() => select(null)}><X size={17}/></button>
      </div>
      <div className="stats">
        <div><small>{status}</small><strong>{Math.round(m.speed*3.6)} km/h</strong></div>
        <div><small>Delay</small><strong>{late >= 1 ? '+' + duration(Math.ceil(late)) : 'On time'}</strong></div>
        <div><small>{finished ? 'Terminus' : 'Next stop'}</small><strong>{stop.name}</strong></div>
        <div><small>{finished ? 'Arrived' : 'ETA'} · Sim</small><strong>{clock(eta(run,m,now))}</strong></div>
      </div>
      {(waiting || holding) && !finished && <p className="sub">Departs {waiting ? run.stops[m.next-1].name : 'after hold'} at {clock(Math.max(m.holdUntil,m.leaveAt))}</p>}
      <button className="follow" aria-pressed={follow === i} onClick={() => followTrain(i)}>
        <Crosshair size={16}/>{follow === i ? 'Stop following' : 'Follow train'}
      </button>
      <div className="telemetry-state" data-frozen={train.frozen}>
        {freshness(age(sim,train), train.frozen)} · {Math.floor(age(sim,train))}s ago
      </div>
      <div className="observations">
        <span>{train.frozen ? 'Reports frozen' : 'Last report'} · {clock(report)}</span>
        <strong>{observed.positionKm.toFixed(2)} km</strong>
        <span>Simulated estimate</span><strong>{m.positionKm.toFixed(2)} km</strong>
      </div>
      <label className="limit">Speed limit
        <input type="range" min="30" max="130" step="5" value={train.actual.limit} disabled={finished}
          onChange={e => { sim.limit(i, +e.target.value); refresh() }} />
        <span>{train.actual.limit} km/h</span>
      </label>
      <div className="flex gap-2 items-center">
        <label className="minutes"><input type="number" aria-label="Delay minutes" min="1" max="120" value={minutes}
          onChange={e => setMinutes(e.target.value)}/> min</label>
        <button className="action flex-1" disabled={!canInject || train.actual.arrivedAt != null} onClick={() => {
          sim.inject(i, { tripId, addMinutes: +minutes }); refresh()
        }}>Inject delay</button>
      </div>
      <button className="action w-full mt-2" onClick={() => {
        sim.freeze(i, { tripId, freeze: !train.frozen }); refresh()
      }}>{train.frozen ? <Radio size={16}/> : <WifiOff size={16}/>}{train.frozen ? 'Resume telemetry' : 'Freeze telemetry'}</button>
    </section>}
    <section className="playback panel" aria-label="Simulation controls">
      <div className="simulation-time"><small>SIM · IST</small><strong>{clock(now)}</strong></div>
      <button className="play" aria-label={sim.playing ? 'Pause simulation' : 'Play simulation'} onClick={() => {
        if (sim.complete) sim.reset(sim.reverse)
        sim.playing = !sim.playing; refresh()
      }}>{sim.playing ? <Pause size={17} fill="currentColor"/> : <Play size={17} fill="currentColor"/>}</button>
      <button title="Reset simulation" aria-label="Reset simulation" onClick={() => reset()}><RotateCcw size={17}/></button>
      <div className="rates">{rates.map(rate => <button key={rate} aria-pressed={sim.rate === rate}
        onClick={() => { sim.rate = rate; refresh() }}>{rate}×</button>)}</div>
      <button title="Skip to connecting departure" aria-label="Skip to connecting departure" disabled={now >= sim.departure}
        onClick={() => { sim.advance(sim.departure - now); refresh() }}><SkipForward size={17}/></button>
      <button title="Restart in opposite direction" aria-label="Restart in opposite direction" aria-pressed={sim.reverse}
        onClick={() => reset(!sim.reverse)}><ArrowRightLeft size={17}/></button>
      <div className="train-picker">
        {sim.trains.map((t,n) => <button className={'train-' + n} key={t.run.id} aria-pressed={selected === n}
          title={t.run.name} onClick={() => select(n)}>{t.run.id}</button>)}
      </div>
    </section>
  </>
}
