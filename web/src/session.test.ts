import { describe, expect, it, vi } from 'vitest'
import type { TokenPair } from './contracts'
import { AuthSession } from './session'

const credentials = { email: 'account@example.com', password: 'synthetic exercise only' }
const user = { id: 'user', email: credentials.email, created_at: '2026-01-01T00:00:00Z' }
const tokens = (name: string): TokenPair => ({
  access_token: name,
  refresh_token: 'refresh-' + name,
  refresh_expires_at: new Date(Date.now() + 3600_000).toISOString(),
  expires_in: 600,
  token_type: 'bearer',
})
const invalidAccess = () => Response.json({ error: { code: 'invalid_access_token' } }, { status: 401 })

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((settle) => { resolve = settle })
  return { promise, resolve }
}

async function setup(handle: (path: string, init?: RequestInit) => Response | Promise<Response>) {
  const request = vi.fn(async (path: string, init?: RequestInit) => {
    if (path === '/api/auth/login') return Response.json(tokens('old'))
    if (path === '/api/auth/me') return Response.json(user)
    return handle(path, init)
  })
  vi.stubGlobal('fetch', request)
  const clear = vi.fn()
  const auth = new AuthSession(clear)
  await auth.login(credentials)
  return { auth, clear, api: auth.getSnapshot().account!.api, request }
}

describe('in-memory authentication', () => {
  it('shares one rotation even when an old 401 arrives after rotation', async () => {
    const late = deferred<Response>()
    const { api, request } = await setup((path, init) => {
      if (path === '/api/auth/refresh') {
        expect(JSON.parse(String(init?.body))).toEqual({ refresh_token: 'refresh-old' })
        return Response.json(tokens('new'))
      }
      if (new Headers(init?.headers).get('Authorization') === 'Bearer new') return Response.json({ ok: true })
      if (path === '/api/late') return late.promise
      return invalidAccess()
    })
    const pending = api.json('/late')
    await expect(Promise.all([api.json('/first'), api.json('/second')])).resolves.toEqual([{ ok: true }, { ok: true }])
    late.resolve(invalidAccess())
    await expect(pending).resolves.toEqual({ ok: true })
    expect(request.mock.calls.filter(([path]) => path.endsWith('/refresh'))).toHaveLength(1)
  })

  it('ends a session when rotation has an ambiguous result and never retries the refresh token', async () => {
    const { auth, api, clear, request } = await setup((path) => {
      if (path === '/api/auth/refresh') throw new TypeError('Network interrupted')
      return invalidAccess()
    })
    await expect(api.json('/private')).rejects.toMatchObject({ code: 'session_ended' })
    await expect(api.json('/private')).rejects.toMatchObject({ code: 'session_ended' })
    expect(auth.getSnapshot().account).toBeNull()
    expect(clear).toHaveBeenCalledTimes(2)
    expect(request.mock.calls.filter(([path]) => path.endsWith('/refresh'))).toHaveLength(1)
  })

  it('logs out locally before revocation and ignores a late refresh from the previous account session', async () => {
    const rotation = deferred<Response>()
    const rotating = deferred<void>()
    const { auth, api, clear, request } = await setup((path) => {
      if (path === '/api/auth/refresh') {
        rotating.resolve()
        return rotation.promise
      }
      if (path === '/api/auth/logout') return new Response(null, { status: 204 })
      return invalidAccess()
    })
    const pending = api.json('/private')
    await rotating.promise
    const loggingOut = auth.logout()
    expect(auth.getSnapshot().account).toBeNull()
    expect(clear).toHaveBeenCalledTimes(2)
    await loggingOut
    await auth.login(credentials)
    rotation.resolve(Response.json(tokens('late')))
    await expect(pending).rejects.toMatchObject({ code: 'session_ended' })
    expect(auth.getSnapshot().account?.user).toEqual(user)
    const logout = request.mock.calls.find(([path]) => path === '/api/auth/logout')
    expect(JSON.parse(String(logout?.[1]?.body))).toEqual({ refresh_token: 'refresh-old' })
  })

  it('bounds unauthorized retries using the approved error code', async () => {
    const { auth, api, request } = await setup((path) =>
      path === '/api/auth/refresh' ? Response.json(tokens('new')) : invalidAccess())
    await expect(api.json('/private')).rejects.toMatchObject({ code: 'invalid_access_token' })
    expect(auth.getSnapshot().account).toBeNull()
    expect(request.mock.calls.filter(([path]) => ['/api/private', '/api/auth/refresh'].includes(path))
      .map(([path]) => path)).toEqual(['/api/private', '/api/auth/refresh', '/api/private'])
  })
})
