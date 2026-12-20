import { create } from 'zustand'

export interface Station {
  id: number
  name: string
  local: string
  state?: string
  district?: string
  zone?: string
  aliases?: string[]
  major?: boolean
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
  CSMT: 'Mumbai CST Bombay Victoria Terminus VT', MMCT: 'Bombay Central', BDTS: 'Mumbai Bandra', LTT: 'Mumbai Kurla',
  HWH: 'Kolkata Calcutta Howrah', SDAH: 'Kolkata Sealdah Calcutta', KOAA: 'Calcutta Chitpur',
  NDLS: 'Delhi New Delhi', DLI: 'Old Delhi', NZM: 'Delhi Nizamuddin', ANVT: 'Delhi Anand Vihar',
  MAS: 'Madras Central MGR Chennai Central', MS: 'Madras Egmore Chennai',
  TVC: 'Trivandrum', ERS: 'Kochi Cochin', MAO: 'Goa Margao', KRMI: 'Goa Karmali',
  SC: 'Hyderabad Secunderabad', HYB: 'Hyderabad Deccan Nampally', BSB: 'Banaras Kashi',
  RKMP: 'Bhopal Habibganj', DDU: 'Mughalsarai MGS', PRYJ: 'Allahabad', BSBS: 'Manduadih',
  BNC: 'Bengaluru Cantonment', SMVB: 'Bengaluru Bangalore Baiyappanahalli',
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
  nationwide: boolean
  overview: () => void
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
  nationwide: false,
  overview: () => set(state => ({ nationwide: true, selected: null, focus: state.focus + 1 })),
  focus: 0,
  select: selected => set(state => ({ selected, nationwide: false, focus: state.focus + 1 })),
  toggle: key => set(state => {
    if (key === 'dark') globalThis.localStorage?.setItem('theme', state.dark ? 'light' : 'dark')
    return { [key]: !state[key] }
  }),
}))
