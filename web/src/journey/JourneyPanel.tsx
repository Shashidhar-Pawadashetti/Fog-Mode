import { useMemo, useRef, useState } from 'react'
import { ArrowRight, ChevronDown, ChevronUp, Clock3, Pencil, Radio, Route, TrainFront } from 'lucide-react'
import { customRoute, type RiskState, type TripState } from '../api/contract'
import { initial, stop } from '../api/watch'
import { plannerSeed } from '../api/service'
import { LivePlanner } from './LivePlanner'
import { LocalControls } from './LocalControls'
import { isMock, integration, apiControls } from '../api/service'
import { useRail, type Network } from '../rail'
import { schedule } from '../sim/motion'
import { staleMinutes } from '../sim/fog'
import { alternatives, fixtureTiming, isoDate, time, transfer, type Plan, type Timing } from './plan'
import { Planner, Profiles } from './Planner'
import { useJourney } from './store'

const guidance = {
  CLEAR: ['Clear', 'Check the platform before you change trains.'],
  AMBER: ['Amber', 'Check the platform and prepare a backup.'],
  RED: ['Red', 'Review later services before changing trains.'],
}
const mins = (value: number) => Math.round(value) + ' min'
const difference = (seconds: number) => seconds >= 30 ? '+' + mins(seconds/60) : 'On time'

const headlines = {
  CLEAR: 'Low simulated risk', AMBER: 'Elevated simulated risk', RED: 'High simulated risk',
}
export function Risk({ trip, compact=false }: { trip: TripState; compact?: boolean }) {
  if (trip.pMiss === null || trip.riskAvailable === false) {
    const reasons: Record<string,string> = {
      waiting_for_poll_window: 'Polling begins 90 minutes before the interchange.',
      onward_cancelled: 'The onward service is cancelled. Check other departures at the station.',
      onward_diverted: 'The onward service is diverted or skips a required stop. Check station announcements.',
      inbound_unavailable: 'Waiting for a usable inbound report. Check station announcements.',
    }
    return <div className="risk" role="status"><strong>Risk estimate unavailable</strong>
      <p>{reasons[trip.feedStatus ?? ''] ?? 'Waiting for train information. Check station announcements.'}</p>
    </div>
  }
  const [status, advice] = guidance[trip.state]
  const simulated = isMock || trip.mode !== 'live'
  const provider = trip.mode === 'live' || trip.mode === 'hybrid'
  const stale = trip.dataStale ?? (trip.dataAgeMin ?? Infinity) >= staleMinutes
  return <div className="risk" role="status" aria-atomic="true" data-state={trip.state}>
    <div className="risk-title">
      <strong>{Math.round(trip.pMiss*100)}%</strong>
      <span>Miss probability<small>{trip.mode === 'replay' ? 'Synthetic replay' : trip.mode === 'hybrid' ? 'What-if simulation' : simulated ? 'Simulated snapshot' : 'Model estimate'}</small></span>
      <b>{status}</b>
    </div>
    <p><strong>{stale && trip.state === 'CLEAR' ? 'No risk alert' : simulated ? headlines[trip.state] : status + ' risk estimate'}.</strong> {advice}</p>
    {!compact && stale && <p className="risk-stale">Stale report. Check official railway updates for travel decisions.</p>}
    {!compact && <p className="risk-age">Snapshot age {trip.dataAgeMin} min · {provider ? 'Provider report' : 'Simulated position'}</p>}
  </div>
}

