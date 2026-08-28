import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'

const ChatWorkspace = lazy(() => import('./pages/chat-workspace'))

export function RootApp() {
  return (
    <Suspense fallback={<div className="route-loading" role="status">正在打开工作台…</div>}>
      <Routes>
        <Route index element={<Navigate to="/chat" replace />} />
        <Route path="/chat" element={<ChatWorkspace />} />
        <Route path="/chat/:conversationId" element={<ChatWorkspace />} />
        <Route path="*" element={<Navigate to="/chat" replace />} />
      </Routes>
    </Suspense>
  )
}
