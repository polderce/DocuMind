import type { Citation, Conversation, Doc, History, KnowledgeBase, ResolvedCitation, Scope, Turn } from './contracts'
import type { SessionApi } from './session'
import { jsonBody } from './transport'

const pageSize = 100
const segment = encodeURIComponent
const basePath = (id: string) => '/knowledge-bases/' + segment(id)
const docPath = (id: string) => '/documents/' + segment(id)
const chatPath = (id: string) => '/conversations/' + segment(id)

async function pages<T>(read: (page: string) => Promise<T[]>): Promise<T[]> {
  const items: T[] = []
  for (let offset = 0; ; offset += pageSize) {
    const page = await read(`limit=${pageSize}&offset=${offset}`)
    items.push(...page)
    if (page.length < pageSize) return items
  }
}

export function workspaceApi(api: SessionApi) {
  return {
    bases: (signal: AbortSignal) =>
      pages<KnowledgeBase>((page) => api.json('/knowledge-bases?' + page, { signal })),
    base: (id: string, signal: AbortSignal) => api.json<KnowledgeBase>(basePath(id), { signal }),
    doc: (id: string, signal: AbortSignal) => api.json<Doc>(docPath(id), { signal }),
    createBase: (name: string) => api.json<KnowledgeBase>('/knowledge-bases', jsonBody({ name })),
    renameBase: (id: string, name: string) =>
      api.json<KnowledgeBase>(basePath(id), { ...jsonBody({ name }), method: 'PATCH' }),
    deleteBase: (id: string, confirmed: boolean) =>
      api.json<void>(basePath(id) + (confirmed ? '?confirm=true' : ''), { method: 'DELETE' }),
    docs: (base: string | undefined, signal: AbortSignal) =>
      pages<Doc>((page) => api.json('/documents/?' + page +
        (base ? '&knowledge_base_id=' + segment(base) : ''), { signal })),
    upload: (base: string, file: File) => {
      const body = new FormData()
      body.append('file', file)
      return api.json<Doc>(basePath(base) + '/documents', { method: 'POST', body })
    },
    download: (id: string) => api.file(docPath(id) + '/content'),
    retryDoc: (id: string) => api.json<Doc>(docPath(id) + '/reprocess', { method: 'POST' }),
    deleteDoc: (id: string) => api.json<void>(docPath(id), { method: 'DELETE' }),
    conversations: (signal: AbortSignal) =>
      pages<Conversation>((page) => api.json('/conversations?' + page, { signal })),
    createChat: (scope: Scope) => api.json<Conversation>('/conversations', jsonBody({ scope })),
    history: async (id: string, signal?: AbortSignal): Promise<History> => {
      const first = await api.json<History>(chatPath(id) + '/messages?limit=' + pageSize, { signal })
      const messages = [...first.messages]
      for (let count = first.messages.length; count === pageSize;) {
        const page = await api.json<History>(
          chatPath(id) + `/messages?limit=${pageSize}&offset=${messages.length}`, { signal },
        )
        count = page.messages.length
        messages.push(...page.messages)
      }
      return { ...first, messages }
    },
    ask: (id: string, query: string) => api.json<Turn>(chatPath(id) + '/questions', jsonBody({ query })),
    citation: (id: string, messageId: string, citation: Citation, signal: AbortSignal) =>
      api.json<ResolvedCitation>(
        chatPath(id) + '/messages/' + segment(messageId) + '/citations/' + segment(citation.chunk_id),
        { signal },
      ),
  }
}

export type WorkspaceApi = ReturnType<typeof workspaceApi>

export async function saveDocument(api: WorkspaceApi, doc: Doc) {
  const url = URL.createObjectURL(await api.download(doc.id))
  const link = document.createElement('a')
  link.href = url
  link.download = doc.filename
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1_000)
}