function Alternatives({ trip, timing, duration, destination, required }: {
  trip: TripState; timing: Timing; duration: number; destination: string; required: number
}) {
  const [open,setOpen] = useState('')
  const list = alternatives(trip,timing,duration)
  return <section className="alternatives">
    <h4>Simulated later trains to {destination}</h4>
    {!list.length && <p className="hint">No later services in this update.</p>}
    {list.map(s => {
      const key = s.train + s.depEpoch
      const available = (s.departure-Math.max(timing.now,timing.estimatedIn))/60
      return <article key={key}>
        <div><strong>{s.train} · {s.name}</strong><span>{time(s.departure)} → {time(s.arrival)}</span></div>
        <div><small>{s.extra >= 0 ? '+'+mins(s.extra)+' wait' : mins(-s.extra)+' earlier'} · PL {s.platform}</small>
          <button aria-expanded={open === key} onClick={() => setOpen(open === key ? '' : key)}>
            {open === key ? 'Hide details' : 'View alternative'} <ArrowRight size={13}/>
          </button>
        </div>
        {open === key && <p className="hint">Hubballi {isoDate(s.departure)} {time(s.departure)} → {destination} {isoDate(s.arrival)} {time(s.arrival)} IST.<br/>
          {mins(available)} for transfer · {mins(required)} required. {available < required && 'Less than your allowance.'}</p>}
      </article>
    })}
    {!!list.length && <p className="hint">Simulated arrivals use the L2 journey time. Extra wait is relative to L2 departure.</p>}
  </section>
}

function Monitor({ trip, plan, network }: { trip: TripState; plan: Plan; network: Network }) {
  const later = useRef<HTMLDivElement>(null)
  const runs = useMemo(() => schedule(network,trip,false,plan), [network,trip,plan])
  const { timing, active, rider, reverse, load } = useJourney()
  const t = timing ?? fixtureTiming(plan,runs,trip)
  const { required, margin, available } = transfer(t,rider)
  const a = runs[0], b = runs[1]
  const first = a.stops[0].name, last = b.stops.at(-1)!.name
  const end = b.stops.at(-1)!.arrival
  const scheduledStart = t.scheduledIn-a.stops.at(-1)!.arrival
  function stamp(epoch: number) {
    return time(epoch) + (isoDate(epoch) !== plan.date ? ' +1' : '')
  }
  function leg(index: number) {
    const run = runs[index]
    return <button className={'journey-leg train-' + index} aria-pressed={active === index}
      onClick={() => useJourney.getState().showTrain(active === index ? null : index)}>
      <TrainFront size={15}/>{run.id} · {run.name}
      <small>{difference(index === 0 ? t.estimatedIn-t.scheduledIn : t.secondDelay)}</small>
    </button>
  }
  function times(scheduled: number, estimated: number) {
    return <span className="j-times"><small>{stamp(scheduled)}</small><b>{stamp(estimated)}</b></span>
  }
  if (reverse) return <div className="j-body"><h4>Reverse playback</h4>
    <p>Monitoring is paused for the forward connection. Reset the simulation to restart this journey.</p></div>
  return <div className="j-body">
    <div className="journey-date">
      <span>{plan.date} · IST</span>
      <button className="later-link" onClick={() => later.current?.scrollIntoView({ block:'start' })}>Later trains <ChevronDown size={12}/></button>
      <button onClick={() => useJourney.setState({ editing:true })}><Pencil size={13}/> Edit journey</button>
    </div>
    <Risk trip={trip}/>
    <div className="journey-line">
      <div className="line-label">Journey timeline<span>Scheduled · Estimated</span></div>
      <div className="station-row"><b>{first}</b>{times(scheduledStart,t.start)}</div>
      {leg(0)}
      <div className="station-row interchange"><b>Hubballi</b><small>Change · PL {trip.leg2.platform}</small></div>
      <div className="station-row"><span>Arrival</span>{times(t.scheduledIn,t.estimatedIn)}</div>
      <div className="station-row"><span>Departure</span>{times(t.scheduledOut,t.estimatedOut)}</div>
      {leg(1)}
      <div className="station-row"><b>{last}</b>{times(scheduledStart+end,t.end)}</div>
    </div>
    <div className="transfer" aria-label="Transfer times">
      <span>Remaining<b>{mins(Math.max(0,available))}</b></span>
      <span>Required<b>{mins(required)}</b></span>
      <span>Margin<b>{t.departed ? 'Closed' : (Math.round(margin)>0 ? '+' : '')+mins(margin)}</b></span>
    </div>
    <p className="hint">The margin uses illustrative walking and buffer times. The backend estimates risk separately.</p>
    <p className="hint">{t.departed ? 'The onward train has departed.' : margin < 0 ? 'The current window is shorter than your transfer allowance.' : 'Your transfer allowance fits the current window.'}</p>
    <div className="last-report"><Radio size={14}/> L1 report {time(t.reported,true)} · {t.frozen ? 'Frozen · ' : ''}{Math.max(0,Math.floor(t.now-t.reported))}s ago</div>
    <div className="last-report"><Radio size={14}/> L2 report {time(t.secondReported,true)} · {t.secondFrozen ? 'Frozen · ' : ''}{Math.max(0,Math.floor(t.now-t.secondReported))}s ago</div>
    <details className="profile-detail">
      <summary>Rider profile <b>{rider === 'step-free' ? 'Step-free' : rider}</b></summary>
      <Profiles value={rider} change={p => useJourney.setState({ rider:p })}/>
    </details>
    <div ref={later}><Alternatives trip={trip} timing={t} required={required} destination={last} duration={end-b.stops[0].departure}/></div>
    <label className="scenario">Risk example
      <select aria-label="Risk example" value={trip.state} onChange={e => void load(e.target.value as RiskState)}>
        {Object.keys(guidance).map(key => <option key={key} value={key}>{guidance[key as RiskState][0]}</option>)}
      </select>
    </label>
    <p className="hint">Changing examples restarts playback. The risk snapshot stays fixed as the simulated transfer times change.</p>
    <button className="quiet" onClick={() => {
      useJourney.setState({ plan:undefined, timing:undefined, active:null, editing:false })
      useRail.getState().select(null)
    }}>End monitoring</button>
  </div>
}

