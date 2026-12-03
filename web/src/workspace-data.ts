import { useQuery } from '@tanstack/react-query'
import { useOutletContext } from 'react-router'
import type { WorkspaceApi } from './api'
import type { Conversation, Doc, History, KnowledgeBase } from './contracts'

export const keys = {
  bases: ['bases'] as const,
  docs: ['documents'] as const,
  documents: (base?: string) => ['documents', base ?? 'all'] as const,
  conversations: ['conversations'] as const,
  histories: ['history'] as const,
  history: (id: string) => ['history', id] as const,
  citations: ['citations'] as const,
}

export interface Draft {
  text: string
  sending?: boolean
  error?: unknown
  notice?: string
  attempt?: { text: string; after: number }
}

export interface Workspace {
  api: WorkspaceApi
  bases: KnowledgeBase[]
  conversations: Conversation[]
  drafts: Record<string, Draft>
  changeDraft: (id: string, update: (draft: Draft) => Draft) => void
  pendingQuestions: Set<string>
}

export function useWorkspace() {
  return useOutletContext<Workspace>()
}

export function useDocuments(api: WorkspaceApi, base?: string, enabled = true) {
  return useQuery({
    queryKey: keys.documents(base),
    queryFn: ({ signal }) => api.docs(base, signal),
    enabled,
    refetchInterval: (query) => query.state.data?.some(isProcessing) ? 2_500 : false,
  })
}

function isProcessing(doc: Doc) {
  return doc.deletion_state === 'active' && (doc.status === 'pending' || doc.status === 'processing')
}

export function addTurn(history: History, turn: { question: History['messages'][number]; answer: History['messages'][number] }): History {
  const messages = new Map(history.messages.map((message) => [message.id, message]))
  for (const message of [turn.question, turn.answer]) messages.set(message.id, message)
  return { ...history, messages: [...messages.values()].sort((a, b) => a.position - b.position) }
}
