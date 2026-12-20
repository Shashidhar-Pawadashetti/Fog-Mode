import { lazy, Suspense, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { StationSearch } from './StationSearch'
import { ArrowRight, ArrowRightLeft, ChevronDown, ChevronUp, Moon, Route, Sun, TrainFront, X } from 'lucide-react'
import { useJourney } from './journey/store'
import { JourneyPanel } from './journey/JourneyPanel'
import { apiControls, isMock, mockService, sourceLabel, tripId } from './api/service'
import { keyStops, title, useRail, type Network } from './rail'
import { initial,stop } from './api/watch'
import { Notice } from './journey/Notice'
import '@fontsource-variable/manrope'
import './app.css'
import './journey/journey.css'
import './sim/fog.css'

const RailMap = lazy(() => import('./RailMap'))

function Corridor({ network }: { network: Network }) {
  const { selected, select } = useRail()
  const choose = useJourney(s => s.chooseStation)
  const view = useJourney(s => s.view)
  const hub = useJourney(s => s.routeDraft?.interchangeId ?? s.trip?.route?.interchangeId ?? 'UBL')
  const [expanded, setExpanded] = useState(false)
  const [all, setAll] = useState(false)
  const stops = network.stations.filter(s => s.km !== undefined).sort((a,b) => a.km! - b.km!)
  const visible = all ? stops : stops.filter(s => keyStops.includes(s.code))
  if (selected) return <aside className="panel detail">
    <button className="square absolute right-2 top-2" aria-label="Close station" onClick={() => select(null)}><X size={18}/></button>
    <div className="eyebrow"><TrainFront size={15}/>{selected.code || 'Rail station'} {selected.code === hub && '· Interchange'}</div>
    <h2>{selected.name}</h2>
    <p className="sub">{[selected.district, selected.state, selected.zone].filter(Boolean).join(' · ')}</p>
    {selected.local && <p className="sub">{selected.local}</p>}
    <p className="mt-3 text-sm">{selected.km != null ? selected.km.toFixed(1) + ' km from Belagavi' : 'Outside the Karnataka demo corridor'}</p>
    {apiControls && <div className="station-actions" role="group" aria-label="Use station in a new connection">
      <button onClick={() => choose('originId', selected.code)}>From here</button>
      <button onClick={() => choose('interchangeId', selected.code)}>Change here</button>
      <button onClick={() => choose('destinationId', selected.code)}>To here</button>
    </div>}
    <button className="back" onClick={() => select(null)}>Back to {view} <ArrowRight size={15}/></button>
  </aside>
  return <aside className={'panel corridor ' + (expanded ? 'expanded' : '')}>
    <div className="intro">
      <div className="eyebrow"><Route size={16} /> Karnataka corridor</div>
      <h2 className="flex items-center gap-2">Belagavi <ArrowRight size={19}/> Bengaluru</h2>
      <div className="sub">{network.totalKm.toFixed(1)} km <b>·</b> {stops.length} stations <b>·</b> 1 interchange</div>
      <button className="expand square" aria-expanded={expanded} aria-label="Toggle corridor stations"
        onClick={() => setExpanded(!expanded)}>{expanded ? <ChevronDown/> : <ChevronUp/>}</button>
    </div>
    <div className="timeline">
      {visible.map(s => <button key={s.id} className={'stop ' + s.code} onClick={() => select(s)}>
        <span className="node">{s.code === 'UBL' && <ArrowRightLeft size={13}/>}</span>
        <span className="truncate text-left flex-1">{title(s)} <small>{s.code}</small>
          {s.code === 'UBL' && <em>Interchange</em>}</span>
        <span className="distance">{s.km!.toFixed(s.km ? 1 : 0)} km</span>
      </button>)}
    </div>
    <button className="show-all" onClick={() => setAll(!all)}>
      {all ? 'Show key stations' : 'View all ' + stops.length + ' stations'} {all ? <ChevronUp size={15}/> : <ChevronDown size={15}/>}
    </button>
  </aside>
}

function App() {
  const { dark, toggle } = useRail()
  const [network, setNetwork] = useState<Network>()
  const [failed, setFailed] = useState(false)
  const trip = useJourney(s => s.trip)
  const demo = useJourney(s => !!s.demo)
  const view = useJourney(s => s.view)
  const station = useRail(s => s.selected)
  useEffect(() => {
    fetch('/data/stations.json').then(r => {
      if (!r.ok) throw Error('Station data unavailable')
      return r.json()
    }).then(data => {
      if (!data.stations?.length) throw Error('No stations')
      setNetwork(data)
    }).catch(() => setFailed(true))
    if (isMock) {
      void useJourney.getState().load()
      return
    }
    void initial()
    return stop
  }, [])
  return <div className="app" data-theme={dark ? 'dark' : 'light'}>
    <header className="flex items-center justify-between">
      <h1 className="flex items-center gap-2.5"><span className="brand"><TrainFront size={23}/></span>Fog Mode</h1>
      <nav aria-label="Panel">
        {(['journey','corridor'] as const).map(v => <button key={v} aria-pressed={!demo && view === v}
          onClick={() => {
            useRail.getState().select(null)
            useJourney.setState({ view: v, collapsed: false, demo: undefined, active: null })
          }}>{v === 'journey' ? 'Journey' : 'Corridor'}</button>)}
        {isMock && trip && <button aria-pressed={demo} onClick={async () => {
          const snapshot = await mockService('CLEAR').getState(tripId)
          useJourney.setState({ demo:snapshot, active:null, reverse:false })
          useRail.getState().select(null)
        }}>Demo</button>}
      </nav>
      {network && <StationSearch network={network} label="Search stations" onSelect={useRail.getState().select}/>}
      <div className="flex items-center gap-4">
        <span className="feed">Source: {sourceLabel}{trip && <> · {trip.mode === 'replay' ? 'Synthetic replay' : trip.mode === 'hybrid' ? 'What-if (simulated overlay)' : trip.mode === 'live' ? 'Live data' : 'Simulated'}</>}</span>
        <button className="square theme" aria-label={dark ? 'Light mode' : 'Dark mode'} onClick={() => toggle('dark')}>
          {dark ? <Sun size={19}/> : <Moon size={19}/>}
        </button>
      </div>
    </header>
    <main className="relative flex-1 min-h-0">
      {!isMock && <Notice/>}
      {network ? <>
        <Suspense fallback={<div className="loading">Loading map…</div>}><RailMap network={network}/></Suspense>
        {!demo && (view === 'corridor' || station) && <Corridor network={network}/>}
        {!demo && view === 'journey' && <div hidden={!!station}><JourneyPanel network={network}/></div>}
      </> : <div className="loading">{failed ? <>Station data unavailable. <button onClick={() => location.reload()}>Retry</button></> : 'Loading India stations…'}</div>}
    </main>
  </div>
}

createRoot(document.getElementById('root')!).render(<App/>)
