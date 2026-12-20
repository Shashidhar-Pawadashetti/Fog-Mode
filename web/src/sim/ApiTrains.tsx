import { useEffect } from 'react'
import { Marker, type Map, type GeoJSONSource } from 'maplibre-gl'
import type { FeatureCollection, LineString } from 'geojson'
import type { Network } from '../rail'
import type { TripState } from '../api/contract'
import { Track } from './track'
import './trains.css'

// Backend snapshots are authoritative. No fabricated second-leg live telemetry.
export function ApiTrains({ map, network, line, trip }: { map: Map; network: Network; line: LineString; trip: TripState }) {
  useEffect(() => {
    if (trip.mode !== 'simulated') return
    const track = new Track(line, network)
    const hub = network.stations.find(s => s.code === 'UBL')?.km
    if (hub == null || trip.interchange.distanceKm !== hub) return
    const markers = [trip.leg1, trip.leg2].map((leg, index) => {
      const node = document.createElement('div')
      const reported = index === 0 && trip.leg1.positionIsLive
      node.className = 'api-train ' + (reported ? 'reported' : 'estimated')
      node.textContent = leg.train
      const label = reported ? 'reported position' : 'estimated position'
      node.title = leg.train + ' — ' + label
      node.setAttribute('aria-label', node.title)
      return new Marker({ element: node }).setLngLat(track.at(leg.positionKm ?? 0)).addTo(map)
    })
    const data: FeatureCollection<LineString> = { type: 'FeatureCollection', features: [] }
    if (!trip.leg1.positionIsLive) {
      const from = Math.min(hub, Math.max(0, trip.leg1.positionKm ?? 0))
      // Illustrative 105 km/h travel bound, not a probability or live GPS.
      const to = Math.min(hub, from + Math.max(0, trip.dataAgeMin ?? 0) * 105 / 60)
      for (let i=0; i<12 && to>from; i++) {
        data.features.push({ type: 'Feature', properties: { width: 5 + 20*(i+1)/12 },
          geometry: { type: 'LineString', coordinates: track.section(from+(to-from)*i/12, from+(to-from)*(i+1)/12) } })
      }
    }
    const render = () => (map.getSource('uncertainty') as GeoJSONSource | undefined)?.setData(data)
    render()
    map.on('styledata', render)
    return () => {
      map.off('styledata', render)
      markers.forEach(marker => marker.remove())
      ;(map.getSource('uncertainty') as GeoJSONSource | undefined)?.setData({ type: 'FeatureCollection', features: [] })
    }
  }, [map, network, line, trip])
  return null
}
