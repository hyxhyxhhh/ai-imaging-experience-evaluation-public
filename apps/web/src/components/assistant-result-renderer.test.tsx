import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { formalApi } from '../api/client'
import type { BaseTierResult, Message, RunStatusResult } from '../types'
import { AssistantResultRenderer } from './assistant-result-renderer'

const result: BaseTierResult = {
  schemaVersion: 'base-tier-result.v1',
  resultId: '11111111-1111-4111-8111-111111111111',
  tenantId: '22222222-2222-4222-8222-222222222222',
  ownerUserId: '33333333-3333-4333-8333-333333333333',
  permissionScopeId: '44444444-4444-4444-8444-444444444444',
  classification: 'S1',
  queryKind: 'score',
  title: 'CN5C · 基础档位',
  metricLabel: '最大丢帧数基础档位',
  scoreSemantics: 'base_tier_only',
  items: [{
    subject: 'CN5C',
    runLabel: '第 1 轮',
    measurementId: 'measurement-cn5c-run-1',
    evidenceId: 'evidence-measurement-cn5c-run-1',
    maximumDroppedFrames: 1,
    availability: 'available',
    baseTierScore: 100,
  }],
  source: {
    sourceId: 'source-approved-workbook-2026-07-30',
    fileName: '基础体验打分模型_测试用例_数据采集.xlsx',
    sha256: 'A'.repeat(64),
    sheetName: '数据采集（拍前+拍后图库用例）',
    testCaseId: 'PreCapture_KEP_04_KEI_10',
    cells: ['X23', 'AG23'],
    authorityStatus: 'department_approved',
  },
  ruleId: 'rule-pre-04-kei-10-ag23',
  ruleVersion: 'AG23.v1',
  ruleHash: 'a'.repeat(64),
  calculationHash: 'b'.repeat(64),
  evidence: [{
    evidenceId: 'evidence-measurement-cn5c-run-1',
    sourceId: 'source-approved-workbook-2026-07-30',
    ruleId: 'rule-pre-04-kei-10-ag23',
    measurementId: 'measurement-cn5c-run-1',
    locator: '数据采集（拍前+拍后图库用例）!X23; AG23',
  }],
  limitation: '基础档位，不含未具备变量的扣分项',
  synthetic: false,
  generatedAt: '2026-08-06T00:00:00Z',
}

const runStatusResult: RunStatusResult = {
  schemaVersion: 'run-status-result.v1',
  resultId: '55555555-5555-4555-8555-555555555555',
  commandId: '55555555-5555-4555-8555-555555555555',
  conversationId: '66666666-6666-4666-8666-666666666666',
  status: 'succeeded',
  attempt: 1,
  maxAttempts: 3,
  errorCode: null,
  createdAt: '2026-08-10T00:00:00Z',
  updatedAt: '2026-08-10T00:00:01Z',
  synthetic: false,
}

afterEach(() => vi.restoreAllMocks())

