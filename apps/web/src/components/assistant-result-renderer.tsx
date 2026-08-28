import { useQuery } from '@tanstack/react-query'
import { Activity, AlertTriangle, BadgeCheck, BookOpen, BrainCircuit, Sigma } from 'lucide-react'

import { formalApi } from '../api/client'
import type { BaseTierResult, Message, RunStatusResult } from '../types'
import { PublicMarkdown } from './public-markdown'

type AssistantContent = Extract<Message['content'], { kind: 'assistant_answer' }>

interface AssistantResultRendererProps {
  content: AssistantContent
}

export function AssistantResultRenderer({ content }: AssistantResultRendererProps) {
  const resultIds = content.scoreResultIds ?? []
  const runStatusResultIds = content.runStatusResultIds ?? []
  const citations = content.citations ?? []
  const isConflict = content.assistantPayload?.status === 'conflict'
  const hasBusinessResult = resultIds.length > 0 || runStatusResultIds.length > 0
  const showTrustedMarkdown = !hasBusinessResult || content.analysisSummary !== undefined
  return (
    <>
      {isConflict && (
        <div className="assistant-conflict" role="status">
          <AlertTriangle size={17} aria-hidden="true" />
          <strong>资料存在冲突，需复核</strong>
        </div>
      )}
      {showTrustedMarkdown && <PublicMarkdown markdown={content.markdown} />}
      {resultIds.map((resultId) => <BaseTierResultCard key={resultId} resultId={resultId} />)}
      {runStatusResultIds.map((resultId) => (
        <RunStatusResultCard key={resultId} resultId={resultId} />
      ))}
      {citations.length > 0 && (
        <details className="knowledge-citations">
          <summary><BookOpen size={15} /> 正式知识依据（{citations.length}）</summary>
          <ol>
            {citations.map((citation) => (
              <li key={citation.citationId}>
                <strong title={citation.documentName}>{citation.documentName}</strong>
                <span>部门已批准 · 来源可定位</span>
                <code title={`document=${citation.documentId}; segment=${citation.segmentId}`}>
                  文档 {citation.documentId} · 片段 {citation.segmentId}
                </code>
              </li>
            ))}
          </ol>
        </details>
      )}
      {content.analysisSummary && <AnalysisSummary summary={content.analysisSummary} />}
      {content.limitations
        && content.limitations.length > 0
        && resultIds.length === 0
        && runStatusResultIds.length === 0 && (
        <details className="message-limitations">
          <summary>查看回答边界</summary>
          <ul>{content.limitations.map((item) => <li key={item}>{item}</li>)}</ul>
        </details>
      )}
      {content.providerTrace && (
        <details className="provider-trace">
          <summary>运行详情</summary>
          <dl>
            <div><dt>AI 会话</dt><dd>{content.providerTrace.conversationId}</dd></div>
            <div><dt>消息</dt><dd>{content.providerTrace.messageId}</dd></div>
            {content.providerTrace.taskId && (
              <div><dt>任务</dt><dd>{content.providerTrace.taskId}</dd></div>
            )}
          </dl>
        </details>
      )}
    </>
  )
}

function AnalysisSummary({ summary }: {
  summary: NonNullable<AssistantContent['analysisSummary']>
}) {
  const intentLabel = {
    general_qa: '知识问答',
    rule_query: '规则查询',
    run_analyze: '运行分析',
    run_status: '运行状态',
    score_overview: '档位结果',
    score_detail: '评分明细',
    comparison: '横向对比',
    score_explain: '计算说明',
    data_quality: '数据质量',
    report_draft: '报告事实',
  }[summary.intent]
  const basisLabel = {
    approved_knowledge: '部门已审批资料',
    postgresql_scoring_facts: 'PostgreSQL 权威评分事实',
    postgresql_run_status: 'PostgreSQL 持久运行状态',
    controlled_status: '受控处理状态',
  }[summary.basis]
  return (
    <details className="analysis-summary">
      <summary><BrainCircuit size={15} /> 分析摘要与处理依据</summary>
      <div>
        <p><b>问题类型</b><span>{intentLabel}</span></p>
        <p><b>事实基础</b><span>{basisLabel}</span></p>
        <p><b>校验结果</b><span>已通过服务端契约与权限校验</span></p>
        {summary.citationCount > 0 && <p><b>知识引用</b><span>{summary.citationCount} 条可定位来源</span></p>}
        {summary.evidenceCount > 0 && <p><b>评分 Evidence</b><span>{summary.evidenceCount} 条精确测量依据</span></p>}
        {summary.resultRef && <p><b>结果绑定</b><code>{summary.resultRef}</code></p>}
      </div>
    </details>
  )
}

function RunStatusResultCard({ resultId }: { resultId: string }) {
  const resultQuery = useQuery({
    queryKey: ['formal', 'run-status-result', resultId],
    queryFn: ({ signal }) => formalApi.getRunStatusResult(resultId, signal),
    retry: false,
    staleTime: 5_000,
  })
  if (resultQuery.isPending) {
    return (
      <section className="run-status-card run-status-loading" aria-label="正在读取运行状态">
        <i /><i /><i />
      </section>
    )
  }
  if (resultQuery.isError) {
    return (
      <section className="run-status-card run-status-error" role="alert">
        <AlertTriangle size={18} aria-hidden="true" />
        <div><strong>运行状态暂时无法读取</strong><span>请稍后重试。</span></div>
      </section>
    )
  }
  return <RunStatusResultView result={resultQuery.data.result} />
}

