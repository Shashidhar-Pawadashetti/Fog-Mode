import { create } from 'zustand'
import type { TripState, RiderProfile } from './contract'
import { trips, tripId, TripApiError } from './service'
import { useJourney } from '../journey/store'
import { profiles } from '../journey/plan'

export const thresholds = {normal:[25,60], luggage:[22,55], 'step-free':[20,50]}
export const rank = { CLEAR:0, AMBER:1, RED:2 }
export interface Trace {
  samples: { at:number; risk:number }[]
  baseline?:number
  fog?:number
  notice?:TripState & { previousState: TripState['state'] }
  previous?:TripState['state']
}
export function record(old:Trace,t:TripState,profile:RiderProfile,at=Date.now()):Trace {
  if (t.pMiss === null || t.riskAvailable === false) {
    // Keep the last known level, without presenting stale advice during an
    // outage. A new trip can already be Red on its first usable report.
    return { ...old, notice: undefined, previous: old.previous ?? t.state }
  }
  const rule = profiles[profile]
  const previous = old.previous
  return {
    samples:[...old.samples.slice(-119),{at,risk:Math.round(t.pMiss*10000)/100}],
    baseline:old.baseline ?? ((t.leg1.delayMin ?? 0) > rule.walk+rule.buffer ? at : undefined),
    fog:old.fog ?? (t.state !== 'CLEAR' ? at : undefined),
    notice:previous && previous !== t.state ? { ...t, previousState:previous } : old.notice,
    previous:t.state,
  }
}
interface Watch {
  trace:Trace
  busy:boolean
  problem:string
  frozen:boolean
  patchy:boolean
}
export const useWatch=create<Watch>(()=>({trace:{samples:[]},busy:false,problem:'',frozen:false,patchy:false}))
let sequence=0
let controller:AbortController|undefined
let current=''
let timer:ReturnType<typeof setTimeout>|undefined
function cancel(){
  clearTimeout(timer)
  controller?.abort()
  return ++sequence
}
function publish(t:TripState,reset=false){
  if(t.riderProfile) useJourney.setState({rider:t.riderProfile})
  const journey=useJourney.getState()
  useWatch.setState({
    trace:record(reset?{samples:[]}:useWatch.getState().trace,t,journey.rider),
    problem:'',
    ...(t.simulation?{frozen:t.simulation.frozen,patchy:t.simulation.patchy}:{}),
  })
  useJourney.setState({trip:t,loading:false,error:undefined})
}
export function follow(t:TripState, id=t.tripId){
  cancel()
  current=id
  useWatch.setState({busy:false,frozen:!!t.simulation?.frozen,patchy:!!t.simulation?.patchy})
  publish(t,true)
  timer=setTimeout(refresh,4000)
}
export function stop(){
  cancel()
  current=''
  useWatch.setState({trace:{samples:[]},problem:'',busy:false,frozen:false,patchy:false})
}
export function refresh(){ return command('read') }
export async function command(action:'read'|'delay'|'reset'|'freeze'|'patchy',minutes=0,leg:'L1'|'L2'='L1'){
  if (!current || useWatch.getState().busy) return
  const token=cancel()
  const tripId=current
  controller=new AbortController()
  const state=useWatch.getState()
  const freeze=action==='freeze'?!state.frozen:state.frozen
  const patchy=action==='patchy'?!state.patchy:state.patchy
  let reset=false
  try{
    if(action!=='read'){
      useWatch.setState({busy:true,problem:''})
      if(action==='delay') await trips.simulate('delay',{tripId,addMinutes:minutes,...(leg==='L2'?{leg}:{})})
      if(action==='freeze') await trips.simulate('freeze',{tripId,freeze})
      if(action==='patchy') await trips.simulate('freeze',{tripId,freeze,patchy})
      if(action==='reset') await trips.simulate('reset',{tripId})
      if(token!==sequence)return
      reset=action==='reset'
      if(reset) useWatch.setState({frozen:false,patchy:false,trace:{samples:[]}})
      if(action==='freeze') useWatch.setState({frozen:freeze})
      if(action==='patchy') useWatch.setState({patchy:patchy})
    }
    const t=await trips.getState(tripId,controller.signal)
    if(token===sequence)publish(t,reset)
  }catch(error){
    if(token===sequence && error instanceof TripApiError && [401,403,404].includes(error.status)){
      stop()
      useJourney.setState({trip:undefined,plan:undefined,timing:undefined,editing:true,loading:false})
      useWatch.setState({problem:'Trip expired or access lost. Sign in again or create a new trip.'})
      return
    }
    if(token===sequence)useWatch.setState({problem:action==='read'?'Update failed. Showing last reading.':'Could not confirm command. Check state before repeating.'})
  }finally{
    if(token===sequence){
      useWatch.setState({busy:false})
      timer=setTimeout(refresh,4000)
    }
  }
}
export async function initial(){
  stop()
  if(!tripId){useJourney.setState({loading:false,editing:true});return}
  // Older snapshots omit riderProfile. Default to normal unless configured.
  const rider=import.meta.env.VITE_RIDER_PROFILE
  useJourney.setState({rider:rider==='luggage'||rider==='step-free'?rider:'normal'})
  const token=sequence
  useJourney.setState({loading:true,error:undefined})
  try{
    const t=await trips.getState(tripId)
    if(token===sequence)follow(t,tripId)
  }catch{
    if(token===sequence)useJourney.setState({loading:false,error:'Could not load trip. Check the API connection.'})
  }
}
