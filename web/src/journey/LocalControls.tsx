import { useState } from 'react'
import { createTrip } from '../api/create'
import { integration, trips } from '../api/service'
import type { RiderProfile, TripState } from '../api/contract'
import { useJourney } from './store'
import './local.css'

export function LocalControls({ trip }: { trip: TripState }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [profile, setProfile] = useState<RiderProfile>('normal')
  const [arrival, setArrival] = useState(10)
  const [gap, setGap] = useState(20)
  const [frozen, setFrozen] = useState(false)
  const tripId = trip.tripId
  const example = tripId === 't1'

  async function run(task: () => Promise<TripState>) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const result = await task()
      useJourney.setState({ trip: result, refreshError: undefined })
    } catch (e) {
      setError((e instanceof Error ? e.message : 'Request failed') + ' Showing the previous snapshot. Refresh before retrying.')
    } finally {
      setBusy(false)
    }
  }

  function update(action: 'freeze' | 'delay' | 'reset', minutes = 0) {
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
    <legend>{integration ? "Local API" : "Cloud API"} / {example ? 'Example snapshot' : 'Simulated trip'}</legend>
    <p className="hint">L1 to L2 via Hubballi. {integration ? "Local evaluation only. No email delivery." : "Simulator controls; SNS delivery depends on the deployed subscription."}</p>
    {!example && <>
      <div className="local-actions">
        <button onClick={() => update('delay',12)}>+12 min</button>
        <button onClick={() => update('delay')}>New reading</button>
        <button onClick={() => update('delay',15)}>+15 min</button>
        <button onClick={() => update('freeze')}>{frozen ? 'Resume' : 'Freeze'}</button>
        <button onClick={() => update('reset')}>Reset</button>
        <button onClick={() => void run(() => trips.getState(tripId))}>Refresh</button>
      </div>
      <p className="hint">{frozen ? 'Feed frozen. Resume to apply delays.' : 'New reading evaluates the current delay. Refresh only reads state.'}</p>
    </>}
    <details open={example}>
      <summary>New connection</summary>
      <label>Rider<select value={profile} onChange={e => setProfile(e.target.value as RiderProfile)}>
        <option value="normal">Normal</option><option value="luggage">Luggage</option><option value="step-free">Step-free</option>
      </select></label>
      <label>Arrival in minutes<input type="number" min={1} max={1440} value={arrival} onChange={e => setArrival(+e.target.value)}/></label>
      <label>Transfer minutes<input type="number" min={1} max={360} value={gap} onChange={e => setGap(+e.target.value)}/></label>
      <button className="primary" onClick={() => void run(async () => {
        const result = await createTrip(profile,arrival,gap)
        setFrozen(false)
        return result
      })}>{integration ? "Create local trip" : "Create trip"}</button>
    </details>
    {busy && <p role="status">Updating trip...</p>}
    {error && <p role="alert">{error}</p>}
  </fieldset>
}
