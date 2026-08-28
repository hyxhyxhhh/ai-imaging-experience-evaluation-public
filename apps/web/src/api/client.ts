import type {
  ConversationListResponse,
  ConversationResponse,
  ErrorResponse,
  MeResponse,
  MessageCommand,
  MessageCommandAccepted,
  MessageListResponse,
  PatchConversationRequest,
  PublicEvent,
  ReadyResponse,
  SendMessageRequest,
  BaseTierResultResponse,
  RunStatusResultResponse,
  SystemStatusResponse,
} from '../types'

const API_ROOT = '/api/v1'

export class ApiRequestError extends Error {
  readonly requestId: string
  readonly code: string
  readonly status: number
  readonly retryable: boolean

  constructor(
    message: string,
    requestId: string,
    code: string,
    status: number,
    retryable = false,
  ) {
    super(message)
    this.name = 'ApiRequestError'
    this.requestId = requestId
    this.code = code
    this.status = status
    this.retryable = retryable
  }
}

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers)
  headers.set('Accept', 'application/json')
  if (init?.body !== undefined) headers.set('Content-Type', 'application/json')
  const response = await safeFetch(`${API_ROOT}${path}`, { ...init, headers })
  const payload = await readJson(response)
  if (!response.ok) throw toApiError(response, payload)
  return payload as T
}

async function fetchReady(): Promise<ReadyResponse> {
  const response = await safeFetch(`${API_ROOT}/health/ready`, {
    headers: { Accept: 'application/json' },
  })
  const payload = await readJson(response)
  if (response.status === 200 || response.status === 503) return payload as ReadyResponse
  throw toApiError(response, payload)
}

export const formalApi = {
  getReady: fetchReady,
  getMe: () => fetchJson<MeResponse>('/me'),
  getSystemStatus: () => fetchJson<SystemStatusResponse>('/system/status'),
  listConversations: (cursor?: string | null, limit = 50) => {
    const query = new URLSearchParams({ limit: String(limit) })
    if (cursor) query.set('cursor', cursor)
    return fetchJson<ConversationListResponse>(`/conversations?${query}`)
  },
  createConversation: (title: string) => fetchJson<ConversationResponse>('/conversations', {
    method: 'POST',
    body: JSON.stringify({ title }),
  }),
  getConversation: (conversationId: string) =>
    fetchJson<ConversationResponse>(`/conversations/${encodeURIComponent(conversationId)}`),
  patchConversation: (conversationId: string, payload: PatchConversationRequest) =>
    fetchJson<ConversationResponse>(`/conversations/${encodeURIComponent(conversationId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  listMessages: (conversationId: string, cursor?: string | null, limit = 100) => {
    const query = new URLSearchParams({ limit: String(limit) })
    if (cursor) query.set('cursor', cursor)
    return fetchJson<MessageListResponse>(
      `/conversations/${encodeURIComponent(conversationId)}/messages?${query}`,
    )
  },
  submitMessage: (
    conversationId: string,
    payload: SendMessageRequest,
    idempotencyKey: string,
    signal?: AbortSignal,
  ) => fetchJson<MessageCommandAccepted>(
    `/conversations/${encodeURIComponent(conversationId)}/messages`,
    {
      method: 'POST',
      headers: { 'Idempotency-Key': idempotencyKey },
      body: JSON.stringify(payload),
      signal,
    },
  ),
  getCommand: (commandId: string, signal?: AbortSignal) =>
    fetchJson<MessageCommand>(`/message-commands/${encodeURIComponent(commandId)}`, { signal }),
  getScoringResult: (resultId: string, signal?: AbortSignal) =>
    fetchJson<BaseTierResultResponse>(
      `/scoring-results/${encodeURIComponent(resultId)}`,
      { signal },
    ),
  getRunStatusResult: (resultId: string, signal?: AbortSignal) =>
    fetchJson<RunStatusResultResponse>(
      `/run-status-results/${encodeURIComponent(resultId)}`,
      { signal },
    ),
  listEvents: async (
    conversationId: string,
    lastEventId?: string | null,
    signal?: AbortSignal,
  ): Promise<PublicEvent[]> => {
    const headers = new Headers({ Accept: 'text/event-stream' })
    if (lastEventId) headers.set('Last-Event-ID', lastEventId)
    const response = await safeFetch(
      `${API_ROOT}/conversations/${encodeURIComponent(conversationId)}/events?limit=200`,
      { headers, signal },
    )
    if (!response.ok) throw toApiError(response, await readJson(response))
    return parseSseEvents(await response.text())
  },
}

async function safeFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(input, init)
  } catch (error) {
    if (isAbortError(error)) throw error
    throw new ApiRequestError(
      '无法连接正式 API。',
      'unknown-request',
      'API_UNAVAILABLE',
      0,
      true,
    )
  }
}

export function parseSseEvents(body: string): PublicEvent[] {
  const events: PublicEvent[] = []
  for (const block of body.replace(/\r\n?/g, '\n').split('\n\n')) {
    if (!block.trim() || block.trimStart().startsWith(':')) continue
    let eventId: string | null = null
    const dataLines: string[] = []
    for (const line of block.split('\n')) {
      if (line.startsWith('id:')) eventId = line.slice(3).trim()
      if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart())
    }
    if (dataLines.length === 0) continue
    const payload: unknown = JSON.parse(dataLines.join('\n'))
    if (!isPublicEvent(payload) || (eventId !== null && eventId !== payload.eventId)) {
      throw new ApiRequestError(
        '公开事件格式无效。',
        'unknown-request',
        'EVENT_STREAM_INVALID',
        502,
      )
    }
    events.push(payload)
  }
  return events
}

function isPublicEvent(value: unknown): value is PublicEvent {
  if (typeof value !== 'object' || value === null) return false
  const record = value as Record<string, unknown>
  return (
    typeof record.eventId === 'string'
    && typeof record.eventType === 'string'
    && typeof record.occurredAt === 'string'
    && typeof record.correlationId === 'string'
    && typeof record.status === 'string'
    && Array.isArray(record.resourceRefs)
    && record.resourceRefs.every((item) => typeof item === 'string')
  )
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json()
  } catch {
    return null
  }
}

function toApiError(response: Response, payload: unknown): ApiRequestError {
  const fallbackRequestId = response.headers.get('X-Request-ID') ?? 'unknown-request'
  if (typeof payload === 'object' && payload !== null && 'error' in payload) {
    const error = (payload as Partial<ErrorResponse>).error
    if (error && typeof error.message === 'string') {
      return new ApiRequestError(
        error.message,
        error.requestId ?? fallbackRequestId,
        error.code ?? 'UNKNOWN_ERROR',
        response.status,
        error.retryable ?? false,
      )
    }
  }
  return new ApiRequestError(
    '服务请求失败。',
    fallbackRequestId,
    'UNKNOWN_ERROR',
    response.status,
    response.status >= 500,
  )
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}
