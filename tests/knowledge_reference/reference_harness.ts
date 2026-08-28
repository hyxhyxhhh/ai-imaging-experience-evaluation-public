import {
  buildRetrievalPlan,
  search,
} from "@reference/retrieval";
import { getKnowledgeStatus } from "@reference/status";

declare const __REFERENCE_COMMIT__: string;

const document = {
  id: "synthetic-document-1",
  path: "synthetic/reference.md",
  title: "Synthetic Reference",
  contentType: "markdown",
  hash: "synthetic-document-hash",
  fileSize: 64,
  updatedAt: null,
  createdAt: "2025-01-01T00:00:00.000Z",
  lastBuiltAt: "2025-01-01T00:00:00.000Z",
  buildRunId: "synthetic-run-1",
  parseStatus: "success",
  parseErrorSummary: null,
};

const section = {
  id: "synthetic-section-1",
  documentId: document.id,
  parentSectionId: null,
  ordinal: 0,
  title: "Synthetic Overview",
  level: 1,
  startLine: 1,
  endLine: 2,
  startOffset: 0,
  endOffset: 64,
  abstract: "Synthetic section for reference behavior.",
  sectionType: "heading",
  createdAt: "2025-01-01T00:00:00.000Z",
};

const evidence = {
  id: "synthetic-evidence-1",
  documentId: document.id,
  sectionId: section.id,
  ordinal: 0,
  content: "Synthetic alpha evidence for deterministic retrieval.",
  tokenEstimate: 8,
  startLine: 1,
  endLine: 2,
  startOffset: 0,
  endOffset: 54,
  contentHash: "synthetic-evidence-hash",
  createdAt: "2025-01-01T00:00:00.000Z",
};

function createStorage(withBuildRun: boolean) {
  return {
    getLatestBuildRun: () =>
      withBuildRun
        ? {
            id: "synthetic-run-1",
            sourceSpecJson: JSON.stringify({
              type: "local_dir",
              path: "synthetic/reference",
            }),
            startedAt: "2025-01-01T00:00:00.000Z",
            finishedAt: "2025-01-01T00:00:01.000Z",
            status: "success",
            documentCount: 1,
            sectionCount: 1,
            evidenceCount: 1,
            parseFailedCount: 0,
            skippedCount: 0,
            durationMs: 1000,
            degraded: false,
            errorSummary: null,
            createdAt: "2025-01-01T00:00:00.000Z",
          }
        : null,
    aggregateCounts: () =>
      withBuildRun
        ? { documents: 1, sections: 1, evidence: 1 }
        : { documents: 0, sections: 0, evidence: 0 },
    hasEmbeddingData: () => false,
    hasVectorIndex: () => false,
    countEmbeddedChunks: () => 0,
    searchEvidenceFts: () => [{ evidence_id: evidence.id, rank: 0 }],
    getEvidenceChunksByIds: (ids: string[]) =>
      ids.includes(evidence.id) ? [evidence] : [],
    getSectionsByIds: (ids: string[]) =>
      ids.includes(section.id) ? [section] : [],
    getDocumentsByIds: (ids: string[]) =>
      ids.includes(document.id) ? [document] : [],
    getEvidenceChunksForSection: (sectionId: string) =>
      sectionId === section.id ? [evidence] : [],
    getEvidenceChunksForSectionSubtree: (sectionId: string) =>
      sectionId === section.id ? [evidence] : [],
    getAllDocuments: () => [document],
    getDocumentsByPaths: () => [document],
    getDocumentsByTagSet: () => [document],
    searchSectionsByTitleTokens: () => [],
    getEvidenceChunksBySectionIds: () => [],
    searchVectorKnn: () => [],
  };
}

const planInputs = {
  map: {
    query: "synthetic 包含哪些模块",
    execution: { mode: "map" },
  },
  lookup: {
    query: "synthetic 状态是什么",
    execution: { mode: "lookup" },
  },
  read: {
    query: "如何阅读 synthetic 设计",
    execution: { mode: "read" },
  },
  explore: {
    query: "比较两个 synthetic 方案",
    execution: { mode: "explore" },
  },
  hinted: {
    query: "synthetic 原始问题",
    planHints: {
      rewrittenQuery: "synthetic alpha",
      queryAliases: ["synthetic alias"],
      intent: { questionType: "fact" },
      scope: {
        paths: ["synthetic/reference.md"],
        tags: ["synthetic"],
        docTypes: ["markdown"],
      },
      execution: {
        mode: "lookup",
        strategy: "evidence_first",
        entryLayer: "L3",
        allowFallback: false,
      },
      budget: { maxCandidates: 3, maxEvidenceChunks: 6 },
      filters: {
        mustInclude: ["alpha"],
        shouldInclude: ["synthetic"],
        exclude: ["excluded"],
      },
      hints: {
        preferredDocuments: ["Synthetic Reference"],
        preferredSections: ["Synthetic Overview"],
        resultStyle: "compact",
      },
      domain: { decision: "in_domain", reason: "synthetic fixture" },
      meta: { plannedBy: "skill", skillName: "synthetic-skill" },
    },
  },
} as const;

const storage = createStorage(true);
const retrievalResult = await search(
  {
    query: "synthetic alpha",
    execution: {
      mode: "lookup",
      strategy: "evidence_first",
      entryLayer: "L3",
    },
    budget: { maxCandidates: 3, maxEvidenceChunks: 6 },
  },
  storage as never,
);

const outOfDomainResult = await search(
  {
    query: "synthetic out of domain",
    execution: { mode: "lookup" },
    planHints: {
      domain: { decision: "out_of_domain", reason: "synthetic fixture" },
      execution: { allowFallback: false },
    },
  },
  storage as never,
);

const output = {
  schemaVersion: "knowledge-reference-runtime.v2",
  sourceCommit: __REFERENCE_COMMIT__,
  implementation: {
    functions: ["buildRetrievalPlan", "getKnowledgeStatus", "search"],
    runtime: "bundled-from-pinned-typescript",
  },
  syntheticInputs: {
    planInputs,
    sourceSpecs: [
      {
        type: "local_dir",
        path: "synthetic/reference",
        include: ["**/*.md"],
        exclude: ["**/excluded/**"],
      },
      { type: "local_file", path: "synthetic/reference.md" },
      { type: "honghu", knowledgeBase: "synthetic-kb" },
      { type: "feishu", spaceId: "synthetic-space" },
      { type: "feishu_drive", folderToken: "synthetic-folder" },
    ],
  },
  retrievalPlans: Object.fromEntries(
    Object.entries(planInputs).map(([name, input]) => [
      name,
      buildRetrievalPlan(input as never),
    ]),
  ),
  knowledgeStatusIdle: getKnowledgeStatus(createStorage(false) as never),
  knowledgeStatusSuccess: getKnowledgeStatus(storage as never),
  retrievalResult,
  outOfDomainResult,
};

process.stdout.write(`${JSON.stringify(output, null, 2)}\n`);
