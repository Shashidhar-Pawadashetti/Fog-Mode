import { rank, useWatch } from '../api/watch'
import { isoDate, time } from './plan'
export function Notice(){
  const t=useWatch(s=>s.trace.notice)
  const eased=t && rank[t.state] < rank[t.previousState]
  const problem=useWatch(s=>s.problem)
  return <div className="api-notice" aria-live="polite" aria-atomic="true">
    {t && <div className="panel" data-risk={t.state}>
      <button aria-label="Dismiss alert" onClick={()=>useWatch.setState(s=>({trace:{...s.trace,notice:undefined}}))}>×</button>
      <strong>{t.state === 'CLEAR' ? 'Connection risk recovered' : eased ? 'Risk decreased' : 'Risk increased'}</strong>
      <div>{t.previousState} → {t.state} · {Math.round((t.pMiss ?? 0)*100)}% {t.mode === 'live' ? 'modelled' : 'simulated'} miss probability</div>
      <div>Report age at change · {t.dataAgeMin} min</div>
      {t.leg2.departureAssumed && <strong>Onward departure assumed on schedule</strong>}
      {t.state !== 'CLEAR' && t.nextServices.length > 0 &&
        <div>{t.source === 'live' ? 'Scheduled' : 'Simulated'} services · {t.nextServices.map(n=>n.train+' '+isoDate(n.depEpoch)+' '+time(n.depEpoch)+' IST').join(', ')}</div>}
    </div>}
    {problem && <div className="panel">{problem}</div>}
  </div>
}
