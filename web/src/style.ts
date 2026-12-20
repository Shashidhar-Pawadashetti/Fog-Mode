import type { StyleSpecification } from 'maplibre-gl'
import { anchors, keyStops, title, type Network } from './rail'

export function style(network: Network, dark: boolean, corridor = true): StyleSpecification {
  const land = dark ? '#14202c' : '#f3f1e9'
  const line = dark ? '#49e2dc' : '#007c82'
  const ink = dark ? '#f0f6ff' : '#132e3d'
  const all = network.stations.map(s => ({
    type: 'Feature' as const,
    geometry: { type: 'Point' as const, coordinates: s.point },
    properties: {
      id: s.id, name: title(s), route: corridor && s.km !== undefined,
      major: !!s.major || anchors.includes(s.code) || ['CSMT','NDLS','HWH','MAS','PUNE','MAO','GHY','JAT','SANG','DBRG','TVC','PNBE','ADI','BBS','SVDK','R'].includes(s.code),
      rank: corridor && anchors.includes(s.code) ? 0 : corridor && keyStops.includes(s.code) ? 1 : corridor && s.km !== undefined ? 2 : 3,
    },
  }))
  return {
    version: 8,
    glyphs: 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf',
    sources: {
      base: { type: 'vector', url: 'https://tiles.openfreemap.org/planet' },
      tracks: { type: 'geojson', data: '/data/tracks.geojson' },
      corridor: { type: 'geojson', data: '/data/corridor.geojson', tolerance: 0.1 },
      stations: { type: 'geojson', data: { type: 'FeatureCollection', features: all } },
    },
    layers: [
      { id: 'land', type: 'background', paint: { 'background-color': land } },
      { id: 'forest', type: 'fill', source: 'base', 'source-layer': 'landcover',
        filter: ['in', 'class', 'wood', 'grass'],
        paint: { 'fill-color': dark ? '#193633' : '#cedfc7', 'fill-opacity': 0.74 } },
      { id: 'urban', type: 'fill', source: 'base', 'source-layer': 'landuse',
        paint: { 'fill-color': dark ? '#22303e' : '#e5e2d8', 'fill-opacity': .65 } },
      { id: 'water', type: 'fill', source: 'base', 'source-layer': 'water',
        paint: { 'fill-color': dark ? '#081625' : '#b8dcee' } },
      { id: 'rivers', type: 'line', source: 'base', 'source-layer': 'waterway',
        paint: { 'line-color': dark ? '#284458' : '#a4d2e4', 'line-width': 1.2 } },
      { id: 'roads', type: 'line', source: 'base', 'source-layer': 'transportation',
        filter: ['!in', 'class', 'rail', 'transit', 'path'],
        paint: { 'line-color': dark ? '#32404e' : '#ffffff', 'line-opacity': dark ? .52 : .95,
          'line-width': ['interpolate', ['linear'], ['zoom'], 5, .6, 10, 1.3, 16, 5] } },
      { id: 'borders', type: 'line', source: 'base', 'source-layer': 'boundary',
        filter: ['<=', 'admin_level', 4],
        paint: { 'line-color': dark ? '#606782' : '#a49fb5', 'line-dasharray': [4, 3], 'line-width': 1.3,
          'line-opacity': ['interpolate', ['linear'], ['zoom'], 3, .28, 7, .9] } },
      { id: 'national-tracks', type: 'line', source: 'base', 'source-layer': 'transportation',
        filter: ['==', 'class', 'rail'],
        paint: { 'line-color': dark ? '#8099b3' : '#8198a5', 'line-opacity': .65,
          'line-width': ['interpolate', ['linear'], ['zoom'], 5, 1, 10, 2, 15, 3] } },
      { id: 'tracks', type: 'line', source: 'tracks', minzoom: 5,
        paint: { 'line-color': dark ? '#8099b3' : '#8198a5', 'line-opacity': .78,
          'line-width': ['interpolate', ['linear'], ['zoom'], 5, 1.25, 9, 2.2, 15, 3] } },
      { id: 'glow', type: 'line', source: 'corridor',
        paint: { 'line-color': line, 'line-opacity': .28, 'line-width': 13, 'line-blur': 8 } },
      { id: 'route', type: 'line', source: 'corridor', layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': line, 'line-width': ['interpolate',['linear'],['zoom'], 5, 3, 9, 5, 15, 7] } },
      { id: 'dots', type: 'circle', source: 'stations', minzoom: 2,
        layout: { 'circle-sort-key': ['-', 4, ['get','rank']] },
        paint: {
          'circle-color': ['case', ['get','route'], land, ['get','major'], line, dark ? '#8096ab' : '#ffffff'],
          'circle-radius': ['step', ['zoom'], ['case', ['get','major'], 2.8, 0], 6, ['case', ['<=',['get','rank'],1],4, ['get','major'],3,1.3], 8, 2, 9, 3, 12, 5],
          'circle-stroke-color': ['case', ['get','route'], line, dark ? '#223245' : '#78909f'],
          'circle-stroke-width': ['step',['zoom'], ['case',['get','major'],1,0], 6, ['case',['<=',['get','rank'],1],2,0.5], 8, ['case', ['get','route'], 1.8, 1]],
        } },
      { id: 'labels', type: 'symbol', source: 'stations', minzoom: 2,
        filter: ['>', 'rank', 0],
        layout: { 'text-field': ['step', ['zoom'], ['case',['get','major'],['get','name'],''],
            6, ['case',['any',['==',['get','rank'],1],['get','major']],['get','name'],''],
            9, ['case',['any',['get','route'],['get','major']],['get','name'],''], 10, ['get','name']],
          'symbol-sort-key': ['get','rank'], 'text-font': ['Noto Sans Regular'],
          'text-variable-anchor': ['left','right','top','bottom'], 'text-radial-offset': 1,
          'text-size': ['interpolate',['linear'],['zoom'], 6, 13, 12, 14] },
        paint: { 'text-color': ink, 'text-halo-color': land, 'text-halo-width': 2 } },
      { id: 'places', type: 'symbol', source: 'base', 'source-layer': 'place',
        filter: ['all',
          ['in', ['get', 'class'], ['literal', ['city','town','state','country','village','suburb']]],
          ['!', ['in', ['coalesce',['get','name:en'],['get','name'],''], ['literal', [
            'Belgaum','Belagavi','Hubballi','Hubli','Bengaluru','Bangalore','Tumakuru','Tumkur',
            'Davanagere','Davangere','Haveri','Arsikere','Birur','Londa',
          ]]]],
        ],
        layout: {
          'text-field': ['coalesce',['get','name:en'],['get','name']],
          'text-font': ['Noto Sans Regular'], 'text-padding': 10,
          'text-size': ['match',['get','class'],'country',18,'state',16,'city',12,10],
          'text-letter-spacing': .07, 'symbol-sort-key': ['get','rank'],
        },
        paint: { 'text-opacity': ['interpolate',['linear'],['zoom'], 3, .5, 7, 1],
          'text-color': dark ? '#92a3b4' : '#6b7980', 'text-halo-color': land, 'text-halo-width': 1.2 } },
    ],
  }
}
