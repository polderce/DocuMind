export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    readonly requestId?: string,
  ) {
    super(code)
  }
}

export function hasCode(error: unknown, code: string): boolean {
  return error instanceof ApiError && error.code === code
}

export function jsonBody(value: unknown): RequestInit {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(value),
  }
}

export async function exchange(path: string, init?: RequestInit): Promise<Response> {
  const response = await fetch('/api' + path, {
    ...init,
    cache: 'no-store',
    credentials: 'omit',
    redirect: 'error',
  })
  if (!response.ok) {
    const body = await response.json().catch(() => undefined)
    const code = body?.error?.code
    const requestId = response.headers.get('X-Request-ID') ?? undefined
    throw new ApiError(response.status, typeof code === 'string' ? code : 'http_error', requestId)
  }
  return response
}

export async function readJson<T>(response: Response): Promise<T> {
  if (response.status === 204) return undefined as T
  return response.json()
}

const messages: Record<string, string> = {
  email_already_registered: 'An account already uses this email. You can sign in instead.',
  invalid_credentials: 'The email or password is incorrect.',
  invalid_access_token: 'Your session has ended. Please sign in again.',
  session_ended: 'Your session has ended. Please sign in again.',
  validation_error: 'Check the values you entered and try again.',
  not_found: 'This item is unavailable.',
  confirmation_required: 'This knowledge base contains documents. Confirm deletion to continue.',
  deletion_in_progress: 'This item is being deleted.',
  deletion_incomplete: 'Deletion is incomplete. Use Retry deletion to finish cleanup.',
  unsupported_file: 'Choose a supported PDF or UTF-8 text file.',
  file_too_large: 'This file exceeds the server’s upload limit.',
  file_unavailable: 'The file is temporarily unavailable. Try downloading it again.',
  upload_unavailable: 'Upload is temporarily unavailable. Try again.',
  document_not_failed: 'Only failed documents can be reprocessed. The status has been refreshed.',
  scope_unavailable: 'The source for this conversation was deleted. Its history is still available.',
  turn_in_progress: 'A question is already being processed in this conversation. Check history before trying again.',
  rag_unavailable: 'The answer service is temporarily unavailable. Your draft is still here.',
  invalid_rag_response: 'The answer service returned an unusable response. Your draft is still here.',
}

export function describeError(error: unknown): string {
  if (!(error instanceof ApiError)) return 'The request could not be completed. Check your connection.'
  return (Object.hasOwn(messages, error.code) ? messages[error.code] : undefined)
    ?? (error.status === 404 ? messages.not_found : 'The request could not be completed. Try again.')
}
