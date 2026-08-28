import { Alert, Button } from 'antd'
import { Bot, ChevronRight, MessageCircle, RotateCcw } from 'lucide-react'
import { useLayoutEffect, useRef, type RefObject } from 'react'

import type { ApiRequestError } from '../api/client'
import type { CommandMonitorState } from '../api/command-monitor'
import type { Message, MessageCommandAccepted } from '../types'
import { AssistantResultRenderer } from './assistant-result-renderer'
import { CommandProgress, type LocalCommandPhase } from './command-progress'

const suggestedQuestions = [
  'CN5C 的切换动效基础档位是多少？',
  '对比全部机型的最大丢帧数基础档位',
  '解释 VIVO V60 的基础档位是怎么计算的',
  '检查这批基础档位数据有哪些质量问题',
]

interface MessageListProps {
  messages: Message[]
  optimisticText: string | null
  loading: boolean
  error: ApiRequestError | null
  hasOlder: boolean
  loadingOlder: boolean
  onLoadOlder: () => Promise<boolean>
  onRetry: () => void
  onSuggestion: (question: string) => void
  commandSlotId: string | null
  commandAccepted: MessageCommandAccepted | null
  commandMonitor: CommandMonitorState | null
  commandPhase: LocalCommandPhase | null
  onResumeCommand: () => void
  onRetryCommand: () => void
}

export function MessageList({
  messages,
  optimisticText,
  loading,
  error,
  hasOlder,
  loadingOlder,
  onLoadOlder,
  onRetry,
  onSuggestion,
  commandSlotId,
  commandAccepted,
  commandMonitor,
  commandPhase,
  onResumeCommand,
  onRetryCommand,
}: MessageListProps) {
  const bottomRef = useRef<HTMLDivElement | null>(null)
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const latestAssistantRef = useRef<HTMLElement | null>(null)
  const historyPositionRef = useRef<{ scrollHeight: number; scrollTop: number } | null>(null)
  const latestPublicMessage = [...messages].reverse().find((message) => (
    message.role !== 'business_event'
  ))
  useLayoutEffect(() => {
    const scroller = scrollRef.current
    const historyPosition = historyPositionRef.current
    if (scroller && historyPosition) {
      scroller.scrollTop = historyPosition.scrollTop
        + (scroller.scrollHeight - historyPosition.scrollHeight)
      historyPositionRef.current = null
      return
    }
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (latestPublicMessage?.role === 'assistant' && optimisticText === null) {
      latestAssistantRef.current?.scrollIntoView({
        block: 'start',
        behavior: reducedMotion ? 'auto' : 'smooth',
      })
    } else {
      bottomRef.current?.scrollIntoView({
        block: 'end',
        behavior: reducedMotion ? 'auto' : 'smooth',
      })
    }
  }, [latestPublicMessage?.id, latestPublicMessage?.role, messages.length, optimisticText])

  const loadOlder = async () => {
    const scroller = scrollRef.current
    if (scroller) {
      historyPositionRef.current = {
        scrollHeight: scroller.scrollHeight,
        scrollTop: scroller.scrollTop,
      }
    }
    try {
      const loaded = await onLoadOlder()
      if (!loaded) historyPositionRef.current = null
    } catch {
      historyPositionRef.current = null
    }
  }

  const activeCommandId = commandMonitor?.command.commandId ?? commandAccepted?.commandId ?? null
  const activeAssistant = messages.find((message) => (
    message.content.kind === 'assistant_answer'
      && (message.id === commandMonitor?.command.assistantMessageId
        || (activeCommandId !== null && message.correlationId === activeCommandId))
  )) ?? null
  const completedAssistant = commandMonitor?.command.status === 'succeeded'
    ? activeAssistant
    : null
  const publicMessages = messages.filter((message) => (
    message.role !== 'business_event' && message.id !== activeAssistant?.id
  ))
  return (
    <div
      className="message-scroll"
      ref={scrollRef}
      aria-live="polite"
      aria-busy={loading || loadingOlder}
    >
      <div className="message-column">
        {loading && publicMessages.length === 0 && (
          <div className="message-skeleton" role="status">
            <i /><i /><i />
            <span>正在读取会话…</span>
          </div>
        )}
        {!loading && publicMessages.length === 0 && optimisticText === null && !error && (
          <EmptyConversation onSuggestion={onSuggestion} />
        )}
        {publicMessages.length > 0 && hasOlder && (
          <div className="message-history-action">
            <Button loading={loadingOlder} disabled={loadingOlder} onClick={() => { void loadOlder() }}>
              加载更早消息
            </Button>
          </div>
        )}
        {publicMessages.map((message, index) => (
          <MessageItem
            message={message}
            key={message.id}
            latestAssistantRef={
              index === publicMessages.length - 1 && message.role === 'assistant'
                ? latestAssistantRef
                : undefined
            }
          />
        ))}
        {optimisticText !== null && (
          <div className="message-row user-message-row pending-message" data-testid="optimistic-user-message">
            <div className="user-message-body">
              <p>{optimisticText}</p>
              <span>正在提交…</span>
            </div>
          </div>
        )}
        {commandSlotId !== null && (
          <ActiveAssistantMessage
            key={commandSlotId}
            completedMessage={completedAssistant}
            accepted={commandAccepted}
            monitor={commandMonitor}
            localPhase={commandPhase}
            onResume={onResumeCommand}
            onRetry={onRetryCommand}
            latestAssistantRef={latestAssistantRef}
          />
        )}
        {error && (
          <Alert
            className="workspace-alert"
            type="error"
            showIcon
            title={error.message}
            description={<span>请求标识：<code>{error.requestId}</code></span>}
            action={<Button icon={<RotateCcw size={15} />} onClick={onRetry}>重试</Button>}
          />
        )}
        <div ref={bottomRef} />
      </div>
    </div>
  )
}

