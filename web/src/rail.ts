import { create } from 'zustand'

export interface Station {
  id: number
  name: string
  local: string
  code: string
  kind: 'station' | 'halt'
  point: [number, number]
  km?: number
  geometryKm?: number
}
export interface Network {
  asOf: string
  totalKm: number
  geometryTotalKm: number
  stations: Station[]
}
export const anchors = ['BGM', 'UBL', 'SBC']
export const keyStops = ['BGM', 'LD', 'UBL', 'HVR', 'DVG', 'RRB', 'ASK', 'TK', 'SBC']
export const aliases: Record<string, string> = {
  BGM: 'Belgaum', UBL: 'Hubli', SBC: 'Bangalore KSR Bengaluru City', TK: 'Tumkur',
  YPR: 'Yeshwanthpur', DVG: 'Davangere', MYS: 'Mysore', MAQ: 'Mangalore',
}
export function title(s: Station) {
  return s.code === 'SBC' ? 'Bengaluru' : s.name.replace(/ Junction$/, '')
}

interface MapState {
  dark: boolean
  tracks: boolean
  stations: boolean
  selected: Station | null
  focus: number
  select: (s: Station | null) => void
  toggle: (key: 'dark' | 'tracks' | 'stations') => void
}

export const useRail = create<MapState>((set) => ({
  dark: globalThis.localStorage?.getItem('theme') !== 'light',
  tracks: true,
  stations: true,
  selected: null,
  focus: 0,
  select: selected => set(state => ({ selected, focus: state.focus + 1 })),
  toggle: key => set(state => {
    if (key === 'dark') globalThis.localStorage?.setItem('theme', state.dark ? 'light' : 'dark')
    return { [key]: !state[key] }
  }),
}))
