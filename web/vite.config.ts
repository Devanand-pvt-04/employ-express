import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// In dev, the UI runs on :5173 and forwards /api to the FastAPI backend.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': process.env.VITE_API_PROXY ?? 'http://localhost:8000',
    },
  },
})