function ActiveAssistantMessage({
  completedMessage,
  accepted,
  monitor,
  localPhase,
  onResume,
  onRetry,
  latestAssistantRef,
}: {
  completedMessage: Message | null
  accepted: MessageCommandAccepted | null
  monitor: CommandMonitorState | null
  localPhase: LocalCommandPhase | null
  onResume: () => void
  onRetry: () => void
  latestAssistantRef: RefObject<HTMLElement | null>
}) {
  const completedContent = completedMessage?.content.kind === 'assistant_answer'
    ? completedMessage.content
    : null
  const answerReady = completedContent !== null
  return (
    <article
      className={`message-row assistant-message-row active-assistant-message${answerReady ? ' answer-ready' : ''}`}
      aria-label={answerReady ? '助手消息' : '助手正在处理'}
      data-testid="active-assistant-message"
      ref={latestAssistantRef}
    >
      <span className="assistant-avatar" aria-hidden="true"><Bot size={17} /></span>
      <div className="assistant-message-body active-assistant-body">
        <div className="assistant-progress-region" aria-hidden={answerReady || undefined}>
          <CommandProgress
            accepted={accepted}
            monitor={monitor}
            localPhase={localPhase}
            onResume={onResume}
            onRetry={onRetry}
          />
        </div>
        <div className="assistant-answer-reveal" aria-live="polite">
          <div>
            {answerReady && (
              <>
                <AssistantResultRenderer content={completedContent} />
                <time dateTime={completedMessage!.createdAt}>{formatTime(completedMessage!.createdAt)}</time>
              </>
            )}
          </div>
        </div>
      </div>
    </article>
  )
}

function EmptyConversation({ onSuggestion }: { onSuggestion: (question: string) => void }) {
  return (
    <section className="empty-conversation" aria-labelledby="empty-heading">
      <span className="empty-symbol" aria-hidden="true"><MessageCircle size={22} /></span>
      <p>AI 评测工作台</p>
      <h2 id="empty-heading">今天要评测什么？</h2>
      <div className="suggestion-list" aria-label="建议问题">
        {suggestedQuestions.map((question) => (
          <button type="button" key={question} onClick={() => onSuggestion(question)}>
            <span>{question}</span><ChevronRight size={16} aria-hidden="true" />
          </button>
        ))}
      </div>
      <small>建议问题只会填入输入框，不会预置答案。</small>
    </section>
  )
}

function MessageItem({
  message,
  latestAssistantRef,
}: {
  message: Message
  latestAssistantRef?: RefObject<HTMLElement | null>
}) {
  const time = formatTime(message.createdAt)
  if (message.content.kind === 'user_text') {
    return (
      <article className="message-row user-message-row" aria-label="用户消息">
        <div className="user-message-body">
          <p>{message.content.text}</p>
          <time dateTime={message.createdAt}>{time}</time>
        </div>
      </article>
    )
  }
  if (message.content.kind !== 'assistant_answer') return null
  return (
    <article
      className="message-row assistant-message-row"
      aria-label="助手消息"
      ref={latestAssistantRef}
    >
      <span className="assistant-avatar" aria-hidden="true"><Bot size={17} /></span>
      <div className="assistant-message-body">
        <AssistantResultRenderer content={message.content} />
        <time dateTime={message.createdAt}>{time}</time>
      </div>
    </article>
  )
}

function formatTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit' }).format(date)
}
