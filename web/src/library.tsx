import { useId, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import { saveDocument } from './api'
import type { Doc, KnowledgeBase } from './contracts'
import { hasCode } from './transport'
import { Empty, ErrorNote, formatDate, Loading, Modal, Status } from './ui'
import { keys, useDocuments, useWorkspace } from './workspace-data'

export function Library() {
  const { api } = useWorkspace()
  const navigate = useNavigate()
  const location = useLocation()
  const [creating, setCreating] = useState(false)
  const bases = useQuery({ queryKey: keys.bases, queryFn: ({ signal }) => api.bases(signal) })

  return (
    <>
      <div className="page-heading">
        <div><h1>Knowledge bases</h1><p>Organize your documents into searchable collections.</p></div>
        <button className="btn primary" onClick={() => setCreating(true)}>＋ New knowledge base</button>
      </div>
      {location.state?.deleted && <p role="status" className="notice success">Knowledge base deleted.</p>}
      {bases.isPending && <Loading>Loading knowledge bases…</Loading>}
      {bases.isError && <ErrorNote error={bases.error}><button className="text-button" onClick={() => void bases.refetch()}>Retry loading knowledge bases</button></ErrorNote>}
      {bases.data?.length === 0 && <section className="panel"><Empty title="No knowledge bases yet" text="Create a knowledge base before uploading your first document." /></section>}
      {!!bases.data?.length && <div className="base-grid">
        {bases.data.map((base) =>
          <Link className="base-card" to={base.id} key={base.id}>
            <span className="file-icon" aria-hidden="true"><span className="nav-icon folder-icon" /></span>
            <h2>{base.name}</h2>
            <span className="muted">{base.deletion_state === 'deleting' ? 'Deletion in progress' : 'Updated ' + formatDate(base.updated_at)}</span>
            <span className="card-arrow" aria-hidden="true">→</span>
          </Link>,
        )}
      </div>}
      {creating && <NameModal close={() => setCreating(false)} complete={(base) => navigate('/knowledge-bases/' + base.id)} />}
    </>
  )
}

function NameModal({ base, close, complete }: {
  base?: KnowledgeBase
  close: () => void
  complete: (base: KnowledgeBase) => void
}) {
  const { api } = useWorkspace()
  const cache = useQueryClient()
  const [name, setName] = useState(base?.name ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>()
  const [validation, setValidation] = useState(false)
  const lock = useRef(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (lock.current) return
    const trimmed = name.trim()
    if (!trimmed || Array.from(trimmed).length > 100 || /[\p{Cc}]/u.test(name)) {
      setValidation(true)
      return
    }
    lock.current = true
    setBusy(true)
    setValidation(false)
    setError(undefined)
    try {
      const result = await (base ? api.renameBase(base.id, trimmed) : api.createBase(trimmed))
      cache.setQueryData<KnowledgeBase[]>(keys.bases, (current = []) => base
        ? current.map((item) => item.id === base.id ? result : item)
        : [result, ...current.filter((item) => item.id !== result.id)])
      void cache.invalidateQueries({ queryKey: keys.bases })
      close()
      complete(result)
    } catch (failure) {
      setError(failure)
      if (hasCode(failure, 'deletion_in_progress')) void cache.invalidateQueries({ queryKey: keys.bases })
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  return <Modal title={base ? 'Rename knowledge base' : 'New knowledge base'} onClose={close} busy={busy}>
    <form className="stack" onSubmit={submit}>
      <label>Name<input autoFocus required value={name} onChange={(event) => setName(event.target.value)} placeholder="e.g. Product documentation" /></label>
      {validation && <ErrorNote>Use 1–100 characters without control characters.</ErrorNote>}
      {error != null && <ErrorNote error={error} />}
      <div className="dialog-actions">
        <button className="btn secondary" type="button" disabled={busy} onClick={close}>Cancel</button>
        <button className="btn primary" type="submit" disabled={busy}>{busy ? 'Saving…' : base ? 'Save name' : 'Create knowledge base'}</button>
      </div>
    </form>
  </Modal>
}

export function Base() {
  const { id } = useParams()
  return <BaseWorkspace key={id} id={id!} />
}

function BaseWorkspace({ id }: { id: string }) {
  const { api } = useWorkspace()
  const navigate = useNavigate()
  const cache = useQueryClient()
  const bases = useQuery({ queryKey: keys.bases, queryFn: ({ signal }) => api.bases(signal) })
  const base = bases.data?.find((item) => item.id === id)
  const docs = useDocuments(api, id, !!base)
  const [modal, setModal] = useState<'rename' | 'upload' | 'delete' | Doc>()
  const [feedback, setFeedback] = useState('')
  const [actionError, setActionError] = useState<unknown>()
  const [busyDoc, setBusyDoc] = useState<string>()
  const docLock = useRef(false)

  function invalidateDocuments() {
    void cache.invalidateQueries({ queryKey: keys.docs })
    void cache.invalidateQueries({ queryKey: keys.histories })
    void cache.invalidateQueries({ queryKey: keys.citations })
  }

  async function documentAction(doc: Doc, action: 'download' | 'retry') {
    if (docLock.current) return
    docLock.current = true
    setBusyDoc(doc.id)
    setActionError(undefined)
    setFeedback('')
    try {
      if (action === 'download') {
        await saveDocument(api, doc)
        setFeedback('Download started.')
      } else {
        await api.retryDoc(doc.id)
        setFeedback('Reprocessing requested.')
      }
    } catch (failure) {
      setActionError(failure)
    } finally {
      if (action === 'retry') invalidateDocuments()
      docLock.current = false
      setBusyDoc(undefined)
    }
  }

  if (bases.isPending) return <Loading>Loading knowledge base…</Loading>
  if (!base) return bases.isError
    ? <ErrorNote><button className="text-button" onClick={() => void bases.refetch()}>Retry loading the knowledge base</button></ErrorNote>
    : <Empty title="Knowledge base unavailable" text="Return to your knowledge bases to choose another collection."><Link className="btn secondary" to="/knowledge-bases">View knowledge bases</Link></Empty>

  const deleting = base.deletion_state === 'deleting'
  const list = docs.data ?? []
  const ready = list.filter((doc) => doc.status === 'completed' && doc.deletion_state === 'active').length

  return (
    <>
      <Link to="/knowledge-bases" className="back-link">← All knowledge bases</Link>
      <div className="page-heading">
        <div><h1>{base.name}</h1><p>Manage the documents available to this knowledge base.</p></div>
        <div className="actions">
          {!deleting && <>
            <button type="button" className="btn secondary" onClick={() => setModal('rename')}>Rename</button>
            <button type="button" className="btn primary" onClick={() => setModal('upload')}>↑ Upload document</button>
          </>}
        </div>
      </div>
      {deleting && <ErrorNote>This knowledge base is being deleted. You can retry cleanup below.</ErrorNote>}
      {feedback && <p role="status" className="notice success">{feedback}</p>}
      {actionError != null && <ErrorNote error={actionError} />}
      <section className="panel documents-panel" aria-labelledby="docs-title">
        <div className="panel-heading">
          <div><h2 id="docs-title">Documents</h2>{docs.data && <p>{list.length} {list.length === 1 ? 'document' : 'documents'} · {ready} ready to search</p>}</div>
          {!deleting && <Link className="btn secondary" to="/conversations/new" state={{ scope: { type: 'knowledge_base', knowledge_base_id: id } }}>Start a conversation <span aria-hidden="true">→</span></Link>}
        </div>
        {docs.isPending && <Loading>Loading documents…</Loading>}
        {docs.isError && <ErrorNote>{'Could not load documents. '}<button className="text-button" onClick={() => void docs.refetch()}>Retry</button></ErrorNote>}
        {docs.data?.length === 0 && <Empty title="No documents yet" text="Upload a PDF or UTF-8 text file to make its contents searchable." />}
        {list.length > 0 && <table className="doc-table">
          <thead><tr><th scope="col">Name</th><th scope="col">Status</th><th scope="col">Actions</th></tr></thead>
          <tbody>
            {list.map((doc) => {
              const isDeleting = deleting || doc.deletion_state === 'deleting'
              return <tr key={doc.id}>
                <td>
                  <div className="file-name"><span className="file-icon" aria-hidden="true">{doc.content_type === 'application/pdf' ? 'PDF' : 'TXT'}</span>
                    <div><strong>{doc.filename}</strong><p>{fileSize(doc.file_size)} · {formatDate(doc.created_at)}</p></div>
                  </div>
                  {doc.status === 'failed' && doc.error_message && <p className="file-error">{doc.error_message}</p>}
                </td>
                <td><Status status={isDeleting ? 'deleting' : doc.status} /></td>
                <td>
                  {!deleting && <div className="row-actions">
                    {!isDeleting && <>
                      <button className="text-button" type="button" disabled={!!busyDoc} onClick={() => void documentAction(doc, 'download')} aria-label={'Download ' + doc.filename}>Download</button>
                      {doc.status === 'failed' && <button className="text-button" type="button" disabled={!!busyDoc} onClick={() => void documentAction(doc, 'retry')} aria-label={'Retry processing ' + doc.filename}>Retry processing</button>}
                    </>}
                    <button className="text-button danger-text" type="button" disabled={!!busyDoc} onClick={() => setModal(doc)} aria-label={(isDeleting ? 'Retry deletion of ' : 'Delete ') + doc.filename}>{isDeleting ? 'Retry deletion' : 'Delete'}</button>
                    {busyDoc === doc.id && <span className="spinner" role="status" aria-label="Working" />}
                  </div>}
                </td>
              </tr>
            })}
          </tbody>
        </table>}
      </section>
      <div className="base-footer">
        <button className="btn secondary danger-text" type="button" onClick={() => setModal('delete')}>{deleting ? 'Retry knowledge base deletion' : 'Delete knowledge base'}</button>
      </div>
      {modal === 'rename' && <NameModal base={base} close={() => setModal(undefined)} complete={() => setFeedback('Knowledge base renamed.')} />}
      {modal === 'upload' && <UploadModal base={base} close={() => setModal(undefined)} complete={() => {
        invalidateDocuments()
        setFeedback('Upload accepted.')
      }} />}
      {(modal === 'delete' || (modal && typeof modal === 'object')) &&
        <DeleteModal
          base={base} doc={typeof modal === 'object' ? modal : undefined}
          knownNonEmpty={list.length > 0}
          close={() => setModal(undefined)}
          changed={() => {
            invalidateDocuments()
            void cache.invalidateQueries({ queryKey: keys.bases })
          }}
          complete={(doc) => {
            if (doc) setFeedback('Document deleted.')
            else {
              cache.setQueryData<KnowledgeBase[]>(keys.bases, (current) => current?.filter((item) => item.id !== id))
              navigate('/knowledge-bases', { replace: true, state: { deleted: true } })
            }
          }}
        />}
    </>
  )
}

function fileSize(bytes: number) {
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + ' KB'
  return (bytes / 1024 ** 2).toFixed(1) + ' MB'
}

function UploadModal({ base, close, complete }: { base: KnowledgeBase; close: () => void; complete: () => void }) {
  const { api } = useWorkspace()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>()
  const lock = useRef(false)
  const fileHint = useId()

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const file = new FormData(event.currentTarget).get('file')
    if (lock.current || !(file instanceof File) || !file.name) return
    lock.current = true
    setBusy(true)
    setError(undefined)
    try {
      await api.upload(base.id, file)
      close()
      complete()
    } catch (failure) {
      setError(failure)
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  return <Modal title="Upload document" onClose={close} busy={busy}>
    <form className="stack" onSubmit={submit}>
      <label>File<input name="file" type="file" required accept=".pdf,.txt,application/pdf,text/plain" aria-describedby={fileHint} /></label>
      <p className="field-hint" id={fileHint}>Choose a PDF with selectable text or a UTF-8 TXT file.</p>
      {error != null && <ErrorNote error={error} />}
      <div className="dialog-actions">
        <button type="button" className="btn secondary" disabled={busy} onClick={close}>Cancel</button>
        <button type="submit" className="btn primary" disabled={busy}>{busy ? 'Uploading…' : 'Upload'}</button>
      </div>
    </form>
  </Modal>
}

function DeleteModal({ base, doc, knownNonEmpty, close, changed, complete }: {
  base: KnowledgeBase
  doc?: Doc
  knownNonEmpty: boolean
  close: () => void
  changed: () => void
  complete: (doc?: Doc) => void
}) {
  const { api } = useWorkspace()
  const [needsConfirm, setNeedsConfirm] = useState(!doc && knownNonEmpty)
  const [retrying, setRetrying] = useState((doc ?? base).deletion_state === 'deleting')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>()
  const lock = useRef(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError(undefined)
    try {
      if (doc) await api.deleteDoc(doc.id)
      else await api.deleteBase(base.id, needsConfirm)
      changed()
      close()
      complete(doc)
    } catch (failure) {
      setError(failure)
      if (hasCode(failure, 'confirmation_required')) setNeedsConfirm(true)
      if (hasCode(failure, 'deletion_incomplete')) setRetrying(true)
      changed()
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  return <Modal title={retrying ? 'Retry deletion' : doc ? 'Delete document' : 'Delete knowledge base'} onClose={close} busy={busy}>
    <form className="stack" onSubmit={submit}>
      <p>{doc
        ? <>Delete <strong>{doc.filename}</strong> and its searchable content?</>
        : needsConfirm
          ? <>Permanently delete <strong>{base.name}</strong> and all its documents, files, and searchable content?</>
          : <>Delete <strong>{base.name}</strong>? If the base contains documents, you will be asked to confirm their deletion.</>}</p>
      <p className="muted">Existing conversation history and saved excerpts remain available.</p>
      {error != null && <ErrorNote error={error} />}
      <div className="dialog-actions">
        <button type="button" className="btn secondary" disabled={busy} onClick={close}>Cancel</button>
        <button type="submit" className="btn danger" disabled={busy}>{busy ? 'Deleting…' : retrying ? 'Retry deletion' : needsConfirm ? 'Delete base and documents' : 'Delete'}</button>
      </div>
    </form>
  </Modal>
}
