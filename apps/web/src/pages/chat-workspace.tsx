import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Drawer, Input, Modal } from 'antd'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'

import { findRecoverableCommand, monitorMessageCommand, type CommandMonitorState } from '../api/command-monitor'
import { ApiRequestError, formalApi } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { LocalCommandPhase } from '../components/command-progress'
import { ConversationSidebar } from '../components/conversation-sidebar'
import { MessageComposer } from '../components/message-composer'
import { MessageList } from '../components/message-list'
import { WorkspaceHeader } from '../components/workspace-header'
import type {
  Conversation,
  Message,
  MessageCommandAccepted,
  PublicEvent,
} from '../types'

interface ActiveCommandState {
  uiSlotId: string
  conversationId: string
  accepted: MessageCommandAccepted | null
  commandId: string
  monitor: CommandMonitorState | null
  phase: LocalCommandPhase
}

interface RetrySubmission {
  conversationId: string
  content: string
  idempotencyKey: string
}

interface ScopedValue<T> {
  conversationId: string | null
  value: T
}

export default function ChatWorkspace() {
  const { conversationId } = useParams<{ conversationId: string }>()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const routeConversationId = conversationId ?? null
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [optimisticState, setOptimisticState] = useState<ScopedValue<string> | null>(null)
  const [activeCommand, setActiveCommand] = useState<ActiveCommandState | null>(null)
  const [workspaceErrorState, setWorkspaceErrorState] = useState<ScopedValue<ApiRequestError> | null>(null)
  const [renameTarget, setRenameTarget] = useState<Conversation | null>(null)
  const [renameValue, setRenameValue] = useState('')
  const [archiveTarget, setArchiveTarget] = useState<Conversation | null>(null)
  const inputRef = useRef<HTMLTextAreaElement | null>(null)
  const monitorAbortRef = useRef<AbortController | null>(null)
  const submitLocks = useRef(new Set<string>())
  const retrySubmission = useRef<RetrySubmission | null>(null)
  const monitoringKey = useRef<string | null>(null)
  const currentConversationIdRef = useRef<string | null>(routeConversationId)
  currentConversationIdRef.current = routeConversationId

  const draftKey = routeConversationId ?? 'new-conversation'
  const draft = drafts[draftKey] ?? ''
  const optimisticText = optimisticState?.conversationId === routeConversationId
    ? optimisticState.value
    : null
  const workspaceError = workspaceErrorState?.conversationId === routeConversationId
    ? workspaceErrorState.value
    : null
  const setDraft = useCallback((value: string) => {
    setDrafts((current) => ({ ...current, [draftKey]: value }))
  }, [draftKey])

  const readyQuery = useQuery({
    queryKey: queryKeys.ready,
    queryFn: formalApi.getReady,
    retry: false,
    refetchInterval: 3_000,
  })
  const isReady = readyQuery.data?.status === 'ready' && !readyQuery.isError
  const statusQuery = useQuery({
    queryKey: queryKeys.systemStatus,
    queryFn: formalApi.getSystemStatus,
    enabled: isReady,
    retry: false,
    refetchInterval: 10_000,
  })
  const meQuery = useQuery({
    queryKey: queryKeys.me,
    queryFn: formalApi.getMe,
    enabled: isReady,
    retry: false,
  })
  const conversationsQuery = useInfiniteQuery({
    queryKey: queryKeys.conversations(),
    queryFn: ({ pageParam }) => formalApi.listConversations(pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.hasMore ? lastPage.nextCursor : undefined,
    enabled: isReady,
    retry: false,
  })
  const selectedConversationQuery = useQuery({
    queryKey: queryKeys.conversation(conversationId ?? 'none'),
    queryFn: () => formalApi.getConversation(conversationId!),
    enabled: isReady && Boolean(conversationId),
    retry: false,
  })
  const messagesQuery = useInfiniteQuery({
    queryKey: queryKeys.messages(conversationId ?? 'none'),
    queryFn: ({ pageParam }) => formalApi.listMessages(conversationId!, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.hasMore ? lastPage.nextCursor : undefined,
    enabled: isReady && Boolean(conversationId),
    retry: false,
  })
  const eventsQuery = useQuery({
    queryKey: queryKeys.events(conversationId ?? 'none'),
    queryFn: () => formalApi.listEvents(conversationId!),
    enabled: isReady && Boolean(conversationId),
    retry: false,
  })

  const conversations = conversationsQuery.data?.pages.flatMap((page) => page.items) ?? []
  const selectedConversation = selectedConversationQuery.data?.conversation
    ?? conversations.find((item) => item.id === conversationId)
    ?? null
  const messagePages = [...(messagesQuery.data?.pages ?? [])].reverse()
  const messages = deduplicateMessages(messagePages.flatMap((page) => page.items))
  const visibleOptimisticText = optimisticText !== null && !messages.some(
    (message) => message.content.kind === 'user_text' && message.content.text === optimisticText,
  ) ? optimisticText : null
  const activeRunRef = findActiveRunRef(messages, eventsQuery.data ?? [])

  const createConversation = useMutation({
    mutationFn: ({ title }: { title: string; sourceConversationId: string | null }) =>
      formalApi.createConversation(title),
    onSuccess: async (response, variables) => {
      queryClient.setQueryData(queryKeys.conversation(response.conversation.id), response)
      await queryClient.invalidateQueries({ queryKey: queryKeys.conversations() })
      if (currentConversationIdRef.current === variables.sourceConversationId) {
        currentConversationIdRef.current = response.conversation.id
        navigate(`/chat/${response.conversation.id}`)
      }
    },
  })

  const refreshConversationFacts = useCallback(async (targetId: string) => {
    await Promise.all([
      queryClient.resetQueries({ queryKey: queryKeys.messages(targetId), exact: true }),
      queryClient.invalidateQueries({ queryKey: queryKeys.conversation(targetId) }),
      queryClient.invalidateQueries({ queryKey: queryKeys.events(targetId) }),
      queryClient.invalidateQueries({ queryKey: ['formal', 'conversations'] }),
    ])
  }, [queryClient])

  const beginMonitor = useCallback((
    targetConversationId: string,
    commandId: string,
    accepted: MessageCommandAccepted | null,
    lastEventId?: string | null,
  ) => {
    monitorAbortRef.current?.abort()
    const controller = new AbortController()
    const monitorKey = `${targetConversationId}:${commandId}`
    monitorAbortRef.current = controller
    monitoringKey.current = monitorKey
    setActiveCommand((current) => ({
      uiSlotId: current?.conversationId === targetConversationId
        && (current.commandId === '' || current.commandId === commandId)
        ? current.uiSlotId
        : `command:${commandId}`,
      conversationId: targetConversationId,
      accepted,
      commandId,
      monitor: null,
      phase: 'waiting',
    }))
    void monitorMessageCommand({
      conversationId: targetConversationId,
      commandId,
      lastEventId,
      signal: controller.signal,
      onUpdate: (monitor) => {
        setActiveCommand((current) => current?.commandId === commandId
          ? { ...current, monitor, phase: 'waiting' }
          : current)
      },
    }).then(async (monitor) => {
      if (monitoringKey.current === monitorKey) monitoringKey.current = null
      setActiveCommand((current) => current?.commandId === commandId
        ? { ...current, monitor, phase: 'waiting' }
        : current)
      await refreshConversationFacts(targetConversationId)
      setOptimisticState((current) => current?.conversationId === targetConversationId
        ? null
        : current)
      if (
        ['succeeded', 'cancelled'].includes(monitor.command.status)
        && retrySubmission.current?.conversationId === targetConversationId
      ) {
        retrySubmission.current = null
      }
    }).catch((error: unknown) => {
      if (monitoringKey.current === monitorKey) monitoringKey.current = null
      if (controller.signal.aborted) return
      const apiError = asApiError(error)
      setWorkspaceErrorState((current) => currentConversationIdRef.current === targetConversationId
        ? { conversationId: targetConversationId, value: apiError }
        : current)
      setActiveCommand((current) => current?.commandId === commandId
        ? {
            ...current,
            phase: apiError.code === 'COMMAND_WAIT_TIMEOUT' ? 'timeout' : 'paused',
          }
        : current)
    })
  }, [refreshConversationFacts])

  useEffect(() => {
    monitorAbortRef.current?.abort()
    monitoringKey.current = null
    setOptimisticState((current) => current?.conversationId === routeConversationId
      ? current
      : null)
    setWorkspaceErrorState((current) => current?.conversationId === routeConversationId
      ? current
      : null)
    setActiveCommand((current) => current?.conversationId === routeConversationId
      ? current
      : null)
    setRenameTarget((current) => current?.id === routeConversationId ? current : null)
    setRenameValue('')
    setArchiveTarget((current) => current?.id === routeConversationId ? current : null)
    if (retrySubmission.current?.conversationId !== routeConversationId) {
      retrySubmission.current = null
    }
    return () => monitorAbortRef.current?.abort()
  }, [routeConversationId])
  useEffect(() => {
    if (!conversationId || !eventsQuery.data) return
    const commandId = findRecoverableCommand(eventsQuery.data)
    if (!commandId) return
    const key = `${conversationId}:${commandId}`
    if (monitoringKey.current === key) return
    beginMonitor(
      conversationId,
      commandId,
      null,
      eventsQuery.data.at(-1)?.eventId ?? null,
    )
  }, [beginMonitor, conversationId, eventsQuery.data])

  const submitContent = useCallback(async (content: string, reuseRetry = false) => {
    const normalized = content.trim()
    const submissionKey = routeConversationId ?? 'new-conversation'
    if (!normalized || submitLocks.current.has(submissionKey) || !isReady) return
    submitLocks.current.add(submissionKey)
    setWorkspaceErrorState(null)
    let targetConversationId = conversationId
    try {
      if (!targetConversationId) {
        const created = await formalApi.createConversation(titleFromQuestion(normalized))
        targetConversationId = created.conversation.id
        queryClient.setQueryData(queryKeys.conversation(targetConversationId), created)
        await queryClient.invalidateQueries({ queryKey: ['formal', 'conversations'] })
        if (currentConversationIdRef.current === routeConversationId) {
          currentConversationIdRef.current = targetConversationId
          navigate(`/chat/${targetConversationId}`)
        }
      }
      const resolvedConversationId = targetConversationId
      const prior = retrySubmission.current
      const idempotencyKey = reuseRetry
        && prior?.conversationId === resolvedConversationId
        && prior.content === normalized
          ? prior.idempotencyKey
          : `web-message-${crypto.randomUUID()}`
      if (currentConversationIdRef.current === resolvedConversationId) {
        retrySubmission.current = {
          conversationId: resolvedConversationId,
          content: normalized,
          idempotencyKey,
        }
        setOptimisticState({ conversationId: resolvedConversationId, value: normalized })
        setActiveCommand({
          uiSlotId: `submit:${crypto.randomUUID()}`,
          conversationId: resolvedConversationId,
          accepted: null,
          commandId: '',
          monitor: null,
          phase: 'submitting',
        })
      }
      const accepted = await formalApi.submitMessage(
        resolvedConversationId,
        {
          content: normalized,
          pageContext: activeRunRef
            ? { schemaVersion: 'page-context.v1', activeRunRef }
            : undefined,
        },
        idempotencyKey,
      )
      setDrafts((current) => ({
        ...current,
        [submissionKey]: '',
        [resolvedConversationId]: '',
      }))
      void queryClient.resetQueries({
        queryKey: queryKeys.messages(resolvedConversationId),
        exact: true,
      })
      if (currentConversationIdRef.current === resolvedConversationId) {
        beginMonitor(resolvedConversationId, accepted.commandId, accepted)
      }
    } catch (error) {
      const errorConversationId = targetConversationId ?? routeConversationId
      setWorkspaceErrorState((current) => currentConversationIdRef.current === errorConversationId
        ? { conversationId: errorConversationId, value: asApiError(error) }
        : current)
      setActiveCommand((current) => current?.conversationId === errorConversationId
        ? { ...current, phase: 'error' }
        : current)
    } finally {
      submitLocks.current.delete(submissionKey)
    }
  }, [
    activeRunRef,
    beginMonitor,
    conversationId,
    isReady,
    navigate,
    queryClient,
    routeConversationId,
  ])

  const retrySubmit = useCallback(() => {
    const retry = retrySubmission.current
    if (retry?.conversationId === routeConversationId) void submitContent(retry.content, true)
    else void messagesQuery.refetch()
  }, [messagesQuery, routeConversationId, submitContent])

  const retryTerminalCommand = useCallback(() => {
    const active = activeCommand?.conversationId === routeConversationId
      ? activeCommand
      : null
    const retained = retrySubmission.current?.conversationId === routeConversationId
      ? retrySubmission.current.content
      : null
    const userMessageId = active?.monitor?.command.userMessageId
    const persisted = userMessageId
      ? messages.find((message) => message.id === userMessageId)?.content
      : null
    const originalText = retained ?? (
      persisted?.kind === 'user_text' ? persisted.text : null
    )
    if (originalText) void submitContent(originalText, false)
  }, [activeCommand, messages, routeConversationId, submitContent])

  const renameMutation = useMutation({
    mutationFn: ({ target, title }: { target: Conversation; title: string }) =>
      formalApi.patchConversation(target.id, { rowVersion: target.rowVersion, title }),
    onSuccess: async (response) => {
      setRenameTarget((current) => current?.id === response.conversation.id ? null : current)
      queryClient.setQueryData(queryKeys.conversation(response.conversation.id), response)
      await queryClient.invalidateQueries({ queryKey: ['formal', 'conversations'] })
    },
    onError: (error, variables) => {
      setWorkspaceErrorState((current) => currentConversationIdRef.current === variables.target.id
        ? { conversationId: variables.target.id, value: asApiError(error) }
        : current)
      void queryClient.invalidateQueries({ queryKey: ['formal', 'conversations'] })
    },
  })
  const archiveMutation = useMutation({
    mutationFn: (target: Conversation) => formalApi.patchConversation(target.id, {
      rowVersion: target.rowVersion,
      archive: true,
    }),
    onSuccess: async (response) => {
      setArchiveTarget((current) => current?.id === response.conversation.id ? null : current)
      queryClient.setQueryData(queryKeys.conversation(response.conversation.id), response)
      await queryClient.invalidateQueries({ queryKey: ['formal', 'conversations'] })
    },
    onError: (error, target) => {
      setWorkspaceErrorState((current) => currentConversationIdRef.current === target.id
        ? { conversationId: target.id, value: asApiError(error) }
        : current)
      void queryClient.invalidateQueries({ queryKey: ['formal', 'conversations'] })
    },
  })

  const sidebarProps = {
    conversations,
    activeId: conversationId ?? null,
    collapsed: sidebarCollapsed,
    loading: conversationsQuery.isLoading,
    hasMore: conversationsQuery.hasNextPage,
    loadingMore: conversationsQuery.isFetchingNextPage,
    onArchive: setArchiveTarget,
    onCollapse: () => setSidebarCollapsed((value) => !value),
    onCreate: () => void createConversation.mutateAsync({
      title: '新对话',
      sourceConversationId: routeConversationId,
    }).catch((error) => {
      setWorkspaceErrorState((current) => currentConversationIdRef.current === routeConversationId
        ? { conversationId: routeConversationId, value: asApiError(error) }
        : current)
    }),
    onLoadMore: () => { void conversationsQuery.fetchNextPage() },
    onRename: (conversation: Conversation) => {
      setRenameTarget(conversation)
      setRenameValue(conversation.title)
    },
    onSelect: (id: string) => {
      monitorAbortRef.current?.abort()
      setMobileNavOpen(false)
      navigate(`/chat/${id}`)
    },
  }
  const mobileSidebarProps = { ...sidebarProps, collapsed: false, onCollapse: () => setMobileNavOpen(false) }

  const messageError = messagesQuery.isError ? asApiError(messagesQuery.error) : null
  const selectedError = selectedConversationQuery.isError ? asApiError(selectedConversationQuery.error) : null
  const activeForConversation = activeCommand?.conversationId === conversationId ? activeCommand : null
  const commandStatus = activeForConversation?.monitor?.command.status
  const commandTerminal = commandStatus !== undefined
    && ['succeeded', 'failed', 'dead', 'cancelled'].includes(commandStatus)
  const waitingForCommand = activeForConversation?.phase === 'waiting'
    && Boolean(activeForConversation.commandId)
    && !commandTerminal
  const submitting = activeForConversation?.phase === 'submitting'
  const waiting = submitting || waitingForCommand
  const archived = selectedConversation?.status === 'archived'
  const composerDisabled = !isReady || archived || waiting || selectedConversationQuery.isLoading
  const disabledReason = !isReady
    ? '正式 API 当前不可用'
    : archived
      ? '已归档会话不能继续发送'
      : waiting
        ? '当前消息正在处理'
        : undefined

  return (
    <div className={`formal-workspace${sidebarCollapsed ? ' sidebar-collapsed' : ''}`}>
      <div className="desktop-sidebar"><ConversationSidebar {...sidebarProps} /></div>
      <Drawer
        className="mobile-sidebar-drawer"
        placement="left"
        size="min(88vw, 320px)"
        open={mobileNavOpen}
        onClose={() => setMobileNavOpen(false)}
        closable={false}
        destroyOnHidden
        styles={{ body: { padding: 0 } }}
      >
        <ConversationSidebar {...mobileSidebarProps} />
      </Drawer>

      <main className="workspace-main">
        <WorkspaceHeader
          title={selectedConversation?.title ?? '新对话'}
          health={readyQuery.data}
          healthError={readyQuery.isError}
          healthPending={readyQuery.isPending}
          status={statusQuery.data}
          principal={meQuery.data}
          onOpenMobileNav={() => setMobileNavOpen(true)}
        />
        {selectedError ? (
          <div className="conversation-error-state">
            <Alert
              type="error"
              showIcon
              title="无法打开这个会话"
              description={<>请求标识：<code>{selectedError.requestId}</code></>}
              action={<Button onClick={() => navigate('/chat')}>返回新对话</Button>}
            />
          </div>
        ) : (
          <section className="conversation-workspace" aria-label="评测对话工作区">
            <MessageList
              key={routeConversationId ?? 'new-conversation'}
              messages={messages}
              optimisticText={visibleOptimisticText}
              loading={Boolean(conversationId) && messagesQuery.isLoading}
              error={messageError ?? workspaceError}
              hasOlder={Boolean(messagesQuery.hasNextPage)}
              loadingOlder={messagesQuery.isFetchingNextPage}
              onLoadOlder={async () => {
                const result = await messagesQuery.fetchNextPage()
                const loadedMessages = deduplicateMessages(
                  [...(result.data?.pages ?? [])]
                    .reverse()
                    .flatMap((page) => page.items),
                )
                return loadedMessages.length > messages.length
              }}
              onRetry={retrySubmit}
              onSuggestion={(question) => {
                setDraft(question)
                window.requestAnimationFrame(() => inputRef.current?.focus())
              }}
              commandSlotId={activeForConversation?.uiSlotId ?? null}
              commandAccepted={activeForConversation?.accepted ?? null}
              commandMonitor={activeForConversation?.monitor ?? null}
              commandPhase={activeForConversation?.phase ?? null}
              onResumeCommand={() => {
                if (!activeForConversation) return
                beginMonitor(
                  activeForConversation.conversationId,
                  activeForConversation.commandId,
                  activeForConversation.accepted,
                )
              }}
              onRetryCommand={
                commandStatus === 'failed' || commandStatus === 'dead'
                  ? retryTerminalCommand
                  : retrySubmit
              }
            />
            <div className="conversation-footer">
              <MessageComposer
                value={draft}
                disabled={composerDisabled}
                disabledReason={disabledReason}
                waiting={Boolean(waitingForCommand)}
                onChange={setDraft}
                onSubmit={() => void submitContent(draft)}
                onStopWaiting={() => {
                  monitorAbortRef.current?.abort()
                  setActiveCommand((current) => current ? { ...current, phase: 'paused' } : current)
                }}
                inputRef={inputRef}
              />
            </div>
          </section>
        )}
      </main>

      <Modal
        key={`rename:${routeConversationId ?? 'new-conversation'}`}
        title="重命名会话"
        open={renameTarget?.id === routeConversationId}
        confirmLoading={renameMutation.isPending
          && renameMutation.variables?.target.id === routeConversationId}
        okText="保存"
        cancelText="取消"
        onCancel={() => setRenameTarget(null)}
        onOk={() => {
          if (renameTarget && renameValue.trim()) {
            renameMutation.mutate({ target: renameTarget, title: renameValue.trim() })
          }
        }}
      >
        <Input
          value={renameValue}
          maxLength={120}
          aria-label="会话标题"
          onChange={(event) => setRenameValue(event.target.value)}
          onPressEnter={() => {
            if (renameTarget && renameValue.trim()) {
              renameMutation.mutate({ target: renameTarget, title: renameValue.trim() })
            }
          }}
        />
      </Modal>
      <Modal
        key={`archive:${routeConversationId ?? 'new-conversation'}`}
        title="归档会话"
        open={archiveTarget?.id === routeConversationId}
        confirmLoading={archiveMutation.isPending
          && archiveMutation.variables?.id === routeConversationId}
        okText="确认归档"
        cancelText="取消"
        okButtonProps={{ danger: true }}
        onCancel={() => setArchiveTarget(null)}
        onOk={() => { if (archiveTarget) archiveMutation.mutate(archiveTarget) }}
      >
        <p>归档后仍可查看历史消息，但不能继续发送。关联的业务事实不会被删除。</p>
      </Modal>
    </div>
  )
}

function titleFromQuestion(question: string): string {
  const compact = question.replace(/\s+/g, ' ').trim()
  return compact.length <= 28 ? compact : `${compact.slice(0, 27)}…`
}

function deduplicateMessages(messages: Message[]): Message[] {
  const seen = new Set<string>()
  return messages.filter((message) => {
    if (seen.has(message.id)) return false
    seen.add(message.id)
    return true
  })
}

function findActiveRunRef(messages: Message[], events: PublicEvent[]): string | null {
  for (const message of [...messages].reverse()) {
    if (message.content.kind !== 'assistant_answer') continue
    const activeRunRef = message.content.assistantPayload?.contextUpdates?.activeRunRef
    if (activeRunRef) return activeRunRef
  }
  return events.at(-1)?.correlationId ?? null
}

function asApiError(error: unknown): ApiRequestError {
  if (error instanceof ApiRequestError) return error
  return new ApiRequestError('服务请求失败。', 'unknown-request', 'UNKNOWN_ERROR', 500, true)
}
