import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { distance, lineString, nearestPointOnLine, length } from '@turf/turf'

const query = '[out:json][timeout:120];area["ISO3166-2"="IN-KA"]->.a;(node["railway"~"^(station|halt)$"](area.a);way[railway=rail][!service](area.a););out geom;'
const input = process.argv[2]
const data = input ? JSON.parse(readFileSync(input)) : await download()

async function download() {
  const url = new URL('https://overpass-api.de/api/interpreter')
  url.searchParams.set('data', query)
  const res = await fetch(url, { headers: { 'User-Agent': 'FogMode-Karnataka-Rail-Study/0.1' } })
  if (!res.ok) throw Error('Overpass returned ' + res.status)
  return res.json()
}

if (data.remark || !data.elements?.length) throw Error(data.remark || 'Empty extract')
const graph = new Map()
const xy = new Map()
const tracks = []
const stations = []
const coordinates = p => [p.lon, p.lat]
for (const element of data.elements) {
  const t = element.tags
  if (element.type === 'node') {
    if (['subway', 'light_rail', 'monorail'].includes(t.station) || t.subway === 'yes') continue
    const name = t['name:en'] || t.name
    if (name) stations.push({
      id: element.id, name, code: t.ref || '', point: coordinates(element),
      local: t['name:kn'] || '', kind: t.railway,
    })
    continue
  }
  if (t.service || t.railway !== 'rail' || t.usage === 'industrial') continue
  const points = element.geometry.map(coordinates)
  tracks.push(points)
  // Shared OSM node IDs represent switches. Crossings without one stay separate.
  element.nodes.forEach((id, i, ids) => {
    xy.set(id, points[i])
    if (!graph.has(id)) graph.set(id, new Map())
    if (!i || id === ids[i-1]) return
    const a = ids[i-1]
    const km = distance(points[i-1], points[i])
    graph.get(a).set(id, km)
    graph.get(id).set(a, km)
  })
}

function nearestNode(code) {
  const station = stations.find(s => s.code === code)
  if (!station) throw Error('Missing station ' + code)
  let best = Infinity, key
  for (const [id, p] of xy) {
    const km = distance(p, station.point)
    if (km < best) { best = km; key = id }
  }
  console.log(code, station.name, best.toFixed(3), 'km from node', key)
  if (best > 0.5) throw Error('Station too far from track')
  return key
}

// Dijkstra on the undirected rail graph. Never bridge disconnected tracks.
function path(start, arrived) {
  const queue = [[0, start]]
  const costs = new Map([[start, 0]])
  const prev = new Map()
  while (queue.length) {
    queue.sort((a, b) => b[0] - a[0])
    const [cost, id] = queue.pop()
    if (arrived(id)) {
      const result = [id]
      while (result.at(-1) !== start) result.push(prev.get(result.at(-1)))
      return result.reverse()
    }
    if (cost > costs.get(id)) continue
    for (const [next, km] of graph.get(id)) {
      if (cost + km >= (costs.get(next) ?? Infinity)) continue
      costs.set(next, cost + km)
      prev.set(next, id)
      queue.push([cost + km, next])
    }
  }
  throw Error('No connected path ' + start + ' (' + costs.size + ' reachable)')
}

const [origin, hub] = ['BGM','UBL'].map(nearestNode)
// SBC has separate platform tracks. Use a reachable platform on the north
// approach instead of forcing the nearest node on an isolated track.
const city = stations.find(s => s.code === 'SBC').point
const ids = [
  ...path(origin, id => id === hub),
  ...path(hub, id => distance(xy.get(id), city) < 0.18).slice(1),
]
if (new Set(ids).size !== ids.length) throw Error('Route doubles back at the interchange')
const corridor = lineString(ids.map(id => xy.get(id)))
const end = nearestPointOnLine(corridor, city)
corridor.geometry.coordinates.splice(end.properties.index + 1, Infinity, end.geometry.coordinates)
const total = length(corridor)
const round = n => Math.round(n * 1000) / 1000

for (const s of stations) {
  // Fast bounding-box prefilter before exact geodesic projection.
  if (!corridor.geometry.coordinates.some(p =>
    Math.abs(p[0]-s.point[0]) < .03 && Math.abs(p[1]-s.point[1]) < .03)) continue
  const snapped = nearestPointOnLine(corridor, s.point)
  if (snapped.properties.dist > 0.35) continue
  s.km = round(snapped.properties.location)
  s.point = snapped.geometry.coordinates
}
const stops = stations.filter(s => s.km !== undefined).sort((a,b) => a.km - b.km)
console.log(stops.map(s => s.code + '=' + s.km).join(' '))
console.log({ tracks: tracks.length, stations: stations.length, stops: stops.length, total, points: ids.length })
if (!stops.some(s => s.code === 'YPR')) throw Error('Expected approach via Yesvantpur')
if (stops[0]?.code !== 'BGM' || stops.at(-1)?.code !== 'SBC' || !stops.some(s => s.code === 'UBL')) {
  throw Error('Unexpected corridor endpoints or missing interchange')
}
mkdirSync('public/data', { recursive: true })
const save = (file, value) => writeFileSync('public/data/' + file, JSON.stringify(value) + '\n')
save('tracks.geojson', { type: 'MultiLineString', coordinates: tracks })
save('corridor.geojson', corridor.geometry)
// Official published whole-km timetable anchors; retain OSM geometry distance.
const hubKm = stops.find(s => s.code === 'UBL').km
const terminalKm = stops.at(-1).km
for (const s of stops) {
  s.geometryKm = s.km
  s.km = round(s.km <= hubKm ? s.km * 142 / hubKm : 142 + (s.km - hubKm) * 469 / (terminalKm - hubKm))
}
writeFileSync('scripts/karnataka.json', JSON.stringify({
  asOf: data.osm3s.timestamp_osm_base, totalKm: 611, geometryTotalKm: round(total), stations,
}) + '\n')
console.log('Run python scripts/stations.py to rebuild the nationwide directory.')
