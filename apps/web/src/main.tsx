import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App as AntApp, ConfigProvider } from 'antd'
import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'

import { RootApp } from './root-app'
import './styles.css'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: false, staleTime: 5_000 },
    mutations: { retry: false },
  },
})

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ConfigProvider
      theme={{
        token: {
          colorPrimary: '#2f756d',
          colorInfo: '#356f9f',
          colorSuccess: '#347557',
          colorWarning: '#a96f20',
          colorError: '#b44848',
          colorBgBase: '#f4f6f7',
          colorBgContainer: '#ffffff',
          colorBorder: '#dce2e5',
          colorText: '#20292f',
          colorTextSecondary: '#65727b',
          borderRadius: 10,
          fontFamily:
            '-apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif',
        },
        components: {
          Button: { controlHeight: 38, fontWeight: 600 },
          Drawer: { colorBgElevated: '#ffffff' },
          Input: { activeShadow: '0 0 0 2px rgb(47 117 109 / 12%)' },
          Modal: { borderRadiusLG: 14 },
        },
      }}
    >
      <AntApp>
        <QueryClientProvider client={queryClient}>
          <BrowserRouter>
            <RootApp />
          </BrowserRouter>
        </QueryClientProvider>
      </AntApp>
    </ConfigProvider>
  </React.StrictMode>,
)
