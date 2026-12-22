import { useState } from 'react'
import { createLiveTrip, searchTrains, type TrainOption } from '../api/create'
import { demoRoute, type RiderProfile, type TripRoute } from '../api/contract'
import { emailAlerts, integration } from '../api/service'
import { follow } from '../api/watch'
import { StationSearch } from '../StationSearch'
import { useRail, type Network } from '../rail'
import { useJourney } from './store'
import { isoDate, time } from './plan'

const key = (train: TrainOption) => train.train + '#' + train.journeyDate

export function LivePlanner({network}: {network: Network}) {
  const route = useJourney(s => s.routeDraft) ?? demoRoute
  const [mode, setMode] = useState<'live'|'hybrid'|'replay'>(integration ? 'replay' : 'live')
  const [firstDate, setFirstDate] = useState(() => isoDate(Date.now()/1000))
  const [secondDate, setSecondDate] = useState(firstDate)
  const [first, setFirst] = useState<TrainOption[]>([])
  const [second, setSecond] = useState<TrainOption[]>([])
  const [firstKey, setFirstKey] = useState('')
  const [secondKey, setSecondKey] = useState('')
  const [searched, setSearched] = useState('')
  const [profile, setProfile] = useState<RiderProfile>('normal')
  const [email, setEmail] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const signature = [route.originId,route.interchangeId,route.destinationId,firstDate,secondDate].join('|')
  const a = first.find(t => key(t) === firstKey)
  const b = second.find(t => key(t) === secondKey)
  const valid = searched === signature && a && b && a.scheduledArrivalEpoch < b.scheduledDepartureEpoch
  const fields: [keyof TripRoute, string][] = [['originId','Live origin'],['interchangeId','Live interchange'],['destinationId','Live destination']]

  async function lookup() {
    if (new Set(Object.values(route)).size !== 3) { setError('Choose three different stations.'); return }
    setError(''); setBusy(true); setSearched(''); setFirstKey(''); setSecondKey('')
    try {
      const [one,two] = await Promise.all([
        searchTrains(route.originId, route.interchangeId, firstDate),
        searchTrains(route.interchangeId, route.destinationId, secondDate),
      ])
      setFirst(one); setSecond(two); setSearched(signature)
      if (!one.length || !two.length) setError('No scheduled trains for one or both legs on those dates.')
    } catch { setError('Live timetable unavailable. Check feed configuration or try the simulator.') }
    finally { setBusy(false) }
  }
  function option(t: TrainOption) {
    return <option key={key(t)} value={key(t)}>{t.train} · {t.name} · {time(t.scheduledDepartureEpoch)}–{time(t.scheduledArrivalEpoch)} IST</option>
  }
  return <details className="custom-connection">
    <summary>{integration ? 'Synthetic replay planner' : 'Plan with RailRadar'}</summary>
    <form onSubmit={async e => {
      e.preventDefault()
      if (!valid || busy) return
      setError(''); setBusy(true)
      try {
        const trip = await createLiveTrip(mode, route, profile, a, firstDate, b, secondDate, email)
        useJourney.setState({routeDraft:undefined, plan:undefined, rider:profile})
        follow(trip)
        useRail.getState().select(null)
      } catch { setError('Could not create real-train trip. Check schedule, date, and configured mode.') }
      finally { setBusy(false) }
    }}>
      <fieldset disabled={busy} className="local-api">
        <legend>{integration ? 'Synthetic replay timetable' : 'Real timetable'}</legend>
        <label>Mode<select value={mode} onChange={e=>setMode(e.target.value as 'live'|'hybrid'|'replay')}>
          {integration ? <option value="replay">Synthetic replay</option> : <><option value="live">Live data</option><option value="hybrid">What-if overlay (simulated)</option></>}
        </select></label>
        {fields.map(([field,label])=><StationSearch key={field} network={network} code={route[field]} label={label}
          onSelect={s=>useJourney.getState().chooseStation(field,s.code)}/>)}
        <label>Leg 1 boarding date (IST)<input type="date" value={firstDate} onChange={e=>setFirstDate(e.target.value)}/></label>
        <label>Leg 2 boarding date (IST)<input type="date" value={secondDate} onChange={e=>setSecondDate(e.target.value)}/></label>
        <button type="button" onClick={()=>void lookup()}>Search scheduled trains</button>
        {searched === signature && <>
          <label>First train<select value={firstKey} onChange={e=>{setFirstKey(e.target.value);setSecondKey('')}}><option value="">Choose train</option>{first.map(option)}</select></label>
          <label>Onward train<select value={secondKey} onChange={e=>setSecondKey(e.target.value)}><option value="">Choose train</option>{second.filter(t=>!a || t.scheduledDepartureEpoch>a.scheduledArrivalEpoch).map(option)}</select></label>
        </>}
        <label>Rider<select value={profile} onChange={e=>setProfile(e.target.value as RiderProfile)}>
          <option value="normal">Normal</option><option value="luggage">Luggage</option><option value="step-free">Step-free</option>
        </select></label>
        {emailAlerts && mode==='live' && <label>Approved email (optional)<input type="email" value={email} onChange={e=>setEmail(e.target.value)}/></label>}
        <p className="hint">{integration ? 'Trains 90001–90003, times and delays are invented. Synthetic replay makes no provider calls and sends no email.' : 'RailRadar supplies timetables and train reports. Independent of Indian Railways. Walking assumptions are not surveyed nationwide. What-if uses simulated added delay and sends no emails.'}</p>
        <button className="primary" type="submit" disabled={!valid || busy}>Start monitoring</button>
        {busy && <p role="status">Loading train data…</p>}
        {error && <p role="alert">{error}</p>}
      </fieldset>
    </form>
  </details>
}
