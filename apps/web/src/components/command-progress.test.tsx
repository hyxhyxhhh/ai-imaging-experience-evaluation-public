import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { CommandMonitorState } from '../api/command-monitor'
import type { PublicEvent } from '../types'
import { CommandProgress } from './command-progress'

const COMMAND_ID = '22222222-2222-4222-8222-222222222222'

function progressEvent(stage: NonNullable<PublicEvent['progress']>['stage']): PublicEvent {
  return {
    eventId: `event-${stage}`,
    eventType: stage === 'understanding'
      ? 'conversation.analysis.started'
      : stage === 'retrieving'
        ? 'conversation.retrieval.started'
        : stage === 'validating'
          ? 'conversation.gateway.received'
          : 'conversation.answer.composing',
    occurredAt: '2026-08-10T08:00:00Z',
    correlationId: COMMAND_ID,
    status: 'running',
    resourceRefs: [],
    progress: stage !== 'composing' ? {
      stage,
      intent: null,
      capability: null,
      basis: 'pending',
      resultRef: null,
      citationCount: 0,
      evidenceCount: 0,
    } : {
      stage,
      intent: 'general_qa',
      capability: null,
      basis: 'approved_knowledge',
      resultRef: null,
      citationCount: 2,
      evidenceCount: 0,
    },
  }
}

function monitor(events: PublicEvent[], status: CommandMonitorState['command']['status'] = 'running'):
CommandMonitorState {
  return {
    command: {
      requestId: 'request-command',
      commandId: COMMAND_ID,
      jobId: COMMAND_ID,
      status,
      attempt: 1,
      maxAttempts: 3,
      userMessageId: 'user-message-1',
      assistantMessageId: 'assistant-message-1',
      errorCode: null,
    },
    events,
    transport: 'sse',
    reconnectCount: 0,
  }
}

describe('CommandProgress', () => {
  it('shows four honest stages immediately without simulating model thoughts', () => {
    render(<CommandProgress
      accepted={null}
      monitor={null}
      localPhase="submitting"
      onResume={vi.fn()}
      onRetry={vi.fn()}
    />)
    expect(screen.getByLabelText('可审计处理阶段')).toBeInTheDocument()
    expect(screen.getByText('理解问题')).toBeInTheDocument()
    expect(screen.getByText('检索审批资料 / 查询评分事实')).toBeInTheDocument()
    expect(screen.getByText('校验权威结果')).toBeInTheDocument()
    expect(screen.getByText('组织回答')).toBeInTheDocument()
    expect(screen.getByText('理解问题').closest('li')).toHaveAttribute('aria-current', 'step')
    expect(screen.queryByText(/thought|prompt|reasoning/i)).not.toBeInTheDocument()
  })

  it('keeps retrieval generic until authoritative provenance is validated', () => {
    render(<CommandProgress
      accepted={null}
      monitor={monitor([progressEvent('understanding'), progressEvent('retrieving')])}
      localPhase="waiting"
      onResume={vi.fn()}
      onRetry={vi.fn()}
    />)
    expect(screen.getByText('检索审批资料 / 查询评分事实')).toBeInTheDocument()
    expect(screen.getByText('检索审批资料 / 查询评分事实').closest('li')).toHaveAttribute('aria-current', 'step')
    expect(screen.getByText('事件已连接')).toBeInTheDocument()
  })

  it('uses validated composing provenance to name the knowledge path', () => {
    render(<CommandProgress
      accepted={null}
      monitor={monitor([
        progressEvent('understanding'),
        progressEvent('retrieving'),
        progressEvent('validating'),
        progressEvent('composing'),
      ])}
      localPhase="waiting"
      onResume={vi.fn()}
      onRetry={vi.fn()}
    />)
    expect(screen.getByText('检索审批资料')).toBeInTheDocument()
    expect(screen.getByText('组织回答').closest('li')).toHaveAttribute('aria-current', 'step')
  })

  it('marks all persisted stages complete only when the command succeeds', () => {
    const events = ['understanding', 'retrieving', 'validating', 'composing'].map((stage) => (
      progressEvent(stage as NonNullable<PublicEvent['progress']>['stage'])
    ))
    const { container } = render(<CommandProgress
      accepted={null}
      monitor={monitor(events, 'succeeded')}
      localPhase="waiting"
      onResume={vi.fn()}
      onRetry={vi.fn()}
    />)
    expect(screen.getByText('处理完成')).toBeInTheDocument()
    expect(container.querySelectorAll("[data-stage-state='complete']")).toHaveLength(4)
  })

  it('keeps polling fallback and paused recovery visible without blocking the task', () => {
    const pausedMonitor = monitor([progressEvent('understanding')])
    pausedMonitor.transport = 'polling'
    render(<CommandProgress
      accepted={null}
      monitor={pausedMonitor}
      localPhase="paused"
      onResume={vi.fn()}
      onRetry={vi.fn()}
    />)
    expect(screen.getByText('状态查询恢复中')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '继续等待' })).toBeEnabled()
    expect(screen.getByText('已停止本页等待')).toBeInTheDocument()
  })

  it.each(['failed', 'dead'] as const)('marks the reached stage failed for %s and offers a new run', (status) => {
    const onRetry = vi.fn()
    const { container } = render(<CommandProgress
      accepted={null}
      monitor={monitor([progressEvent('understanding'), progressEvent('retrieving')], status)}
      localPhase="waiting"
      onResume={vi.fn()}
      onRetry={onRetry}
    />)
    expect(container.querySelector("[data-stage-state='active']")).toBeNull()
    expect(container.querySelectorAll("[data-stage-state='failed']")).toHaveLength(1)
    screen.getByRole('button', { name: '重新处理' }).click()
    expect(onRetry).toHaveBeenCalledOnce()
  })

  it('marks cancellation as stopped without presenting a retry action', () => {
    const { container } = render(<CommandProgress
      accepted={null}
      monitor={monitor([progressEvent('understanding')], 'cancelled')}
      localPhase="waiting"
      onResume={vi.fn()}
      onRetry={vi.fn()}
    />)
    expect(container.querySelector("[data-stage-state='active']")).toBeNull()
    expect(container.querySelectorAll("[data-stage-state='stopped']")).toHaveLength(1)
    expect(screen.queryByRole('button', { name: '重新处理' })).not.toBeInTheDocument()
  })
})
