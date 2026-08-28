// tmp/task001-remediation-reference/clean/packages/core/src/status/status.ts
function getKnowledgeStatus(storage2) {
  const run = storage2.getLatestBuildRun();
  const counts = storage2.aggregateCounts();
  const embeddingEnabled = storage2.hasEmbeddingData();
  const vectorIndexAvailable = storage2.hasVectorIndex();
  const embeddedChunkCount = storage2.countEmbeddedChunks();
  if (!run) {
    return {
      lastBuildStatus: "idle",
      lastBuildAt: null,
      buildRunId: null,
      sourceSpecJson: null,
      indexVersion: "none",
      degraded: false,
      lastErrorSummary: null,
      parseFailedCount: 0,
      skippedCount: 0,
      durationMs: null,
      documentCount: counts.documents,
      sectionCount: counts.sections,
      evidenceCount: counts.evidence,
      embeddingEnabled,
      vectorIndexAvailable,
      embeddedChunkCount
    };
  }
  const lastBuildAt = run.finishedAt ?? run.startedAt;
  const lastBuildStatus = run.status === "running" ? "running" : run.status === "success" ? "success" : "failed";
  return {
    lastBuildStatus,
    lastBuildAt,
    buildRunId: run.id,
    sourceSpecJson: run.sourceSpecJson,
    indexVersion: run.id,
    degraded: run.degraded || embeddingEnabled && !vectorIndexAvailable,
    lastErrorSummary: run.errorSummary,
    parseFailedCount: run.parseFailedCount,
    skippedCount: run.skippedCount,
    durationMs: run.durationMs,
    documentCount: counts.documents,
    sectionCount: counts.sections,
    evidenceCount: counts.evidence,
    embeddingEnabled,
    vectorIndexAvailable,
    embeddedChunkCount
  };
}

// reference-stub:reference-embedder-stub
async function createEmbedder() {
  throw new Error("synthetic runtime disables embeddings");
}

