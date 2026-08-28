import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

import { formalProxyPlugin } from './server/formal-proxy.ts'

export default defineConfig({
  plugins: [react(), formalProxyPlugin()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined
          if (id.includes('@tanstack/react-query')) return 'data-client'
          if (id.includes('lucide-react')) return 'icon-library'
          if (id.includes('/react/') || id.includes('/react-dom/') || id.includes('react-router')) {
            return 'react-core'
          }
          if (id.includes('/antd/') || id.includes('/@ant-design/') || id.includes('/rc-')) {
            return 'ui-library'
          }
          return 'vendor'
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    include: ['src/**/*.test.{ts,tsx}', 'server/**/*.test.ts'],
    setupFiles: './src/test/setup.ts',
    css: true,
    restoreMocks: true,
  },
})
