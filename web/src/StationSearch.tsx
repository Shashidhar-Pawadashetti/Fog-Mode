import { useId, useRef, useState } from 'react'
import { MapPin, Search } from 'lucide-react'
import { stationsFor } from './stationIndex'
import { title, type Network, type Station } from './rail'

interface Props {
  network: Network
  label: string
  code?: string
  onSelect: (station: Station) => void
}

export function StationSearch({ network, label, code, onSelect }: Props) {
  const id = useId()
  const field = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  const index = stationsFor(network)
  const selected = code ? index.byCode.get(code) : undefined
  const results = open ? index.search(query) : []
  function close() {
    setOpen(false)
    setQuery('')
    setActive(0)
  }
  function choose(station: Station) {
    onSelect(station)
    close()
  }
  return <div className={code ? 'route-search relative' : 'search relative'} onBlur={e => {
    if (!e.currentTarget.contains(e.relatedTarget)) close()
  }}>
    {code ? <label htmlFor={id}>{label}</label> : <Search size={18}/>}
    <input ref={field} id={id} aria-label={label} role="combobox" aria-autocomplete="list"
      aria-expanded={open} aria-controls={id + '-matches'} autoComplete="off"
      aria-activedescendant={results[active] ? id + '-' + active : undefined}
      placeholder={code ? 'Station or code' : 'Station name or code'}
      value={selected && !open ? selected.code + ' · ' + title(selected) : query}
      onClick={() => setOpen(true)} onFocus={() => setOpen(true)}
      onChange={e => { setQuery(e.target.value); setOpen(true); setActive(0) }}
      onKeyDown={e => {
        const input = e.currentTarget
        if (e.key === 'Escape') { close(); input.blur() }
        if (e.key === 'Enter' && open) {
          e.preventDefault()
          if (results[active]) { choose(results[active]); input.blur() }
        }
        if (results.length && ['ArrowDown','ArrowUp'].includes(e.key)) {
          e.preventDefault()
          const next = (active + (e.key === 'ArrowDown' ? 1 : -1) + results.length) % results.length
          setActive(next)
          document.getElementById(id + '-' + next)?.scrollIntoView({ block: 'nearest' })
        }
      }}/>
    {open && <div id={id + '-matches'} className="matches panel" role="listbox" aria-label={label + ' results'}>
      {!results.length && <p className="p-4">No matching station</p>}
      {results.map((s,i) => <button key={s.code} id={id + '-' + i} type="button" role="option" tabIndex={-1}
        aria-selected={i === active} onMouseDown={e => e.preventDefault()}
        onClick={() => { choose(s); field.current?.blur() }}>
        <MapPin size={15}/><span className="flex-1 text-left">{s.name}
          <small>{[s.district, s.state].filter(Boolean).join(' · ')}</small></span>
        <strong>{s.code}</strong>
      </button>)}
    </div>}
  </div>
}
