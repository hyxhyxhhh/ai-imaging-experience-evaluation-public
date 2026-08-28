import { Button, Tooltip } from 'antd'
import { Send, Square } from 'lucide-react'
import { useEffect, useRef } from 'react'
import type { RefObject } from 'react'

interface MessageComposerProps {
  value: string
  disabled: boolean
  disabledReason?: string
  waiting: boolean
  onChange: (value: string) => void
  onSubmit: () => void
  onStopWaiting: () => void
  inputRef?: RefObject<HTMLTextAreaElement | null>
}

export function MessageComposer({
  value,
  disabled,
  disabledReason,
  waiting,
  onChange,
  onSubmit,
  onStopWaiting,
  inputRef,
}: MessageComposerProps) {
  const localRef = useRef<HTMLTextAreaElement | null>(null)
  const composing = useRef(false)
  const textareaRef = inputRef ?? localRef

  useEffect(() => {
    const textarea = textareaRef.current
    if (!textarea) return
    textarea.style.height = '0px'
    textarea.style.height = `${Math.min(textarea.scrollHeight, 164)}px`
  }, [textareaRef, value])

  return (
    <div className="composer-area">
      <div className={`message-composer${disabled ? ' is-disabled' : ''}`}>
        <textarea
          ref={textareaRef}
          value={value}
          rows={1}
          maxLength={4_000}
          disabled={disabled}
          aria-label="输入评测问题"
          placeholder={disabledReason ?? '输入评测问题'}
          onChange={(event) => onChange(event.target.value)}
          onCompositionStart={() => { composing.current = true }}
          onCompositionEnd={() => { composing.current = false }}
          onKeyDown={(event) => {
            if (
              event.key === 'Enter'
              && !event.shiftKey
              && !composing.current
              && !event.nativeEvent.isComposing
            ) {
              event.preventDefault()
              onSubmit()
            }
          }}
        />
        {waiting ? (
          <Tooltip title="只停止本页等待，后台任务仍会继续">
            <Button
              icon={<Square size={16} />}
              aria-label="停止等待处理结果"
              onClick={onStopWaiting}
            >
              停止等待
            </Button>
          </Tooltip>
        ) : (
          <Button
            type="primary"
            icon={<Send size={17} />}
            aria-label="发送消息"
            disabled={disabled || value.trim().length === 0}
            onClick={onSubmit}
          >
            发送
          </Button>
        )}
      </div>
      <div className="composer-help">
        <span>Enter 发送 · Shift+Enter 换行</span>
        <span>{waiting ? '关闭页面不会取消后台任务' : '结果以服务端保存记录为准'}</span>
      </div>
    </div>
  )
}
