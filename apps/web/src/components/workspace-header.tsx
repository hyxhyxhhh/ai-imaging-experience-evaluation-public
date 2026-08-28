import { Button, Drawer, Tag } from 'antd'
import { Activity, BookCheck, Database, Menu, Server, UserRound, X } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'

import type { MeResponse, ReadyResponse, SystemStatusResponse } from '../types'

interface WorkspaceHeaderProps {
  title: string
  health?: ReadyResponse
  healthError: boolean
  healthPending: boolean
  status?: SystemStatusResponse
  principal?: MeResponse
  onOpenMobileNav: () => void
}

export function WorkspaceHeader({
  title,
  health,
  healthError,
  healthPending,
  status,
  principal,
  onOpenMobileNav,
}: WorkspaceHeaderProps) {
  const [detailsOpen, setDetailsOpen] = useState(false)
  const apiState = healthPending
    ? { label: 'API 检查中', tone: 'pending' }
    : healthError || health?.status !== 'ready'
      ? { label: 'API 不可用', tone: 'unavailable' }
      : { label: 'API 已连接', tone: 'ready' }
  const retrievalConnected = status?.knowledge.retrievalStatus === 'ready'
  const scoringFactsReady = status?.capabilities.deterministicScoring === true

  return (
    <>
      <header className="workspace-header">
        <div className="header-leading">
          <Button
            type="text"
            className="mobile-menu-button"
            icon={<Menu size={19} />}
            aria-label="打开会话侧栏"
            onClick={onOpenMobileNav}
          />
          <div className="header-title">
            <span>当前会话</span>
            <h1 title={title}>{title}</h1>
          </div>
        </div>
        <button className="status-summary" type="button" onClick={() => setDetailsOpen(true)} aria-label="打开服务状态详情">
          <span className="status-chip approved"><BookCheck size={14} />部门已批准</span>
          <span className={`status-chip ${retrievalConnected || scoringFactsReady ? 'ready' : 'pending'}`}>
            <Database size={14} />{
              retrievalConnected
                ? '知识服务已连接'
                : scoringFactsReady
                  ? '评分事实已就绪'
                  : '知识服务待接入'
            }
          </span>
          <span className={`status-chip ${apiState.tone}`}><Activity size={14} />{apiState.label}</span>
        </button>
      </header>

      <Drawer
        className="status-detail-drawer"
        title="服务状态"
        open={detailsOpen}
        onClose={() => setDetailsOpen(false)}
        size="min(92vw, 380px)"
        closeIcon={<X size={18} />}
      >
        <div className="status-detail-list">
          <StatusDetail
            icon={<Activity size={18} />}
            label="正式 API"
            value={apiState.label}
            state={apiState.tone}
          />
          <StatusDetail
            icon={<Database size={18} />}
            label="业务事实库"
            value={humanComponent(status?.persistence.status, '等待状态')}
            state={status?.persistence.status ?? 'pending'}
          />
          <StatusDetail
            icon={<BookCheck size={18} />}
            label="资料权威性"
            value="部门已批准"
            state="ready"
          />
          <StatusDetail
            icon={<Server size={18} />}
            label={scoringFactsReady && !retrievalConnected ? '评分事实' : '知识服务'}
            value={retrievalConnected || scoringFactsReady ? '已就绪' : '待接入'}
            state={retrievalConnected || scoringFactsReady ? 'ready' : 'pending'}
          />
          <StatusDetail
            icon={<UserRound size={18} />}
            label="当前用户"
            value={principal?.principal.displayName ?? '尚未获取'}
            state={principal ? 'ready' : 'pending'}
          />
        </div>
        <dl className="technical-details">
          <div><dt>知识版本</dt><dd>{status?.knowledge.knowledgeVersion ?? '待获取'}</dd></div>
          <div><dt>构建版本</dt><dd>{status?.buildVersion ?? '待获取'}</dd></div>
          <div><dt>检索状态</dt><dd>{status?.knowledge.retrievalStatus ?? 'unknown'}</dd></div>
          <div><dt>持久化状态</dt><dd>{status?.persistence.code ?? 'unknown'}</dd></div>
        </dl>
        <Tag className="status-note" variant="filled">
          {scoringFactsReady
            ? '当前评分严格使用已审批来源与确定性规则，结果保留精确来源定位。'
            : '服务未连接时，页面不会生成知识命中、来源或评分结论。'}
        </Tag>
      </Drawer>
    </>
  )
}

function StatusDetail({
  icon,
  label,
  value,
  state,
}: {
  icon: ReactNode
  label: string
  value: string
  state: string
}) {
  return (
    <div className="status-detail-row">
      <span className={`status-detail-icon state-${state}`}>{icon}</span>
      <div><span>{label}</span><strong>{value}</strong></div>
    </div>
  )
}

function humanComponent(status: string | undefined, fallback: string): string {
  if (status === 'ready') return '已连接'
  if (status === 'degraded') return '部分可用'
  if (status === 'not_ready') return '不可用'
  return fallback
}
