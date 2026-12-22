import { LineChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { thresholds,useWatch } from '../api/watch'
import { profiles,time } from './plan'
import { useJourney } from './store'
const clock=(ms:number)=>time(ms/1000,true)
export default function History(){
  const {samples,baseline,fog}=useWatch(s=>s.trace)
  const rider=useJourney(s=>s.rider)
  const [amber,red]=thresholds[rider]
  const rule=profiles[rider]
  return <section className="history">
    <h4>Simulated miss probability · IST</h4>
    <p className="hint">{rule.label} · Amber {amber}% / Red {red}% · {samples.length} readings</p>
    <div style={{height:145,minWidth:0}} aria-label="Miss probability history">
      <ResponsiveContainer width="100%" height="100%" minWidth={1}>
        <LineChart data={samples} margin={{top:10,right:12,bottom:0,left:0}}>
          <XAxis dataKey="at" tickFormatter={clock} minTickGap={32} fontSize={10} stroke="currentColor"/>
          <YAxis domain={[0,100]} ticks={[0,amber,red,100]} width={34} fontSize={10} stroke="currentColor" unit="%"/>
          <Tooltip labelFormatter={x=>clock(Number(x))} contentStyle={{background:'var(--bg)',borderRadius:10}}/>
          <ReferenceLine y={amber} stroke="#ea9c16" strokeDasharray="5 3"/>
          <ReferenceLine y={red} stroke="#f45e69" strokeDasharray="5 3"/>
          <Line name="P(miss)" unit="%" dataKey="risk" stroke="var(--accent)" strokeWidth={2.5}
            isAnimationActive={false} dot={samples.length<15?{r:3}:false}/>
        </LineChart>
      </ResponsiveContainer>
    </div>
    <h4>Static rule vs Fog Mode</h4>
    <div className="compare"><span>Delay &gt; {rule.walk+rule.buffer} min<b>{baseline?clock(baseline):'No alert'}</b></span>
      <span>Fog Mode<b>{fog?clock(fog):'No alert'}</b></span></div>
    <p className="hint">First qualifying readings observed here, in IST. State also depends on timing and repeated readings.</p>
  </section>
}
