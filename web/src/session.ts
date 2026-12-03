import type { Credentials, TokenPair, User } from './contracts'
import { ApiError, exchange, hasCode, jsonBody, readJson } from './transport'

export interface SessionApi {
  json<T>(path: string, options?: RequestInit): Promise<T>
  file(path: string): Promise<Blob>
}

interface Lease {
  pair: TokenPair
  accessDeadline: number
  controller: AbortController
  refresh?: Promise<void>
}

interface SignedIn {
  user: User
  api: SessionApi
}

interface Snapshot {
  account: SignedIn | null
  notice?: string
  signedOut?: boolean
}

const ended = () => new ApiError(401, 'session_ended')
const revoked = 'Your session has ended. Please sign in again.'

export class AuthSession {
  #lease: Lease | null = null
  #snapshot: Snapshot = { account: null }
  #listeners = new Set<() => void>()

  constructor(private readonly clearPrivateData: () => void) {}

  subscribe = (listener: () => void) => {
    this.#listeners.add(listener)
    return () => { this.#listeners.delete(listener) }
  }

  getSnapshot = () => this.#snapshot

  #publish(snapshot: Snapshot) {
    this.#snapshot = snapshot
    for (const listener of this.#listeners) listener()
  }

  #assertCurrent(lease: Lease) {
    if (this.#lease !== lease) throw ended()
  }

  #end(details?: Omit<Snapshot, 'account'>) {
    this.#lease?.controller.abort()
    this.#lease = null
    this.clearPrivateData()
    this.#publish({ account: null, ...details })
  }

  async register(credentials: Credentials): Promise<void> {
    await exchange('/auth/register', jsonBody(credentials))
  }

  async login(credentials: Credentials): Promise<void> {
    if (this.#lease) throw new Error('Sign out before starting another session.')
    const pair = await readJson<TokenPair>(await exchange('/auth/login', jsonBody(credentials)))
    if (this.#lease) {
      await this.#revoke(pair.refresh_token).catch(() => undefined)
      throw ended()
    }
    const lease: Lease = {
      pair,
      accessDeadline: Date.now() + pair.expires_in * 1000,
      controller: new AbortController(),
    }
    this.#lease = lease
    const api: SessionApi = {
      json: <T>(path: string, options?: RequestInit) => this.#request(lease, path, options, readJson<T>),
      file: (path) => this.#request(lease, path, undefined, (response) => response.blob()),
    }

    try {
      const user = await api.json<User>('/auth/me')
      this.#assertCurrent(lease)
      this.clearPrivateData()
      this.#publish({ account: { user, api } })
    } catch (error) {
      if (this.#lease === lease) {
        this.#end()
        await this.#revoke(lease.pair.refresh_token).catch(() => undefined)
      }
      throw error
    }
  }

  async logout(): Promise<void> {
    const token = this.#lease?.pair.refresh_token
    this.#end({ signedOut: true })
    if (!token) return
    const signedOut = this.#snapshot
    try {
      await this.#revoke(token)
    } catch {
      if (this.#snapshot === signedOut && !this.#lease) {
        this.#publish({
          account: null,
          signedOut: true,
          notice: 'You signed out here. The server could not confirm session revocation.',
        })
      }
    }
  }

  #revoke(token: string) {
    return exchange('/auth/logout', {
      ...jsonBody({ refresh_token: token }),
      signal: AbortSignal.timeout(10_000),
    })
  }

  #refresh(lease: Lease): Promise<void> {
    this.#assertCurrent(lease)
    if (!lease.refresh) {
      lease.refresh = this.#rotate(lease).finally(() => { lease.refresh = undefined })
    }
    return lease.refresh
  }

  async #rotate(lease: Lease) {
    try {
      if (Date.parse(lease.pair.refresh_expires_at) <= Date.now()) throw ended()
      const response = await exchange('/auth/refresh', {
        ...jsonBody({ refresh_token: lease.pair.refresh_token }),
        signal: AbortSignal.any([lease.controller.signal, AbortSignal.timeout(15_000)]),
      })
      const pair = await readJson<TokenPair>(response)
      this.#assertCurrent(lease)
      lease.pair = pair
      lease.accessDeadline = Date.now() + pair.expires_in * 1000
    } catch {
      // The server might have rotated the credential before a lost response.
      if (this.#lease === lease) this.#end({ notice: revoked })
      throw ended()
    }
  }

  async #request<T>(
    lease: Lease,
    path: string,
    options: RequestInit | undefined,
    decode: (response: Response) => Promise<T>,
  ): Promise<T> {
    this.#assertCurrent(lease)
    const signal = options?.signal
      ? AbortSignal.any([options.signal, lease.controller.signal])
      : lease.controller.signal
    signal.throwIfAborted()
    if (lease.refresh || Date.now() >= lease.accessDeadline - 5_000) {
      await this.#refresh(lease)
    }

    const send = (token: string) => {
      this.#assertCurrent(lease)
      const headers = new Headers(options?.headers)
      headers.set('Authorization', 'Bearer ' + token)
      return exchange(path, { ...options, headers, signal })
    }

    const token = lease.pair.access_token
    let response: Response
    try {
      response = await send(token)
    } catch (error) {
      if (!hasCode(error, 'invalid_access_token')) throw error
      signal.throwIfAborted()
      if (lease.refresh || lease.pair.access_token === token) await this.#refresh(lease)
      try {
        response = await send(lease.pair.access_token)
      } catch (retryError) {
        if (hasCode(retryError, 'invalid_access_token') && this.#lease === lease) this.#end({ notice: revoked })
        throw retryError
      }
    }
    const value = await decode(response)
    this.#assertCurrent(lease)
    signal.throwIfAborted()
    return value
  }
}
