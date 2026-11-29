import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

// The FastAPI backend uses cookie sessions + CSRF tokens and has no CORS
// configuration. Serving the API through this proxy makes the browser see a
// single origin, so the existing backend works unchanged.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const backend = env.CURIO_BACKEND_URL || 'http://127.0.0.1:8000'
  const proxy = {
    '/backend': {
      target: backend,
      changeOrigin: true,
      rewrite: (path) => path.replace(/^\/backend/, '') || '/',
    },
  }

  return {
    plugins: [react()],
    server: { port: Number(env.PORT) || 5173, proxy },
    preview: { port: 4173, proxy },
    build: {
      target: 'es2020',
      chunkSizeWarningLimit: 600,
      rollupOptions: {
        output: {
          manualChunks: {
            react: ['react', 'react-dom', 'react-router-dom'],
          },
        },
      },
    },
  }
})
