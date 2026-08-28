import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useNavigate } from 'react-router-dom'

import { RootApp } from './root-app'
import type {
  Conversation,
  Message,
  MessageCommandStatus,
  MessageListResponse,
  PublicEvent,
} from './types'

const NOW = '2026-08-06T08:00:00Z'
const CONVERSATION_ID = '11111111-1111-4111-8111-111111111111'
const USER_MESSAGE_ID = '22222222-2222-4222-8222-222222222222'
const ASSISTANT_MESSAGE_ID = '33333333-3333-4333-8333-333333333333'
const COMMAND_ID = '44444444-4444-4444-8444-444444444444'
const SECOND_CONVERSATION_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
const CREATED_CONVERSATION_ID = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'

beforeAll(async () => {
  await import('./pages/chat-workspace')
})

function conversation(overrides: Partial<Conversation> = {}): Conversation {
  return {
    schemaVersion: 'conversation.v1',
    id: CONVERSATION_ID,
    ownerUserId: '55555555-5555-4555-8555-555555555555',
    title: '影像体验规则讨论',
    status: 'active',
    sourceChannel: 'web',
    classification: 'S1',
    permissionScopeId: '66666666-6666-4666-8666-666666666666',
    lastMessageAt: null,
    rowVersion: 0,
    createdAt: NOW,
    archivedAt: null,
    ...overrides,
  }
}

function userMessage(text = '基础体验评分需要哪些输入？', targetId = CONVERSATION_ID): Message {
  return {
    schemaVersion: 'message.v1',
    id: USER_MESSAGE_ID,
    conversationId: targetId,
    role: 'user',
    messageType: 'user_text',
    content: { kind: 'user_text', text },
    status: 'accepted',
    classification: 'S1',
    permissionScopeId: '66666666-6666-4666-8666-666666666666',
    correlationId: COMMAND_ID,
    createdAt: NOW,
  }
}

function assistantMessage(targetId = CONVERSATION_ID): Message {
  return {
    schemaVersion: 'message.v1',
    id: ASSISTANT_MESSAGE_ID,
    conversationId: targetId,
    role: 'assistant',
    messageType: 'assistant_answer',
    content: {
      kind: 'assistant_answer',
      markdown: '当前知识服务尚未连接。请补充评测对象、场景和测量项，接入后再查询正式规则依据。',
      citationIds: [],
      scoreResultIds: [],
      limitations: ['当前请求未执行知识检索或评分计算。'],
    },
    status: 'accepted',
    classification: 'S1',
    permissionScopeId: '66666666-6666-4666-8666-666666666666',
    correlationId: COMMAND_ID,
    createdAt: '2026-08-06T08:00:01Z',
  }
}

interface MockApiOptions {
  ready?: boolean
  status?: MessageCommandStatus
  failRequest?: boolean
  permissionDenied?: boolean
  patchConflict?: boolean
  deferredCommand?: boolean
  deferredCreate?: boolean
  deferredSubmit?: boolean
  initialConversations?: Conversation[]
  initialMessages?: Message[]
  messagePages?: Record<string, MessageListResponse>
}

