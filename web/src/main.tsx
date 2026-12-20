import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { createRoot } from 'react-dom/client'
import Fuse from 'fuse.js'
import { ArrowRight, ArrowRightLeft, ChevronDown, ChevronUp, MapPin, Moon, Route, Search, Sun, TrainFront, X } from 'lucide-react'
import { useJourney } from './journey/store'
import { JourneyPanel } from './journey/JourneyPanel'
import { initial,stop } from './api/watch'
import { Notice } from './journey/Notice'
import { isMock, mockService, tripId } from './api/service'
import { aliases, keyStops, title, useRail, type Network, type Station } from './rail'
import '@fontsource-variable/manrope'
import './app.css'
import './journey/journey.css'
import './sim/fog.css'

const RailMap = lazy(() => import('./RailMap'))

function SearchBox({ network }: { network: Network }) {
  const select = useRail(s => s.select)
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  const index = useMemo(() => new Fuse(network.stations.map(s => ({ ...s, alias: s.name === 'Mysore Junction' ? 'Mysuru MYS' : aliases[s.code] })), {
    keys: ['name','local','code','alias'], threshold: 0.3, ignoreLocation: true,
  }), [network])
  const term = query.trim()
  const results = term
    ? index.search(term, { limit: 7 }).map(r => r.item)
        .sort((a,b) => Number(b.code === term.toUpperCase()) - Number(a.code === term.toUpperCase()))
    : keyStops.slice(0,6).map(code => network.stations.find(s => s.code === code)!)
  function choose(station: Station) {
    select(station)
    setOpen(false)
    setQuery('')
    setActive(0)
  }
  return <div className="search relative" onBlur={e => {
    if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false)
  }}>
    <Search size={18} />
    <input aria-label="Search stations" role="combobox" aria-expanded={open} aria-controls="matches"
      aria-activedescendant={open && results[active] ? 'match-' + active : undefined}
      placeholder="Search station or code" value={query} autoComplete="off"
      onClick={() => setOpen(true)} onFocus={() => setOpen(true)}
      onChange={e => { setQuery(e.target.value); setOpen(true); setActive(0) }}
      onKeyDown={e => {
        if (e.key === 'Escape') { setOpen(false); e.currentTarget.blur() }
        if (!results.length) return
        if (e.key === 'Enter' && open) { choose(results[active]); e.currentTarget.blur() }
        if (['ArrowDown','ArrowUp'].includes(e.key)) {
          e.preventDefault()
          setOpen(true)
          setActive((active + (e.key === 'ArrowDown' ? 1 : -1) + results.length) % results.length)
        }
      }}/>
    {open && <div id="matches" className="matches panel" role="listbox">
      {!results.length && <p className="p-4">No matching station in Karnataka</p>}
      {results.map((s,i) => <button key={s.id} id={'match-' + i} role="option" aria-selected={i === active}
        onMouseDown={e => e.preventDefault()} onClick={() => choose(s)}>
        <MapPin size={15} /><span className="flex-1 text-left">{s.name}</span><small>{s.code}</small>
      </button>)}
    </div>}
  </div>
}

function Corridor({ network }: { network: Network }) {
  const { selected, select } = useRail()
  const [expanded, setExpanded] = useState(false)
  const [all, setAll] = useState(false)
  const stops = network.stations.filter(s => s.km !== undefined).sort((a,b) => a.km! - b.km!)
  const visible = all ? stops : stops.filter(s => keyStops.includes(s.code))
  if (selected) return <aside className="panel detail">
    <button className="square absolute right-2 top-2" aria-label="Close station" onClick={() => select(null)}><X size={18}/></button>
    <div className="eyebrow"><TrainFront size={15}/>{selected.code || 'Rail station'} {selected.code === 'UBL' && '· Interchange'}</div>
    <h2>{selected.name}</h2>
    {selected.local && <p className="sub">{selected.local}</p>}
    <p className="mt-3 text-sm">{selected.km != null ? selected.km.toFixed(1) + ' km from Belagavi' : 'Outside this corridor'}</p>
    <button className="back" onClick={() => select(null)}>View full corridor <ArrowRight size={15}/></button>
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
  const loading = useJourney(s => s.loading)
  const view = useJourney(s => s.view)
  const station = useRail(s => s.selected)
  const feed = loading ? 'Connecting' : !trip ? 'Plan a trip' : isMock || trip.mode === 'simulated' ? 'Simulated' : 'Live'
  useEffect(() => {
    fetch('/data/stations.json').then(r => {
      if (!r.ok) throw Error('Station data unavailable')
      return r.json()
    }).then(data => {
      if (!data.stations?.length) throw Error('No stations')
      setNetwork(data)
    }).catch(() => setFailed(true))
    if(isMock) void useJourney.getState().load()
    else {void initial();return stop}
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
      {network && <SearchBox network={network}/>}
      <div className="flex items-center gap-4">
        <span className="feed">{feed}</span>
        <button className="square theme" aria-label={dark ? 'Light mode' : 'Dark mode'} onClick={() => toggle('dark')}>
          {dark ? <Sun size={19}/> : <Moon size={19}/>}
        </button>
      </div>
    </header>
    <main className="relative flex-1 min-h-0">
      {!isMock && <Notice/>}
      {network ? <>
        <Suspense fallback={<div className="loading">Loading map…</div>}><RailMap network={network}/></Suspense>
        {demo ? null : view === 'corridor' || station ? <Corridor network={network}/> : <JourneyPanel network={network}/>}
      </> : <div className="loading">{failed ? <>Station data unavailable. <button onClick={() => location.reload()}>Retry</button></> : 'Loading Karnataka railways…'}</div>}
    </main>
  </div>
}

createRoot(document.getElementById('root')!).render(<App/>)