function RunStatusResultView({ result }: { result: RunStatusResult }) {
  const statusLabel = {
    queued: '等待处理',
    running: '正在处理',
    succeeded: '已完成',
    failed: '处理失败',
    dead: '已终止',
    cancelled: '已取消',
  }[result.status]
  return (
    <section className="run-status-card" aria-label="运行状态">
      <header>
        <span><Activity size={17} aria-hidden="true" /> 运行状态</span>
        <strong>{statusLabel}</strong>
      </header>
      <dl>
        <div><dt>执行次数</dt><dd>{result.attempt}/{result.maxAttempts}</dd></div>
        <div><dt>更新时间</dt><dd>{new Date(result.updatedAt).toLocaleString('zh-CN')}</dd></div>
        {result.errorCode && <div><dt>错误代码</dt><dd>{result.errorCode}</dd></div>}
      </dl>
    </section>
  )
}

function BaseTierResultCard({ resultId }: { resultId: string }) {
  const resultQuery = useQuery({
    queryKey: ['formal', 'scoring-result', resultId],
    queryFn: ({ signal }) => formalApi.getScoringResult(resultId, signal),
    retry: false,
    staleTime: Number.POSITIVE_INFINITY,
  })
  if (resultQuery.isPending) {
    return (
      <section className="score-result-card score-result-loading" aria-label="正在读取评分结果">
        <i /><i /><i />
      </section>
    )
  }
  if (resultQuery.isError) {
    return (
      <section className="score-result-card score-result-error" role="alert">
        <AlertTriangle size={18} aria-hidden="true" />
        <div><strong>评分事实暂时无法读取</strong><span>请稍后重试，已保存的会话不会丢失。</span></div>
      </section>
    )
  }
  return <BaseTierResultView result={resultQuery.data.result} />
}

function BaseTierResultView({ result }: { result: BaseTierResult }) {
  const available = result.items.filter((item) => item.availability === 'available')
  const unavailable = result.items.length - available.length
  const kindLabel = {
    score: '档位结果',
    comparison: '横向对比',
    explanation: '计算说明',
    quality: '数据质量',
  }[result.queryKind]
  return (
    <section className="score-result-card" aria-label={result.title}>
      <header className="score-result-header">
        <div>
          <span className="score-result-eyebrow"><BadgeCheck size={15} /> 已审批来源 · 确定性计算</span>
          <h3>{result.title}</h3>
          <p>{kindLabel} · {result.metricLabel}</p>
        </div>
        <span className="score-result-version">{result.ruleVersion}</span>
      </header>

      <div className={`score-result-grid ${result.queryKind === 'comparison' ? 'comparison-grid' : ''}`}>
        {result.items.map((item) => (
          <article
            className={`score-item ${item.availability === 'available' ? '' : 'score-item-unavailable'}`}
            key={item.measurementId}
          >
            <div className="score-item-meta"><strong>{item.subject}</strong><span>{item.runLabel}</span></div>
            {item.availability === 'available' ? (
              <>
                <div className="score-number"><b>{item.baseTierScore}</b><span>/100</span></div>
                {result.queryKind === 'comparison' && (
                  <div className="score-bar" aria-label={`基础档位 ${item.baseTierScore} 分`}>
                    <i style={{ width: `${item.baseTierScore ?? 0}%` }} />
                  </div>
                )}
                <small>最大丢帧数 {item.maximumDroppedFrames}</small>
              </>
            ) : (
              <>
                <span className="score-unavailable-label">暂不可评分</span>
                <small>最大丢帧数 {item.maximumDroppedFrames}，超出已批准档位</small>
              </>
            )}
          </article>
        ))}
      </div>

      {result.queryKind === 'explanation' && (
        <div className="score-rule-callout">
          <Sigma size={18} aria-hidden="true" />
          <div><strong>批准档位规则</strong><span>0 / 1 → 100，2 → 90，3 → 80，4 → 70；范围外不插值、不外推。</span></div>
        </div>
      )}
      {result.queryKind === 'quality' && (
        <div className="score-rule-callout">
          <AlertTriangle size={18} aria-hidden="true" />
          <div><strong>可计算性检查</strong><span>{available.length} 条可计算，{unavailable} 条超出批准范围。</span></div>
        </div>
      )}

      <div className="score-limitation"><span>计算边界</span><strong>{result.limitation}</strong></div>
      <details className="score-evidence">
        <summary><BookOpen size={15} /> 查看规则与来源</summary>
        <div>
          <p><b>来源文件</b><span>{result.source.fileName}</span></p>
          <p><b>工作表</b><span>{result.source.sheetName}</span></p>
          <p><b>用例</b><span>{result.source.testCaseId}</span></p>
          <p><b>规则定位</b><span>AG23</span></p>
          <p><b>计算哈希</b><code>{result.calculationHash.slice(0, 16)}…</code></p>
        </div>
      </details>
    </section>
  )
}
