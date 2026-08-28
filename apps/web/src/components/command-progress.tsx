import { Button } from 'antd'
import { AlertCircle, Check, CheckCircle2, Clock3, RefreshCw, RotateCcw, XCircle } from 'lucide-react'

import type { CommandMonitorState } from '../api/command-monitor'
import type { MessageCommandAccepted } from '../types'

export type LocalCommandPhase = 'submitting' | 'waiting' | 'paused' | 'timeout' | 'error'

interface CommandProgressProps {
  accepted: MessageCommandAccepted | null
  monitor: CommandMonitorState | null
  localPhase: LocalCommandPhase | null
  onResume: () => void
  onRetry: () => void
}

export function CommandProgress({ accepted, monitor, localPhase, onResume, onRetry }: CommandProgressProps) {
  if (localPhase === null && accepted === null) return null
  const status = monitor?.command.status ?? accepted?.status ?? 'queued'
  const terminal = ['succeeded', 'failed', 'dead', 'cancelled'].includes(status)
  const presentation = statusPresentation(status, localPhase)
  const stages = processingStages(monitor, status)

  return (
    <section className={`command-progress command-${presentation.tone}`} aria-live="polite" aria-label="消息处理进度">
      <div className="command-progress-heading">
        <span className="command-progress-icon" aria-hidden="true">{presentation.icon}</span>
        <div>
          <strong>{presentation.title}</strong>
          <span>{presentation.description}</span>
        </div>
      </div>
      <ol className="command-stage-list" aria-label="可审计处理阶段">
        {stages.map((stage) => (
          <li key={stage.key} data-stage-state={stage.state} aria-current={stage.state === 'active' ? 'step' : undefined}>
            <span aria-hidden="true">{
              stage.state === 'complete'
                ? <Check size={12} />
                : stage.state === 'failed' || stage.state === 'stopped'
                  ? <XCircle size={12} />
                  : stage.index
            }</span>
            <div><strong>{stage.label}</strong><small>{stage.description}</small></div>
          </li>
        ))}
      </ol>
      <div className="command-progress-actions">
        {monitor && !terminal && (
          <small>{monitor.transport === 'sse' ? '事件已连接' : '状态查询恢复中'}</small>
        )}
        {(localPhase === 'paused' || localPhase === 'timeout') && (
          <Button size="small" icon={<RefreshCw size={14} />} onClick={onResume}>继续等待</Button>
        )}
        {localPhase === 'error' && (
          <Button size="small" icon={<RotateCcw size={14} />} onClick={onRetry}>重试提交</Button>
        )}
        {(status === 'failed' || status === 'dead') && (
          <Button size="small" icon={<RotateCcw size={14} />} onClick={onRetry}>重新处理</Button>
        )}
      </div>
    </section>
  )
}

function processingStages(monitor: CommandMonitorState | null, status: string) {
  const persistedStages = new Set(
    (monitor?.events ?? []).map((event) => event.progress?.stage).filter(Boolean),
  )
  const verified = [...(monitor?.events ?? [])].reverse().find((event) => event.progress?.intent)?.progress
  const knowledge = verified?.basis === 'approved_knowledge'
    || verified?.intent === 'general_qa'
    || verified?.intent === 'rule_query'
  const sourceLabel = verified === undefined
    ? '检索审批资料 / 查询评分事实'
    : knowledge ? '检索审批资料' : '查询评分事实'
  const sourceDescription = verified === undefined
    ? '根据问题类型进入审批资料检索或 PostgreSQL 事实查询。'
    : knowledge
      ? '仅使用部门已审批知识的可定位引用。'
      : '从 PostgreSQL 读取当前权限内的权威事实。'
  const definitions = [
    ['understanding', '理解问题', '识别本轮需要解决的业务问题。'],
    ['retrieving', sourceLabel, sourceDescription],
    ['validating', '校验权威结果', '核对当前轮次、权限、引用或 Evidence 绑定。'],
    ['composing', '组织回答', '按已验证事实组织结论、解读与边界。'],
  ] as const
  const latestIndex = definitions.reduce((latest, [key], index) => (
    persistedStages.has(key) ? Math.max(latest, index) : latest
  ), -1)
  return definitions.map(([key, label, description], index) => ({
    key,
    label,
    description,
    index: index + 1,
    state: status === 'succeeded'
      ? 'complete'
      : status === 'failed' || status === 'dead'
        ? index < Math.max(latestIndex, 0)
          ? 'complete'
          : index === Math.max(latestIndex, 0) ? 'failed' : 'pending'
        : status === 'cancelled'
          ? index < Math.max(latestIndex, 0)
            ? 'complete'
            : index === Math.max(latestIndex, 0) ? 'stopped' : 'pending'
          : index < latestIndex
            ? 'complete'
            : index === Math.max(latestIndex, 0)
              ? 'active'
              : 'pending',
  }))
}

function statusPresentation(status: string, localPhase: LocalCommandPhase | null) {
  if (localPhase === 'submitting') return {
    tone: 'active', icon: <Clock3 size={18} />, title: '正在提交', description: '正在持久化消息与处理命令。',
  }
  if (localPhase === 'paused') return {
    tone: 'neutral', icon: <AlertCircle size={18} />, title: '已停止本页等待', description: '后台任务未取消，可随时继续获取状态。',
  }
  if (localPhase === 'timeout') return {
    tone: 'warning', icon: <AlertCircle size={18} />, title: '等待超时', description: '任务仍可通过持久记录恢复。',
  }
  if (localPhase === 'error') return {
    tone: 'danger', icon: <XCircle size={18} />, title: '提交失败', description: '尚未确认命令是否被接受，请使用相同请求重试。',
  }
  if (status === 'succeeded') return {
    tone: 'success', icon: <CheckCircle2 size={18} />, title: '处理完成', description: '页面已同步服务端权威消息。',
  }
  if (status === 'failed') return {
    tone: 'danger', icon: <XCircle size={18} />, title: '处理失败', description: '没有保存助手回答，请查看请求标识后重试。',
  }
  if (status === 'dead') return {
    tone: 'danger', icon: <XCircle size={18} />, title: '任务已终止', description: '任务达到恢复上限，未保存助手回答。',
  }
  if (status === 'cancelled') return {
    tone: 'neutral', icon: <AlertCircle size={18} />, title: '任务已取消', description: '服务端已记录取消状态。',
  }
  return {
    tone: 'active', icon: <Clock3 size={18} />, title: status === 'running' ? '正在处理' : '已进入队列', description: '进度由持久事件和任务状态同步。',
  }
}
