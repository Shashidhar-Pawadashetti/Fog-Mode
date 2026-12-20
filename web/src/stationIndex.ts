import { aliases, keyStops, type Network, type Station } from './rail'

function normalize(value: string) {
  return value.toLowerCase().normalize('NFC').replace(/[^\p{L}\p{M}\p{N}]+/gu, ' ').trim()
}

export function stationIndex(network: Network) {
  const byCode = new Map(network.stations.map(s => [s.code, s]))
  const suggestions = ['NDLS', 'CSMT', 'HWH', 'MAS', 'BGM', 'UBL', 'SBC'].map(c => byCode.get(c)).filter(Boolean) as Station[]
  const entries = network.stations.map(s => {
    const names = [s.name, s.local, aliases[s.code], ...(s.aliases ?? [])].filter(Boolean).map(normalize)
    const area = normalize([s.district, s.state].join(' '))
    return { s, names, area, text: [s.code.toLowerCase(), ...names, area].join(' '),
      major: s.major || keyStops.includes(s.code) || suggestions.includes(s) }
  })

  function search(query: string) {
    const term = normalize(query)
    if (!term) return suggestions
    const code = term.toUpperCase()
    const words = term.split(' ')
    const results: Station[][] = Array.from({ length: 10 }, () => [])
    for (const { s, names, text, area, major } of entries) {
      if (!words.every(word => text.includes(word))) continue
      let rank = 8
      if (s.code === code) rank = 0
      else if (names.includes(term)) rank = 1
      else if (names.some(n => n.startsWith(term))) rank = 2
      else if (s.code.startsWith(code)) rank = 4
      else if (names.some(n => n.includes(term)) || words.length > 1) rank = 6
      else if (!area.includes(term)) continue
      if (rank >= 2 && !major) rank++
      if (results[rank].length < 8) results[rank].push(s)
    }
    return results.flat().slice(0, 8)
  }
  return { byCode, search }
}

const indexes = new WeakMap<Network, ReturnType<typeof stationIndex>>()

export function stationsFor(network: Network) {
  if (!indexes.has(network)) indexes.set(network, stationIndex(network))
  return indexes.get(network)!
}
