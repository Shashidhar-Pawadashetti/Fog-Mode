import type { TripState } from '../api/contract'
import type { FeatureCollection, LineString } from 'geojson'
import type { Track } from './track'

// Project legacy synthetic station distances onto the local OSM route.
export function positions(t:TripState,hub:number,length:number){
  const via=t.interchange.distanceKm || hub
  const first=Math.min(hub,(t.leg1.positionKm ?? 0)*hub/via)
  const scale=via===71?(length-hub)/(475-via):1
  const second=Math.min(length,hub+Math.max(0,(t.leg2.positionKm ?? via)-via)*scale)
  return [first,second]
}
export function spread(t:TripState,hub:number,track:Track):FeatureCollection<LineString>{
  const features:FeatureCollection<LineString>['features']=[]
  const [from]=positions(t,hub,track.length)
  // Illustrative upper travel extent at 105 km/h, capped at the interchange.
  const span=Math.min(hub-from,(t.dataAgeMin ?? 0)*105/60)
  if (span>0 && (!t.leg1.positionIsLive || (t.dataAgeMin ?? Infinity)>=1)){
    for(let i=0;i<12;i++){
      features.push({type:'Feature',properties:{width:5+2*i},
        geometry:{type:'LineString',coordinates:track.section(from+span*i/12,from+span*(i+1)/12)}})
    }
  }
  return {type:'FeatureCollection',features}
}