describe('AssistantResultRenderer', () => {
  it('renders a typed PostgreSQL run status and hides provider prose', async () => {
    vi.spyOn(formalApi, 'getRunStatusResult').mockResolvedValue({
      requestId: 'request-run-status',
      result: runStatusResult,
    })
    const content: Extract<Message['content'], { kind: 'assistant_answer' }> = {
      kind: 'assistant_answer',
      markdown: 'Provider 声称未完成',
      scoreResultIds: [],
      runStatusResultIds: [runStatusResult.resultId],
      citationIds: [],
      limitations: [],
      assistantPayload: {
        schemaVersion: 'assistant-payload.v1',
        turnRef: 'turn-run-status-001',
        intent: 'run_status',
        status: 'ok',
        uiView: 'run_status',
        resultRef: runStatusResult.resultId,
        contextUpdates: {
          activeRunRef: runStatusResult.commandId,
          selectedView: 'run_status',
        },
      },
    }
    render(
      <QueryClientProvider client={new QueryClient()}>
        <AssistantResultRenderer content={content} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('已完成')).toBeInTheDocument()
    expect(screen.getByText('执行次数')).toBeInTheDocument()
    expect(screen.queryByText(/Provider 声称/)).not.toBeInTheDocument()
  })

  it('renders the authoritative typed result instead of provider markdown', async () => {
    vi.spyOn(formalApi, 'getScoringResult').mockResolvedValue({
      requestId: 'request-1',
      result,
    })
    const content: Extract<Message['content'], { kind: 'assistant_answer' }> = {
      kind: 'assistant_answer',
      markdown: '供应商自由文本声称 99 分',
      scoreResultIds: [result.resultId],
      limitations: [],
      citationIds: [],
    }
    render(
      <QueryClientProvider client={new QueryClient()}>
        <AssistantResultRenderer content={content} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('100')).toBeInTheDocument()
    expect(screen.getByText('基础档位，不含未具备变量的扣分项')).toBeInTheDocument()
    expect(screen.queryByText(/99 分/)).not.toBeInTheDocument()
    expect(screen.getByText(/已审批来源/)).toBeInTheDocument()
  })

  it('renders approved knowledge citations separately from technical trace details', () => {
    const content: Extract<Message['content'], { kind: 'assistant_answer' }> = {
      kind: 'assistant_answer',
      markdown: '这是基于部门已批准资料形成的知识回答。',
      scoreResultIds: [],
      citationIds: [],
      limitations: [],
      citations: [{
        citationId: 'dify-citation-0123456789abcdef0123456789abcdef',
        datasetId: 'afdc4fa9-818c-44d2-a481-f0ec9ed05442',
        documentId: 'document-approved-001',
        documentName: '影像体验规则.md',
        segmentId: 'segment-approved-001',
        authorityStatus: 'department_approved',
        retrievalStatus: 'source_located',
      }],
      assistantPayload: {
        schemaVersion: 'assistant-payload.v1',
        turnRef: 'turn-formal-001',
        intent: 'general_qa',
        status: 'ok',
        uiView: 'text',
        contextUpdates: {},
      },
      providerTrace: {
        provider: 'dify',
        conversationId: 'provider-conversation-001',
        messageId: 'provider-message-001',
        taskId: 'provider-task-001',
      },
      analysisSummary: {
        schemaVersion: 'public-analysis-summary.v1',
        intent: 'general_qa',
        outcome: 'ok',
        basis: 'approved_knowledge',
        capability: null,
        verification: 'citation_validated',
        citationCount: 1,
        evidenceCount: 0,
        resultRef: null,
      },
    }
    render(<AssistantResultRenderer content={content} />)
    expect(screen.getByText('正式知识依据（1）')).toBeInTheDocument()
    expect(screen.getByText('影像体验规则.md')).toBeInTheDocument()
    expect(screen.getByText('部门已批准 · 来源可定位')).toBeInTheDocument()
    expect(screen.getByText('运行详情')).toBeInTheDocument()
    expect(screen.getByText('分析摘要与处理依据')).toBeInTheDocument()
    expect(screen.getByText('部门已审批资料')).toBeInTheDocument()
  })

  it('shows a formal conflict state without requesting or rendering a score result', () => {
    const scoreSpy = vi.spyOn(formalApi, 'getScoringResult')
    const citations = [1, 2].map((index) => ({
      citationId: `dify-citation-${String(index).repeat(32)}`,
      datasetId: 'afdc4fa9-818c-44d2-a481-f0ec9ed05442' as const,
      documentId: `document-approved-00${index}`,
      documentName: `已审批规则来源 ${index}.md`,
      segmentId: `segment-approved-00${index}`,
      authorityStatus: 'department_approved' as const,
      retrievalStatus: 'source_located' as const,
    }))
    const content: Extract<Message['content'], { kind: 'assistant_answer' }> = {
      kind: 'assistant_answer',
      markdown: '检索到的已审批资料存在实质冲突，暂不形成唯一结论，请复核相关来源。',
      scoreResultIds: [],
      citationIds: citations.map((citation) => citation.citationId),
      limitations: [],
      citations,
      assistantPayload: {
        schemaVersion: 'assistant-payload.v1',
        turnRef: 'turn-formal-conflict-001',
        intent: 'rule_query',
        status: 'conflict',
        uiView: 'text',
        contextUpdates: {},
      },
      providerTrace: {
        provider: 'dify',
        conversationId: 'provider-conversation-conflict-001',
        messageId: 'provider-message-conflict-001',
      },
    }
    render(<AssistantResultRenderer content={content} />)
    expect(screen.getByText('资料存在冲突，需复核')).toBeInTheDocument()
    expect(screen.getByText('正式知识依据（2）')).toBeInTheDocument()
    expect(scoreSpy).not.toHaveBeenCalled()
  })
})
