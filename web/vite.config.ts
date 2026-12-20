import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'
import { sourceFor } from './src/api/source'

export default defineConfig(({ mode }) => {
  const source = sourceFor(mode, loadEnv(mode, process.cwd()).VITE_DATA_SOURCE)
  const loopback = source === 'cloud' || source === 'integration' ? {
    host: '127.0.0.1', port: 5174, strictPort: true,
    proxy: {
      '^/api/(create-trip|planner/trains|trip-state/[^/]+|sim/(delay|freeze|reset))$': {
        target: source === 'cloud' ? 'http://127.0.0.1:3002' : 'http://127.0.0.1:3001', changeOrigin: true,
        rewrite: (path: string) => path.slice(4),
      },
    },
  } : {}
  return {
    plugins: [react(), tailwind()],
    build: {
      outDir: mode === 'mock' ? '.cache/mock-dist' : 'dist',
      // Keep the lazy map engine cacheable across application releases.
      rollupOptions: { output: { manualChunks: { maplibre: ['maplibre-gl'] } } },
    },
    server: { watch: { ignored: ['**/.cache/**'] }, ...loopback },
    preview: loopback,
  }
})
