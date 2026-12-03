// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { App } from './app'
import type { Conversation, KnowledgeBase, Message } from './contracts'
import { AuthSession } from './session'

const date = '2026-01-01T00:00:00Z'
const base: KnowledgeBase = { id: 'some-base', name: 'Manuals', deletion_state: 'active', created_at: date, updated_at: date }
const chat: Conversation = { id: 'some-chat', scope: { type: 'collection' }, created_at: date }
const apiError = (code: string, status: number) => Response.json({ error: { code } }, { status })

// Simulate the open attribute in jsdom; Playwright exercises the native modal.
Object.defineProperties(HTMLDialogElement.prototype, {
  showModal: { configurable: true, value(this: HTMLDialogElement) { this.open = true } },
  close: { configurable: true, value(this: HTMLDialogElement) { this.open = false } },
})

afterEach(cleanup)

async function open(path: string, reply: (url: string, init?: RequestInit) => Response | Promise<Response>) {
  const request = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/api/auth/login') return Response.json({
      access_token: 'example-access', refresh_token: 'example-refresh',
      expires_in: 600, refresh_expires_at: '2099-01-01T00:00:00Z', token_type: 'bearer',
    })
    if (url === '/api/auth/me') return Response.json({ id: 'user', email: 'account@example.com', created_at: date })
    if (url.startsWith('/api/conversations?')) return Response.json([chat])
    if (url.startsWith('/api/knowledge-bases?')) return Response.json([base])
    return reply(url, init)
  })
  vi.stubGlobal('fetch', request)
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const auth = new AuthSession(() => cache.clear())
  await auth.login({ email: 'account@example.com', password: 'synthetic exercise only' })
  render(<QueryClientProvider client={cache}><MemoryRouter initialEntries={[path]}><App auth={auth} /></MemoryRouter></QueryClientProvider>)
  return { request, user: userEvent.setup() }
}

it('blocks duplicate questions immediately and preserves the draft on a provider failure', async () => {
  let finish!: (response: Response) => void
  const waiting = new Promise<Response>((resolve) => { finish = resolve })
  const { request, user } = await open('/conversations/some-chat', (url) =>
    url.endsWith('/questions') ? waiting : Response.json({ ...chat, messages: [] }))
  const question = await screen.findByLabelText('Your question')
  await user.type(question, 'Where is the firmware guide?')
  const composer = question.closest('form')!
  fireEvent.submit(composer)
  fireEvent.submit(composer)
  await waitFor(() => expect(request.mock.calls.filter(([url]) => url.endsWith('/questions'))).toHaveLength(1))
  expect(screen.getByRole('button', { name: /Send question/ }).hasAttribute('disabled')).toBe(true)
  finish(apiError('rag_unavailable', 503))
  await screen.findByText(/answer service is temporarily unavailable/)
  expect((question as HTMLTextAreaElement).value).toBe('Where is the firmware guide?')
})

it('checks history after a lost response and avoids resending a saved turn', async () => {
  const messages: Message[] = []
  const { request, user } = await open('/conversations/some-chat', (url) => {
    if (url.endsWith('/questions')) {
      messages.push(
        { id: 'question', role: 'user', text: 'Question saved', status: null, position: 1, citations: [], created_at: date },
        { id: 'answer', role: 'assistant', text: null, status: 'insufficient_evidence', position: 2, citations: [], created_at: date },
      )
      throw new TypeError('Lost response')
    }
    return Response.json({ ...chat, messages })
  })
  const question = await screen.findByLabelText('Your question')
  await user.type(question, 'Question saved')
  await user.click(screen.getByRole('button', { name: /Send question/ }))
  await user.click(await screen.findByRole('button', { name: 'Check history' }))
  await screen.findByText('Your previous question was saved.')
  expect((question as HTMLTextAreaElement).value).toBe('')
  expect(request.mock.calls.filter(([url]) => url.endsWith('/questions'))).toHaveLength(1)
})

it('requires explicit non-empty confirmation and retries partial deletion without showing success early', async () => {
  const deletes: string[] = []
  const { user } = await open('/knowledge-bases/some-base', (url, init) => {
    if (init?.method !== 'DELETE') return Response.json([])
    deletes.push(url)
    if (deletes.length === 1) return apiError('confirmation_required', 409)
    if (deletes.length === 2) return apiError('deletion_incomplete', 503)
    return new Response(null, { status: 204 })
  })
  await user.click(await screen.findByRole('button', { name: 'Delete knowledge base' }))
  const dialog = within(screen.getByRole('dialog'))
  await user.click(dialog.getByRole('button', { name: /^Delete$/ }))
  await user.click(await dialog.findByRole('button', { name: 'Delete base and documents' }))
  await dialog.findByText(/Deletion is incomplete/)
  expect(screen.queryByText('Knowledge base deleted.')).toBeNull()
  await user.click(dialog.getByRole('button', { name: 'Retry deletion' }))
  await screen.findByText('Knowledge base deleted.')
  expect(deletes).toEqual([
    '/api/knowledge-bases/some-base',
    '/api/knowledge-bases/some-base?confirm=true',
    '/api/knowledge-bases/some-base?confirm=true',
  ])
})

it('renders answers and passages as untrusted text', async () => {
  const text = '<img src="bad" onerror="globalThis.injected=true">'
  const { user } = await open('/conversations/some-chat', (url) => {
    if (url.includes('/citations/')) return Response.json({ available: true, text })
    return Response.json({ ...chat, messages: [{
      id: 'answer', role: 'assistant', text, status: 'answered', position: 1, created_at: date,
      citations: [{
        chunk_id: 'chunk', filename: 'source.txt', page_number: null, document_id: 'document',
        knowledge_base_id: 'base', start_offset: 0, end_offset: text.length, quote: text, available: true,
      }],
    }] })
  })
  await screen.findByText(text)
  await user.click(screen.getByRole('button', { name: /source.txt/ }))
  const dialog = within(screen.getByRole('dialog'))
  await dialog.findByRole('heading', { name: 'Current source passage' })
  expect(dialog.getByText(text)).toBeTruthy()
  expect(screen.queryByRole('img')).toBeNull()
})
