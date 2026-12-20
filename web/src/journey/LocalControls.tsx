import { lazy,Suspense,useState } from 'react'
import { command,follow,refresh,useWatch } from '../api/watch'
import { createTrip } from '../api/create'
import { integration,tripId } from '../api/service'
import type { TripState } from '../api/contract'
import { useJourney } from './store'
import { profiles } from './plan'
import './local.css'
const History=lazy(()=>import('./History'))
export function LocalControls({trip}:{trip:TripState}){
  const {busy,problem,frozen}=useWatch()
  const [starting,setStarting]=useState(false)
  const [failed,setFailed]=useState(false)
  const rider=useJourney(s=>s.rider)
  const rule=profiles[rider]
  const example=tripId==='mock' && ['mock','t1'].includes(trip.tripId)
  async function quick(){
    setStarting(true)
    setFailed(false)
    try{
      const t=await createTrip('normal',10,20)
      useJourney.setState({rider:'normal',plan:undefined})
      follow(t)
    }catch{setFailed(true)}finally{setStarting(false)}
  }
  return <>
    <fieldset className="local-api" disabled={busy||starting}>
      <legend>{integration?'Local API':'Trip API'} · {example?'Example snapshot':'4 s polling'}</legend>
      {example ? <><button className="primary" onClick={quick}>{starting?'Creating…':failed?'Retry':'Create local trip'}</button>
        <p className="hint">Normal rider · arrival in 10 min · 20 min transfer</p>
        {failed && <p role="alert">Could not create trip.</p>}</> : <>
        <p className="hint">Static baseline · {Math.round((trip.leg2.depEpoch-trip.leg1.etaEpoch)/60-rule.walk-rule.buffer)} min margin after {rule.walk+rule.buffer} min allowance. Backend risk is probabilistic.</p>
        <div className="local-actions">
          {trip.mode==='simulated' && <>
          <button onClick={()=>command('delay',12)}>+12 min</button>
          <button onClick={()=>command('delay')}>New reading</button>
          <button onClick={()=>command('delay',15)}>+15 min</button>
          <button onClick={()=>command('freeze')}>{frozen?'Resume':'Freeze'}</button>
          <button onClick={()=>command('reset')}>Reset</button></>}
          <button onClick={()=>refresh()}>{problem?'Retry':'Refresh'}</button>
        </div>
        <p className="hint">{busy?'Updating…':frozen?'Feed frozen · resume for new positions.':'Refresh reads state. New reading runs the evaluator.'}</p>
      </>}
    </fieldset>
    {!example && <Suspense fallback={<p>Loading chart…</p>}><History/></Suspense>}
  </>
}
