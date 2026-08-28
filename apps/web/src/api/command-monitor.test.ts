import { ApiRequestError, formalApi } from './client'
import { findRecoverableCommand, monitorMessageCommand } from './command-monitor'
import type { MessageCommand, PublicEvent } from '../types'

const CONVERSATION_ID = '11111111-1111-4111-8111-111111111111'
const COMMAND_ID = '22222222-2222-4222-8222-222222222222'

function command(status: MessageCommand['status']): MessageCommand {
  return {
    requestId: 'request-command',
    commandId: COMMAND_ID,
    jobId: '33333333-3333-4333-8333-333333333333',
    status,
    attempt: status === 'queued' ? 0 : 1,
    maxAttempts: 3,
    userMessageId: '44444444-4444-4444-8444-444444444444',
    assistantMessageId: '55555555-5555-4555-8555-555555555555',
    errorCode: null,
  }
}

function event(overrides: Partial<PublicEvent> = {}): PublicEvent {
  return {
    eventId: '66666666-6666-4666-8666-666666666666',
    eventType: 'message.received',
    occurredAt: '2026-08-06T08:00:00Z',
    correlationId: COMMAND_ID,
    status: 'queued',
    resourceRefs: [],
    progress: null,
    ...overrides,
  }
}

test('monitor resumes with Last-Event-ID, deduplicates events, and isolates another command', async () => {
  const own = event()
  const other = event({
    eventId: '77777777-7777-4777-8777-777777777777',
    correlationId: '88888888-8888-4888-8888-888888888888',
  })
  const listEvents = vi.spyOn(formalApi, 'listEvents')
    .mockResolvedValueOnce([own, own, other])
  vi.spyOn(formalApi, 'getCommand').mockResolvedValue(command('succeeded'))
  const updates: string[] = []

  const result = await monitorMessageCommand({
    conversationId: CONVERSATION_ID,
    commandId: COMMAND_ID,
    lastEventId: '99999999-9999-4999-8999-999999999999',
    signal: new AbortController().signal,
    intervalMs: 1,
    onUpdate: (state) => updates.push(state.command.status),
  })

  expect(listEvents).toHaveBeenCalledWith(
    CONVERSATION_ID,
    '99999999-9999-4999-8999-999999999999',
    expect.any(AbortSignal),
  )
  expect(result.events).toEqual([own])
  expect(result.transport).toBe('sse')
  expect(updates).toEqual(['succeeded'])
})

test('SSE failure falls back to bounded command polling and recovers', async () => {
  vi.spyOn(formalApi, 'listEvents')
    .mockRejectedValue(new ApiRequestError('事件暂不可用。', 'request-event', 'SSE_UNAVAILABLE', 502, true))
  vi.spyOn(formalApi, 'getCommand')
    .mockResolvedValueOnce(command('running'))
    .mockResolvedValueOnce(command('succeeded'))

  const result = await monitorMessageCommand({
    conversationId: CONVERSATION_ID,
    commandId: COMMAND_ID,
    signal: new AbortController().signal,
    intervalMs: 1,
  })

  expect(result.command.status).toBe('succeeded')
  expect(result.transport).toBe('polling')
  expect(result.reconnectCount).toBe(2)
})

test('retryable command polling failure is bounded and later succeeds', async () => {
  vi.spyOn(formalApi, 'listEvents').mockResolvedValue([])
  vi.spyOn(formalApi, 'getCommand')
    .mockRejectedValueOnce(new ApiRequestError('API 暂不可用。', 'request-api', 'API_UNAVAILABLE', 0, true))
    .mockResolvedValueOnce(command('succeeded'))

  const result = await monitorMessageCommand({
    conversationId: CONVERSATION_ID,
    commandId: COMMAND_ID,
    signal: new AbortController().signal,
    intervalMs: 1,
  })

  expect(result.command.status).toBe('succeeded')
  expect(result.reconnectCount).toBe(1)
})

test('abort cleans up polling wait immediately', async () => {
  vi.spyOn(formalApi, 'listEvents').mockResolvedValue([])
  vi.spyOn(formalApi, 'getCommand').mockResolvedValue(command('running'))
  const controller = new AbortController()
  const pending = monitorMessageCommand({
    conversationId: CONVERSATION_ID,
    commandId: COMMAND_ID,
    signal: controller.signal,
    intervalMs: 10_000,
  })
  controller.abort()
  await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
})

test('bounded waiting reports a recoverable local timeout', async () => {
  await expect(monitorMessageCommand({
    conversationId: CONVERSATION_ID,
    commandId: COMMAND_ID,
    signal: new AbortController().signal,
    timeoutMs: 0,
  })).rejects.toMatchObject({
    code: 'COMMAND_WAIT_TIMEOUT',
    retryable: true,
  })
})

test('recoverable command selection returns the latest running command', () => {
  expect(findRecoverableCommand([
    event({ correlationId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', status: 'succeeded' }),
    event({ correlationId: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', status: 'queued' }),
    event({ correlationId: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', status: 'running' }),
  ])).toBe('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
})

test.each(['failed', 'dead'])('recoverable command selection restores latest %s command for retry', (status) => {
  expect(findRecoverableCommand([
    event({ correlationId: COMMAND_ID, status }),
  ])).toBe(COMMAND_ID)
})

test('recoverable command selection does not revive an older failure after a newer success', () => {
  expect(findRecoverableCommand([
    event({ correlationId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', status: 'failed' }),
    event({ correlationId: COMMAND_ID, status: 'succeeded' }),
  ])).toBeNull()
})
