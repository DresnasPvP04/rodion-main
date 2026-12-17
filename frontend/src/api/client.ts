import { t } from '../i18n/fr'
import type {
  Conversation,
  ConversationDetail,
  Passage,
  TurnEvent,
  UploadedFile,
  User,
} from '../types/api'
import { readEvents } from './sse'

const BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? 'http://localhost:8000'
const TOKEN_KEY = 'fiscal.token'

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message)
  }
}

let onUnauthorized: () => void = () => {}

export const session = {
  get token() {
    return localStorage.getItem(TOKEN_KEY)
  },
  set(token: string) {
    localStorage.setItem(TOKEN_KEY, token)
  },
  clear() {
    localStorage.removeItem(TOKEN_KEY)
  },
  /** Called when the API rejects the stored token. */
  onExpired(callback: () => void) {
    onUnauthorized = callback
  },
}

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  const token = session.token
  if (token) headers.set('Authorization', `Bearer ${token}`)
  let response: Response
  try {
    response = await fetch(BASE + path, { ...init, headers })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, 'network_error', t.errors.network)
  }
  if (response.ok) return response
  const error = await readError(response)
  if (error.code === 'unauthorized' && token) onUnauthorized()
  throw error
}

async function readError(response: Response): Promise<ApiError> {
  try {
    const { error } = (await response.json()) as { error: { code: string; message: string } }
    return new ApiError(response.status, error.code, error.message)
  } catch {
    return new ApiError(response.status, 'unknown_error', t.errors.unknown)
  }
}

async function json<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const init: RequestInit = { method }
  if (body !== undefined) {
    init.body = JSON.stringify(body)
    init.headers = { 'Content-Type': 'application/json' }
  }
  const response = await request(path, init)
  return (response.status === 204 ? undefined : await response.json()) as T
}

interface TokenResponse {
  access_token: string
  user: User
}

export const api = {
  ready: async (): Promise<boolean> => {
    try {
      return (await fetch(`${BASE}/ready`)).ok
    } catch {
      return false
    }
  },
  me: () => json<User>('/auth/me'),
  login: (email: string, password: string) =>
    json<TokenResponse>('/auth/login', 'POST', { email, password }),
  register: (email: string, password: string, inviteCode: string) =>
    json<TokenResponse>('/auth/register', 'POST', {
      email,
      password,
      invite_code: inviteCode || null,
    }),

  conversations: () => json<Conversation[]>('/conversations'),
  conversation: (id: string) => json<ConversationDetail>(`/conversations/${id}`),
  createConversation: () => json<Conversation>('/conversations', 'POST', {}),
  renameConversation: (id: string, title: string) =>
    json<Conversation>(`/conversations/${id}`, 'PATCH', { title }),
  deleteConversation: (id: string) => json<void>(`/conversations/${id}`, 'DELETE'),

  source: (chunkId: string) => json<Passage>(`/sources/${chunkId}`),
  feedback: (messageId: string, rating: 'up' | 'down', comment?: string) =>
    json<void>(`/messages/${messageId}/feedback`, 'POST', { rating, comment: comment ?? null }),

  upload: async (file: File): Promise<UploadedFile> => {
    const form = new FormData()
    form.append('file', file)
    const response = await request('/files', { method: 'POST', body: form })
    return (await response.json()) as UploadedFile
  },
  deleteFile: (id: string) => json<void>(`/files/${id}`, 'DELETE'),
  /** Downloads need the token, so a plain link cannot be used. */
  download: async (id: string, filename: string) => {
    const blob = await (await request(`/files/${id}/download`)).blob()
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 10_000)
  },

  send: async function* (
    conversationId: string,
    content: string,
    attachmentIds: string[],
    signal: AbortSignal,
  ): AsyncGenerator<TurnEvent> {
    const response = await request(`/conversations/${conversationId}/messages`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content, attachment_ids: attachmentIds }),
      signal,
    })
    if (!response.body) throw new ApiError(0, 'network_error', t.errors.network)
    for await (const { event, data } of readEvents(response.body)) {
      yield { event, data: JSON.parse(data) as unknown } as TurnEvent
    }
  },
}

export function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : t.errors.unknown
}
