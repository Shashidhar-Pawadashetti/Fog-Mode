import { Marker, type GeoJSONSource, type Map } from 'maplibre-gl'
import { useEffect } from 'react'
import { coneData } from './fog'
import type { Track } from './track'
import type { Simulation } from './simulation'

export function useUncertainty(map: Map, sim: Simulation, track: Track) {
  useEffect(() => {
    let dirty = false
    let last = ''
    const pins: (Marker | undefined)[] = []
    function update() {
      const source = map.getSource<GeoJSONSource>('uncertainty')
      const key = sim.trains.map(t => t.frozen ? t.observed.lastReportEpoch : '').join('/')
      const frozen = key !== '/'
      if (!frozen && !dirty) return
      const stamp = key + sim.elapsed
      if (stamp === last) return
      sim.trains.forEach((t,i) => {
        if (t.frozen && !pins[i]) {
          const el = document.createElement('div')
          el.className = 'last-fix'
          el.title = t.run.id + ' · Last confirmed simulation report'
          el.setAttribute('aria-label',el.title)
          pins[i] = new Marker({element:el}).setLngLat(track.at(t.observed.positionKm)).addTo(map)
        } else if (!t.frozen && pins[i]) {
          pins[i]?.remove()
          pins[i] = undefined
        }
      })
      if (!source) return
      source.setData(coneData(sim,track))
      dirty = frozen
      last = stamp
    }
    function reload() { last = ''; update() }
    map.on('style.load',reload)
    const timer = setInterval(update, 250)
    return () => {
      map.off('style.load',reload)
      clearInterval(timer)
      pins.forEach(p => p?.remove())
      if (dirty) map.getSource<GeoJSONSource>('uncertainty')?.setData({type:'FeatureCollection',features:[]})
    }
  }, [map,sim,track])
}
