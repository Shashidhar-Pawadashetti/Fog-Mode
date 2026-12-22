import { useEffect, useRef, useState } from 'react'
import { LngLatBounds, Map, Marker } from 'maplibre-gl'
import { Earth, Maximize, Minus, Plus } from 'lucide-react'
import 'maplibre-gl/dist/maplibre-gl.css'
import { anchors, title, useRail, type Network, type Station } from './rail'
import { customRoute } from './api/contract'
import { stationsFor } from './stationIndex'
import { isMock } from './api/service'
import { Reported } from './sim/Reported'
import { Trains } from './sim/Trains'
import { useJourney } from './journey/store'
import type { LineString } from 'geojson'
import { lineSliceAlong, lineString } from '@turf/turf'
import { style } from './style'

function tripCodes({ trip, view, routeDraft } = useJourney.getState()) {
  const route = trip ? trip.route : routeDraft
  if (!isMock && view === 'journey' && route && customRoute(route))
    return [route.originId, route.interchangeId, route.destinationId]
}

function waypoints(network: Network) {
  const { plan, demo } = useJourney.getState()
  const codes = tripCodes() ?? (!demo && plan ? [plan.origin, plan.via, plan.destination] : anchors)
  return codes.map(c => stationsFor(network).byCode.get(c)).filter((s): s is Station => !!s)
}

function fit(map: Map, network: Network, duration = 550) {
  const bounds = new LngLatBounds()
  const stops = waypoints(network)
  if (useRail.getState().nationwide) {
    bounds.extend([68, 8]).extend([97, 35])
  } else if (tripCodes()) {
    if (!stops.length) return
    stops.forEach(s => bounds.extend(s.point))
  } else network.stations.forEach(s => {
    if (s.km != null && s.km >= stops[0].km! && s.km <= stops.at(-1)!.km!) bounds.extend(s.point)
  })
  const mobile = map.getContainer().clientWidth <= 760
  const short = map.getContainer().clientHeight < 480
  const narrow = map.getContainer().clientWidth < 1080
  const padding = mobile
    ? { top: 86, bottom: short ? 136 : 216, left: isMock ? 38 : 104, right: 64 }
    : { top: 105, bottom: 134, left: useJourney.getState().view === 'journey' ? 432 : 377, right: narrow ? 80 : 136 }
  if (useRail.getState().nationwide) {
    padding.top = mobile ? 60 : 42
    padding.bottom = mobile ? 104 : 90
  }
  map.fitBounds(bounds, { padding, duration, maxZoom: 9 })
}

function pin(map: Map, s: Station, active: boolean, hub: boolean, compact: boolean) {
  const element = document.createElement('div')
  const button = document.createElement('button')
  button.className = 'pin ' + (active ? 'active' : hub ? 'UBL' : compact ? 'endpoint' : s.code)
  button.textContent = compact && !active ? s.code : title(s)
  button.title = s.name
  button.onclick = () => useRail.getState().select(s)
  element.append(button)
  if (hub) {
    const ring = document.createElement('button')
    ring.className = 'hub-ring'
    ring.setAttribute('aria-label',title(s) + ' connection risk')
    ring.onclick = e => { e.stopPropagation(); button.onclick?.(e) }
    element.append(ring)
    if (active) button.classList.add('hub-selected')
  }
  return new Marker({ element }).setLngLat(s.point).addTo(map)
}