function ApiJourney({ trip, network }: { trip?: TripState; network: Network }) {
  const refreshError = useJourney(s => s.refreshError)
  const draft = useJourney(s => s.routeDraft)
  const custom = customRoute(trip?.route)
  const providerMode = trip?.mode === 'live' || trip?.mode === 'hybrid'
  return <div className="j-body">
    {!trip && apiControls && <>
      {import.meta.env.VITE_ENABLE_LIVE === 'true' && <LivePlanner network={network}/>}
      <p className="route-summary">Belagavi → Hubballi → Bengaluru</p>
      <p className="hint">Only this demo route includes mapped trains and simulated later departures.</p>
      <Planner network={network} trip={plannerSeed}/>
      <details className="custom-connection" open={!!draft}>
        <summary>Create a connection between any stations</summary>
        <LocalControls network={network}/>
      </details>
    </>}
    {trip && <>
      {custom && trip.mode === 'simulated' && <p className="hint"><b>Illustrative risk only.</b> Distance is straight-line. The model assumes a six-minute average walk before rider adjustments. No timetable or later services are available.</p>}
      <p className="hint">{trip.mode === 'replay' ? 'Synthetic replay · Invented trains, times and delays.' : trip.mode === 'live' ? 'Provider data · Walking times and risk probabilities are illustrative. Demo-corridor inbound position is projected onto the local track; other routes show stations only.' : trip.mode === 'hybrid' ? 'What-if overlay · Real timetable and feed, simulated added delay. No email alerts.' : 'Simulated data'}</p>
      <Risk trip={trip}/>
      {trip.route && <p className="route-summary">{trip.route.originId} → {trip.route.interchangeId} → {trip.route.destinationId}</p>}
      <h4>{trip.interchange.station} · IST</h4>
      <p>{trip.leg1.train} arrives {trip.leg1.etaEpoch === null ? 'report unavailable' : time(trip.leg1.etaEpoch)}{trip.leg1.delayMin !== null && ' · ' + difference(trip.leg1.delayMin*60)}</p>
      <p>{trip.leg2.train} · {time(trip.leg2.depEpoch)} · PL {trip.leg2.platform}
        {trip.leg2.departureAssumed ? <strong className="assumed">Assumed on schedule · 0 min delay</strong>
          : trip.mode !== 'simulated' && (trip.leg2.departureIsEstimate ? ' · Updated estimate' : ' · Scheduled time only')}
      </p>
      {trip.leg2.departureAssumed && <p className="hint" role="status">
        {trip.leg2.assumptionReason === 'not_started' ? 'The onward train has not started.' : 'No usable onward report.'}
        {' '}Risk uses the scheduled departure until a report arrives.
      </p>}
      <p className="hint">Last report {trip.leg1.lastReportEpoch === null ? 'unavailable' : time(trip.leg1.lastReportEpoch,true)}. {integration ? 'Local simulator.' : 'API trip.'}</p>
      {(!custom || trip.mode !== 'simulated') && <h4>Next services · {trip.mode === 'replay' ? 'Synthetic replay' : trip.mode === 'simulated' ? 'Simulated' : 'Scheduled (confirm availability)'}</h4>}
      {providerMode && <p className="hint">
        {trip.alternativesThrough ? 'Searched through ' + trip.alternativesThrough + ' IST.' : 'Same boarding date only.'}
        {' '}Platforms are scheduled when available. Confirm at the station.
      </p>}
      {(!custom || trip.mode !== 'simulated') && trip.nextServices.map(s => <p key={s.train+s.depEpoch}>
        {s.train} · {providerMode && isoDate(s.depEpoch) + ' '}{time(s.depEpoch)} · {s.platform === 'unknown' ? 'Platform unknown' : 'PL ' + s.platform}
      </p>)}
      {(!custom || trip.mode !== 'simulated') && !trip.nextServices.length && <p>No alternatives reported.</p>}
      {refreshError && <p role="alert">{refreshError}</p>}
      <button className="quiet" onClick={() => {
        stop()
        useJourney.setState({ trip: undefined, plan: undefined, timing: undefined, editing: true })
      }}>Plan another journey</button>
    </>}
    {trip && apiControls ? <LocalControls trip={trip} network={network}/> : trip
      ? <button className="quiet" onClick={() => void useJourney.getState().refresh()}>Refresh trip</button>
      : !apiControls && <p role="alert">Configure VITE_TRIP_ID to monitor an existing trip.</p>}
  </div>
}

