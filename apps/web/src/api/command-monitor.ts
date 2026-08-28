import { ApiRequestError, formalApi } from './client'
import type { MessageCommand, MessageCommandStatus, PublicEvent } from '../types'

const TERMINAL_STATUSES = new Set<MessageCommandStatus>([
  'succeeded',
  'failed',
  'dead',
  'cancelled',
])

export interface CommandMonitorState {
  command: MessageCommand
  events: PublicEvent[]
  transport: 'sse' | 'polling'
  reconnectCount: number
}

export interface MonitorCommandOptions {
  conversationId: string
  commandId: string
  signal: AbortSignal
  lastEventId?: string | null
  intervalMs?: number
  timeoutMs?: number
  onUpdate?: (state: CommandMonitorState) => void
}

export async function monitorMessageCommand(
  options: MonitorCommandOptions,
): Promise<CommandMonitorState> {
  const intervalMs = options.intervalMs ?? 400
  const timeoutMs = options.timeoutMs ?? 60_000
  const startedAt = Date.now()
  const eventsById = new Map<string, PublicEvent>()
  let lastEventId = options.lastEventId ?? null
  let reconnectCount = 0

  while (Date.now() - startedAt < timeoutMs) {
    throwIfAborted(options.signal)
    let transport: CommandMonitorState['transport']
    try {
      const events = await formalApi.listEvents(
        options.conversationId,
        lastEventId,
        options.signal,
      )
      for (const event of events) {
        if (event.correlationId !== options.commandId) continue
        eventsById.set(event.eventId, event)
        lastEventId = event.eventId
      }
      transport = 'sse'
    } catch (error) {
      if (isAbortError(error)) throw error
      reconnectCount += 1
      transport = 'polling'
    }

    let command: MessageCommand
    try {
      command = await formalApi.getCommand(options.commandId, options.signal)
    } catch (error) {
      if (isAbortError(error)) throw error
      if (!(error instanceof ApiRequestError) || !error.retryable) throw error
      reconnectCount += 1
      await abortableDelay(intervalMs, options.signal)
      continue
    }
    const state: CommandMonitorState = {
      command,
      events: [...eventsById.values()],
      transport,
      reconnectCount,
    }
    options.onUpdate?.(state)
    if (TERMINAL_STATUSES.has(command.status)) return state
    await abortableDelay(intervalMs, options.signal)
  }

  throw new ApiRequestError(
    '等待处理结果超时，任务仍可稍后恢复。',
    'unknown-request',
    'COMMAND_WAIT_TIMEOUT',
    408,
    true,
  )
}

export function findRecoverableCommand(events: PublicEvent[]): string | null {
  const statuses = new Map<string, string>()
  for (const event of events) statuses.set(event.correlationId, event.status)
  const latest = [...statuses.entries()].at(-1)
  if (!latest) return null
  const [commandId, status] = latest
  return ['queued', 'running', 'failed', 'dead'].includes(status) ? commandId : null
}

function abortableDelay(durationMs: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException('Aborted', 'AbortError'))
      return
    }
    const onAbort = () => {
      globalThis.clearTimeout(timeout)
      reject(new DOMException('Aborted', 'AbortError'))
    }
    const timeout = globalThis.setTimeout(() => {
      signal.removeEventListener('abort', onAbort)
      resolve()
    }, durationMs)
    signal.addEventListener('abort', onAbort, { once: true })
  })
}

function throwIfAborted(signal: AbortSignal): void {
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError')
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}
