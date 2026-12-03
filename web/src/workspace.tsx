import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, NavLink, Outlet, useLocation } from 'react-router'
import type { WorkspaceApi } from './api'
import type { User } from './contracts'
import type { Draft, Workspace } from './workspace-data'
import { keys } from './workspace-data'
import { Brand, formatDate, scopeLabel } from './ui'

export function WorkspaceShell({ api, user, logout }: { api: WorkspaceApi; user: User; logout: () => void }) {
  const location = useLocation()
  const [mobileOpen, setMobileOpen] = useState(false)
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const [pendingQuestions] = useState(() => new Set<string>())
  const bases = useQuery({ queryKey: keys.bases, queryFn: ({ signal }) => api.bases(signal) })
  const conversations = useQuery({ queryKey: keys.conversations, queryFn: ({ signal }) => api.conversations(signal) })
  const workspace: Workspace = {
    api,
    bases: bases.data ?? [],
    conversations: conversations.data ?? [],
    drafts,
    changeDraft: (id, update) =>
      setDrafts((current) => ({ ...current, [id]: update(current[id] ?? { text: '' }) })),
    pendingQuestions,
  }
  const inChat = location.pathname.startsWith('/conversations')
  const closeMenu = () => setMobileOpen(false)

  return (
    <div className="app-shell">
      <a className="skip-link" href="#workspace-main">Skip to content</a>
      <aside className={'sidebar ' + (mobileOpen ? 'mobile-open' : '')} id="workspace-sidebar">
        <Link to="/knowledge-bases" className="brand-link" onClick={closeMenu}><Brand /></Link>
        <nav className="side-nav" aria-label="Workspace">
          <div className="nav-block">
            <NavLink className="nav-title" to="/knowledge-bases" end onClick={closeMenu}>
              <span className="nav-icon folder-icon" aria-hidden="true" />Knowledge bases
            </NavLink>
            {workspace.bases.slice(0, 8).map((base) =>
              <NavLink className="nav-item" to={'/knowledge-bases/' + base.id} key={base.id} onClick={closeMenu}>
                <span className="nav-dot" aria-hidden="true" /><span className="truncate">{base.name}</span>
              </NavLink>,
            )}
          </div>
          <div className="nav-block">
            <NavLink className="nav-title" to="/conversations" end onClick={closeMenu}>
              <span className="nav-icon chat-icon" aria-hidden="true" />Conversations
            </NavLink>
            {workspace.conversations.slice(0, 8).map((chat) => {
              const scope = chat.scope
              const title = scope.type === 'knowledge_base'
                ? workspace.bases.find((base) => base.id === scope.knowledge_base_id)?.name ?? scopeLabel[scope.type]
                : scopeLabel[scope.type]
              return <NavLink className="nav-item" to={'/conversations/' + chat.id} key={chat.id} onClick={closeMenu}>
                <span className="nav-dot" aria-hidden="true" /><span className="truncate" title={title}>{title} · {formatDate(chat.created_at)}</span>
              </NavLink>
            })}
          </div>
        </nav>
        <div className="sidebar-bottom">
          <Link className="btn secondary sidebar-action" to="/conversations/new" onClick={closeMenu}><span aria-hidden="true">＋</span> New conversation</Link>
          <div className="account">
            <span className="avatar" aria-hidden="true">{user.email.slice(0, 1).toUpperCase()}</span>
            <span className="account-email truncate" title={user.email}>{user.email}</span>
            <button type="button" className="icon-btn" aria-label="Sign out" title="Sign out" onClick={logout}>↪</button>
          </div>
        </div>
      </aside>
      <div className="workspace">
        <header className="topbar">
          <button className="btn secondary lg:hidden" type="button" onClick={() => setMobileOpen(!mobileOpen)} aria-controls="workspace-sidebar" aria-expanded={mobileOpen}>Menu</button>
          <div className="breadcrumbs"><span>Workspace</span><span aria-hidden="true">/</span><strong>{inChat ? 'Conversations' : 'Knowledge bases'}</strong></div>
        </header>
        <main className="main-content" id="workspace-main" tabIndex={-1}>
          <Outlet context={workspace} />
        </main>
      </div>
    </div>
  )
}
