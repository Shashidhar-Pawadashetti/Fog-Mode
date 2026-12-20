import { useState } from 'react'
import { createTrip } from '../api/create'
import { integration, trips } from '../api/service'
import type { RiderProfile, TripState } from '../api/contract'
import { customRoute, demoRoute, type TripRoute } from '../api/contract'
import { StationSearch } from '../StationSearch'
import { useRail, type Network } from '../rail'
import { useJourney } from './store'
import './local.css'

const fields: [keyof TripRoute, string][] = [
  ['originId', 'From'], ['interchangeId', 'Change at'], ['destinationId', 'To'],
]

export function LocalControls({ trip, network }: { trip?: TripState; network: Network }) {
  const draft = useJourney(s => s.routeDraft)
  const choose = useJourney(s => s.chooseStation)
  const route = draft ?? trip?.route ?? demoRoute
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [profile, setProfile] = useState<RiderProfile>('normal')
  const [arrival, setArrival] = useState(10)
  const [gap, setGap] = useState(20)
  const [email, setEmail] = useState('')
  const [confirmEmail, setConfirmEmail] = useState(false)
  const [frozen, setFrozen] = useState(false)

  async function run(task: () => Promise<TripState>) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const result = await task()
      useJourney.setState({ trip: result, refreshError: undefined })
    } catch (e) {
      setError((e instanceof Error ? e.message : 'Request failed') + (trip ? ' Showing the previous snapshot.' : ''))
    } finally {
      setBusy(false)
    }
  }

  function update(action: 'freeze' | 'delay' | 'reset', minutes = 0) {
    if (!trip) return
    const tripId = trip.tripId
    void run(async () => {
      if (action === 'freeze') {
        await trips.simulate('freeze', { tripId, freeze: !frozen })
        setFrozen(!frozen)
      } else if (action === 'reset') {
        await trips.simulate('reset', { tripId })
        setFrozen(false)
      } else await trips.simulate('delay', { tripId, addMinutes: minutes })
      return trips.getState(tripId)
    })
  }

  return <fieldset className="local-api" disabled={busy}>
    <legend>Simulated trip</legend>
    <p className="hint">{!trip ? 'Choose two legs and a transfer station.' : customRoute(trip.route) ? 'Simulated times and transfer. Map shows stations only.' : 'L1 to L2 via Hubballi.'} {integration && 'Local evaluation only. No email delivery.'}</p>
    {confirmEmail && <p className="hint" role="status">Check your inbox for an Amazon SNS confirmation if this is your first subscription.</p>}
    {trip && <>
      <div className="local-actions">
        <button onClick={() => update('delay',12)}>+12 min</button>
        <button onClick={() => update('delay')}>New reading</button>
        <button onClick={() => update('delay',15)}>+15 min</button>
        <button onClick={() => update('freeze')}>{frozen ? 'Resume' : 'Freeze'}</button>
        <button onClick={() => update('reset')}>Reset</button>
        <button onClick={() => void run(() => trips.getState(trip.tripId))}>Refresh</button>
      </div>
      <p className="hint">{frozen ? 'Feed frozen. Resume to apply delays.' : 'Amber needs two readings at least a minute apart. Red can appear immediately. Refresh only reads state.'}</p>
    </>}
    <details open={!trip || !!draft}>
      <summary>New connection</summary>
      <form onSubmit={e => {
        e.preventDefault()
        void run(async () => {
          const result = await createTrip(profile, arrival, gap, email, route)
          useJourney.setState({ routeDraft: undefined })
          useRail.getState().select(null)
          setFrozen(false)
          setConfirmEmail(!!email.trim())
          setEmail('')
          return result
        })
      }}>
        <div className="route-fields">
          {fields.map(([key, label]) => <StationSearch key={key} network={network} code={route[key]} label={label}
            onSelect={s => choose(key, s.code)}/>)}
        </div>
        {customRoute(route) ? <p className="hint">Simulate any three stations. Routes and timetables are unverified.
          <button type="button" className="demo-route" onClick={() => { useJourney.setState({routeDraft:demoRoute}); useRail.getState().select(null) }}>Use Karnataka demo</button>
        </p> : <p className="hint">Choose from {network.stations.length.toLocaleString('en-IN')} station codes across India.</p>}
        <label>Rider<select value={profile} onChange={e => setProfile(e.target.value as RiderProfile)}>
          <option value="normal">Normal</option><option value="luggage">Luggage</option><option value="step-free">Step-free</option>
        </select></label>
        <label>Arrival in minutes<input type="number" min={1} max={1440} value={arrival} onChange={e => setArrival(+e.target.value)}/></label>
        <label>Transfer minutes<input type="number" min={1} max={360} value={gap} onChange={e => setGap(+e.target.value)}/></label>
        {!integration && <>
          <label className="recipient">Alert email (optional)
            <input type="email" autoComplete="email" maxLength={254} value={email} onChange={e => setEmail(e.target.value)}/>
          </label>
          <p className="hint">Confirm the Amazon SNS email to receive alerts. Leave blank to monitor on screen only.</p>
        </>}
        <button type="submit" className="primary">{integration ? "Create local trip" : "Create trip"}</button>
      </form>
    </details>
    {busy && <p role="status">Updating trip...</p>}
    {error && <p role="alert">{error}</p>}
  </fieldset>
}
