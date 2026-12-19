import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'

export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwind()],
  server: {
    watch: { ignored: ['**/.cache/**'] },
    ...(['integration', 'cloud'].includes(mode) ? {
      host: '127.0.0.1', port: 5174, strictPort: true,
      proxy: {
        '^/api/(create-trip|trip-state/[^/]+|sim/(delay|freeze|reset))$': {
          target: mode === 'cloud' ? 'http://127.0.0.1:3002' : 'http://127.0.0.1:3001', changeOrigin: true,
          rewrite: (path: string) => path.slice(4),
        },
      },
    } : {}),
  },
}))