export function JourneyPanel({ network }: { network: Network }) {
  const trip = useJourney(s => s.trip)
  const loading = useJourney(s => s.loading)
  const error = useJourney(s => s.error)
  const plan = useJourney(s => s.plan)
  const editing = useJourney(s => s.editing)
  const collapsed = useJourney(s => s.collapsed)
  const monitoring = !isMock || (plan && !editing)
  const heading = !trip && apiControls ? 'Create a connection' : monitoring ? 'Connection monitor' : 'Plan your journey'
  return <aside className={'panel journey '+(collapsed ? 'folded':'')} aria-label="Journey panel">
    <button className="j-head" aria-expanded={!collapsed} onClick={() => useJourney.setState({collapsed:!collapsed})}>
      <span className="j-icon">{monitoring ? <Clock3 size={18}/> : <Route size={18}/>}</span>
      <strong>{heading}</strong>
      {collapsed && trip && monitoring && <span>{trip.pMiss === null ? 'Awaiting reports' : guidance[trip.state][0] + ' · ' + Math.round(trip.pMiss*100) + '%'}</span>}
      {collapsed ? <ChevronUp size={17}/> : <ChevronDown size={17}/>}
    </button>
    <div className="j-content" hidden={collapsed}>
      {loading ? <p className="j-body" role="status">Loading journey…</p> :
        error || (isMock && !trip) ? <div className="j-body" role="alert">{error || 'No trip available.'}
          <button className="quiet" onClick={() => void (isMock ? useJourney.getState().load() : initial())}>Retry</button></div> :
        !isMock ? <ApiJourney trip={trip} network={network}/> :
        plan && !editing && trip ? <Monitor network={network} plan={plan} trip={trip}/> :
        <Planner network={network} trip={trip ?? plannerSeed}/>}
    </div>
  </aside>
}
