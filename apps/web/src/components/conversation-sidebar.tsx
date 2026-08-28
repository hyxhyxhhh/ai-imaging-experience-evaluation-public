import { Button, Dropdown, Tag, Tooltip } from 'antd'
import { Archive, ChevronLeft, ChevronRight, MessageSquare, MoreHorizontal, Plus, Settings2 } from 'lucide-react'

import type { Conversation } from '../types'

interface ConversationSidebarProps {
  conversations: Conversation[]
  activeId: string | null
  collapsed: boolean
  loading: boolean
  hasMore: boolean
  loadingMore: boolean
  onArchive: (conversation: Conversation) => void
  onCollapse: () => void
  onCreate: () => void
  onLoadMore: () => void
  onRename: (conversation: Conversation) => void
  onSelect: (conversationId: string) => void
}

export function ConversationSidebar({
  conversations,
  activeId,
  collapsed,
  loading,
  hasMore,
  loadingMore,
  onArchive,
  onCollapse,
  onCreate,
  onLoadMore,
  onRename,
  onSelect,
}: ConversationSidebarProps) {
  return (
    <aside className={`conversation-sidebar${collapsed ? ' is-collapsed' : ''}`} aria-label="会话侧栏">
      <div className="product-lockup">
        <span className="product-mark" aria-hidden="true">IE</span>
        {!collapsed && (
          <div>
            <strong>影像体验评测</strong>
            <span>AI 评测工作台</span>
          </div>
        )}
      </div>

      <div className="sidebar-primary-actions">
        <Tooltip title={collapsed ? '新建会话' : undefined} placement="right">
          <Button
            type="primary"
            icon={<Plus size={17} />}
            onClick={onCreate}
            aria-label="新建会话"
            block
          >
            {!collapsed && '新建会话'}
          </Button>
        </Tooltip>
      </div>

      <div className="sidebar-section-heading">
        {!collapsed && <span>最近会话</span>}
        {!collapsed && <Tag variant="filled">{conversations.length}</Tag>}
      </div>
      <nav className="conversation-list" aria-label="会话历史" aria-busy={loading}>
        {loading && !collapsed && <p className="sidebar-muted" role="status">正在读取会话…</p>}
        {!loading && conversations.length === 0 && !collapsed && (
          <p className="sidebar-muted">还没有会话</p>
        )}
        {conversations.map((conversation) => (
          <div
            className={`conversation-list-item${activeId === conversation.id ? ' is-active' : ''}`}
            key={conversation.id}
          >
            <Tooltip title={collapsed ? conversation.title : undefined} placement="right">
              <button
                type="button"
                className="conversation-select"
                aria-current={activeId === conversation.id ? 'page' : undefined}
                onClick={() => onSelect(conversation.id)}
              >
                <MessageSquare size={16} aria-hidden="true" />
                {!collapsed && (
                  <span>
                    <strong>{conversation.title}</strong>
                    <small>
                      {conversation.status === 'archived' ? '已归档' : formatRelativeDate(conversation.lastMessageAt ?? conversation.createdAt)}
                    </small>
                  </span>
                )}
              </button>
            </Tooltip>
            {!collapsed && (
              <Dropdown
                trigger={['click']}
                menu={{
                  items: [
                    {
                      key: 'rename',
                      label: '重命名',
                      icon: <Settings2 size={15} />,
                      disabled: conversation.status === 'archived',
                      onClick: () => onRename(conversation),
                    },
                    {
                      key: 'archive',
                      label: '归档',
                      icon: <Archive size={15} />,
                      danger: true,
                      disabled: conversation.status === 'archived',
                      onClick: () => onArchive(conversation),
                    },
                  ],
                }}
              >
                <Button
                  type="text"
                  size="small"
                  icon={<MoreHorizontal size={16} />}
                  aria-label={`${conversation.title} 的更多操作`}
                />
              </Dropdown>
            )}
          </div>
        ))}
        {hasMore && !collapsed && (
          <Button
            type="text"
            size="small"
            block
            loading={loadingMore}
            onClick={onLoadMore}
          >
            加载更多会话
          </Button>
        )}
      </nav>

      <div className="sidebar-footer">
        {!collapsed && (
          <div>
            <span className="footer-kicker">资料治理</span>
            <strong>部门已批准</strong>
          </div>
        )}
        <Tooltip title={collapsed ? '展开侧栏' : '收起侧栏'} placement="right">
          <Button
            type="text"
            icon={collapsed ? <ChevronRight size={17} /> : <ChevronLeft size={17} />}
            aria-label={collapsed ? '展开会话侧栏' : '收起会话侧栏'}
            onClick={onCollapse}
          />
        </Tooltip>
      </div>
    </aside>
  )
}

function formatRelativeDate(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '时间未知'
  return new Intl.DateTimeFormat('zh-CN', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date)
}
