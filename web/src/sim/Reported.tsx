import { useEffect,useMemo,useRef } from 'react'
import { Marker,type Map,type GeoJSONSource } from 'maplibre-gl'
import type { LineString } from 'geojson'
import type { TripState } from '../api/contract'
import { Track } from './track'
import { positions,spread } from './projection'

export function Reported({map,line,trip,hub}:{map:Map;line:LineString;trip:TripState;hub:number}){
  const real = trip.mode !== 'simulated'
  const count = real ? 1 : 2
  const track=useMemo(()=>new Track(line),[line])
  const markers=useRef<Marker[]>([])
  const previous=useRef<number[]>([])
  useEffect(()=>{
    markers.current=Array.from({length:count},(_,i)=>{
      const el=document.createElement('div')
      el.className='api-pin'
      el.setAttribute('role','img')
      el.appendChild(document.createElement('span'))
      return new Marker({element:el,anchor:'right',offset:[-12,i?19:-19]}).setLngLat(track.at(0)).addTo(map)
    })
    return ()=>{
      markers.current.forEach(m=>m.remove())
      previous.current=[]
      map.getSource<GeoJSONSource>('uncertainty')?.setData({type:'FeatureCollection',features:[]})
    }
  },[map,track,count])
  useEffect(()=>{
    const end=positions(trip,hub,track.length).slice(0,count)
    const from=previous.current.length===end.length?[...previous.current]:end
    const cone=spread(trip,hub,track)
    const apply=()=>map.getSource<GeoJSONSource>('uncertainty')?.setData(cone)
    map.on('style.load',apply)
    apply()
    const {leg1:a,leg2:b}=trip
    const live=a.positionIsLive && (trip.dataAgeMin ?? Infinity)<1
    markers.current.forEach((m,i)=>{
      const el=m.getElement()
      el.dataset.km=end[i].toFixed(3)
      el.dataset.fix=i?'onward':live?'live':'estimated'
      el.dataset.cone=String(i?0:cone.features.length)
      el.firstElementChild!.textContent=i?b.train:a.train+' · '+((a.delayMin ?? 0)>0?'+':'')+(a.delayMin ?? 0)+'m'
      el.title=(i?b.train+' · Simulated position':a.train+' · '+(trip.source === 'live' ? (live?'Provider-reported fix, projected on track':'Estimated projection') : 'Simulated position')+' · '+trip.dataAgeMin+' min old')+' · '+end[i].toFixed(2)+' km'
      el.setAttribute('aria-label',el.title)
    })
    const start=performance.now()
    let frame=0
    const animate=(now:number)=>{
      const u=matchMedia('(prefers-reduced-motion: reduce)').matches?1:Math.min(1,Math.max(0,(now-start)/900))
      previous.current=end.map((km,i)=>from[i]+(km-from[i])*u)
      markers.current.forEach((m,i)=>m.setLngLat(track.at(previous.current[i])))
      if(u<1 && end.some((v,i)=>v!==from[i]))frame=requestAnimationFrame(animate)
    }
    animate(start)
    return ()=>{cancelAnimationFrame(frame);map.off('style.load',apply)}
  },[trip,track,hub,map,count])
  return null
}