export default function RailMap({ network }: { network: Network }) {
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<Map | null>(null)
  const [offline,setOffline]=useState(()=>!navigator.onLine || new URLSearchParams(location.search).has('tracksOnly'))
  useEffect(()=>{
    const fallback=()=>setOffline(true)
    window.addEventListener('offline',fallback)
    return ()=>window.removeEventListener('offline',fallback)
  },[])
  const [ready, setReady] = useState<Map>()
  const [error, setError] = useState('')
  const demo = useJourney(s => !!s.demo)
  const trip = useJourney(s => s.demo ?? s.trip)
  const plan = useJourney(s => s.demo ? undefined : s.plan)
  const [line,setLine] = useState<LineString>()
  useEffect(() => {
    const controller = new AbortController()
    fetch('/data/corridor.geojson', { signal: controller.signal }).then(r => r.json())
      .then(setLine).catch(() => { if (!controller.signal.aborted) setError('Route geometry unavailable') })
    return () => controller.abort()
  }, [])
  const { focus, selected, select, dark, tracks, stations, toggle, nationwide, overview } = useRail()
  const view = useJourney(s => s.view)
  const routeKey = useJourney(s => tripCodes(s)?.join('-'))
  const custom = !!routeKey

  useEffect(() => {
    let map: Map
    try {
      map = new Map({
        container: container.current!, minZoom: 2, maxZoom: 17,
        center: [76,14.5], zoom: 6, attributionControl: false,
        dragRotate: false, pitchWithRotate: false, touchPitch: false,
      })
    } catch {
      setError('WebGL is unavailable. Enable hardware acceleration to view the railway map.')
      return
    }
    mapRef.current = map
    setReady(map)
    map.touchZoomRotate.disableRotation()
    fit(map, network, 0)
    map.on('error', event => {
      if (('sourceId' in event && event.sourceId==='base') || /openfreemap|glyph|failed to fetch|networkerror/i.test(event.error.message)) {
        setOffline(true)
        return
      }
      console.error(event.error)
      setError('Some map layers could not load. Check your connection.')
    })
    map.on('click', e => {
      if (!map.getLayer('dots')) return
      const { x, y } = e.point
      const hits = map.queryRenderedFeatures([[x-8,y-8],[x+8,y+8]], { layers: map.getLayer('labels')?['dots','labels']:['dots'] })
      const station = network.stations.find(s => s.id === hits[0]?.properties.id)
      if (station) select(station)
    })
    map.on('mousemove', 'dots', () => { map.getCanvas().style.cursor = 'pointer' })
    map.on('mouseleave', 'dots', () => { map.getCanvas().style.cursor = '' })
    const resize = () => {
      map.resize()
      if (!useRail.getState().selected) fit(map, network, 0)
    }
    window.addEventListener('resize', resize)
    return () => {
      window.removeEventListener('resize', resize)
      map.remove()
      mapRef.current = null
    }
  }, [network, select])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const spec = style(network, dark, !custom && !nationwide)
    if (plan && line) {
      const path = lineString(line.coordinates)
      const stops = waypoints(network)
      for (const layer of spec.layers) {
        if (layer.id === 'route' && layer.type === 'line') layer.paint = { ...layer.paint, 'line-opacity': .26 }
        if (layer.id === 'glow' && layer.type === 'line') layer.paint = { ...layer.paint, 'line-opacity': .06 }
      }
      for (const i of [0,1]) {
        const id = 'leg-' + i
        spec.sources[id] = { type: 'geojson', tolerance: .1,
          data: lineSliceAlong(path, stops[i].geometryKm!, stops[i+1].geometryKm!) }
        spec.layers.splice(spec.layers.findIndex(layer => layer.id === 'dots'), 0, {
          id, source: id, type: 'line', layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: { 'line-color': (dark ? ['#ffbc67','#9baaff'] : ['#bd5c07','#5457bf'])[i],
            'line-width': ['interpolate',['linear'],['zoom'], 5, 3.5, 10, 5.5, 15, 8] },
        })
      }
    }
    for (const layer of spec.layers) {
      if ((!tracks && ['tracks','national-tracks'].includes(layer.id)) ||
          ((custom || nationwide) && ['glow','route','leg-0','leg-1'].includes(layer.id)) ||
          (!stations && ['dots','labels'].includes(layer.id))) {
        layer.layout = { ...layer.layout, visibility: 'none' }
      }
    }
    spec.sources.uncertainty = { type:'geojson', data:{ type:'FeatureCollection', features:[] }, tolerance:0 }
    spec.layers.splice(spec.layers.findIndex(l => l.id === 'dots'), 0, {
      id:'stale-track', source:'uncertainty', type:'line',
      layout:{ 'line-cap':'round', 'line-join':'round' },
      paint:{ 'line-color':dark ? '#8bd8ff' : '#1065bc', 'line-opacity':.48,
        'line-width':['get','width'], 'line-blur':3 },
    })
    if(offline){
      delete spec.sources.base
      delete spec.glyphs
      spec.layers=spec.layers.filter(l=>l.type!=='symbol' && !('source' in l && l.source==='base'))
    }
    map.setStyle(spec,{diff:false})
  }, [network, dark, tracks, stations, plan, line, custom, nationwide, offline])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const points = nationwide ? [] : waypoints(network)
    const hub = points[1]
    const pins = [...new Set(points)].filter(s => selected?.id !== s.id)
      .map(s => pin(map, s, false, s === hub, custom))
    if (selected) pins.push(pin(map, selected, true, selected === hub, custom))
    return () => pins.forEach(p => p.remove())
  }, [network, selected, plan, demo, routeKey, custom, nationwide])

  useEffect(() => {
    const label = container.current?.querySelector('.hub-selected')
    if (label && trip && trip.pMiss !== null && selected && (isMock || view === 'journey')) label.textContent = title(selected) + ' · P(miss) ' + Math.round(trip.pMiss*100) + '%'
  }, [selected,trip,plan,view])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    if (!selected) return fit(map, network)
    const mobile = map.getContainer().clientWidth <= 760
    map.flyTo({ center: selected.point, zoom: 13, duration: 950,
      offset: mobile ? [0, -55] : [120, 0] })
  }, [network, focus, selected, plan, routeKey])

  return <>
    <div ref={container} data-risk={trip?.riskAvailable === false ? undefined : customRoute(trip?.route) && view === 'corridor' ? undefined : trip?.state} className="absolute inset-0" aria-label="India railway map" />
    {ready && !nationwide && isMock && <Trains key={String(demo)} map={ready} network={network}/>}
    {ready && !nationwide && !isMock && line && trip && (trip.mode === 'simulated' || trip.mode === 'live' && trip.leg1.positionKm !== null) && !customRoute(trip.route) &&
      <Reported key={trip.tripId} map={ready} line={line} trip={trip}
        hub={network.stations.find(s=>s.code==='UBL')?.km ?? trip.interchange.distanceKm}/>}
    {offline && <button className="panel offline-mode" onClick={()=>{setError('');setOffline(false)}}>Tracks only · Retry basemap</button>}
    {error && <div className="map-warning panel" role="alert">{error}</div>}
    <div className="tools grid gap-3 absolute right-5">
      <button className="panel square india" title="Show all India" aria-label="Show all India" aria-pressed={nationwide}
        onClick={() => { overview(); if (window.innerWidth <= 760) useJourney.setState({ collapsed: true }) }}>
        <Earth size={17}/><span>India</span>
      </button>
      <button className="panel square" title={custom ? 'Fit journey' : 'Fit corridor'} aria-label={custom ? 'Fit journey' : 'Fit corridor'} onClick={() => select(null)}><Maximize size={18}/></button>
      <div className="panel">
        <button className="square" aria-label="Zoom in" onClick={() => mapRef.current?.zoomIn()}><Plus size={20}/></button>
        <button className="square" aria-label="Zoom out" onClick={() => mapRef.current?.zoomOut()}><Minus size={20}/></button>
      </div>
    </div>
    <div className="legend panel flex items-center">
      {nationwide ? <span>India</span> : custom ? <span>Trip stops</span> : plan ? <span className="legs"><i/>L1<i/>L2</span> : <span><i className="sample" />Corridor</span>}
      <button onClick={() => toggle('tracks')} aria-pressed={tracks}><i className="sample tracks" />Rail network</button>
      <button onClick={() => toggle('stations')} aria-pressed={stations}><i className="sample stations" />Stations</button>
    </div>
    <div className="credit">
      <a href="/data/credits.html" target="_blank" rel="noreferrer">Station credits</a> · <a href="https://openfreemap.org/">OpenFreeMap</a> · <a href="https://openmaptiles.org/">© OpenMapTiles</a> · <a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a>
    </div>
  </>
}
