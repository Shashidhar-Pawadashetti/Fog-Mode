import { lazy,Suspense,useState } from 'react'
import { command,follow,refresh,useWatch } from '../api/watch'
import { createTrip, InvalidTrip } from '../api/create'
import { emailAlerts, integration } from '../api/service'
import { LivePlanner } from './LivePlanner'
import type { RiderProfile, TripState } from '../api/contract'
import { customRoute, demoRoute, type TripRoute } from '../api/contract'
import { StationSearch } from '../StationSearch'
import { useRail, type Network } from '../rail'
import { useJourney } from './store'
import './local.css'
const History=lazy(()=>import('./History'))
const fields: [keyof TripRoute, string][] = [
  ['originId', 'From'], ['interchangeId', 'Change at'], ['destinationId', 'To'],
]

export function LocalControls({ trip, network }: { trip?: TripState; network: Network }) {
  const draft = useJourney(s => s.routeDraft)
  const choose = useJourney(s => s.chooseStation)
  const route = draft ?? trip?.route ?? demoRoute
  const { busy: updating, problem, frozen, patchy } = useWatch()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [profile, setProfile] = useState<RiderProfile>('normal')
  const [arrival, setArrival] = useState(10)
  const [gap, setGap] = useState(20)
  const [email, setEmail] = useState('')

  async function run(task: () => Promise<TripState>) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const result = await task()
      useJourney.setState({ trip: result, refreshError: undefined })
    } catch (e) {
      setError((e instanceof InvalidTrip
        ? e.message : 'Could not create trip. Check the connection and trip details.') + (trip ? ' Showing the previous snapshot.' : ''))
    } finally {
      setBusy(false)
    }
  }

  function update(action: 'freeze' | 'patchy' | 'delay' | 'reset', minutes = 0, leg: 'L1' | 'L2' = 'L1') {
    if (!trip) return
    void command(action, minutes, leg)
  }

  return <>
  {import.meta.env.VITE_ENABLE_LIVE === 'true' && !!trip && <LivePlanner network={network}/>}
  <fieldset className="local-api" disabled={busy || updating}>
    <legend>{trip?.mode === 'replay' ? 'Synthetic replay' : trip?.mode === 'live' ? 'Live monitoring' : trip?.mode === 'hybrid' ? 'What-if controls' : 'Simulated trip'}</legend>
    <p className="hint">{!trip ? 'Choose two legs and a transfer station.' : trip.mode !== 'simulated' ? '' : customRoute(trip.route) ? 'Simulated times and transfer. Map shows stations only.' : 'L1 to L2 via Hubballi.'} {integration && 'Local evaluation only. No email delivery.'}</p>
    {trip?.emailStatus === 'pending' && <p className="hint" role="status">Check your inbox for the Amazon SNS confirmation. One confirmation covers your pending trips. Linking can take a few minutes.</p>}
    {trip?.emailStatus === 'subscribed' && <p className="hint" role="status">Email alerts linked. SNS filter changes may take up to 15 minutes.</p>}
    {trip?.emailStatus === 'unavailable' && <p className="hint" role="status">Monitoring on screen only. Email needs operator approval. No confirmation was sent.</p>}
    {trip && trip.mode !== 'live' && trip.mode !== 'replay' && <>
      <div className="local-actions">
        <button onClick={() => update('delay',12)}>+12 min</button>
        <button onClick={() => update('delay')}>New reading</button>
        <button onClick={() => update('delay',15)}>+15 min</button>
        <button disabled={frozen || (trip.leg1.delayMin ?? 0) <= 0} onClick={() => update('delay', -Math.min(120, trip.mode === 'hybrid' ? (trip.leg1.overlayDelayMin ?? 0) : (trip.leg1.delayMin ?? 0)))}>
          Recover {Math.min(120, trip.mode === 'hybrid' ? (trip.leg1.overlayDelayMin ?? 0) : (trip.leg1.delayMin ?? 0))} min
        </button>
        {trip.mode === 'simulated' && <>
          <button onClick={() => update('delay', 15, 'L2')}>L2 +15 min</button>
          <button disabled={(trip.leg2.delayMin ?? 0) <= 0} onClick={() => update('delay', -Math.min(120, trip.leg2.delayMin ?? 0), 'L2')}>
            {(trip.leg2.delayMin ?? 0) > 0 ? `Recover L2 ${Math.min(120, trip.leg2.delayMin ?? 0)} min` : 'Recover L2'}
          </button>
          <button onClick={() => update('freeze')}>{frozen ? 'Resume' : 'Freeze'}</button>
          <button aria-pressed={patchy} onClick={() => update('patchy')}>{patchy ? 'Stop patchy' : 'Patchy updates'}</button>
          <button onClick={() => update('reset')}>Reset</button>
        </>}
        <button onClick={() => void refresh()}>{problem ? 'Retry' : 'Refresh'}</button>
      </div>
      <p className="hint">{trip.mode === 'hybrid' ? 'Added delay is simulated, not a change to the provider report.' : problem || (frozen ? 'Feed frozen. Resume to apply L1 delays.' : patchy ? 'Patchy updates on (35% chance a report is dropped). Refresh only reads state.' : 'Amber needs two readings at least a minute apart. Red can appear immediately. Refresh only reads state.')}</p>
      {trip.mode === 'simulated' && (trip.leg2.delayMin ?? 0) > 0 && <p className="hint">Simulated onward L2 delay: +{trip.leg2.delayMin} min.</p>}
    </>}
    {(trip?.mode === 'live' || trip?.mode === 'replay') && <button onClick={() => void refresh()}>Refresh snapshot</button>}
    <details open={!trip || !!draft}>
      <summary>New simulated connection</summary>
      <form onSubmit={e => {
        e.preventDefault()
        void run(async () => {
          const result = await createTrip(profile, arrival, gap, email, route)
          useJourney.setState({ routeDraft: undefined, plan: undefined, rider: profile })
          follow(result)
          useRail.getState().select(null)

          setEmail('')
          return result
        })
      }}>
        <div className="route-fields">
          {fields.map(([key, label]) => <StationSearch key={key} network={network} code={route[key]} label={label}
            onSelect={s => choose(key, s.code)}/>)}
        </div>
        {customRoute(route) ? <p className="hint">Illustrative risk only. Distance is straight-line, the base walk averages six minutes and no later trains are modelled.
          <button type="button" className="demo-route" onClick={() => { useJourney.setState({routeDraft:demoRoute}); useRail.getState().select(null) }}>Use Karnataka demo</button>
        </p> : <p className="hint">Choose from {network.stations.length.toLocaleString('en-IN')} station codes across India.</p>}
        <label>Rider<select value={profile} onChange={e => setProfile(e.target.value as RiderProfile)}>
          <option value="normal">Normal</option><option value="luggage">Luggage</option><option value="step-free">Step-free</option>
        </select></label>
        <label>Arrival in minutes<input type="number" min={1} max={1440} value={arrival} onChange={e => setArrival(+e.target.value)}/></label>
        <label>Transfer minutes<input type="number" min={1} max={360} value={gap} onChange={e => setGap(+e.target.value)}/></label>
        {emailAlerts && <>
          <label className="recipient">Alert email (optional)
            <input type="email" autoComplete="email" maxLength={254} value={email} onChange={e => setEmail(e.target.value)}/>
          </label>
          <p className="hint">Only approved addresses can receive a new SNS confirmation. Leave blank to monitor on screen only.</p>
        </>}
        <button type="submit" className="primary">{integration ? "Create local trip" : "Create trip"}</button>
      </form>
    </details>
    {busy && <p role="status">Updating trip...</p>}
    {error && <p role="alert">{error}</p>}
  </fieldset>
  {trip && <Suspense fallback={<p>Loading chart…</p>}><History/></Suspense>}
  </>
}