// tmp/task001-remediation-reference/clean/packages/core/src/retrieval/retrieval.ts
var RETRIEVAL_PLAN_VERSION = "1.0.0";
var _embedderPromise = null;
function getQueryEmbedder() {
  if (!_embedderPromise) {
    const provider = process.env.EMBEDDING_PROVIDER ?? "local";
    _embedderPromise = createEmbedder({
      enabled: true,
      provider
    }).catch((err) => {
      _embedderPromise = null;
      throw err;
    });
  }
  return _embedderPromise;
}
var STRUCTURE_KEYWORDS = /目录|结构|页面|模块|组件|大纲|章节|有哪些|包括哪些|整体架构/;
function isOutOfDomainQuery(query, planHints) {
  const decision = planHints?.domain?.decision;
  if (decision === "in_domain")
    return false;
  if (decision === "out_of_domain") {
    return planHints?.execution?.allowFallback !== true;
  }
  const q = query.trim();
  if (/\bRedis\b/i.test(q) && /\bSentinel\b/i.test(q))
    return true;
  if (/\bKubernetes\b/i.test(q) && /\bIngress\b/i.test(q))
    return true;
  if (/\bPostgreSQL\b/i.test(q) && /逻辑复制/.test(q))
    return true;
  return false;
}
var FTS_STOP = new Set(
  [
    "\u7684",
    "\u4E86",
    "\u548C",
    "\u4E0E",
    "\u6216",
    "\u54EA\u4E9B",
    "\u4EC0\u4E48",
    "\u600E\u4E48",
    "\u5982\u4F55",
    "\u5417",
    "\u5462",
    "\u5427",
    "\u554A",
    "\u662F",
    "\u5728",
    "\u6709",
    "\u4E3A",
    "\u8981",
    "\u4F1A",
    "\u53EF",
    "\u80FD",
    "\u90FD",
    "\u5C31",
    "\u8FD8",
    "\u53C8",
    "\u4E5F",
    "\u5F88",
    "\u66F4",
    "\u6700",
    "\u4F46",
    "\u800C",
    "\u53CA",
    "\u5982\u679C",
    "\u56E0\u4E3A",
    "\u6240\u4EE5",
    "\u4E00\u4E2A",
    "\u8FD9\u4E2A",
    "\u90A3\u4E2A",
    "\u662F\u5426",
    "\u4E0D\u4F1A",
    "\u4E0D\u80FD",
    "\u5173\u4E8E",
    "\u57FA\u4E8E",
    "\u5BF9\u4E8E",
    "\u4E48",
    "\u561B",
    "\u5565",
    "\u548B",
    "\u591A\u5C11",
    "\u4F55\u65F6",
    "\u54EA\u91CC",
    "\u54EA\u79CD",
    "\u600E\u6837",
    "\u4E3B\u8981",
    "\u5305\u542B",
    "\u5E94\u8BE5",
    "\u9700\u8981",
    "\u53EF\u4EE5",
    "\u5C06\u4F1A",
    "\u8FD8\u662F",
    "\u6216\u8005",
    "\u4EE5\u53CA",
    "\u8FD8\u6709",
    "\u4EC0\u4E48",
    "\u54EA\u4E9B",
    "\u65F6",
    "\u7528",
    "\u5C06",
    "\u88AB",
    "\u7531",
    "\u4ECE",
    "\u5230",
    "\u5BF9",
    "\u628A",
    "\u8BA9"
  ].map((s) => s)
);
function tokenizeQueryTerms(query) {
  const re = /[\u4e00-\u9fff]+|[A-Za-z0-9_\-/.]+/g;
  const found = query.match(re) ?? [];
  const seen = /* @__PURE__ */ new Set();
  const out = [];
  for (const t of found) {
    if (!seen.has(t)) {
      seen.add(t);
      out.push(t);
    }
    if (out.length >= 14)
      break;
  }
  return out;
}
function escapeFtsToken(s) {
  return s.replace(/"/g, '""');
}
function termSalience(t) {
  if (/^[A-Za-z][A-Za-z0-9_\-]*$/.test(t)) {
    let sc = 200 + t.length * 3;
    if (/[a-z][A-Z]/.test(t))
      sc += 100;
    else if (/[A-Z]/.test(t) && /[a-z]/.test(t))
      sc += 120;
    else if (/^[A-Z]{2,}$/.test(t))
      sc += 80;
    return sc;
  }
  if (/^\d+$/.test(t))
    return 160;
  if (/^[\u4e00-\u9fff]+$/.test(t)) {
    let sc = 70 + t.length * 22;
    if (t.length >= 4)
      sc += 55;
    if (t.length >= 6)
      sc += 45;
    return sc;
  }
  if (t.length >= 4)
    return 80 + t.length;
  if (t.length >= 3)
    return 55;
  return 25 + t.length;
}
function cjkRunsForFtsAnd(q) {
  const runs = q.match(/[\u4e00-\u9fff]{3,}/g) ?? [];
  const out = [];
  for (const run of runs) {
    if (run.length <= 6) {
      out.push(run);
      continue;
    }
    out.push(run.slice(0, 4));
    const mid = run.slice(4, 8);
    if (mid.length >= 3)
      out.push(mid);
    if (run.length > 8)
      out.push(run.slice(-4));
  }
  return out;
}
function selectFtsTermsForAnd(query) {
  const q = query.trim();
  const raw = tokenizeQueryTerms(q);
  const longHan = cjkRunsForFtsAnd(q);
  const merged = [...longHan, ...raw];
  let terms = merged.filter((t) => !FTS_STOP.has(t));
  if (terms.length === 0)
    terms = raw.length > 0 ? raw : merged;
  const seen = /* @__PURE__ */ new Set();
  const scored = terms.map((t) => ({ t, sc: termSalience(t) }));
  scored.sort((a, b) => b.sc - a.sc);
  const out = [];
  for (const { t } of scored) {
    if (!seen.has(t)) {
      seen.add(t);
      out.push(t);
    }
  }
  return out;
}
function formatSingleTermForFts(t) {
  if (/^[A-Za-z0-9_\-/.]+$/.test(t)) {
    return `"${escapeFtsToken(t)}"`;
  }
  const cjkRun = t.replace(/[\s\-_,.，。、]/g, "");
  if (/^[\u4e00-\u9fff]+$/.test(cjkRun) && cjkRun.length >= 2) {
    if (cjkRun.length <= 8) {
      return `"${escapeFtsToken(cjkRun)}"`;
    }
    const chars2 = [...cjkRun];
    return `(${chars2.map((c) => `"${escapeFtsToken(c)}"`).join(" OR ")})`;
  }
  const chars = [...t].filter((c) => !/[\s\-_,.，。、]/.test(c));
  if (chars.length === 0)
    return `"${escapeFtsToken(t)}"`;
  if (chars.length <= 3) {
    return `"${escapeFtsToken(chars.join(""))}"`;
  }
  return `(${chars.map((c) => `"${escapeFtsToken(c)}"`).join(" OR ")})`;
}
function splitLongCjkTokens(terms) {
  const out = [];
  for (const t of terms) {
    if (/^[\u4e00-\u9fff]{12,}$/.test(t)) {
      const win = 4;
      for (let i = 0; i < t.length; i += win) {
        out.push(t.slice(i, i + win));
      }
      continue;
    }
    out.push(t);
  }
  return out;
}
function buildFtsMatchQuery(raw) {
  const trimmed = raw.trim();
  if (!trimmed)
    return '""';
  let terms = tokenizeQueryTerms(trimmed);
  if (terms.length === 0)
    terms = [trimmed];
  terms = splitLongCjkTokens(terms);
  const parts = [];
  for (const t of terms) {
    parts.push(formatSingleTermForFts(t));
  }
  if (parts.length === 0)
    return `"${escapeFtsToken(trimmed)}"`;
  return parts.length === 1 ? parts[0] : `(${parts.join(") OR (")})`;
}
function buildFtsAndQuery(terms) {
  const parts = terms.map(formatSingleTermForFts).filter(Boolean);
  if (parts.length === 0)
    return '""';
  return parts.join(" AND ");
}
function normalizeQueryForRetrieval(query) {
  return query.replace(/文件\s*@\s*/g, "\u6587\u4EF6@").replace(/(\S)\s*@\s*/g, "$1@").trim();
}
function runFtsSearch(query, storage2, limit, allowedDocumentIds, planHints) {
  query = normalizeQueryForRetrieval(query);
  if (isOutOfDomainQuery(query, planHints))
    return [];
  const salient = selectFtsTermsForAnd(query);
  const tryAnd = (n) => {
    const sub = salient.slice(0, Math.min(n, salient.length));
    if (sub.length < 2)
      return [];
    try {
      return storage2.searchEvidenceFts(
        buildFtsAndQuery(sub),
        limit,
        allowedDocumentIds
      );
    } catch {
      return [];
    }
  };
  let rows = [];
  if (salient.length <= 1) {
    try {
      rows = storage2.searchEvidenceFts(
        buildFtsMatchQuery(query),
        limit,
        allowedDocumentIds
      );
    } catch {
      try {
        rows = storage2.searchEvidenceFts(
          `"${escapeFtsToken(query.trim().slice(0, 200))}"`,
          limit,
          allowedDocumentIds
        );
      } catch {
        rows = [];
      }
    }
    return rows;
  }
  const thresholds = [8, 7, 6, 5, 4, 3, 2];
  for (const n of thresholds) {
    if (n > salient.length)
      continue;
    rows = tryAnd(n);
    const need = n >= 4 ? 2 : 1;
    if (rows.length >= need)
      break;
  }
  if (rows.length === 0) {
    try {
      rows = storage2.searchEvidenceFts(
        buildFtsMatchQuery(query),
        limit,
        allowedDocumentIds
      );
    } catch {
      try {
        rows = storage2.searchEvidenceFts(
          `"${escapeFtsToken(query.trim().slice(0, 200))}"`,
          limit,
          allowedDocumentIds
        );
      } catch {
        rows = [];
      }
    }
  }
  return rows;
}
function planQuery(query) {
  return STRUCTURE_KEYWORDS.test(query) ? "structure_first" : "evidence_first";
}
function pushTraceStep(trace, step) {
  trace?.push(step);
}
function inferQuestionType(query) {
  const q = query.trim();
  if (/对比|比较|区别|差异|还是/.test(q))
    return "comparison";
  if (/如何|怎么|怎样/.test(q))
    return "howto";
  if (/是什么|什么叫|定义|含义/.test(q))
    return "definition";
  if (/哪些|包括|主要|是否/.test(q))
    return "fact";
  return "open";
}
function defaultExecutionMode(input) {
  return input.execution?.mode ?? "explore";
}
function mergeScope(base, hint) {
  if (!base && !hint)
    return void 0;
  const paths = base?.paths != null && base.paths.length > 0 ? base.paths : hint?.paths;
  const tags = base?.tags != null && base.tags.length > 0 ? base.tags : hint?.tags;
  const docTypes = base?.docTypes != null && base.docTypes.length > 0 ? base.docTypes : hint?.docTypes;
  const out = {};
  if (paths != null && paths.length > 0)
    out.paths = paths;
  if (tags != null && tags.length > 0)
    out.tags = tags;
  if (docTypes != null && docTypes.length > 0)
    out.docTypes = docTypes;
  return Object.keys(out).length > 0 ? out : void 0;
}
function mergeExecution(base, hint) {
  if (!base && !hint)
    return void 0;
  const mode = base?.mode ?? hint?.mode;
  const strategy = base?.strategy ?? hint?.strategy;
  const entryLayer = base?.entryLayer ?? hint?.entryLayer;
  if (mode == null && strategy == null && entryLayer == null)
    return void 0;
  return { mode, strategy, entryLayer };
}
function mergeBudget(base, hint) {
  if (!base && !hint)
    return void 0;
  const maxCandidates = base?.maxCandidates ?? hint?.maxCandidates;
  const maxEvidenceChunks = base?.maxEvidenceChunks ?? hint?.maxEvidenceChunks;
  if (maxCandidates == null && maxEvidenceChunks == null)
    return void 0;
  return { maxCandidates, maxEvidenceChunks };
}
function applyPlanHints(input) {
  const hints = input.planHints;
  const rw = hints?.rewrittenQuery?.trim();
  const effectiveQuery = rw != null && rw.length > 0 ? rw : input.query;
  return {
    mergedInput: {
      ...input,
      scope: mergeScope(input.scope, hints?.scope),
      execution: mergeExecution(input.execution, hints?.execution),
      budget: mergeBudget(input.budget, hints?.budget) ?? input.budget,
      planHints: hints
    },
    effectiveQuery
  };
}
function computeTargetLayers(entryLayer, strategy) {
  if (entryLayer === "L0")
    return ["L0", "L1", "L3"];
  if (entryLayer === "L3")
    return ["L3", "L1"];
  return strategy === "structure_first" ? ["L1", "L3"] : ["L3", "L1"];
}
function buildRetrievalPlanFromApplied(applied, plannedBy) {
  const { mergedInput, effectiveQuery } = applied;
  const normalized = normalizeSearchInput(mergedInput, effectiveQuery);
  const mode = defaultExecutionMode(mergedInput);
  const hints = mergedInput.planHints;
  return {
    query: mergedInput.query,
    intent: {
      mode,
      questionType: hints?.intent?.questionType ?? inferQuestionType(mergedInput.query)
    },
    scope: mergedInput.scope,
    execution: {
      strategy: normalized.strategy,
      entryLayer: normalized.entryLayer,
      targetLayers: computeTargetLayers(normalized.entryLayer, normalized.strategy)
    },
    budget: normalized.budget,
    meta: {
      plannedBy: hints?.meta?.plannedBy ?? plannedBy,
      planVersion: RETRIEVAL_PLAN_VERSION
    }
  };
}
function buildRetrievalPlan(input, plannedBy = "default_planner") {
  return buildRetrievalPlanFromApplied(applyPlanHints(input), plannedBy);
}
var DEFAULT_MAX_CANDIDATES = 10;
var DEFAULT_MAX_EVIDENCE_CHUNKS = 10;
function hasScope(scope) {
  if (!scope)
    return false;
  const hasPaths = scope.paths != null && scope.paths.length > 0;
  const hasTags = scope.tags != null && scope.tags.length > 0;
  const hasDocTypes = scope.docTypes != null && scope.docTypes.length > 0;
  return hasPaths || hasTags || hasDocTypes;
}
function defaultStrategyForMode(mode, query) {
  switch (mode) {
    case "map":
    case "read":
      return "structure_first";
    case "lookup":
      return "evidence_first";
    case "explore":
      return planQuery(query);
    default:
      return planQuery(query);
  }
}
function defaultEntryLayerForMode(mode) {
  switch (mode) {
    case "map":
      return "L0";
    case "lookup":
      return "L3";
    case "read":
    case "explore":
      return "L1";
    default:
      return "L1";
  }
}
function defaultEntryLayerForStrategy(strategy) {
  return strategy === "structure_first" ? "L1" : "L3";
}
function normalizeBudget(budget, mode) {
  const defaults = mode === "read" ? { maxCandidates: 6, maxEvidenceChunks: 12 } : mode === "explore" ? { maxCandidates: 12, maxEvidenceChunks: 24 } : {
    maxCandidates: DEFAULT_MAX_CANDIDATES,
    maxEvidenceChunks: DEFAULT_MAX_EVIDENCE_CHUNKS
  };
  const maxCandidates = budget?.maxCandidates ?? defaults.maxCandidates;
  const maxEvidenceChunks = budget?.maxEvidenceChunks ?? (budget?.maxCandidates != null ? budget.maxCandidates : defaults.maxEvidenceChunks);
  return {
    maxCandidates,
    maxEvidenceChunks
  };
}
function deriveRetrievalTopK(budget) {
  return Math.max(
    budget.maxCandidates ?? DEFAULT_MAX_CANDIDATES,
    Math.ceil((budget.maxEvidenceChunks ?? DEFAULT_MAX_EVIDENCE_CHUNKS) / 3)
  );
}
function normalizeSearchInput(input, retrievalQuery) {
  const q = retrievalQuery ?? input.query;
  const mode = input.execution?.mode;
  const strategy = input.execution?.strategy ?? (mode ? defaultStrategyForMode(mode, q) : planQuery(q));
  const budget = normalizeBudget(input.budget, mode);
  const entryLayer = input.execution?.entryLayer ?? (mode ? defaultEntryLayerForMode(mode) : defaultEntryLayerForStrategy(strategy));
  return {
    query: q,
    topK: deriveRetrievalTopK(budget),
    strategy,
    entryLayer,
    mode,
    scope: input.scope,
    budget
  };
}
function scopeActuallyApplied(scope, tagsSupported) {
  if (!scope)
    return false;
  const pathsUsed = scope.paths != null && scope.paths.length > 0;
  const docTypesUsed = scope.docTypes != null && scope.docTypes.length > 0;
  const tagsUsed = tagsSupported && scope.tags != null && scope.tags.length > 0;
  return pathsUsed || docTypesUsed || tagsUsed;
}
function resolveScopedDocumentIds(storage2, scope) {
  if (!scope || !hasScope(scope))
    return void 0;
  const paths = scope.paths ?? [];
  const docTypes = scope.docTypes ?? [];
  const tags = scope.tags ?? [];
  let allowedDocs = paths.length > 0 ? storage2.getDocumentsByPaths(paths) : storage2.getAllDocuments();
  if (docTypes.length > 0) {
    allowedDocs = allowedDocs.filter((d) => docTypes.includes(d.contentType));
  }
  if (tags.length > 0) {
    const byTags = storage2.getDocumentsByTagSet(tags);
    const tagDocIds = new Set(byTags.map((d) => d.id));
    allowedDocs = allowedDocs.filter((d) => tagDocIds.has(d.id));
  }
  return allowedDocs.map((d) => d.id);
}
function filterByScope(result, storage2, scope) {
  const paths = scope.paths ?? [];
  const docTypes = scope.docTypes ?? [];
  const tags = scope.tags ?? [];
  let allowedDocs = paths.length > 0 ? storage2.getDocumentsByPaths(paths) : storage2.getAllDocuments();
  if (docTypes.length > 0) {
    allowedDocs = allowedDocs.filter((d) => docTypes.includes(d.contentType));
  }
  if (tags.length > 0) {
    const byTags = storage2.getDocumentsByTagSet(tags);
    const tagPathSet = new Set(byTags.map((d) => d.path));
    allowedDocs = allowedDocs.filter((d) => tagPathSet.has(d.path));
  }
  const allowedPathSet = new Set(allowedDocs.map((d) => d.path));
  const pathAllowed = (path) => allowedPathSet.has(path);
  return {
    ...result,
    candidates: result.candidates.filter((c) => pathAllowed(c.path)),
    evidence: result.evidence.filter((e) => pathAllowed(e.path))
  };
}
function applyBudget(result, budget) {
  const maxCandidates = budget.maxCandidates;
  const maxEvidenceChunks = budget.maxEvidenceChunks;
  return {
    ...result,
    candidates: maxCandidates != null && maxCandidates > 0 ? result.candidates.slice(0, maxCandidates) : result.candidates,
    evidence: maxEvidenceChunks != null && maxEvidenceChunks > 0 ? result.evidence.slice(0, maxEvidenceChunks) : result.evidence
  };
}
function sectionMatchScore(title, terms) {
  if (!title || terms.length === 0)
    return 0;
  return terms.filter((t) => title.includes(t)).length;
}
function countTermHits(text, terms) {
  if (!text || terms.length === 0)
    return 0;
  const haystack = text.toLocaleLowerCase();
  let hits = 0;
  for (const term of terms) {
    const needle = term.trim().toLocaleLowerCase();
    if (needle && haystack.includes(needle))
      hits += 1;
  }
  return hits;
}
function extractQueryEntities(query) {
  const q = normalizeQueryForRetrieval(query);
  const tokens = tokenizeQueryTerms(q);
  const seen = /* @__PURE__ */ new Set();
  const out = [];
  const add = (s) => {
    const t = s.trim();
    if (t.length < 2 || seen.has(t))
      return false;
    seen.add(t);
    out.push(t);
    return out.length >= 16;
  };
  const hanRuns = q.match(/[\u4e00-\u9fff]{2,}/g) ?? [];
  for (const run of hanRuns) {
    if (add(run))
      return out;
    if (run.length >= 5 && add(run.slice(0, 5)))
      return out;
  }
  for (const t of tokens) {
    if (out.length >= 16)
      break;
    if (FTS_STOP.has(t))
      continue;
    if (/^[A-Za-z][A-Za-z0-9_\-]*$/.test(t)) {
      if (/[A-Z]/.test(t) || t.length >= 4)
        add(t);
      continue;
    }
    if (/^[\u4e00-\u9fff]+$/.test(t) && t.length >= 2)
      add(t);
  }
  return out;
}
function entityPathTitleBonus(docTitle, sectionTitle, path, entities) {
  if (entities.length === 0)
    return 0;
  const dt = docTitle.toLocaleLowerCase();
  const st = sectionTitle.toLocaleLowerCase();
  const pt = path.toLocaleLowerCase();
  let bonus = 0;
  for (const e of entities) {
    const el = e.toLocaleLowerCase();
    if (el.length < 2)
      continue;
    if (dt.includes(el))
      bonus += 15;
    if (st.includes(el))
      bonus += 10;
    if (pt.includes(el))
      bonus += 8;
  }
  return bonus;
}
function genericStructureHintScore(text) {
  return STRUCTURE_KEYWORDS.test(text) ? 1 : 0;
}
function preferredCandidateBonus(candidate, planHints) {
  const prefs = planHints?.hints;
  if (!prefs)
    return 0;
  let b = 0;
  const pathLower = candidate.path.toLocaleLowerCase();
  const titleLower = (candidate.title ?? "").toLocaleLowerCase();
  const secLower = (candidate.section ?? "").toLocaleLowerCase();
  for (const pref of prefs.preferredDocuments ?? []) {
    const p = pref.trim().toLocaleLowerCase();
    if (p.length < 2)
      continue;
    if (pathLower.includes(p) || titleLower.includes(p))
      b += 25;
  }
  for (const pref of prefs.preferredSections ?? []) {
    const p = pref.trim().toLocaleLowerCase();
    if (p.length < 2)
      continue;
    if (secLower.includes(p))
      b += 20;
  }
  return b;
}
function preferredChunkBonus(docTitle, path, sectionTitle, planHints) {
  const prefs = planHints?.hints;
  if (!prefs)
    return 0;
  let b = 0;
  const pathLower = path.toLocaleLowerCase();
  const titleLower = docTitle.toLocaleLowerCase();
  const secLower = sectionTitle.toLocaleLowerCase();
  for (const pref of prefs.preferredDocuments ?? []) {
    const p = pref.trim().toLocaleLowerCase();
    if (p.length < 2)
      continue;
    if (pathLower.includes(p) || titleLower.includes(p))
      b += 25;
  }
  for (const pref of prefs.preferredSections ?? []) {
    const p = pref.trim().toLocaleLowerCase();
    if (p.length < 2)
      continue;
    if (secLower.includes(p))
      b += 20;
  }
  return b;
}
function buildScoringTerms(query, planHints) {
  const entities = extractQueryEntities(query);
  const base = selectFtsTermsForAnd(query).slice(0, 12);
  const out = [];
  const seen = /* @__PURE__ */ new Set();
  const push = (value) => {
    if (!value || seen.has(value))
      return false;
    seen.add(value);
    out.push(value);
    return out.length >= 28;
  };
  for (const term of planHints?.queryAliases ?? []) {
    const t = term.trim();
    if (t)
      push(t);
  }
  for (const term of planHints?.filters?.mustInclude ?? []) {
    const t = term.trim();
    if (t)
      push(t);
  }
  for (const term of planHints?.filters?.shouldInclude ?? []) {
    const t = term.trim();
    if (t)
      push(t);
  }
  for (const term of entities)
    push(term);
  for (const term of base) {
    push(term);
    if (/^[\u4e00-\u9fff]{4,}$/.test(term)) {
      for (let i = 0; i < term.length - 1 && out.length < 28; i++) {
        push(term.slice(i, i + 2));
      }
    }
    if (out.length >= 28)
      break;
  }
  return out;
}
function chunksFromStructurePath(query, storage2, topK, allowedDocumentIds) {
  const terms = tokenizeQueryTerms(query);
  const fallbackTerms = terms.length > 0 ? terms : query.trim() ? [query.trim()] : [];
  const sections = storage2.searchSectionsByTitleTokens(query, 500, allowedDocumentIds);
  const scored = sections.map((s) => ({
    section: s,
    score: sectionMatchScore(s.title, fallbackTerms)
  }));
  scored.sort((a, b) => {
    if (b.score !== a.score)
      return b.score - a.score;
    return (a.section.ordinal ?? 0) - (b.section.ordinal ?? 0);
  });
  const seenSection = /* @__PURE__ */ new Set();
  const orderedSectionIds = [];
  for (const { section: s } of scored) {
    if (seenSection.has(s.id))
      continue;
    seenSection.add(s.id);
    orderedSectionIds.push(s.id);
  }
  const chunkLimit = Math.max(topK * 6, 40);
  return storage2.getEvidenceChunksBySectionIds(
    orderedSectionIds.slice(0, 100),
    chunkLimit
  );
}
function rerankChunksByQueryOverlap(query, chunks, storage2, planHints) {
  const q = normalizeQueryForRetrieval(query);
  const qt = buildScoringTerms(q, planHints);
  if (qt.length === 0)
    return chunks;
  const secIds = [
    ...new Set(chunks.map((c) => c.sectionId).filter(Boolean))
  ];
  const sections = storage2.getSectionsByIds(secIds);
  const secTitle = new Map(sections.map((s) => [s.id, s.title ?? ""]));
  const docIds = [...new Set(chunks.map((c) => c.documentId))];
  const docsById = new Map(
    storage2.getDocumentsByIds(docIds).map((d) => [d.id, d])
  );
  const structureIntent = STRUCTURE_KEYWORDS.test(q);
  const entities = extractQueryEntities(q);
  const docHitCount = /* @__PURE__ */ new Map();
  for (const ch of chunks) {
    docHitCount.set(ch.documentId, (docHitCount.get(ch.documentId) ?? 0) + 1);
  }
  const docDensityBonus = /* @__PURE__ */ new Map();
  for (const [docId, hits] of docHitCount.entries()) {
    if (hits <= 1) {
      docDensityBonus.set(docId, 0);
    } else if (hits <= 3) {
      docDensityBonus.set(docId, hits * 2);
    } else {
      docDensityBonus.set(docId, 6 + Math.min(hits - 3, 3) * 1);
    }
  }
  const scored = chunks.map((ch, index) => {
    const title = ch.sectionId ? secTitle.get(ch.sectionId) ?? "" : "";
    const doc = docsById.get(ch.documentId);
    const docTitle = doc?.title ?? "";
    const path = doc?.path ?? "";
    const preview = ch.content.slice(0, 600);
    const titleHits = countTermHits(title, qt);
    const docTitleHits = countTermHits(docTitle, qt);
    const pathHits = countTermHits(path, qt);
    const contentHits = countTermHits(preview, qt);
    let signal = titleHits * 6 + docTitleHits * 4 + pathHits * 3 + contentHits * 2;
    signal += entityPathTitleBonus(docTitle, title, path, entities);
    if (titleHits > 0 && contentHits > 0)
      signal += 3;
    if (structureIntent && genericStructureHintScore(`${title}
${docTitle}`) > 0) {
      signal += 4;
    }
    const densityBonus = docDensityBonus.get(ch.documentId) ?? 0;
    signal += densityBonus;
    signal += preferredChunkBonus(docTitle, path, title, planHints);
    return { ch, signal, index };
  });
  scored.sort((a, b) => {
    if (b.signal !== a.signal)
      return b.signal - a.signal;
    return a.index - b.index;
  });
  return scored.map((x) => x.ch);
}
function getEvidenceChunksForQuery(query, storage2, topK, allowedDocumentIds, planHints) {
  const q = normalizeQueryForRetrieval(query);
  const rows = runFtsSearch(
    q,
    storage2,
    Math.max(topK * 14, 72),
    allowedDocumentIds,
    planHints
  );
  const ids = rows.map((r) => r.evidence_id);
  const rankById = new Map(rows.map((r) => [r.evidence_id, r.rank]));
  let chunks = storage2.getEvidenceChunksByIds(ids);
  chunks = rerankChunksByQueryOverlap(q, chunks, storage2, planHints);
  return { chunks, rankById };
}
async function getVectorChunks(query, storage2, limit, allowedDocumentIds) {
  if (!storage2.hasVectorIndex() || !storage2.hasEmbeddingData()) {
    return [];
  }
  try {
    const embedder = await getQueryEmbedder();
    const vectors = await embedder.embed([query]);
    const queryEmbedding = vectors[0];
    const results = storage2.searchVectorKnn(queryEmbedding, limit, allowedDocumentIds);
    if (results.length === 0) {
      return [];
    }
    const evidenceIds = results.map((r) => r.evidenceId);
    return storage2.getEvidenceChunksByIds(evidenceIds);
  } catch {
    return [];
  }
}
function mergeAvailableChunks(ftsChunks, structChunks, vectorChunks, ftsFirst) {
  if (vectorChunks.length === 0) {
    if (ftsChunks.length > 0 && structChunks.length > 0) {
      return rrfMergeChunks([
        { chunks: ftsChunks, weight: ftsFirst ? 1.2 : 1, label: "fts" },
        { chunks: structChunks, weight: ftsFirst ? 1 : 1.15, label: "structure" }
      ]);
    }
    if (ftsChunks.length > 0) {
      const sourceMap2 = new Map(ftsChunks.map((c) => [c.id, ["fts"]]));
      return { chunks: ftsChunks, sourceMap: sourceMap2 };
    }
    const sourceMap = new Map(structChunks.map((c) => [c.id, ["structure"]]));
    return { chunks: structChunks, sourceMap };
  }
  return rrfMergeChunks([
    { chunks: ftsChunks, weight: ftsFirst ? 1.2 : 1, label: "fts" },
    { chunks: structChunks, weight: ftsFirst ? 1 : 1.15, label: "structure" },
    { chunks: vectorChunks, weight: 1.1, label: "vector" }
  ]);
}
function rrfMergeChunks(lists) {
  const score = /* @__PURE__ */ new Map();
  const byId = /* @__PURE__ */ new Map();
  const sourceMap = /* @__PURE__ */ new Map();
  for (const { chunks, weight, label } of lists) {
    chunks.forEach((ch, i) => {
      byId.set(ch.id, ch);
      score.set(ch.id, (score.get(ch.id) ?? 0) + weight / (20 + i));
      if (label) {
        const sources = sourceMap.get(ch.id) ?? [];
        if (!sources.includes(label)) {
          sources.push(label);
          sourceMap.set(ch.id, sources);
        }
      }
    });
  }
  const ids = [...byId.keys()].sort((a, b) => score.get(b) - score.get(a));
  return { chunks: ids.map((id) => byId.get(id)), sourceMap };
}
function mergedSectionContent(storage2, sectionId, fallback) {
  if (!sectionId)
    return fallback;
  const own = storage2.getEvidenceChunksForSection(sectionId);
  const ownText = own.map((c) => c.content).join("\n");
  const secs = storage2.getSectionsByIds([sectionId]);
  const lev = secs[0]?.level ?? 99;
  if (ownText.length < 200 && lev > 1) {
    const sub = storage2.getEvidenceChunksForSectionSubtree(sectionId);
    const full = sub.map((c) => c.content).join("\n\n");
    if (full.length > ownText.length + 80) {
      return full.length > 8500 ? `${full.slice(0, 8500)}
\u2026` : full;
    }
  }
  if (own.length === 0)
    return fallback;
  const j = own.map((c) => c.content).join("\n\n");
  return j.length > 6500 ? `${j.slice(0, 6500)}
\u2026` : j;
}
function assembleFromChunks(chunks, storage2, topK, sourceMap) {
  const docIds = [...new Set(chunks.map((c) => c.documentId))];
  const docs = storage2.getDocumentsByIds(docIds);
  const docById = new Map(docs.map((d) => [d.id, d]));
  const sectionIds = [
    ...new Set(chunks.map((c) => c.sectionId).filter(Boolean))
  ];
  const sections = storage2.getSectionsByIds(sectionIds);
  const sectionById = new Map(sections.map((s) => [s.id, s]));
  const evidence2 = [];
  const candidates = [];
  const seenCandidate = /* @__PURE__ */ new Set();
  for (let i = 0; i < chunks.length && evidence2.length < topK * 3; i++) {
    const ch = chunks[i];
    const doc = docById.get(ch.documentId);
    if (!doc)
      continue;
    const sec = ch.sectionId ? sectionById.get(ch.sectionId) : void 0;
    const sectionTitle = sec?.title ?? null;
    const body = mergedSectionContent(storage2, ch.sectionId, ch.content);
    const source = sourceMap?.get(ch.id)?.join("+") ?? void 0;
    evidence2.push({
      documentId: doc.id,
      document: doc.title,
      path: doc.path,
      sectionId: ch.sectionId,
      section: sectionTitle,
      content: body,
      startLine: ch.startLine,
      endLine: ch.endLine,
      source
    });
    const candKey = `${ch.documentId}\0${ch.sectionId ?? ""}`;
    if (!seenCandidate.has(candKey) && candidates.length < topK) {
      seenCandidate.add(candKey);
      candidates.push({
        id: ch.id,
        document: doc.title,
        path: doc.path,
        title: doc.title,
        section: sectionTitle,
        content: body,
        score: 1e3 - i,
        source
      });
    }
  }
  return { candidates, evidence: evidence2 };
}
function finalizeCandidateOrder(query, candidates, topK, planHints) {
  const q = normalizeQueryForRetrieval(query);
  const qt = buildScoringTerms(q, planHints);
  const structureIntent = STRUCTURE_KEYWORDS.test(q);
  const entities = extractQueryEntities(q);
  const docHitCount = /* @__PURE__ */ new Map();
  for (const cand of candidates) {
    docHitCount.set(cand.path, (docHitCount.get(cand.path) ?? 0) + 1);
  }
  const ordered = [...candidates].sort((a, b) => {
    const scoreCandidate = (candidate) => {
      const sectionHits = countTermHits(candidate.section, qt);
      const titleHits = countTermHits(candidate.title, qt);
      const pathHits = countTermHits(candidate.path, qt);
      const contentHits = countTermHits(candidate.content.slice(0, 600), qt);
      let signal = sectionHits * 6 + titleHits * 4 + pathHits * 3 + contentHits * 2;
      signal += entityPathTitleBonus(
        candidate.title ?? "",
        candidate.section ?? "",
        candidate.path,
        entities
      );
      if (sectionHits > 0 && contentHits > 0)
        signal += 3;
      if (structureIntent && genericStructureHintScore(`${candidate.section ?? ""}
${candidate.title}`) > 0) {
        signal += 4;
      }
      const hitCount = docHitCount.get(candidate.path) ?? 0;
      if (hitCount > 1) {
        signal += Math.min(hitCount * 1.5, 6);
      }
      signal += preferredCandidateBonus(candidate, planHints);
      return signal;
    };
    const signalDiff = scoreCandidate(b) - scoreCandidate(a);
    if (signalDiff !== 0)
      return signalDiff;
    if (b.score !== a.score)
      return b.score - a.score;
    return a.path.localeCompare(b.path);
  });
  return ordered.slice(0, topK);
}
async function searchInternal(query, storage2, options) {
  const topK = options?.topK ?? 10;
  const trace = options?.traceSteps;
  const traceState = options?.traceState;
  const allowedDocumentIds = options?.allowedDocumentIds;
  if (isOutOfDomainQuery(query, options?.planHints)) {
    pushTraceStep(trace, {
      step: "search_fts",
      layer: "L3",
      action: "skipped_out_of_domain",
      durationMs: 0,
      outputCount: 0
    });
    pushTraceStep(trace, {
      step: "assemble_results",
      action: "empty",
      durationMs: 0,
      outputCount: 0
    });
    return {
      query,
      strategy: "evidence_first",
      candidates: [],
      evidence: []
    };
  }
  const strategy = options?.strategy ?? planQuery(query);
  const entryLayer = options?.entryLayer ?? defaultEntryLayerForStrategy(strategy);
  if (strategy === "structure_first") {
    let t02 = performance.now();
    const { chunks: ftsChunks2, rankById: rankById2 } = getEvidenceChunksForQuery(
      query,
      storage2,
      topK,
      allowedDocumentIds,
      options?.planHints
    );
    pushTraceStep(trace, {
      step: "search_fts",
      layer: "L3",
      action: "fts_evidence",
      durationMs: performance.now() - t02,
      outputCount: ftsChunks2.length
    });
    t02 = performance.now();
    const structChunks2 = chunksFromStructurePath(
      query,
      storage2,
      topK,
      allowedDocumentIds
    );
    pushTraceStep(trace, {
      step: "search_structure",
      layer: "L1",
      action: "section_title_tokens",
      durationMs: performance.now() - t02,
      outputCount: structChunks2.length
    });
    t02 = performance.now();
    const vectorChunks2 = await getVectorChunks(
      query,
      storage2,
      Math.max(topK * 8, 40),
      allowedDocumentIds
    );
    pushTraceStep(trace, {
      step: "search_vector",
      layer: "L3",
      action: "vector_knn",
      durationMs: performance.now() - t02,
      outputCount: vectorChunks2.length
    });
    const merged2 = mergeAvailableChunks(
      ftsChunks2,
      structChunks2,
      vectorChunks2,
      entryLayer === "L3"
    );
    if (traceState && ftsChunks2.length === 0 && structChunks2.length === 0 && vectorChunks2.length > 0 && merged2.chunks.length > 0) {
      traceState.fallbackUsed = true;
    }
    if (merged2.chunks.length === 0) {
      pushTraceStep(trace, {
        step: "assemble_results",
        layer: entryLayer,
        action: "merge_rank_finalize",
        durationMs: 0,
        outputCount: 0,
        inputCount: 0
      });
      return {
        query,
        strategy: "structure_first",
        candidates: [],
        evidence: []
      };
    }
    t02 = performance.now();
    const { candidates, evidence: evidence2 } = assembleFromChunks(merged2.chunks, storage2, topK, merged2.sourceMap);
    const ordered2 = finalizeCandidateOrder(
      query,
      candidates.map((c, i) => ({
        ...c,
        score: rankById2.get(c.id) != null ? -rankById2.get(c.id) : 500 - i
      })),
      topK,
      options?.planHints
    );
    pushTraceStep(trace, {
      step: "assemble_results",
      layer: entryLayer,
      action: "merge_rank_finalize",
      durationMs: performance.now() - t02,
      outputCount: ordered2.length,
      inputCount: merged2.chunks.length
    });
    return { query, strategy: "structure_first", candidates: ordered2, evidence: evidence2 };
  }
  let t0 = performance.now();
  const { chunks: ftsChunks, rankById } = getEvidenceChunksForQuery(
    query,
    storage2,
    topK,
    allowedDocumentIds,
    options?.planHints
  );
  pushTraceStep(trace, {
    step: "search_fts",
    layer: "L3",
    action: "fts_evidence",
    durationMs: performance.now() - t0,
    outputCount: ftsChunks.length
  });
  let structChunks = [];
  if (entryLayer === "L3") {
    pushTraceStep(trace, {
      step: "search_structure",
      layer: "L1",
      action: "skipped",
      durationMs: 0,
      outputCount: 0,
      reason: "entry_layer_L3"
    });
  } else {
    t0 = performance.now();
    structChunks = chunksFromStructurePath(
      query,
      storage2,
      topK,
      allowedDocumentIds
    );
    pushTraceStep(trace, {
      step: "search_structure",
      layer: "L1",
      action: "section_title_tokens",
      durationMs: performance.now() - t0,
      outputCount: structChunks.length
    });
  }
  t0 = performance.now();
  const vectorChunks = await getVectorChunks(
    query,
    storage2,
    Math.max(topK * 8, 40),
    allowedDocumentIds
  );
  pushTraceStep(trace, {
    step: "search_vector",
    layer: "L3",
    action: "vector_knn",
    durationMs: performance.now() - t0,
    outputCount: vectorChunks.length
  });
  const merged = mergeAvailableChunks(
    ftsChunks,
    structChunks,
    vectorChunks,
    entryLayer !== "L0"
  );
  if (traceState && ftsChunks.length === 0 && structChunks.length === 0 && vectorChunks.length > 0 && merged.chunks.length > 0) {
    traceState.fallbackUsed = true;
  }
  if (merged.chunks.length === 0) {
    pushTraceStep(trace, {
      step: "assemble_results",
      layer: entryLayer,
      action: "merge_rank_finalize",
      durationMs: 0,
      outputCount: 0,
      inputCount: 0
    });
    return {
      query,
      strategy: "evidence_first",
      candidates: [],
      evidence: []
    };
  }
  t0 = performance.now();
  const ev = assembleFromChunks(merged.chunks, storage2, topK, merged.sourceMap);
  const ordered = finalizeCandidateOrder(
    query,
    ev.candidates.map((c, i) => ({
      ...c,
      score: rankById.get(c.id) != null ? -rankById.get(c.id) : 1e3 - i
    })),
    topK,
    options?.planHints
  );
  pushTraceStep(trace, {
    step: "assemble_results",
    layer: entryLayer,
    action: "merge_rank_finalize",
    durationMs: performance.now() - t0,
    outputCount: ordered.length,
    inputCount: merged.chunks.length
  });
  return {
    query,
    strategy: "evidence_first",
    candidates: ordered,
    evidence: ev.evidence
  };
}
async function search(queryOrInput, storage2, options) {
  const isSearchInput = (x) => typeof x === "object" && x !== null && "query" in x;
  if (isSearchInput(queryOrInput)) {
    const input = queryOrInput;
    const applied = applyPlanHints(input);
    const plan = buildRetrievalPlanFromApplied(applied, "default_planner");
    const normalized = normalizeSearchInput(
      applied.mergedInput,
      applied.effectiveQuery
    );
    const allowedDocumentIds = resolveScopedDocumentIds(storage2, normalized.scope);
    let result = await searchInternal(normalized.query, storage2, {
      topK: normalized.topK,
      strategy: normalized.strategy,
      entryLayer: normalized.entryLayer,
      allowedDocumentIds,
      planHints: applied.mergedInput.planHints
    });
    if (normalized.scope && hasScope(normalized.scope)) {
      result = filterByScope(result, storage2, normalized.scope);
    }
    result = applyBudget(result, normalized.budget);
    const status = getKnowledgeStatus(storage2);
    const tagsSupported = typeof storage2.getDocumentsByTagSet === "function";
    const meta = {
      strategy: result.strategy,
      entryLayer: normalized.entryLayer,
      degraded: status.degraded,
      scopeApplied: normalized.scope != null && hasScope(normalized.scope) && scopeActuallyApplied(normalized.scope, tagsSupported)
    };
    return { ...result, meta, plan };
  }
  return searchInternal(queryOrInput, storage2, options);
}

// tests/knowledge_reference/reference_harness.ts
var document = {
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
  parseErrorSummary: null
};
var section = {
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
  createdAt: "2025-01-01T00:00:00.000Z"
};
var evidence = {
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
  createdAt: "2025-01-01T00:00:00.000Z"
};
function createStorage(withBuildRun) {
  return {
    getLatestBuildRun: () => withBuildRun ? {
      id: "synthetic-run-1",
      sourceSpecJson: JSON.stringify({
        type: "local_dir",
        path: "synthetic/reference"
      }),
      startedAt: "2025-01-01T00:00:00.000Z",
      finishedAt: "2025-01-01T00:00:01.000Z",
      status: "success",
      documentCount: 1,
      sectionCount: 1,
      evidenceCount: 1,
      parseFailedCount: 0,
      skippedCount: 0,
      durationMs: 1e3,
      degraded: false,
      errorSummary: null,
      createdAt: "2025-01-01T00:00:00.000Z"
    } : null,
    aggregateCounts: () => withBuildRun ? { documents: 1, sections: 1, evidence: 1 } : { documents: 0, sections: 0, evidence: 0 },
    hasEmbeddingData: () => false,
    hasVectorIndex: () => false,
    countEmbeddedChunks: () => 0,
    searchEvidenceFts: () => [{ evidence_id: evidence.id, rank: 0 }],
    getEvidenceChunksByIds: (ids) => ids.includes(evidence.id) ? [evidence] : [],
    getSectionsByIds: (ids) => ids.includes(section.id) ? [section] : [],
    getDocumentsByIds: (ids) => ids.includes(document.id) ? [document] : [],
    getEvidenceChunksForSection: (sectionId) => sectionId === section.id ? [evidence] : [],
    getEvidenceChunksForSectionSubtree: (sectionId) => sectionId === section.id ? [evidence] : [],
    getAllDocuments: () => [document],
    getDocumentsByPaths: () => [document],
    getDocumentsByTagSet: () => [document],
    searchSectionsByTitleTokens: () => [],
    getEvidenceChunksBySectionIds: () => [],
    searchVectorKnn: () => []
  };
}
var planInputs = {
  map: {
    query: "synthetic \u5305\u542B\u54EA\u4E9B\u6A21\u5757",
    execution: { mode: "map" }
  },
  lookup: {
    query: "synthetic \u72B6\u6001\u662F\u4EC0\u4E48",
    execution: { mode: "lookup" }
  },
  read: {
    query: "\u5982\u4F55\u9605\u8BFB synthetic \u8BBE\u8BA1",
    execution: { mode: "read" }
  },
  explore: {
    query: "\u6BD4\u8F83\u4E24\u4E2A synthetic \u65B9\u6848",
    execution: { mode: "explore" }
  },
  hinted: {
    query: "synthetic \u539F\u59CB\u95EE\u9898",
    planHints: {
      rewrittenQuery: "synthetic alpha",
      queryAliases: ["synthetic alias"],
      intent: { questionType: "fact" },
      scope: {
        paths: ["synthetic/reference.md"],
        tags: ["synthetic"],
        docTypes: ["markdown"]
      },
      execution: {
        mode: "lookup",
        strategy: "evidence_first",
        entryLayer: "L3",
        allowFallback: false
      },
      budget: { maxCandidates: 3, maxEvidenceChunks: 6 },
      filters: {
        mustInclude: ["alpha"],
        shouldInclude: ["synthetic"],
        exclude: ["excluded"]
      },
      hints: {
        preferredDocuments: ["Synthetic Reference"],
        preferredSections: ["Synthetic Overview"],
        resultStyle: "compact"
      },
      domain: { decision: "in_domain", reason: "synthetic fixture" },
      meta: { plannedBy: "skill", skillName: "synthetic-skill" }
    }
  }
};
var storage = createStorage(true);
var retrievalResult = await search(
  {
    query: "synthetic alpha",
    execution: {
      mode: "lookup",
      strategy: "evidence_first",
      entryLayer: "L3"
    },
    budget: { maxCandidates: 3, maxEvidenceChunks: 6 }
  },
  storage
);
var outOfDomainResult = await search(
  {
    query: "synthetic out of domain",
    execution: { mode: "lookup" },
    planHints: {
      domain: { decision: "out_of_domain", reason: "synthetic fixture" },
      execution: { allowFallback: false }
    }
  },
  storage
);
var output = {
  schemaVersion: "knowledge-reference-runtime.v2",
  sourceCommit: "59b8b513bb40909e214b2f47758d99336dcaca7b",
  implementation: {
    functions: ["buildRetrievalPlan", "getKnowledgeStatus", "search"],
    runtime: "bundled-from-pinned-typescript"
  },
  syntheticInputs: {
    planInputs,
    sourceSpecs: [
      {
        type: "local_dir",
        path: "synthetic/reference",
        include: ["**/*.md"],
        exclude: ["**/excluded/**"]
      },
      { type: "local_file", path: "synthetic/reference.md" },
      { type: "honghu", knowledgeBase: "synthetic-kb" },
      { type: "feishu", spaceId: "synthetic-space" },
      { type: "feishu_drive", folderToken: "synthetic-folder" }
    ]
  },
  retrievalPlans: Object.fromEntries(
    Object.entries(planInputs).map(([name, input]) => [
      name,
      buildRetrievalPlan(input)
    ])
  ),
  knowledgeStatusIdle: getKnowledgeStatus(createStorage(false)),
  knowledgeStatusSuccess: getKnowledgeStatus(storage),
  retrievalResult,
  outOfDomainResult
};
process.stdout.write(`${JSON.stringify(output, null, 2)}
`);
