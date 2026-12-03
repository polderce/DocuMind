import { useMemo, useSyncExternalStore } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router'
import { workspaceApi } from './api'
import { AuthView } from './auth-view'
import { Chat, Chats, NewChat } from './chat'
import { Base, Library } from './library'
import type { AuthSession } from './session'
import { WorkspaceShell } from './workspace'

export function App({ auth }: { auth: AuthSession }) {
  const { account, notice, signedOut } = useSyncExternalStore(auth.subscribe, auth.getSnapshot)
  const location = useLocation()
  const api = useMemo(() => account && workspaceApi(account.api), [account])

  if (!account || !api) {
    return (
      <Routes>
        <Route path="/login" element={<AuthView key="login" auth={auth} register={false} notice={notice} />} />
        <Route path="/register" element={<AuthView key="register" auth={auth} register notice={notice} />} />
        <Route path="*" element={<Navigate to="/login" replace state={signedOut ? undefined : { from: location.pathname }} />} />
      </Routes>
    )
  }

  const from = location.state?.from
  const destination = typeof from === 'string' && /^\/(knowledge-bases|conversations)(\/|$)/.test(from) ? from : '/knowledge-bases'
  return (
    <Routes>
      <Route element={<WorkspaceShell key={account.user.id} user={account.user} api={api} logout={() => { void auth.logout() }} />}>
        <Route path="/knowledge-bases" element={<Library />} />
        <Route path="/knowledge-bases/:id" element={<Base />} />
        <Route path="/conversations" element={<Chats />} />
        <Route path="/conversations/new" element={<NewChat />} />
        <Route path="/conversations/:id" element={<Chat />} />
      </Route>
      <Route path="/login" element={<Navigate to={destination} replace />} />
      <Route path="/register" element={<Navigate to={destination} replace />} />
      <Route path="*" element={<Navigate to="/knowledge-bases" replace />} />
    </Routes>
  )
}
