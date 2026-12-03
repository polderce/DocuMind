import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const proxy = {
  '/api/': {
    target: process.env.DOCUMIND_API_TARGET ?? 'http://127.0.0.1:8000',
    rewrite: (path: string) => path.slice('/api'.length),
  },
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { host: '127.0.0.1', strictPort: true, proxy },
  preview: { host: '127.0.0.1', strictPort: true, proxy },
})
