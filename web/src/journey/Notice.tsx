import { useWatch } from '../api/watch'
import { time } from './plan'
export function Notice(){
  const t=useWatch(s=>s.trace.notice)
  const problem=useWatch(s=>s.problem)
  return <div className="api-notice" aria-live="polite" aria-atomic="true">
    {t && <div className="panel" data-risk={t.state}>
      <button aria-label="Dismiss alert" onClick={()=>useWatch.setState(s=>({trace:{...s.trace,notice:undefined}}))}>×</button>
      <strong>{t.state} · {Math.round(t.pMiss*100)}% simulated miss probability</strong>
      <div>At escalation · report age {t.dataAgeMin} min</div>
      <div>Simulated services · {t.nextServices.map(n=>n.train+' '+time(n.depEpoch)+' IST').join(', ') || 'None reported'}</div>
    </div>}
    {problem && <div className="panel">{problem}</div>}
  </div>
}
