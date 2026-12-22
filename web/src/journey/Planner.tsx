import { isMock } from '../api/service'
import { follow } from '../api/watch'
import { submit } from '../api/create'
import { schedule } from '../sim/motion'
import { isoDate,time,startEpoch } from './plan'
import { useState } from 'react'
import { ArrowRight, Backpack, Check, ChevronDown, Accessibility, PersonStanding } from 'lucide-react'
import type { RiderProfile, TripState } from '../api/contract'
import { aliases, title, type Network, type Station } from '../rail'
import { inbound, outbound } from '../sim/motion'
import { defaultPlan, profiles, today, validate, type Plan } from './plan'
import { useJourney } from './store'

function StationField({ label, options, code, change }: {
  label: string; options: Station[]; code: string; change: (code: string) => void
}) {
  const [query, setQuery] = useState<string | null>(null)
  const [index, setIndex] = useState(0)
  const current = options.find(s => s.code === code)
  const matches = options.filter(s =>
    [s.code,s.name,s.local,aliases[s.code]].join(' ').toLowerCase().includes((query || '').trim().toLowerCase()))
  function choose(s: Station) {
    change(s.code)
    setQuery(null)
  }
  return <div className="station-field" onBlur={e => {
    if (!e.currentTarget.contains(e.relatedTarget)) setQuery(null)
  }}>
    <label>{label}
      <input role="combobox" aria-label={label} aria-expanded={query !== null}
        aria-controls={label+'-options'} autoComplete="off" placeholder="Search station or code"
        value={query ?? (current ? title(current) + ' · ' + current.code : '')}
        onFocus={() => { setIndex(0); setQuery('') }} onClick={() => { if (query === null) setQuery('') }}
        onChange={e => { setIndex(0); setQuery(e.target.value); change('') }}
        onKeyDown={e => {
          if (e.key === 'Escape') e.currentTarget.blur()
          if (e.key === 'Enter') {
            e.preventDefault()
            if (matches[index]) choose(matches[index])
            e.currentTarget.blur()
          }
          if (matches.length && ['ArrowDown','ArrowUp'].includes(e.key)) {
            e.preventDefault()
            setIndex((index + (e.key === 'ArrowDown' ? 1 : -1) + matches.length) % matches.length)
          }
        }}/>
      <ChevronDown size={14}/>
    </label>
    {query !== null && <div role="listbox" id={label+'-options'} className="panel station-options">
      {!matches.length && <p>No scheduled stop matches this search.</p>}
      {matches.map((s,i) => <button key={s.id} role="option" type="button" aria-selected={index === i}
        onMouseDown={e => e.preventDefault()} onClick={() => choose(s)}>
        {title(s)} <small>{s.code}</small>{s.code === code && <Check size={14}/>}
      </button>)}
    </div>}
  </div>
}

export function Profiles({ value, change }: { value: RiderProfile; change: (p: RiderProfile) => void }) {
  const profile = profiles[value]
  return <div className="riders">
    <div className="profile-options" role="group" aria-label="Rider profile">
      {(['normal','luggage','step-free'] as const).map((key,i) => {
        const Icon = [PersonStanding,Backpack,Accessibility][i]
        return <button type="button" key={key} aria-pressed={value === key} onClick={() => change(key)}>
          <Icon size={16}/>{profiles[key].label}
        </button>
      })}
    </div>
    <p className="hint"><b>{profile.walk} min walk + {profile.buffer} min buffer</b> · Walking times and risk are illustrative. Check official railway updates.<br/>{profile.note}</p>
  </div>
}

export function Planner({ network, trip }: { network: Network; trip: TripState }) {
  const active = useJourney(s => s.plan)
  const rider = useJourney(s => s.rider)
  const [busy,setBusy]=useState(false)
  const [gap,setGap]=useState(20)
  const [draft, setDraft] = useState<Plan>(() => {
    if (active) return {...active,profile:rider}
    const p=defaultPlan(trip)
    const next=Date.now()/1000+300
    return isMock?p:{...p,profile:rider,date:isoDate(next),time:time(next)}
  })
  const [error, setError] = useState('')
  function update<K extends keyof Plan>(key: K, value: Plan[K]) {
    setDraft(prev => ({ ...prev, [key]: value }))
    setError('')
  }
  const stops = (codes: string[]) => codes.map(c => network.stations.find(s => s.code === c))
    .filter((s): s is Station => s?.km != null)
  return <form className="planner" noValidate onSubmit={async e => {
    e.preventDefault()
    const message = validate(draft,network,trip)
    if (message) setError(message)
    else if(isMock) useJourney.getState().monitor(draft)
    else if(!busy){
      setBusy(true)
      try{
        const hub=network.stations.find(s=>s.code==='UBL')!.km!
        const run=schedule(network,{...trip,interchange:{...trip.interchange,distanceKm:hub}},false,draft)[0]
        const arrival=startEpoch(draft)+run.stops.at(-1)!.arrival
        const remaining=arrival-Date.now()/1000
        if(remaining<=0 || remaining>86400 || !Number.isInteger(gap) || gap<1 || gap>360){
          setError('Choose an arrival at Hubballi within the next 24 hours and a transfer of 1–360 minutes.')
          return
        }
        const created=await submit({leg1:{train:draft.first,scheduledArrivalEpoch:arrival},
          leg2:{train:draft.second,scheduledDepartureEpoch:arrival+gap*60,platform:'3'},
          originId:draft.origin,interchangeId:draft.via,destinationId:draft.destination,riderProfile:draft.profile})
        useJourney.getState().monitor(draft)
        follow(created)
      }catch{setError('Trip creation failed. Check the API and schedule, then retry.')}
      finally{setBusy(false)}
    }
  }}>
    <fieldset disabled={busy}>
    <div className="plan-stops">
      <StationField label="Origin" code={draft.origin} options={stops(inbound.slice(0,-1))} change={v => update('origin',v)}/>
      <StationField label="Interchange" code={draft.via} options={stops(['UBL'])} change={v => update('via',v)}/>
      <StationField label="Destination" code={draft.destination} options={stops(outbound.slice(1))} change={v => update('destination',v)}/>
    </div>
    <div className="form-pair">
      <label>First train<select aria-label="First train" value={draft.first} onChange={e => update('first',e.target.value)}>
        <option value="">Choose train</option><option value={trip.leg1.train}>{trip.leg1.train} · Malaprabha</option>
      </select></label>
      <label>Second train<select aria-label="Second train" value={draft.second} onChange={e => update('second',e.target.value)}>
        <option value="">Choose train</option><option value={trip.leg2.train}>{trip.leg2.train} · Tungabhadra</option>
      </select></label>
      <label>Travel date<input type="date" min={today()} value={draft.date} onChange={e => update('date',e.target.value)}/></label>
      <label>Departure · IST<input type="time" value={draft.time} onChange={e => update('time',e.target.value)}/></label>
    </div>
    {!isMock && <label>Transfer at Hubballi in minutes<input type="number" min="1" max="360" value={gap} onChange={e=>setGap(+e.target.value)}/></label>}
    <h4>Rider profile</h4>
    <Profiles value={draft.profile} change={p => update('profile',p)}/>
    <div className="submit-area">
      {error && <p role="alert">{error}</p>}
      <button className="primary" type="submit">{busy?'Creating trip…':error?'Retry':'Start monitoring'} <ArrowRight size={17}/></button>
    </div>
    {active && <button type="button" className="quiet" onClick={() => useJourney.setState({ editing:false })}>Keep current journey</button>}
    </fieldset>
  </form>
}
