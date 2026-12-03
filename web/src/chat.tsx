import { useId, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import type { Citation, Conversation, Doc, History, KnowledgeBase, Message, Scope } from './contracts'
import { ApiError, hasCode } from './transport'
import { Empty, ErrorNote, formatDate, Loading, Modal, scopeLabel } from './ui'
import { addTurn, keys, useDocuments, useWorkspace } from './workspace-data'

export function Chats() {
  const { api, bases } = useWorkspace()
  const conversations = useQuery({ queryKey: keys.conversations, queryFn: ({ signal }) => api.conversations(signal) })
  return <>
    <div className="page-heading">
      <div><h1>Conversations</h1><p>Ask questions about your documents and revisit cited answers.</p></div>
      <Link to="/conversations/new" className="btn primary">＋ New conversation</Link>
    </div>
    {conversations.isPending && <Loading>Loading conversations…</Loading>}
    {conversations.isError && <ErrorNote>{'Could not load conversations. '}<button className="text-button" onClick={() => void conversations.refetch()}>Retry</button></ErrorNote>}
    {conversations.data?.length === 0 && <section className="panel"><Empty title="No conversations yet" text="Start with a single document, a knowledge base, or your whole collection." /></section>}
    {!!conversations.data?.length && <ul className="panel chat-list">
      {conversations.data.map((chat) => <li key={chat.id}>
        <Link to={chat.id}>
          <span className="file-icon" aria-hidden="true"><span className="nav-icon chat-icon" /></span>
          <div><strong>{conversationTitle(chat.scope, bases)}</strong><p>{scopeLabel[chat.scope.type]} · {formatDate(chat.created_at)}</p></div>
          <span className="card-arrow" aria-hidden="true">→</span>
        </Link>
      </li>)}
    </ul>}
  </>
}

function conversationTitle(scope: Scope, bases: KnowledgeBase[], doc?: Doc) {
  if (scope.type === 'knowledge_base') return bases.find((base) => base.id === scope.knowledge_base_id)?.name ?? 'Knowledge base conversation'
  if (scope.type === 'document') return doc?.filename ?? 'Document conversation'
  return 'My collection'
}

export function NewChat() {
  const { api } = useWorkspace()
  const location = useLocation()
  const navigate = useNavigate()
  const cache = useQueryClient()
  const initial = location.state?.scope as Scope | undefined
  const [kind, setKind] = useState<Scope['type']>(initial?.type ?? 'collection')
  const [baseID, setBaseID] = useState(initial?.type === 'knowledge_base' ? initial.knowledge_base_id : '')
  const [docID, setDocID] = useState(initial?.type === 'document' ? initial.document_id : '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>()
  const lock = useRef(false)
  const bases = useQuery({ queryKey: keys.bases, queryFn: ({ signal }) => api.bases(signal), enabled: kind === 'knowledge_base' })
  const docs = useDocuments(api, undefined, kind === 'document')

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (lock.current) return
    const scope: Scope = kind === 'collection' ? { type: kind }
      : kind === 'knowledge_base' ? { type: kind, knowledge_base_id: baseID }
        : { type: kind, document_id: docID }
    lock.current = true
    setBusy(true)
    setError(undefined)
    try {
      const chat = await api.createChat(scope)
      cache.setQueryData<Conversation[]>(keys.conversations, (existing = []) => [chat, ...existing.filter((item) => item.id !== chat.id)])
      void cache.invalidateQueries({ queryKey: keys.conversations })
      navigate('/conversations/' + chat.id, { replace: true })
    } catch (failure) {
      setError(failure)
      if (failure instanceof ApiError && [404, 409].includes(failure.status)) {
        if (kind === 'document') void docs.refetch()
        if (kind === 'knowledge_base') void bases.refetch()
      }
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  return <>
    <Link to="/conversations" className="back-link">← All conversations</Link>
    <div className="page-heading"><div><h1>New conversation</h1><p>Choose the sources this conversation can use. Its scope is fixed after creation.</p></div></div>
    <form className="panel setup-panel stack" onSubmit={submit}>
      <fieldset disabled={busy}>
        <legend>Conversation scope</legend>
        {(Object.keys(scopeLabel) as Scope['type'][]).map((value) => <label className="scope-option" key={value}>
          <input type="radio" name="scope" value={value} checked={kind === value} onChange={() => { setKind(value); setError(undefined) }} />
          <span>{scopeLabel[value]}</span>
        </label>)}
      </fieldset>
      {kind === 'knowledge_base' && <>
        {bases.isPending && <Loading>Loading knowledge bases…</Loading>}
        {bases.isError && <ErrorNote>{'Could not load knowledge bases. '}<button type="button" className="text-button" onClick={() => void bases.refetch()}>Retry</button></ErrorNote>}
        <label>Knowledge base
          <select required disabled={busy} value={baseID} onChange={(event) => setBaseID(event.target.value)}>
            <option value="">Select a knowledge base</option>
            {bases.data?.filter((base) => base.deletion_state === 'active').map((base) => <option key={base.id} value={base.id}>{base.name}</option>)}
          </select>
        </label>
      </>}
      {kind === 'document' && <>
        {docs.isPending && <Loading>Loading documents…</Loading>}
        {docs.isError && <ErrorNote>{'Could not load documents. '}<button type="button" className="text-button" onClick={() => void docs.refetch()}>Retry</button></ErrorNote>}
        <label>Document
          <select required disabled={busy} value={docID} onChange={(event) => setDocID(event.target.value)}>
            <option value="">Select a document</option>
            {docs.data?.filter((doc) => doc.deletion_state === 'active').map((doc) => <option key={doc.id} value={doc.id}>{doc.filename} · {bases.data?.find((base) => base.id === doc.knowledge_base_id)?.name ?? 'Knowledge base'}</option>)}
          </select>
        </label>
      </>}
      {error != null && <ErrorNote error={error} />}
      <div className="actions">
        <button type="submit" className="btn primary" disabled={busy}>{busy ? 'Creating…' : 'Start conversation'}</button>
        {!busy && <Link className="btn secondary" to="/conversations">Cancel</Link>}
      </div>
    </form>
  </>
}

export function Chat() {
  const { id } = useParams()
  return <ChatWorkspace key={id} id={id!} />
}

const knownRejections = new Set([
  'scope_unavailable', 'deletion_in_progress', 'validation_error', 'rag_unavailable',
  'invalid_rag_response', 'session_ended', 'not_found',
])
const questionLimit = 1892
const bytes = new TextEncoder()

function ChatWorkspace({ id }: { id: string }) {
  const { api, bases, drafts, changeDraft, pendingQuestions } = useWorkspace()
  const cache = useQueryClient()
  const draft = drafts[id] ?? { text: '' }
  const [citation, setCitation] = useState<{ messageId: string; source: Citation }>()
  const hint = useId()
  const historyOptions = { queryKey: keys.history(id), queryFn: ({ signal }: { signal: AbortSignal }) => api.history(id, signal) }
  const history = useQuery(historyOptions)
  const scope = history.data?.scope
  const targetID = scope?.type === 'document' ? scope.document_id
    : scope?.type === 'knowledge_base' ? scope.knowledge_base_id : undefined
  const target = useQuery({
    queryKey: [scope?.type === 'document' ? 'documents' : 'bases', 'scope', targetID],
    enabled: !!targetID,
    queryFn: ({ signal }) => scope?.type === 'document'
      ? api.doc(targetID!, signal) as Promise<Doc | KnowledgeBase>
      : api.base(targetID!, signal),
  })
  const unavailable = hasCode(draft.error, 'scope_unavailable') || hasCode(target.error, 'not_found')
    || (target.error instanceof ApiError && target.error.status === 404)
  const deleting = target.data?.deletion_state === 'deleting'
  const length = bytes.encode(draft.text).length

  async function checkOrSend(event: FormEvent, checkOnly = false) {
    event.preventDefault()
    if (pendingQuestions.has(id) || unavailable || deleting) return
    if (!checkOnly && (!draft.text.trim() || length > questionLimit || draft.attempt)) return
    pendingQuestions.add(id)
    changeDraft(id, (value) => ({ ...value, sending: true, error: undefined, notice: undefined }))
    let outgoing: { text: string; after: number } | undefined
    try {
      const current = await cache.fetchQuery({ ...historyOptions, staleTime: 0 })
      if (checkOnly && draft.attempt) {
        const attempt = draft.attempt
        const saved = current.messages.some((message) =>
          message.role === 'user' && message.position > attempt.after && message.text === attempt.text)
        changeDraft(id, (value) => ({
          ...value,
          text: saved && value.text === attempt.text ? '' : value.text,
          attempt: undefined,
          notice: saved ? 'Your previous question was saved.' : 'The question is not in the latest history. If processing has finished, you can send it again.',
        }))
        return
      }
      outgoing = { text: draft.text, after: current.messages.at(-1)?.position ?? 0 }
      const turn = await api.ask(id, outgoing.text)
      cache.setQueryData<History>(keys.history(id), (previous) => addTurn(previous ?? current, turn))
      changeDraft(id, () => ({ text: '' }))
      void cache.invalidateQueries({ queryKey: keys.history(id) })
    } catch (error) {
      const uncertain = outgoing && (!(error instanceof ApiError) || !knownRejections.has(error.code))
      changeDraft(id, (value) => ({ ...value, error, attempt: uncertain ? outgoing : value.attempt }))
      if (targetID && (hasCode(error, 'deletion_in_progress') || hasCode(error, 'scope_unavailable'))) void target.refetch()
    } finally {
      pendingQuestions.delete(id)
      changeDraft(id, (value) => ({ ...value, sending: false }))
    }
  }

  if (history.isPending) return <Loading>Loading conversation…</Loading>
  if (!history.data || !scope) return <>
    <Link to="/conversations" className="back-link">← All conversations</Link>
    <ErrorNote>{'Could not open this conversation. '}<button className="text-button" onClick={() => void history.refetch()}>Retry</button></ErrorNote>
  </>

  return <>
    <Link to="/conversations" className="back-link">← All conversations</Link>
    <div className="page-heading chat-heading">
      <div><h1>{conversationTitle(scope, bases, target.data && 'filename' in target.data ? target.data : undefined)}</h1>
        <p>{scopeLabel[scope.type]} <span aria-hidden="true">·</span> Fixed scope <span aria-hidden="true">·</span> {formatDate(history.data.created_at)}</p></div>
      <Link className="btn secondary" to="/conversations/new">＋ New conversation</Link>
    </div>
    <section className="panel chat-panel" aria-label="Conversation">
      <div className="panel-heading">
        <h2>Conversation history</h2>
        <button type="button" className="text-button" disabled={history.isFetching || draft.sending} onClick={() => void history.refetch()}>{history.isFetching ? 'Refreshing…' : 'Refresh history'}</button>
      </div>
      {history.isError && <ErrorNote error={history.error} />}
      {history.data.messages.length === 0 && <Empty title="Ask your first question" text="Answers can cite relevant passages from the sources in this scope." />}
      <ol className="messages" aria-label="Messages">
        {history.data.messages.map((message) => <MessageCard key={message.id} message={message} open={(source) => setCitation({ messageId: message.id, source })} />)}
      </ol>
      <form className="composer stack" onSubmit={(event) => void checkOrSend(event)}>
        {unavailable && <ErrorNote>The source for this conversation was deleted. Its history is still available.</ErrorNote>}
        {deleting && !unavailable && <ErrorNote>The source for this conversation is being deleted. You can still read its history.</ErrorNote>}
        {!unavailable && draft.error != null && <ErrorNote error={draft.error} />}
        {draft.attempt && <p className="notice" role="status">Check the latest history before sending again. The previous request may have been saved.</p>}
        {draft.notice && <p className="notice" role="status">{draft.notice}</p>}
        {draft.sending && <Loading>{draft.attempt ? 'Checking history…' : 'Preparing your answer…'}</Loading>}
        <label>Your question
          <textarea
            rows={3}
            placeholder="Ask a question about your sources…"
            value={draft.text}
            disabled={draft.sending || unavailable || deleting}
            aria-describedby={hint}
            aria-invalid={length > questionLimit}
            onChange={(event) => changeDraft(id, (value) => ({ ...value, text: event.target.value, notice: undefined }))}
          />
        </label>
        <div className="composer-actions">
          <span className={length > questionLimit ? 'danger-text' : 'field-hint'} id={hint}>{length.toLocaleString('en')} / 1,892 bytes</span>
          {draft.attempt
            ? <button className="btn secondary" type="button" disabled={draft.sending || unavailable || deleting} onClick={(event) => void checkOrSend(event, true)}>Check history</button>
            : <button className="btn primary" type="submit" disabled={draft.sending || unavailable || deleting || !draft.text.trim() || length > questionLimit}>Send question <span aria-hidden="true">↑</span></button>}
        </div>
      </form>
    </section>
    {citation && <CitationModal conversation={id} {...citation} close={() => {
      setCitation(undefined)
    }} />}
  </>
}

function MessageCard({ message, open }: { message: Message; open: (citation: Citation) => void }) {
  const user = message.role === 'user'
  return <li className={'message ' + (user ? 'user-message' : 'answer-message')}>
    <span className="message-avatar" aria-hidden="true">{user ? 'Y' : 'D'}</span>
    <div className="message-body">
      <h3>{user ? 'You' : 'DocuMind'}</h3>
      <p className="message-text">{message.status === 'insufficient_evidence'
        ? 'There was not enough evidence in this conversation’s sources to answer the question.'
        : message.text}</p>
      {message.citations.length > 0 && <div className="sources">
        <h4>Sources</h4>
        <ul>{message.citations.map((citation, index) => <li key={citation.chunk_id}>
          <button type="button" className="citation" onClick={() => open(citation)}>
            <span className="source-number">{index + 1}</span>
            <span>{citation.filename}{citation.page_number != null ? ' · p. ' + citation.page_number : ''}</span>
            {!citation.available && <span className="unavailable">Unavailable source</span>}
          </button>
        </li>)}</ul>
      </div>}
    </div>
  </li>
}

function CitationModal({ conversation, messageId, source, close }: {
  conversation: string
  messageId: string
  source: Citation
  close: () => void
}) {
  const { api } = useWorkspace()
  const citation = useQuery({
    queryKey: [...keys.citations, conversation, messageId, source.chunk_id],
    queryFn: ({ signal }) => api.citation(conversation, messageId, source, signal),
    staleTime: 0,
    gcTime: 0,
  })
  const unavailable = citation.data?.available === false || (!citation.data && !source.available)
  const current = !citation.isFetching && !citation.isError && citation.data?.available
    ? citation.data.text
    : null
  return <Modal title="Source reference" onClose={close}>
    <div className="stack">
      <div><strong className="break-all">{source.filename}</strong>
        <p className="muted">{source.page_number != null && 'Page ' + source.page_number + ' · '}Character offsets {source.start_offset}–{source.end_offset}</p>
      </div>
      {unavailable && <p className="notice" role="status">Unavailable source. The quote saved with the answer is still shown below.</p>}
      {current !== source.quote && <section><h3>Saved quote</h3><blockquote className="passage">{source.quote}</blockquote></section>}
      {citation.isFetching && <Loading>Checking current source…</Loading>}
      {citation.isError && <ErrorNote>{'Could not check the current source. '}<button className="text-button" onClick={() => void citation.refetch()}>Retry</button></ErrorNote>}
      {current !== null && <section>
        <h3>Current source passage</h3><p className="passage">{current}</p>
      </section>}
    </div>
  </Modal>
}
