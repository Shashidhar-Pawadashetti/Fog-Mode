// The Vite proxy and the client must always agree about the active backend.
export function sourceFor(mode: string, configured?: string) {
  if (mode === 'cloud' || mode === 'integration' || mode === 'mock') return mode
  if (!configured || configured === 'cloud') return 'cloud'
  if (configured === 'mock' || configured === 'http') return configured
  throw new Error('VITE_DATA_SOURCE must be cloud, mock or http')
}
