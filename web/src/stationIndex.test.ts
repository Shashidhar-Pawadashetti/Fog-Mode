import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import type { Network } from './rail'
import { stationsFor } from './stationIndex'

const network: Network = JSON.parse(readFileSync('public/data/stations.json', 'utf8'))
const { byCode, search } = stationsFor(network)

it('ships the same unique station codes, names and coordinates to Lambda and the map', () => {
  const lookup = JSON.parse(readFileSync('../backend/src/stations.json', 'utf8'))
  expect(byCode.size).toBeGreaterThan(9000)
  expect(byCode.size).toBe(network.stations.length)
  expect(new Set(network.stations.map(s => s.id)).size).toBe(byCode.size)
  expect(new Set(network.stations.map(s => s.state)).size).toBeGreaterThanOrEqual(32)
  expect(network.stations.every(s => s.state && s.name && /^[A-Z][A-Z0-9]{0,5}$/.test(s.code) &&
    s.point[0] >= 67.9 && s.point[0] <= 97.5 && s.point[1] >= 7.95 && s.point[1] <= 35.1)).toBe(true)
  expect(lookup).toEqual(Object.fromEntries(network.stations.map(s => [s.code, [s.name, ...s.point]])))
  expect(network.stations.filter(s => s.km != null)).toHaveLength(85)
})

it('ranks exact codes first across regions, including single-letter codes', () => {
  for (const code of ['NDLS','HWH','MAS','CSMT','R','S','BGM','UBL','SBC','SANG','MAO','DBRG','GHY','JAT','SVDK','BBS','TVC','PUNE','ADI','NZM','MMCT','SMVB',
    'DR','DDR','UJN','BSL','MCTM','VGLJ','NOLI','PYGS','KSNA']) {
    expect(search(code.toLowerCase())[0]?.code, code).toEqual(code)
  }
})

it('matches earlier codes, city aliases, regional scripts, and district or state terms', () => {
  for (const [query,code] of [['CSTM','CSMT'],['BCT','MMCT'],['HNZM','NZM'],['JHS','VGLJ'],['UHP','MCTM'],['Allahabad','PRYJ'],
    ['Belgaum','BGM'],['Mysuru','MYS'],['Trivandrum','TVC'],['नई दिल्ली','NDLS'],
    ['Kolkata','HWH'],['Mumbai','CSMT'],['Madgaon Goa','MAO'],['Chiplun','CHI']]) {
    expect(search(query).map(s => s.code), query).toContain(code)
  }
  expect(search('station that does not exist')).toEqual([])
  expect(search('a').length).toBeLessThanOrEqual(8)
})