function installFormalApiMock(options: MockApiOptions = {}) {
  let conversations = [...(options.initialConversations ?? [])]
  const messages = new Map<string, Message[]>([
    [CONVERSATION_ID, [...(options.initialMessages ?? [])]],
  ])
  let commandStatus: MessageCommandStatus = options.status ?? 'succeeded'
  let releaseCommand: (() => void) | undefined
  const commandGate = new Promise<void>((resolve) => { releaseCommand = resolve })
  let releaseSubmit: (() => void) | undefined
  const submitGate = new Promise<void>((resolve) => { releaseSubmit = resolve })
  let releaseCreate: (() => void) | undefined
  const createGate = new Promise<void>((resolve) => { releaseCreate = resolve })
  let createResponseCount = 0
  let submitResponseCount = 0
  const submittedBodies: unknown[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = new URL(String(input), 'http://local.test')
    const method = init?.method ?? 'GET'
    if (url.pathname.endsWith('/health/ready')) {
      return Response.json({
        requestId: 'request-health',
        status: options.ready === false ? 'not_ready' : 'ready',
        components: {
          database: { status: options.ready === false ? 'not_ready' : 'ready', code: 'database_ready' },
          principal: { status: options.ready === false ? 'not_ready' : 'ready', code: 'principal_ready' },
        },
      }, { status: options.ready === false ? 503 : 200 })
    }
    if (options.failRequest && !url.pathname.endsWith('/health/ready')) {
      return Response.json({
        error: {
          code: 'API_UNAVAILABLE',
          message: '服务暂时不可用。',
          details: {},
          retryable: true,
          requestId: 'request-visible-error',
        },
      }, { status: 503 })
    }
    if (options.permissionDenied && !url.pathname.endsWith('/health/ready')) {
      return Response.json({
        error: {
          code: 'PERMISSION_DENIED',
          message: '当前用户无权访问此资源。',
          details: {},
          retryable: false,
          requestId: 'request-permission-denied',
        },
      }, { status: 403 })
    }
    if (url.pathname.endsWith('/system/status')) {
      return Response.json({
        requestId: 'request-status',
        buildVersion: 'task-005',
        persistence: { status: 'ready', code: 'postgresql_ready' },
        provider: { status: 'degraded', code: 'knowledge_not_connected' },
        knowledge: {
          authorityStatus: 'department_approved',
          preparationStatus: 'source_material_pending_structuring',
          retrievalStatus: 'not_connected',
          knowledgeVersion: 'MVP-KNOWLEDGE-V1',
        },
        capabilities: { conversations: true, messaging: true },
      })
    }
    if (url.pathname.endsWith('/me')) {
      return Response.json({
        requestId: 'request-me',
        principal: {
          id: '55555555-5555-4555-8555-555555555555',
          displayName: '本地评测用户',
          roles: ['evaluator'],
          scopes: [{
            id: '66666666-6666-4666-8666-666666666666',
            name: '本地工作区',
            classificationClearance: 'S1',
          }],
        },
        capabilities: { conversations: true, messaging: true },
      })
    }
    if (url.pathname.endsWith('/conversations') && method === 'GET') {
      return Response.json({ requestId: 'request-list', items: conversations, nextCursor: null, hasMore: false })
    }
    if (url.pathname.endsWith('/conversations') && method === 'POST') {
      if (options.deferredCreate) await createGate
      createResponseCount += 1
      const created = conversation({
        id: CREATED_CONVERSATION_ID,
        title: JSON.parse(String(init?.body)).title,
      })
      conversations = [created, ...conversations.filter((item) => item.id !== created.id)]
      messages.set(created.id, [])
      return Response.json({ requestId: 'request-create', conversation: created }, { status: 201 })
    }
    const conversationMatch = url.pathname.match(/\/conversations\/([^/]+)$/)
    if (conversationMatch && method === 'GET') {
      const found = conversations.find((item) => item.id === conversationMatch[1])
      return found
        ? Response.json({ requestId: 'request-conversation', conversation: found })
        : errorResponse(404, 'RESOURCE_NOT_FOUND')
    }
    if (conversationMatch && method === 'PATCH') {
      if (options.patchConflict) return errorResponse(409, 'ROW_VERSION_CONFLICT')
      const body = JSON.parse(String(init?.body)) as { title?: string; archive?: true; rowVersion: number }
      const index = conversations.findIndex((item) => item.id === conversationMatch[1])
      const current = conversations[index]
      if (!current || current.rowVersion !== body.rowVersion) return errorResponse(409, 'ROW_VERSION_CONFLICT')
      const updated = conversation({
        ...current,
        title: body.title ?? current.title,
        status: body.archive ? 'archived' : current.status,
        archivedAt: body.archive ? '2026-08-06T08:05:00Z' : current.archivedAt,
        rowVersion: current.rowVersion + 1,
      })
      conversations[index] = updated
      return Response.json({ requestId: 'request-patch', conversation: updated })
    }
    const messagesMatch = url.pathname.match(/\/conversations\/([^/]+)\/messages$/)
    if (messagesMatch && method === 'GET') {
      const targetId = messagesMatch[1]
      if (!targetId) throw new Error('Missing conversation id')
      const pageKey = `${targetId}:${url.searchParams.get('cursor') ?? 'initial'}`
      const configuredPage = options.messagePages?.[pageKey]
      if (configuredPage) return Response.json(configuredPage)
      return Response.json({
        requestId: 'request-messages',
        items: messages.get(targetId) ?? [],
        nextCursor: null,
        hasMore: false,
      })
    }
    if (messagesMatch && method === 'POST') {
      const targetId = messagesMatch[1]
      if (!targetId) throw new Error('Missing conversation id')
      const body = JSON.parse(String(init?.body)) as { content: string }
      submittedBodies.push(body)
      const text = body.content
      if (options.deferredSubmit && targetId === CONVERSATION_ID) await submitGate
      submitResponseCount += 1
      const submitted = userMessage(text, targetId)
      messages.set(targetId, [submitted])
      if (commandStatus === 'succeeded') messages.set(targetId, [submitted, assistantMessage(targetId)])
      return Response.json({
        requestId: 'request-submit',
        commandId: COMMAND_ID,
        jobId: '77777777-7777-4777-8777-777777777777',
        status: 'queued',
        userMessage: submitted,
        statusUrl: `/api/v1/message-commands/${COMMAND_ID}`,
        eventsUrl: `/api/v1/conversations/${targetId}/events`,
        idempotentReplay: false,
      }, { status: 202 })
    }
    if (url.pathname.endsWith('/events')) {
      const event: PublicEvent = {
        eventId: '88888888-8888-4888-8888-888888888888',
        eventType: commandStatus === 'succeeded' ? 'answer.completed' : 'message.received',
        occurredAt: NOW,
        correlationId: COMMAND_ID,
        status: commandStatus,
        resourceRefs: [USER_MESSAGE_ID],
        progress: null,
      }
      return new Response(`id: ${event.eventId}\ndata: ${JSON.stringify(event)}\n\n`, {
        headers: { 'Content-Type': 'text/event-stream' },
      })
    }
    if (url.pathname.endsWith(`/message-commands/${COMMAND_ID}`)) {
      if (options.deferredCommand) await commandGate
      return Response.json({
        requestId: 'request-command',
        commandId: COMMAND_ID,
        jobId: '77777777-7777-4777-8777-777777777777',
        status: commandStatus,
        attempt: commandStatus === 'queued' ? 0 : 1,
        maxAttempts: 3,
        userMessageId: USER_MESSAGE_ID,
        assistantMessageId: ASSISTANT_MESSAGE_ID,
        errorCode: commandStatus === 'failed' || commandStatus === 'dead' ? 'PROVIDER_FAILED' : null,
      })
    }
    throw new Error(`Unexpected request: ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return {
    fetchMock,
    getCreateResponseCount: () => createResponseCount,
    getSubmitResponseCount: () => submitResponseCount,
    getSubmittedBodies: () => [...submittedBodies],
    releaseCommand: () => releaseCommand?.(),
    releaseCreate: () => releaseCreate?.(),
    releaseSubmit: () => releaseSubmit?.(),
    setCommandStatus: (status: MessageCommandStatus) => { commandStatus = status },
  }
}

function errorResponse(status: number, code: string): Response {
  return Response.json({
    error: { code, message: '请求无法完成。', details: {}, retryable: false, requestId: 'request-error' },
  }, { status })
}

function renderApp(path = '/chat') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}><RootApp /></MemoryRouter>
    </QueryClientProvider>,
  )
}

function HistoryControls() {
  const navigate = useNavigate()
  return (
    <>
      <button type="button" data-testid="history-back" onClick={() => navigate(-1)}>back</button>
      <button type="button" data-testid="history-forward" onClick={() => navigate(1)}>forward</button>
    </>
  )
}

function renderHistoryApp(entries: string[], initialIndex = 0) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={entries} initialIndex={initialIndex}>
        <HistoryControls />
        <RootApp />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

test('formal empty workspace exposes approved authority and input suggestions without legacy labels', async () => {
  installFormalApiMock()
  renderApp()
  expect(await screen.findByRole('heading', { name: '今天要评测什么？' })).toBeVisible()
  expect(screen.getAllByText('部门已批准').length).toBeGreaterThan(0)
  expect(screen.getByText('知识服务待接入')).toBeVisible()
  expect(document.body.textContent).not.toMatch(/FakeProvider|demo_fixture|unverified|非正式结论|演示环境/)
})

test.each([
  'CN5C 的切换动效基础档位是多少？',
  '对比全部机型的最大丢帧数基础档位',
  '解释 VIVO V60 的基础档位是怎么计算的',
  '检查这批基础档位数据有哪些质量问题',
])('suggestion %s fills the composer without submitting a preset answer', async (question) => {
  const { fetchMock } = installFormalApiMock()
  renderApp()
  await userEvent.click(await screen.findByRole('button', { name: question }))
  expect(screen.getByLabelText('输入评测问题')).toHaveValue(question)
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false)
})

test('creates and selects a PostgreSQL-backed conversation', async () => {
  installFormalApiMock()
  renderApp()
  await userEvent.click(await screen.findByRole('button', { name: '新建会话' }))
  expect(await screen.findByRole('heading', { name: '新对话' })).toBeVisible()
})

test('renames a conversation with row-version-backed mutation', async () => {
  installFormalApiMock({ initialConversations: [conversation()] })
  renderApp(`/chat/${CONVERSATION_ID}`)
  const actions = await screen.findByRole('button', { name: '影像体验规则讨论 的更多操作' })
  await userEvent.click(actions)
  await userEvent.click(await screen.findByRole('menuitem', { name: '重命名' }))
  const titleInput = screen.getByLabelText('会话标题')
  await userEvent.clear(titleInput)
  await userEvent.type(titleInput, '正式评测会话')
  await userEvent.click(screen.getByRole('button', { name: /保\s*存/ }))
  expect(await screen.findByRole('heading', { name: '正式评测会话' })).toBeVisible()
})

test('reports a concurrent rename conflict with a sanitized request identifier', async () => {
  installFormalApiMock({ initialConversations: [conversation()], patchConflict: true })
  renderApp(`/chat/${CONVERSATION_ID}`)
  await userEvent.click(await screen.findByRole('button', { name: '影像体验规则讨论 的更多操作' }))
  await userEvent.click(await screen.findByRole('menuitem', { name: '重命名' }))
  const titleInput = screen.getByLabelText('会话标题')
  await userEvent.clear(titleInput)
  await userEvent.type(titleInput, '并发更新后的标题')
  await userEvent.click(screen.getByRole('button', { name: /保\s*存/ }))
  expect(await screen.findByText('request-error')).toBeVisible()
  expect(screen.getByRole('heading', { name: '影像体验规则讨论' })).toBeVisible()
})

test('archives a conversation with explicit confirmation and disables sending', async () => {
  installFormalApiMock({ initialConversations: [conversation()] })
  renderApp(`/chat/${CONVERSATION_ID}`)
  await userEvent.click(await screen.findByRole('button', { name: '影像体验规则讨论 的更多操作' }))
  const latestMenu = (await screen.findAllByRole('menu')).at(-1)
  expect(latestMenu).toBeDefined()
  await userEvent.click(within(latestMenu!).getByRole('menuitem', { name: '归档' }))
  const archiveDialog = await screen.findByRole('dialog', { name: '归档会话' })
  expect(archiveDialog).toHaveTextContent('关联的业务事实不会被删除')
  await userEvent.click(screen.getByRole('button', { name: /确\s*认\s*归\s*档/ }))
  expect(await screen.findByText('已归档')).toBeVisible()
  expect(screen.getByLabelText('输入评测问题')).toBeDisabled()
})

test('submits a 202 command, prevents duplicate clicks, and refreshes authoritative messages', async () => {
  const { fetchMock, releaseCommand } = installFormalApiMock({
    initialConversations: [conversation()],
    deferredCommand: true,
  })
  renderApp(`/chat/${CONVERSATION_ID}`)
  const input = await screen.findByLabelText('输入评测问题')
  await waitFor(() => expect(input).toBeEnabled())
  await userEvent.type(input, '请说明评分输入')
  const send = screen.getByRole('button', { name: '发送消息' })
  fireEvent.click(send)
  fireEvent.click(send)
  expect(await screen.findByText('已进入队列')).toBeVisible()
  const pendingAssistantCard = screen.getByTestId('active-assistant-message')
  expect(within(pendingAssistantCard).getByLabelText('可审计处理阶段')).toBeVisible()
  expect(within(pendingAssistantCard).queryByText(/当前知识服务尚未连接/)).not.toBeInTheDocument()
  const submitCalls = fetchMock.mock.calls.filter(([url, init]) => String(url).includes('/messages') && init?.method === 'POST')
  expect(submitCalls).toHaveLength(1)
  const submitCall = submitCalls.at(0)
  expect(submitCall).toBeDefined()
  expect(new Headers(submitCall?.[1]?.headers).get('Idempotency-Key')).toMatch(/^web-message-/)
  releaseCommand()
  expect(await screen.findByText(/当前知识服务尚未连接/)).toBeVisible()
  expect(screen.getByText('处理完成')).toBeVisible()
  const completedAssistantCard = screen.getByTestId('active-assistant-message')
  expect(completedAssistantCard).toBe(pendingAssistantCard)
  expect(completedAssistantCard).toHaveClass('answer-ready')
  const completedStages = completedAssistantCard.querySelectorAll('.command-stage-list > li')
  expect(completedStages).toHaveLength(4)
  for (const stage of completedStages) {
    expect(stage).toHaveAttribute('data-stage-state', 'complete')
  }
})

test('retries a failed command with retained text and a fresh idempotency key', async () => {
  const api = installFormalApiMock({
    initialConversations: [conversation()],
    status: 'failed',
  })
  renderApp(`/chat/${CONVERSATION_ID}`)
  const input = await screen.findByLabelText('输入评测问题')
  await waitFor(() => expect(input).toBeEnabled())
  await userEvent.type(input, '失败后重新处理原问题')
  await userEvent.click(screen.getByRole('button', { name: '发送消息' }))
  const retry = await screen.findByRole('button', { name: '重新处理' })
  expect(screen.getByTestId('active-assistant-message').querySelector("[data-stage-state='active']")).toBeNull()
  const firstPost = api.fetchMock.mock.calls.find(([url, init]) => (
    String(url).includes('/messages') && init?.method === 'POST'
  ))
  expect(firstPost).toBeDefined()
  const firstKey = new Headers(firstPost?.[1]?.headers).get('Idempotency-Key')
  api.setCommandStatus('succeeded')
  await userEvent.click(retry)
  await waitFor(() => {
    const posts = api.fetchMock.mock.calls.filter(([url, init]) => (
      String(url).includes('/messages') && init?.method === 'POST'
    ))
    expect(posts).toHaveLength(2)
    expect(JSON.parse(String(posts[1]?.[1]?.body))).toMatchObject({
      content: '失败后重新处理原问题',
    })
    expect(new Headers(posts[1]?.[1]?.headers).get('Idempotency-Key')).not.toBe(firstKey)
  })
  expect(await screen.findByText(/当前知识服务尚未连接/)).toBeVisible()
})

test('restores a failed command after refresh and retries its persisted user message', async () => {
  const api = installFormalApiMock({
    initialConversations: [conversation()],
    initialMessages: [userMessage('刷新后恢复的原始问题')],
    status: 'failed',
  })
  renderApp(`/chat/${CONVERSATION_ID}`)
  const retry = await screen.findByRole('button', { name: '重新处理' })
  api.setCommandStatus('succeeded')
  await userEvent.click(retry)
  await waitFor(() => {
    const post = api.fetchMock.mock.calls.find(([url, init]) => (
      String(url).includes('/messages') && init?.method === 'POST'
    ))
    expect(post).toBeDefined()
    expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({
      content: '刷新后恢复的原始问题',
    })
    expect(new Headers(post?.[1]?.headers).get('Idempotency-Key')).toMatch(/^web-message-/)
  })
})

test('submits only the server-authored active run reference in controlled page context', async () => {
  const activeRunRef = '99999999-9999-4999-8999-999999999999'
  const priorAssistant = assistantMessage()
  if (priorAssistant.content.kind !== 'assistant_answer') throw new Error('assistant fixture invalid')
  priorAssistant.content.assistantPayload = {
    schemaVersion: 'assistant-payload.v1',
    turnRef: 'turn-prior-result',
    intent: 'score_overview',
    status: 'ok',
    uiView: 'score_overview',
    resultRef: '88888888-8888-4888-8888-888888888888',
    contextUpdates: {
      activeRunRef,
      selectedScoreResultId: '88888888-8888-4888-8888-888888888888',
      selectedView: 'score_overview',
    },
  }
  const { getSubmittedBodies } = installFormalApiMock({
    initialConversations: [conversation()],
    initialMessages: [userMessage(), priorAssistant],
  })
  renderApp(`/chat/${CONVERSATION_ID}`)
  const input = await screen.findByLabelText('输入评测问题')
  await waitFor(() => expect(input).toBeEnabled())
  await userEvent.type(input, '查看当前评测任务状态')
  await userEvent.click(screen.getByRole('button', { name: '发送消息' }))
  await waitFor(() => expect(getSubmittedBodies()).toHaveLength(1))
  expect(getSubmittedBodies()[0]).toEqual({
    content: '查看当前评测任务状态',
    pageContext: { schemaVersion: 'page-context.v1', activeRunRef },
  })
})

test('Enter submits, Shift+Enter inserts a newline, and Chinese IME composition does not submit', async () => {
  const { fetchMock } = installFormalApiMock({ initialConversations: [conversation()] })
  renderApp(`/chat/${CONVERSATION_ID}`)
  const input = await screen.findByLabelText('输入评测问题')
  await waitFor(() => expect(input).toBeEnabled())
  await userEvent.type(input, '第一行{Shift>}{Enter}{/Shift}第二行')
  expect(input).toHaveValue('第一行\n第二行')
  fireEvent.compositionStart(input)
  fireEvent.keyDown(input, { key: 'Enter', isComposing: true })
  fireEvent.compositionEnd(input)
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0)
  fireEvent.keyDown(input, { key: 'Enter' })
  await waitFor(() => expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1))
})

test.each(['failed', 'dead', 'cancelled'] as const)('renders %s terminal command state without an assistant answer', async (status) => {
  installFormalApiMock({ initialConversations: [conversation()], status })
  renderApp(`/chat/${CONVERSATION_ID}`)
  const input = await screen.findByLabelText('输入评测问题')
  await waitFor(() => expect(input).toBeEnabled())
  await userEvent.type(input, '触发处理失败')
  await userEvent.click(screen.getByRole('button', { name: '发送消息' }))
  const expected = status === 'failed'
    ? '处理失败'
    : status === 'dead'
      ? '任务已终止'
      : '任务已取消'
  expect(await screen.findByText(expected)).toBeVisible()
  expect(screen.queryByText(/当前知识服务尚未连接/)).not.toBeInTheDocument()
})

test('switching conversations aborts the previous command monitor', async () => {
  const secondConversation = conversation({
    id: SECOND_CONVERSATION_ID,
    title: '另一个评测会话',
  })
  const { fetchMock, releaseCommand } = installFormalApiMock({
    initialConversations: [conversation(), secondConversation],
    deferredCommand: true,
  })
  renderApp(`/chat/${CONVERSATION_ID}`)
  const input = await screen.findByLabelText('输入评测问题')
  await waitFor(() => expect(input).toBeEnabled())
  await userEvent.type(input, '验证会话切换清理')
  await userEvent.click(screen.getByRole('button', { name: '发送消息' }))
  await screen.findByText('已进入队列')
  const commandRequest = await waitFor(() => {
    const match = fetchMock.mock.calls.find(([url]) => String(url).includes(`/message-commands/${COMMAND_ID}`))
    expect(match).toBeDefined()
    return match!
  })
  const monitorSignal = commandRequest[1]?.signal
  expect(monitorSignal).toBeInstanceOf(AbortSignal)
  await userEvent.click(screen.getByText('另一个评测会话'))
  await waitFor(() => expect(monitorSignal?.aborted).toBe(true))
  releaseCommand()
})

test('history navigation isolates draft, error, and rename modal by conversation', async () => {
  const secondConversation = conversation({
    id: SECOND_CONVERSATION_ID,
    title: '历史前进目标会话',
  })
  installFormalApiMock({
    initialConversations: [conversation(), secondConversation],
    patchConflict: true,
  })
  renderHistoryApp([
    `/chat/${CONVERSATION_ID}`,
    `/chat/${SECOND_CONVERSATION_ID}`,
  ])

  const input = await screen.findByLabelText('输入评测问题')
  await waitFor(() => expect(input).toBeEnabled())
  await userEvent.type(input, '只属于会话 A 的草稿')
  await userEvent.click(screen.getByRole('button', { name: '影像体验规则讨论 的更多操作' }))
  await userEvent.click(await screen.findByRole('menuitem', { name: '重命名' }))
  await userEvent.click(screen.getByRole('button', { name: /保\s*存/ }))
  expect(await screen.findByText('request-error')).toBeVisible()
  expect(screen.getByRole('dialog', { name: '重命名会话' })).toBeInTheDocument()

  fireEvent.click(screen.getByTestId('history-forward'))
  expect(await screen.findByRole('heading', { name: '历史前进目标会话' })).toBeVisible()
  expect(screen.getByLabelText('输入评测问题')).toHaveValue('')
  expect(screen.queryByText('request-error')).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog', { name: '重命名会话' })).not.toBeInTheDocument()
})

test('history navigation hides pending input and does not globally lock another conversation', async () => {
  const secondConversation = conversation({
    id: SECOND_CONVERSATION_ID,
    title: '独立提交会话',
  })
  const { fetchMock, releaseSubmit } = installFormalApiMock({
    initialConversations: [conversation(), secondConversation],
    deferredSubmit: true,
  })
  renderHistoryApp([
    `/chat/${CONVERSATION_ID}`,
    `/chat/${SECOND_CONVERSATION_ID}`,
  ])

  const firstInput = await screen.findByLabelText('输入评测问题')
  await waitFor(() => expect(firstInput).toBeEnabled())
  await userEvent.type(firstInput, '会话 A 挂起的提交')
  await userEvent.click(screen.getByRole('button', { name: '发送消息' }))
  await screen.findByTestId('optimistic-user-message')
  await waitFor(() => expect(fetchMock.mock.calls.filter(
    ([url, init]) => String(url).includes('/messages') && init?.method === 'POST',
  )).toHaveLength(1))

  fireEvent.click(screen.getByTestId('history-forward'))
  expect(await screen.findByRole('heading', { name: '独立提交会话' })).toBeVisible()
  expect(screen.queryByText('会话 A 挂起的提交')).not.toBeInTheDocument()
  const secondInput = screen.getByLabelText('输入评测问题')
  await waitFor(() => expect(secondInput).toBeEnabled())
  expect(secondInput).toHaveValue('')
  await userEvent.type(secondInput, '会话 B 可独立提交')
  await userEvent.click(screen.getByRole('button', { name: '发送消息' }))
  await waitFor(() => expect(fetchMock.mock.calls.filter(
    ([url, init]) => String(url).includes('/messages') && init?.method === 'POST',
  )).toHaveLength(2))
  releaseSubmit()
})

test('a delayed submission completion cannot clear the current conversation draft', async () => {
  const secondConversation = conversation({
    id: SECOND_CONVERSATION_ID,
    title: '草稿保护会话',
  })
  const { getSubmitResponseCount, releaseSubmit } = installFormalApiMock({
    initialConversations: [conversation(), secondConversation],
    deferredSubmit: true,
  })
  renderHistoryApp([
    `/chat/${CONVERSATION_ID}`,
    `/chat/${SECOND_CONVERSATION_ID}`,
  ])

  const firstInput = await screen.findByLabelText('输入评测问题')
  await waitFor(() => expect(firstInput).toBeEnabled())
  await userEvent.type(firstInput, '会话 A 的延迟请求')
  await userEvent.click(screen.getByRole('button', { name: '发送消息' }))
  await screen.findByTestId('optimistic-user-message')

  fireEvent.click(screen.getByTestId('history-forward'))
  expect(await screen.findByRole('heading', { name: '草稿保护会话' })).toBeVisible()
  const secondInput = screen.getByLabelText('输入评测问题')
  await waitFor(() => expect(secondInput).toBeEnabled())
  await userEvent.type(secondInput, '会话 B 未发送草稿')
  expect(secondInput).toHaveValue('会话 B 未发送草稿')
  act(() => { releaseSubmit() })
  await waitFor(() => expect(getSubmitResponseCount()).toBe(1))
  await act(async () => { await Promise.resolve() })
  expect(secondInput).toHaveValue('会话 B 未发送草稿')
})

test('returning after deferred acceptance does not restore a stale submitting command', async () => {
  const secondConversation = conversation({
    id: SECOND_CONVERSATION_ID,
    title: '终态恢复会话',
  })
  const { getSubmitResponseCount, releaseSubmit } = installFormalApiMock({
    initialConversations: [conversation(), secondConversation],
    deferredSubmit: true,
  })
  renderHistoryApp([
    `/chat/${CONVERSATION_ID}`,
    `/chat/${SECOND_CONVERSATION_ID}`,
  ])

  const firstInput = await screen.findByLabelText('输入评测问题')
  await waitFor(() => expect(firstInput).toBeEnabled())
  await userEvent.type(firstInput, '会话 A 延迟受理后应由持久事实恢复')
  await userEvent.click(screen.getByRole('button', { name: '发送消息' }))
  expect(await screen.findByText('正在提交')).toBeVisible()

  fireEvent.click(screen.getByTestId('history-forward'))
  expect(await screen.findByRole('heading', { name: '终态恢复会话' })).toBeVisible()
  const secondInput = screen.getByLabelText('输入评测问题')
  await waitFor(() => expect(secondInput).toBeEnabled())
  await userEvent.type(secondInput, '会话 B 未发送草稿保持不变')

  act(() => { releaseSubmit() })
  await waitFor(() => expect(getSubmitResponseCount()).toBe(1))
  await act(async () => { await Promise.resolve() })
  expect(screen.getByRole('heading', { name: '终态恢复会话' })).toBeVisible()
  expect(secondInput).toHaveValue('会话 B 未发送草稿保持不变')

  fireEvent.click(screen.getByTestId('history-back'))
  expect(await screen.findByRole('heading', { name: '影像体验规则讨论' })).toBeVisible()
  expect(await screen.findByText(/当前知识服务尚未连接/)).toBeVisible()
  const returnedInput = screen.getByLabelText('输入评测问题')
  await waitFor(() => expect(returnedInput).toBeEnabled())
  expect(screen.queryByText('正在提交')).not.toBeInTheDocument()
  expect(screen.queryByTestId('optimistic-user-message')).not.toBeInTheDocument()

  fireEvent.click(screen.getByTestId('history-forward'))
  expect(await screen.findByRole('heading', { name: '终态恢复会话' })).toBeVisible()
  expect(screen.getByLabelText('输入评测问题')).toHaveValue('会话 B 未发送草稿保持不变')
})

test('a submitted new-conversation draft does not reappear after navigating back', async () => {
  installFormalApiMock()
  renderHistoryApp(['/chat'])
  const input = await screen.findByLabelText('输入评测问题')
  await waitFor(() => expect(input).toBeEnabled())
  await userEvent.type(input, '从新会话提交的问题')
  await userEvent.click(screen.getByRole('button', { name: '发送消息' }))
  expect(await screen.findByText(/当前知识服务尚未连接/)).toBeVisible()
  fireEvent.click(screen.getByTestId('history-back'))
  expect(await screen.findByRole('heading', { name: '今天要评测什么？' })).toBeVisible()
  expect(screen.getByLabelText('输入评测问题')).toHaveValue('')
})

test('a delayed create-and-submit cannot navigate away from the conversation chosen later', async () => {
  const secondConversation = conversation({
    id: SECOND_CONVERSATION_ID,
    title: '用户已选择的会话',
  })
  const { fetchMock, getCreateResponseCount, getSubmitResponseCount, releaseCreate } = installFormalApiMock({
    initialConversations: [secondConversation],
    deferredCreate: true,
  })
  renderHistoryApp(['/chat', `/chat/${SECOND_CONVERSATION_ID}`])
  const initialInput = await screen.findByLabelText('输入评测问题')
  await waitFor(() => expect(initialInput).toBeEnabled())
  await userEvent.type(initialInput, '需要在后台受理的新会话问题')
  await userEvent.click(screen.getByRole('button', { name: '发送消息' }))
  await waitFor(() => expect(fetchMock.mock.calls.some(
    ([url, init]) => String(url).endsWith('/conversations') && init?.method === 'POST',
  )).toBe(true))

  fireEvent.click(screen.getByTestId('history-forward'))
  expect(await screen.findByRole('heading', { name: '用户已选择的会话' })).toBeVisible()
  const selectedInput = screen.getByLabelText('输入评测问题')
  await waitFor(() => expect(selectedInput).toBeEnabled())
  await userEvent.type(selectedInput, '会话 B 草稿不应被覆盖')

  act(() => { releaseCreate() })
  await waitFor(() => expect(getCreateResponseCount()).toBe(1))
  await waitFor(() => expect(fetchMock.mock.calls.some(
    ([url, init]) => String(url).includes(`/conversations/${CREATED_CONVERSATION_ID}/messages`)
      && init?.method === 'POST',
  )).toBe(true))
  await waitFor(() => expect(getSubmitResponseCount()).toBe(1))
  await act(async () => { await Promise.resolve() })
  expect(screen.getByRole('heading', { name: '用户已选择的会话' })).toBeVisible()
  expect(selectedInput).toHaveValue('会话 B 草稿不应被覆盖')
  expect(screen.queryByTestId('optimistic-user-message')).not.toBeInTheDocument()
})

test('a delayed sidebar create cannot hijack later history navigation', async () => {
  const secondConversation = conversation({
    id: SECOND_CONVERSATION_ID,
    title: '侧栏创建守护目标',
  })
  const { getCreateResponseCount, releaseCreate } = installFormalApiMock({
    initialConversations: [conversation(), secondConversation],
    deferredCreate: true,
  })
  renderHistoryApp([
    `/chat/${CONVERSATION_ID}`,
    `/chat/${SECOND_CONVERSATION_ID}`,
  ])
  await userEvent.click(await screen.findByRole('button', { name: '新建会话' }))
  fireEvent.click(screen.getByTestId('history-forward'))
  expect(await screen.findByRole('heading', { name: '侧栏创建守护目标' })).toBeVisible()
  act(() => { releaseCreate() })
  await waitFor(() => expect(getCreateResponseCount()).toBe(1))
  expect(await screen.findByText('新对话')).toBeVisible()
  expect(screen.getByRole('heading', { name: '侧栏创建守护目标' })).toBeVisible()
})

test('shows the latest 100-message window and loads older history without gaps or duplicates', async () => {
  const allMessages = Array.from({ length: 102 }, (_, index) => ({
    ...userMessage(`持久消息 ${index + 1}`),
    id: `message-${String(index + 1).padStart(3, '0')}`,
    createdAt: new Date(Date.parse(NOW) + index * 1_000).toISOString(),
  }))
  installFormalApiMock({
    initialConversations: [conversation()],
    messagePages: {
      [`${CONVERSATION_ID}:initial`]: {
        requestId: 'request-latest-window',
        items: allMessages.slice(2),
        nextCursor: 'older-window',
        hasMore: true,
      },
      [`${CONVERSATION_ID}:older-window`]: {
        requestId: 'request-older-window',
        items: allMessages.slice(0, 2),
        nextCursor: null,
        hasMore: false,
      },
    },
  })
  const view = renderApp(`/chat/${CONVERSATION_ID}`)
  expect(await screen.findByText('持久消息 102')).toBeVisible()
  expect(screen.queryByText('持久消息 1')).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '加载更早消息' }))
  expect(await screen.findByText('持久消息 1')).toBeVisible()
  expect(screen.getAllByText('持久消息 1')).toHaveLength(1)
  expect(screen.getAllByText('持久消息 102')).toHaveLength(1)

  view.unmount()
  renderApp(`/chat/${CONVERSATION_ID}`)
  expect(await screen.findByText('持久消息 102')).toBeVisible()
  expect(screen.queryByText('持久消息 1')).not.toBeInTheDocument()
})

test('API unavailable state is explicit and disables the composer', async () => {
  installFormalApiMock({ initialConversations: [conversation()], ready: false })
  renderApp(`/chat/${CONVERSATION_ID}`)
  expect(await screen.findByText('API 不可用')).toBeVisible()
  expect(screen.getByLabelText('输入评测问题')).toBeDisabled()
})

test('API error exposes only the sanitized request identifier', async () => {
  installFormalApiMock({ initialConversations: [conversation()], failRequest: true })
  renderApp(`/chat/${CONVERSATION_ID}`)
  expect(await screen.findAllByText('request-visible-error')).not.toHaveLength(0)
})

test('permission denied remains a stable formal error state', async () => {
  installFormalApiMock({
    initialConversations: [conversation()],
    permissionDenied: true,
  })
  renderApp(`/chat/${CONVERSATION_ID}`)
  expect(await screen.findByText('无法打开这个会话')).toBeVisible()
  expect(screen.getByText('request-permission-denied')).toBeVisible()
})

test('mobile navigation opens as an accessible drawer', async () => {
  installFormalApiMock({ initialConversations: [conversation()] })
  renderApp(`/chat/${CONVERSATION_ID}`)
  const open = await screen.findByRole('button', { name: '打开会话侧栏' })
  await userEvent.click(open)
  const dialogs = screen.getAllByRole('dialog')
  expect(within(dialogs.at(-1)!).getByRole('complementary', { name: '会话侧栏' })).toBeVisible()
})
