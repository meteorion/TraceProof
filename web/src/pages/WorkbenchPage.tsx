/**
 * 生成工作台（MS3 / G3-7 / T3-9）。
 *
 * 覆盖 `docs/contracts/ms3-api-contract.md` §3–§5：
 * 1. 来源 → `POST /api/generate/decompose` 拆解候选卡 + 确认点（可关联 task_id）
 * 2. 确认点逐条 adopt / merge / ignore / edit；`POST .../batch-adopt` 整批采用并展示 skipped 原因
 * 3. 候选池（adopted 代表卡，可选含 merged）→ 候选生成 CaseSpec 草稿
 * 4. CaseSpec 草稿编辑（元信息 / origin / citation / steps / assertions / 空断言提示）→ 保存（POST /specs 或 PUT /draft）
 *    → 版本列表 + 阶段条（draft / reviewed / compiled / dry-run / active，含 stale / 状态 / 版本 diff）
 *    → 评审（approve / reject，comment 必填）→ 编译 → dry-run（attempts / flaky / needs_revision）→ 入库 → 回滚
 * 5. 关联任务状态（waiting_human / succeeded / failed + error 详情）
 *
 * mock：右上角开关或 URL `?mock=1`（强制开）/ `?mock=0`（强制关），本地 `?mock=1` 见 `api/generation.ts`。
 * 所有请求经 `api/generation.ts`，字段与 `backend/traceproof/core/contracts/ms3.py` 对齐。
 */

import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import { readApiError } from '../api/projects'
import type { ApiErrorInfo } from '../api/projects'
import { useProject } from '../context/ProjectContext'
import {
  ASSERTION_KINDS,
  AUTHORITY_LEVELS,
  CASE_PRIORITIES,
  COMPARATORS,
  MOCK_SCENARIOS,
  SCENARIO_TYPES,
  SOURCE_TYPES,
  batchAdoptCandidates,
  commitSpecVersion,
  compileSpecVersion,
  createSpecDraft,
  decompose,
  diffSpecVersions,
  dryRunSpecVersion,
  getCandidatePool,
  getMockScenario,
  getSpecVersion,
  getTask,
  isMockEnabled,
  listCandidates,
  listConfirmationPoints,
  listSpecs,
  listSpecVersions,
  listWorkbenchSources,
  resetMockState,
  resolveConfirmationPoint,
  reviewSpecVersion,
  rollbackSpec,
  setMockEnabled,
  setMockScenario,
  updateSpecDraft,
} from '../api/generation'
import type {
  Assertion,
  AssertionKind,
  AuthorityLevel,
  BatchAdoptResponse,
  CandidateEdit,
  CandidateOut,
  CandidateStatus,
  CandidateStep,
  CasePriority,
  CaseSpec,
  CaseStatus,
  Citation,
  CommitResponse,
  Comparator,
  CompileResponse,
  ConfirmationAction,
  ConfirmationPointOut,
  DryRunResponse,
  ExpectedBasis,
  GenerationEntry,
  JsonRecord,
  MockScenario,
  ReviewAction,
  ReviewStatus,
  RollbackResponse,
  ScenarioType,
  SourceType,
  SpecDiffResponse,
  SpecVersionOut,
  TaskDetail,
} from '../api/generation'
import { useToast } from '../components/Toast'
import { WorkbenchTaskBoard } from './WorkbenchTaskBoard'
import {
  AiPreReviewPanel,
  CompileArtifactsPanel,
  ExploreTrajectoryPanel,
  TaskStagePanel,
} from './WorkbenchTaskDetail'
import '../styles/workbench.css'

// ---------------------------------------------------------------- 常量 / 工具

const PROJECT_ID_RE = /^[a-z][a-z0-9_-]{1,39}$/
const TASK_ID_RE = /^TASK-\d{6}-\d{3}$/
const CASE_ID_RE = /^TC-[A-Z0-9][A-Z0-9-]{2,}$/
const STEP_KEY_RE = /^s\d+$/
const ASSERTION_KEY_RE = /^a\d+$/
/** 任务处于执行中状态时轮询任务详情；终态与 waiting_human 不轮询（无后台进展可等）。 */
const TASK_POLL_STATUSES = new Set(['pending_execution', 'queued', 'running'])
const TASK_POLL_INTERVAL_MS = 3000

const SCENARIO_LABELS: Record<ScenarioType, string> = {
  normal: '正常主流程',
  boundary: '边界',
  state: '状态',
  combination: '组合',
  validation: '校验',
  exception: '异常',
  permission: '权限',
  data_state: '数据状态',
  idempotency: '幂等',
  session: '会话',
  display: '展示',
  a11y: '无障碍',
}

const CANDIDATE_STATUS_LABEL: Record<CandidateStatus, string> = {
  proposed: '待确认',
  adopted: '已采用',
  merged: '已合并',
  ignored: '已忽略',
}

const ACTION_LABEL: Record<ConfirmationAction, string> = {
  adopt: '采用',
  merge: '合并',
  ignore: '忽略',
  edit: '编辑',
}

const BATCH_SKIP_LABEL: Record<string, string> = {
  ignored: '已忽略，不可再采用',
  expected_edited: '已手工编辑 expected，需人工确认',
  already_decided: '已决策（adopted / merged）',
  multi_match: '多处匹配（多锚点 / 多 AC / 多来源），需逐条确认',
  conflict: '与同组候选或已覆盖场景冲突',
}

const STAGE_LABEL: Record<string, string> = {
  compile: '编译（compile）',
  dry_run: 'dry-run',
  commit: '入库（commit）',
}

const TASK_STATUS_LABEL: Record<string, string> = {
  draft: '草稿',
  pending_execution: '待执行',
  waiting_human: '等待人工',
  queued: '排队中',
  running: '运行中',
  succeeded: '已完成',
  failed: '失败',
  cancelled: '已取消',
  archived: '已归档',
}

function candidateStatusBadge(status: CandidateStatus): string {
  switch (status) {
    case 'adopted':
      return 'b-pass'
    case 'merged':
      return 'b-brand'
    case 'ignored':
      return 'b-draft'
    default:
      return 'b-info'
  }
}

function versionStatusBadge(status: CaseStatus): string {
  switch (status) {
    case 'active':
      return 'b-pass'
    case 'reviewed':
      return 'b-info'
    case 'deprecated':
      return 'b-cv'
    default:
      return 'b-draft'
  }
}

function reviewBadge(status: ReviewStatus): string {
  switch (status) {
    case 'approved':
      return 'b-pass'
    case 'rejected':
      return 'b-fail'
    default:
      return 'b-draft'
  }
}

function runOutcomeBadge(outcome: string): string {
  if (outcome === 'passed') return 'b-pass'
  if (outcome === 'failed') return 'b-fail'
  return 'b-cv'
}

function changeBadge(change: SpecDiffResponse['changes'][number]['change']): string {
  if (change === 'added') return 'b-pass'
  if (change === 'removed') return 'b-fail'
  return 'b-cv'
}

function taskStatusBadge(status: string): string {
  switch (status) {
    case 'succeeded':
      return 'b-pass'
    case 'failed':
    case 'cancelled':
      return 'b-fail'
    case 'waiting_human':
      return 'b-cv'
    case 'running':
    case 'queued':
      return 'b-info'
    default:
      return 'b-draft'
  }
}

function fmtTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function shortHash(value: string | null | undefined, length = 10): string {
  if (!value) return '—'
  return value.length <= length ? value : `${value.slice(0, length)}…`
}

function jsonPretty(value: unknown): string {
  if (value === null || value === undefined) return 'null'
  try {
    return JSON.stringify(value, null, 2) ?? String(value)
  } catch {
    return String(value)
  }
}

function compactJson(value: unknown): string {
  if (value === null || value === undefined) return 'null'
  try {
    const text = JSON.stringify(value)
    if (text === undefined) return String(value)
    return text.length > 72 ? `${text.slice(0, 72)}…` : text
  } catch {
    return String(value)
  }
}

function fmtExpected(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string') return value
  return JSON.stringify(value)
}

function isBlankValue(value: unknown): boolean {
  if (value === null || value === undefined) return true
  if (typeof value === 'string') return value.trim() === ''
  if (Array.isArray(value)) return value.length === 0
  if (typeof value === 'object') return Object.keys(value as object).length === 0
  return false
}

function specKey(caseId: string, version: number): string {
  return `${caseId}@v${version}`
}

function toOptionalInt(text: string): number | null | 'invalid' {
  const trimmed = text.trim()
  if (trimmed === '') return null
  if (!/^\d+$/.test(trimmed)) return 'invalid'
  const value = Number(trimmed)
  if (!Number.isFinite(value) || value < 1) return 'invalid'
  return value
}

// ---------------------------------------------------------------- 草稿 / 候选编辑模型

interface StepDraft {
  key: string
  action: string
  target: string
  input: string
}

interface AssertionDraft {
  key: string
  kind: AssertionKind
  target: string
  stepKey: string
  comparator: Comparator
  expected: string
  basis: ExpectedBasis
  confirmedBy: string
  citSection: string
  citLineStart: string
  citLineEnd: string
  citQuote: string
}

interface DraftModel {
  isNew: boolean
  baseStatus: CaseStatus | null
  caseId: string
  version: number
  title: string
  priority: CasePriority
  scenarioType: ScenarioType
  authority: AuthorityLevel
  journey: string
  tags: string
  notes: string
  sourceType: SourceType
  originSourceId: string
  originNote: string
  originSection: string
  originLineStart: string
  originLineEnd: string
  originQuote: string
  preconditions: string
  data: string
  steps: StepDraft[]
  assertions: AssertionDraft[]
  createdBy: string
  createdAt: string
}

interface CandidateEditModel {
  title: string
  scenarioType: ScenarioType
  preconditions: string
  stepsJson: string
  dataJson: string
  suggestedExpected: string
}

function expectedToText(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  return JSON.stringify(value)
}

function textToExpected(text: string): unknown {
  const trimmed = text.trim()
  if (trimmed === '') return null
  try {
    const parsed: unknown = JSON.parse(trimmed)
    if (parsed === null) return trimmed
    return parsed
  } catch {
    return trimmed
  }
}

function parseJsonObjectText(text: string): { value: JsonRecord | null; error: string | null } {
  const trimmed = text.trim()
  if (trimmed === '') return { value: {}, error: null }
  try {
    const parsed: unknown = JSON.parse(trimmed)
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
      return { value: null, error: '必须是 JSON 对象（{...}）' }
    }
    return { value: parsed as JsonRecord, error: null }
  } catch (error) {
    return { value: null, error: `JSON 无法解析：${error instanceof Error ? error.message : String(error)}` }
  }
}

function assertionDraftFrom(assertion: Assertion): AssertionDraft {
  const citation = assertion.citation ?? null
  return {
    key: assertion.key,
    kind: assertion.kind,
    target: assertion.target,
    stepKey: assertion.step_key ?? '',
    comparator: assertion.comparator,
    expected: expectedToText(assertion.expected),
    basis: assertion.basis ?? 'human_confirmed',
    confirmedBy: assertion.confirmed_by ?? '',
    citSection: citation?.section ?? '',
    citLineStart: citation?.line_start != null ? String(citation.line_start) : '',
    citLineEnd: citation?.line_end != null ? String(citation.line_end) : '',
    citQuote: citation?.quote ?? '',
  }
}

function draftFromSpec(
  spec: CaseSpec,
  opts: { isNew: boolean; baseStatus: CaseStatus | null; baseVersion: number },
): DraftModel {
  const origin = spec.origin
  const citation = origin?.citation ?? null
  return {
    isNew: opts.isNew,
    baseStatus: opts.baseStatus,
    caseId: spec.case_id,
    version: opts.baseVersion || spec.version || 1,
    title: spec.title,
    priority: spec.priority,
    scenarioType: spec.scenario_type,
    authority: spec.authority,
    journey: spec.journey ?? '',
    tags: (spec.tags ?? []).join(', '),
    notes: spec.notes ?? '',
    sourceType: origin?.source_type ?? 'prd',
    originSourceId: origin?.source_id ?? '',
    originNote: origin?.note ?? '',
    originSection: citation?.section ?? '',
    originLineStart: citation?.line_start != null ? String(citation.line_start) : '',
    originLineEnd: citation?.line_end != null ? String(citation.line_end) : '',
    originQuote: citation?.quote ?? '',
    preconditions: (spec.preconditions ?? []).join('\n'),
    data: JSON.stringify(spec.data ?? {}, null, 2),
    steps: (spec.steps ?? []).map((step) => ({
      key: step.key,
      action: step.action,
      target: step.target ?? '',
      input: JSON.stringify(step.input ?? {}, null, 2),
    })),
    assertions: (spec.assertions ?? []).map(assertionDraftFrom),
    createdBy: spec.created_by || 'local',
    createdAt: spec.created_at || new Date().toISOString(),
  }
}

function blankDraft(actor: string): DraftModel {
  return {
    isNew: true,
    baseStatus: null,
    caseId: 'TC-NEW-01',
    version: 1,
    title: '',
    priority: 'P1',
    scenarioType: 'normal',
    authority: 'L2',
    journey: '',
    tags: '',
    notes: '',
    sourceType: 'prd',
    originSourceId: '',
    originNote: '',
    originSection: '',
    originLineStart: '',
    originLineEnd: '',
    originQuote: '',
    preconditions: '',
    data: '{}',
    steps: [{ key: 's1', action: '', target: '', input: '{}' }],
    assertions: [
      {
        key: 'a1',
        kind: 'ui_text',
        target: '',
        stepKey: 's1',
        comparator: 'eq',
        expected: '',
        basis: 'human_confirmed',
        confirmedBy: actor,
        citSection: '',
        citLineStart: '',
        citLineEnd: '',
        citQuote: '',
      },
    ],
    createdBy: actor,
    createdAt: new Date().toISOString(),
  }
}

function candidateToSpec(candidate: CandidateOut, actor: string): CaseSpec {
  const steps: CandidateStep[] = candidate.steps.length
    ? candidate.steps.map((step) => ({
        action: step.action,
        target: step.target ?? null,
        input: step.input ?? {},
      }))
    : [{ action: candidate.title, target: null, input: {} }]
  const hasExpected = !isBlankValue(candidate.suggested_expected)
  const citation = candidate.citation ?? null
  const basis: ExpectedBasis =
    candidate.expected_basis === 'l1_source' && citation ? 'l1_source' : 'human_confirmed'
  const caseSteps = steps.map((step, index) => ({
    key: `s${index + 1}`,
    action: step.action,
    target: step.target ?? null,
    input: step.input ?? {},
  }))
  const lastStepKey = caseSteps[caseSteps.length - 1].key
  const assertion: Assertion = hasExpected
    ? {
        key: 'a1',
        kind: 'ui_text',
        target: candidate.title,
        step_key: lastStepKey,
        comparator: 'eq',
        expected: candidate.suggested_expected,
        basis,
        citation: basis === 'l1_source' ? citation : null,
        confirmed_by: basis === 'human_confirmed' ? actor : null,
      }
    : {
        key: 'a1',
        kind: 'ui_text',
        target: candidate.title,
        step_key: lastStepKey,
        comparator: 'eq',
        expected: null,
        basis: null,
        citation: null,
        confirmed_by: null,
      }
  return {
    case_id: `TC-${candidate.id}`,
    version: 1,
    status: 'draft',
    title: candidate.title,
    priority: 'P1',
    scenario_type: candidate.scenario_type,
    authority: candidate.authority_level,
    origin: {
      source_type: candidate.source_type,
      source_id: candidate.source_id,
      citation,
      note: `由候选 ${candidate.id} 生成（${candidate.authority_level}）`,
    },
    tags: [],
    journey: null,
    preconditions: [...candidate.preconditions],
    data: JSON.parse(JSON.stringify(candidate.data ?? {})) as JsonRecord,
    steps: caseSteps,
    assertions: [assertion],
    notes: null,
    created_at: new Date().toISOString(),
    created_by: actor,
  }
}

function buildSpecFromDraft(draft: DraftModel, actor: string): { spec: CaseSpec | null; errors: string[] } {
  const errors: string[] = []
  const caseId = draft.caseId.trim()
  if (!CASE_ID_RE.test(caseId)) {
    errors.push('case_id 需形如 TC-0142 / TC-SAMPLE-01（TC- 后至少 2 位大写字母/数字/连字符）')
  }
  if (!draft.title.trim()) errors.push('title 不能为空')
  const dataParse = parseJsonObjectText(draft.data)
  if (dataParse.error) errors.push(`data：${dataParse.error}`)

  const parsedSteps: { key: string; action: string; target: string | null; input: JsonRecord }[] = []
  const stepKeys = new Set<string>()
  if (draft.steps.length === 0) errors.push('steps 至少需要 1 个步骤')
  draft.steps.forEach((step, index) => {
    const key = step.key.trim()
    const action = step.action.trim()
    if (!STEP_KEY_RE.test(key)) errors.push(`steps[${index}].key 需形如 s1：${step.key || '（空）'}`)
    if (stepKeys.has(key)) errors.push(`steps[${index}].key 重复：${key}`)
    stepKeys.add(key)
    if (!action) errors.push(`steps[${index}].action 不能为空`)
    const inputParse = parseJsonObjectText(step.input)
    if (inputParse.error) errors.push(`steps[${index}].input：${inputParse.error}`)
    const target = step.target.trim()
    parsedSteps.push({ key, action, target: target === '' ? null : target, input: inputParse.value ?? {} })
  })

  const originLineStart = toOptionalInt(draft.originLineStart)
  const originLineEnd = toOptionalInt(draft.originLineEnd)
  const originSection = draft.originSection.trim()
  const originQuote = draft.originQuote.trim()
  const originSourceId = draft.originSourceId.trim()
  if (originLineStart === 'invalid') errors.push('citation.line_start 必须是不小于 1 的整数')
  if (originLineEnd === 'invalid') errors.push('citation.line_end 必须是不小于 1 的整数')
  const originLS = originLineStart === 'invalid' ? null : originLineStart
  const originLE = originLineEnd === 'invalid' ? null : originLineEnd
  if (originLS !== null && originLE !== null && originLE < originLS) {
    errors.push('citation.line_end 不得小于 line_start')
  }
  const hasOriginCitation = Boolean(
    originQuote || originSection || originLS !== null || originLE !== null || draft.originSourceId.trim(),
  )
  let originCitation: Citation | null = null
  if (hasOriginCitation) {
    if (!originQuote) errors.push('citation 存在时必须填写 quote（原文原句）')
    if (!originSourceId) errors.push('citation 存在时必须填写 origin.source_id')
    originCitation = {
      source_type: draft.sourceType,
      source_id: originSourceId,
      section: originSection || null,
      line_start: originLS,
      line_end: originLE,
      quote: originQuote,
    }
  }
  if (draft.sourceType === 'prd' && !originCitation) {
    errors.push('PRD 来源必须带 origin citation（section / 行号 / quote）')
  }

  const assertions: Assertion[] = []
  const assertionKeys = new Set<string>()
  draft.assertions.forEach((item, index) => {
    const key = item.key.trim()
    if (!ASSERTION_KEY_RE.test(key)) errors.push(`assertions[${index}].key 需形如 a1：${item.key || '（空）'}`)
    if (assertionKeys.has(key)) errors.push(`assertions[${index}].key 重复：${key}`)
    assertionKeys.add(key)
    const target = item.target.trim()
    if (!target) errors.push(`assertions[${index}].target 不能为空`)
    const stepKey = item.stepKey.trim()
    if (stepKey && !stepKeys.has(stepKey)) {
      errors.push(`assertions[${index}].step_key 引用了不存在的步骤：${stepKey}`)
    }
    const expected = textToExpected(item.expected)
    if (expected === null) {
      assertions.push({
        key,
        kind: item.kind,
        target,
        step_key: stepKey || null,
        comparator: item.comparator,
        expected: null,
        basis: null,
        citation: null,
        confirmed_by: null,
      })
      return
    }
    if (item.basis === 'l1_source') {
      const quote = item.citQuote.trim() || originQuote
      const section = item.citSection.trim() || originSection
      const useOriginLines = item.citLineStart.trim() === '' && item.citLineEnd.trim() === ''
      const ls = toOptionalInt(item.citLineStart)
      const le = toOptionalInt(item.citLineEnd)
      if (ls === 'invalid') errors.push(`assertions[${index}].citation.line_start 必须是不小于 1 的整数`)
      if (le === 'invalid') errors.push(`assertions[${index}].citation.line_end 必须是不小于 1 的整数`)
      const lineStart = useOriginLines ? originLS : ls === 'invalid' ? null : ls
      const lineEnd = useOriginLines ? originLE : le === 'invalid' ? null : le
      if (lineStart !== null && lineEnd !== null && lineEnd < lineStart) {
        errors.push(`assertions[${index}].citation.line_end 不得小于 line_start`)
      }
      if (!quote) errors.push(`断言 ${key}（l1_source）缺少 citation.quote（且 origin citation 为空）`)
      if (!originSourceId) errors.push(`断言 ${key}（l1_source）缺少 citation.source_id（请填写 origin.source_id）`)
      assertions.push({
        key,
        kind: item.kind,
        target,
        step_key: stepKey || null,
        comparator: item.comparator,
        expected,
        basis: 'l1_source',
        citation: {
          source_type: draft.sourceType,
          source_id: originSourceId,
          section: section || null,
          line_start: lineStart,
          line_end: lineEnd,
          quote,
        },
        confirmed_by: null,
      })
      return
    }
    const confirmedBy = item.confirmedBy.trim()
    if (!confirmedBy) errors.push(`断言 ${key}（human_confirmed）缺少 confirmed_by`)
    assertions.push({
      key,
      kind: item.kind,
      target,
      step_key: stepKey || null,
      comparator: item.comparator,
      expected,
      basis: 'human_confirmed',
      citation: null,
      confirmed_by: confirmedBy || null,
    })
  })

  const tags = Array.from(
    new Set(
      draft.tags
        .split(/[,，]/)
        .map((tag) => tag.trim())
        .filter(Boolean),
    ),
  )
  const preconditions = draft.preconditions
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
  const journey = draft.journey.trim()

  if (errors.length > 0) return { spec: null, errors }

  const version = draft.isNew ? 1 : draft.baseStatus === 'draft' ? draft.version : draft.version + 1
  const spec: CaseSpec = {
    case_id: caseId,
    version,
    status: 'draft',
    title: draft.title.trim(),
    priority: draft.priority,
    scenario_type: draft.scenarioType,
    authority: draft.authority,
    origin: {
      source_type: draft.sourceType,
      source_id: originSourceId || null,
      citation: originCitation,
      note: draft.originNote.trim() || null,
    },
    tags,
    journey: journey || null,
    preconditions,
    data: dataParse.value ?? {},
    steps: parsedSteps.map((step) => ({
      key: step.key,
      action: step.action,
      target: step.target,
      input: step.input,
    })),
    assertions,
    notes: draft.notes.trim() || null,
    created_at: draft.createdAt || new Date().toISOString(),
    created_by: draft.createdBy || actor,
  }
  return { spec, errors: [] }
}

function buildCandidateEdit(model: CandidateEditModel): { edited: CandidateEdit | null; errors: string[] } {
  const errors: string[] = []
  const title = model.title.trim()
  if (!title) errors.push('title 不能为空')
  if (title.length > 200) errors.push('title 不能超过 200 字符')
  let steps: CandidateStep[] | null = null
  try {
    const parsed: unknown = JSON.parse(model.stepsJson)
    if (!Array.isArray(parsed)) {
      errors.push('steps 必须是 JSON 数组（每项含 action / target / input）')
    } else {
      steps = parsed.map((item, index) => {
        const record = (item ?? {}) as Record<string, unknown>
        const action = typeof record.action === 'string' ? record.action.trim() : ''
        if (!action) errors.push(`steps[${index}].action 不能为空`)
        const target = typeof record.target === 'string' ? record.target.trim() : ''
        const input = record.input
        if (input !== undefined && input !== null && (typeof input !== 'object' || Array.isArray(input))) {
          errors.push(`steps[${index}].input 必须是 JSON 对象`)
        }
        return {
          action,
          target: target || null,
          input:
            input && typeof input === 'object' && !Array.isArray(input) ? (input as JsonRecord) : {},
        }
      })
      if (steps.length === 0) errors.push('steps 至少 1 个步骤')
    }
  } catch (error) {
    errors.push(`steps JSON 无法解析：${error instanceof Error ? error.message : String(error)}`)
  }
  const dataParse = parseJsonObjectText(model.dataJson)
  if (dataParse.error) errors.push(`data：${dataParse.error}`)
  const preconditions = model.preconditions
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
  if (errors.length > 0 || !steps || !dataParse.value) return { edited: null, errors }
  return {
    edited: {
      title,
      scenario_type: model.scenarioType,
      preconditions,
      steps,
      data: dataParse.value,
      suggested_expected: textToExpected(model.suggestedExpected),
    },
    errors: [],
  }
}

// ---------------------------------------------------------------- 数据加载 hook

interface AsyncState<T> {
  data: T | null
  loading: boolean
  error: ApiErrorInfo | null
}

interface AsyncDataOptions<T> {
  /** 请求完成后按返回数据判断是否继续轮询（例如任务仍处于执行中）。 */
  pollWhile?: (data: T) => boolean
  pollIntervalMs?: number
}

function useAsyncData<T>(
  loader: (signal: AbortSignal) => Promise<T>,
  deps: unknown[],
  enabled = true,
  options?: AsyncDataOptions<T>,
): AsyncState<T> & { reload: () => void } {
  const [state, setState] = useState<AsyncState<T>>({ data: null, loading: enabled, error: null })
  const [nonce, setNonce] = useState(0)
  const loaderRef = useRef(loader)
  loaderRef.current = loader
  const optionsRef = useRef(options)
  optionsRef.current = options

  useEffect(() => {
    if (!enabled) {
      setState({ data: null, loading: false, error: null })
      return
    }
    const controller = new AbortController()
    let disposed = false
    let timer: ReturnType<typeof setTimeout> | null = null

    // 上一次请求结束（成功 / 失败）后再排下一次，天然避免重叠请求。
    const run = () => {
      if (disposed) return
      loaderRef.current(controller.signal)
        .then((data) => {
          if (controller.signal.aborted || disposed) return
          setState({ data, loading: false, error: null })
          const currentOptions = optionsRef.current
          if (currentOptions?.pollWhile?.(data)) {
            timer = setTimeout(run, currentOptions.pollIntervalMs ?? 3000)
          }
        })
        .catch((error: unknown) => {
          if (controller.signal.aborted || disposed) return
          const info = readApiError(error)
          if (info.kind === 'aborted') return
          // 出错即停止轮询，避免对失败请求定时重放；用户可手动刷新。
          setState((prev) => ({ data: prev.data, loading: false, error: info }))
        })
    }

    setState((prev) => ({ data: prev.data, loading: true, error: null }))
    run()
    return () => {
      disposed = true
      if (timer !== null) clearTimeout(timer)
      controller.abort()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, enabled, nonce])

  const reload = () => setNonce((value) => value + 1)
  return { ...state, reload }
}

// ---------------------------------------------------------------- 展示小组件

type FeedbackKey =
  | 'decompose'
  | 'resolve'
  | 'batch'
  | 'save'
  | 'review'
  | 'compile'
  | 'dryRun'
  | 'commit'
  | 'rollback'
  | 'diff'

interface StageFeedback {
  tone: 'ok' | 'warn' | 'fail'
  text: string
  info?: ApiErrorInfo
  hint?: string
}

function FeedbackView({ value }: { value: StageFeedback | undefined }) {
  if (!value) return null
  const tone = value.tone
  return (
    <div className={`wb-feedback ${tone}`} role={tone === 'fail' ? 'alert' : 'status'}>
      <span className="wb-feedback-mark" aria-hidden="true">
        {tone === 'ok' ? '✓' : tone === 'warn' ? '!' : '×'}
      </span>
      <div className="wb-feedback-main">
        <div className="wb-feedback-title">{value.text}</div>
        {value.hint && <div className="wb-feedback-sub">{value.hint}</div>}
        {value.info && (
          <div className="wb-feedback-meta">
            <span className="tagx">code: {value.info.code}</span>
            {value.info.status > 0 && <span className="tagx">HTTP {value.info.status}</span>}
            {value.info.traceId && <span className="tagx">trace {value.info.traceId}</span>}
          </div>
        )}
        {value.info?.details !== undefined && value.info?.details !== null && (
          <pre className="wb-pre wb-pre-sm wb-feedback-details">{jsonPretty(value.info.details)}</pre>
        )}
      </div>
    </div>
  )
}

function QueryError({ info, onRetry }: { info: ApiErrorInfo | null; onRetry: () => void }) {
  if (!info) return null
  return (
    <div className="wb-feedback fail" role="alert">
      <span className="wb-feedback-mark" aria-hidden="true">
        ×
      </span>
      <div className="wb-feedback-main">
        <div className="wb-feedback-title">{info.message}</div>
        <div className="wb-feedback-meta">
          <span className="tagx">code: {info.code}</span>
          {info.status > 0 && <span className="tagx">HTTP {info.status}</span>}
          {info.kind === 'network' && <span className="tagx">无法连接控制进程</span>}
          <button type="button" className="btn mini" onClick={onRetry}>
            重试
          </button>
        </div>
      </div>
    </div>
  )
}

function CitationMini({ citation }: { citation: Citation }) {
  return (
    <div className="wb-cite">
      <div className="wb-quote">“{citation.quote}”</div>
      <div className="wb-cite-meta">
        <span className="tagx">
          {citation.source_type} · {citation.source_id}
        </span>
        {citation.section && <span className="tagx">{citation.section}</span>}
        {(citation.line_start != null || citation.line_end != null) && (
          <span className="tagx">
            L{citation.line_start ?? '?'}–{citation.line_end ?? '?'}
          </span>
        )}
      </div>
    </div>
  )
}

interface StageStep {
  key: string
  label: string
  state: 'done' | 'current' | 'todo' | 'fail' | 'warn'
  note: string
}

function StageBar({
  version,
  compile,
  dryRun,
  commit,
}: {
  version: SpecVersionOut
  compile: CompileResponse | undefined
  dryRun: DryRunResponse | undefined
  commit: CommitResponse | undefined
}) {
  const active = version.status === 'active'
  const deprecated = version.status === 'deprecated'
  const reviewed = version.review_status === 'approved'
  const rejected = version.review_status === 'rejected'
  const compiled = Boolean(compile) || active
  const dryPassed = dryRun ? dryRun.status === 'passed' : active
  const steps: StageStep[] = [
    {
      key: 'draft',
      label: '草稿 draft',
      state: 'done',
      note: `${version.spec.status} · v${version.version}`,
    },
    {
      key: 'reviewed',
      label: '评审 reviewed',
      state: reviewed ? 'done' : rejected ? 'fail' : 'current',
      note: reviewed ? 'approved' : rejected ? 'rejected（待修订）' : 'pending',
    },
    {
      key: 'compiled',
      label: '编译 compiled',
      state: compiled ? 'done' : reviewed ? 'current' : 'todo',
      note: compile
        ? compile.status === 'already_compiled'
          ? 'already_compiled'
          : 'compiled'
        : active
          ? '已入库（隐含）'
          : '未编译',
    },
    {
      key: 'dry-run',
      label: 'dry-run',
      state: dryRun ? (dryPassed ? 'done' : 'fail') : active ? 'done' : compiled ? 'current' : 'todo',
      note: dryRun
        ? `${dryRun.status}${dryRun.flaky ? ' · flaky' : ''}${dryRun.needs_revision ? ' · needs_revision' : ''}`
        : active
          ? '已通过（隐含）'
          : '未运行',
    },
    {
      key: 'active',
      label: '入库 active',
      state: active ? 'done' : deprecated ? 'warn' : dryPassed ? 'current' : 'todo',
      note: active
        ? `active${commit ? ` · ${shortHash(commit.commit_sha, 10)}` : ''}`
        : deprecated
          ? 'deprecated（已弃用 / 已回滚）'
          : '未提交',
    },
  ]
  return (
    <div className="wb-stagebar">
      <div className="wb-stagebar-head">
        <span className="wb-section-title">
          阶段条 <span className="mono">{version.case_id}@v{version.version}</span>
        </span>
        <span className="wb-badges">
          <span className={`badge ${versionStatusBadge(version.status)}`}>{version.status}</span>
          <span className={`badge ${reviewBadge(version.review_status)}`}>
            review {version.review_status}
          </span>
          {version.stale ? (
            <span className="badge b-cv" title={version.stale_reason ?? undefined}>
              stale{version.stale_reason ? `：${version.stale_reason}` : ''}
            </span>
          ) : (
            <span className="badge b-pass">非 stale</span>
          )}
          <span className="tagx" title={version.spec_hash}>
            hash {shortHash(version.spec_hash, 10)}
          </span>
          <span className="tagx">by {version.created_by}</span>
          <span className="tagx">更新 {fmtTime(version.updated_at)}</span>
        </span>
      </div>
      <ol className="wb-stepper">
        {steps.map((step, index) => (
          <li key={step.key} className={`wb-step is-${step.state}`}>
            <span className="wb-step-dot" aria-hidden="true">
              {step.state === 'done' ? '✓' : step.state === 'fail' ? '!' : step.state === 'warn' ? '↺' : index + 1}
            </span>
            <span className="wb-step-body">
              <span className="wb-step-label">{step.label}</span>
              <span className="wb-step-note">{step.note}</span>
            </span>
          </li>
        ))}
      </ol>
      {version.stale && (
        <div className="wb-hint wb-hint-warn">
          该版本已 stale{version.stale_reason ? `（${version.stale_reason}）` : ''}：不能评审 / 编译 / dry-run /
          入库；请切到最新版本，或基于本版本派生新草稿（保存后生成新版本）。
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- 页面

export function WorkbenchPage() {
  const { currentProject, status } = useProject()
  if (!currentProject) {
    return (
      <div className="page-head">
        <div>
          <h1 className="page-title">生成工作台</h1>
          <p className="page-sub">{status === 'loading' ? '加载项目…' : '请先在“数据源”创建并选择一个项目'}</p>
        </div>
      </div>
    )
  }
  return <WorkbenchContent key={currentProject.id} initialProjectId={currentProject.id} />
}

function WorkbenchContent({ initialProjectId }: { initialProjectId: string }) {
  const { toast } = useToast()

  // 顶部配置
  const [mockEnabled, setMockEnabledState] = useState<boolean>(() => isMockEnabled())
  const [mockScenario, setMockScenarioState] = useState<MockScenario>(() => getMockScenario())
  const [projectId, setProjectId] = useState(initialProjectId)
  const [projectInput, setProjectInput] = useState(initialProjectId)
  const [actor, setActor] = useState('local')
  const actorSafe = actor.trim() || 'local'
  const [reloadToken, setReloadToken] = useState(0)
  const reloadAll = () => setReloadToken((value) => value + 1)
  const [busy, setBusy] = useState<string | null>(null)

  // 反馈
  const [feedback, setFeedback] = useState<Partial<Record<FeedbackKey, StageFeedback>>>({})
  const setStageFeedback = (key: FeedbackKey, value: StageFeedback | undefined) => {
    setFeedback((prev) => {
      const next: Partial<Record<FeedbackKey, StageFeedback>> = { ...prev }
      if (value === undefined) delete next[key]
      else next[key] = value
      return next
    })
  }
  const clearStageFeedback = (keys: FeedbackKey[]) => {
    setFeedback((prev) => {
      const next: Partial<Record<FeedbackKey, StageFeedback>> = { ...prev }
      for (const key of keys) delete next[key]
      return next
    })
  }

  // 步骤 1：拆解
  const [sourceId, setSourceId] = useState('')
  const [taskIdInput, setTaskIdInput] = useState<string>(() =>
    isMockEnabled() ? 'TASK-261226-001' : '',
  )
  // 任务列表 / 新建任务表单（B3）：createRequest 递增即让列表卡片打开创建表单。
  const [createRequest, setCreateRequest] = useState(0)
  const [createEntry, setCreateEntry] = useState<GenerationEntry>('prd')
  const requestCreateTask = (entry: GenerationEntry) => {
    setCreateEntry(entry)
    setCreateRequest((value) => value + 1)
    document.getElementById('wb-sec-task-board')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
  const [decomposeInfo, setDecomposeInfo] = useState<{
    source_id: string
    task_id: string | null
    candidates: number
    points: number
  } | null>(null)

  // 查询
  const sourcesQ = useAsyncData(
    (signal) => listWorkbenchSources(projectId, signal),
    [projectId, mockEnabled, reloadToken],
    projectId.length > 0,
  )
  const candidatesQ = useAsyncData(
    (signal) => listCandidates(projectId, {}, signal),
    [projectId, mockEnabled, reloadToken],
    projectId.length > 0,
  )
  const pointsQ = useAsyncData(
    (signal) => listConfirmationPoints(projectId, {}, signal),
    [projectId, mockEnabled, reloadToken],
    projectId.length > 0,
  )
  const [includeMerged, setIncludeMerged] = useState(false)
  const poolQ = useAsyncData(
    (signal) => getCandidatePool(projectId, includeMerged, signal),
    [projectId, mockEnabled, includeMerged, reloadToken],
    projectId.length > 0,
  )
  const specsQ = useAsyncData(
    (signal) => listSpecs(projectId, {}, signal),
    [projectId, mockEnabled, reloadToken],
    projectId.length > 0,
  )

  const taskId = taskIdInput.trim()
  const taskIdValid = TASK_ID_RE.test(taskId)
  const taskQ = useAsyncData<TaskDetail>(
    (signal) => getTask(taskId, signal),
    [taskId, mockEnabled, reloadToken],
    taskIdValid && projectId.length > 0,
    {
      pollWhile: (data) => TASK_POLL_STATUSES.has(data.task.status),
      pollIntervalMs: TASK_POLL_INTERVAL_MS,
    },
  )
  // 切换 task_id 后，旧请求的数据可能还留在 state 里：只认与当前 task_id 匹配的详情。
  const taskDetail = taskQ.data && taskQ.data.task.id === taskId ? taskQ.data : null

  // 步骤 2：确认点交互
  const [batchSel, setBatchSel] = useState<Record<string, boolean>>({})
  const [batchResult, setBatchResult] = useState<BatchAdoptResponse | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editModel, setEditModel] = useState<CandidateEditModel | null>(null)
  const [mergeFor, setMergeFor] = useState<string | null>(null)
  const [mergeTarget, setMergeTarget] = useState('')

  // 步骤 4：版本 / 草稿
  const [selectedCaseId, setSelectedCaseId] = useState<string | null>(null)
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null)
  const [draft, setDraft] = useState<DraftModel | null>(null)
  const [draftDirty, setDraftDirty] = useState(false)
  const [syncedKey, setSyncedKey] = useState<string | null>(null)
  const [saveDownstream, setSaveDownstream] = useState<
    | {
        reset_stages: string[]
        artifacts_marked_stale: number
        task_status: string | null
      }
    | null
  >(null)
  const [reviewComment, setReviewComment] = useState('')
  const [dryAttempts, setDryAttempts] = useState<1 | 2>(1)
  const [rollbackSha, setRollbackSha] = useState('')
  const [rollbackReason, setRollbackReason] = useState('')
  const [compileResults, setCompileResults] = useState<Record<string, CompileResponse>>({})
  const [dryRunResults, setDryRunResults] = useState<Record<string, DryRunResponse>>({})
  const [commitResults, setCommitResults] = useState<Record<string, CommitResponse>>({})
  const [diffFrom, setDiffFrom] = useState<number | null>(null)
  const [diffTo, setDiffTo] = useState<number | null>(null)
  const [diffResult, setDiffResult] = useState<SpecDiffResponse | null>(null)
  const editorRef = useRef<HTMLElement | null>(null)

  const versionsQ = useAsyncData(
    (signal) => listSpecVersions(projectId, selectedCaseId ?? '', signal),
    [projectId, mockEnabled, selectedCaseId, reloadToken],
    Boolean(projectId && selectedCaseId),
  )
  const versionDetailQ = useAsyncData(
    (signal) => getSpecVersion(projectId, selectedCaseId ?? '', selectedVersion ?? 0, signal),
    [projectId, mockEnabled, selectedCaseId, selectedVersion, reloadToken],
    Boolean(projectId && selectedCaseId && selectedVersion !== null),
  )
  const detail = versionDetailQ.data
  const versionItems = versionsQ.data?.items ?? []
  const latestVersion = versionItems.length > 0 ? versionItems[versionItems.length - 1].version : null

  // 版本列表返回时自动选最新（或修正越界选择）
  useEffect(() => {
    const items = versionsQ.data?.items ?? []
    if (items.length === 0) return
    const latest = items[items.length - 1].version
    if (selectedVersion === null || !items.some((item) => item.version === selectedVersion)) {
      setSelectedVersion(latest)
    }
  }, [versionsQ.data, selectedVersion])

  // 版本详情返回时同步草稿（未脏时）
  useEffect(() => {
    if (!detail || draftDirty) return
    if (detail.case_id !== selectedCaseId || detail.version !== selectedVersion) return
    const key = `${detail.case_id}@${detail.version}@${detail.updated_at}`
    if (key === syncedKey) return
    setDraft(
      draftFromSpec(detail.spec, {
        isNew: false,
        baseStatus: detail.status,
        baseVersion: detail.version,
      }),
    )
    setSyncedKey(key)
  }, [detail, draftDirty, syncedKey, selectedCaseId, selectedVersion])

  // diff 版本默认值
  useEffect(() => {
    const items = versionsQ.data?.items ?? []
    if (items.length === 0) {
      setDiffFrom(null)
      setDiffTo(null)
      return
    }
    const latest = items[items.length - 1].version
    const previous = items.length > 1 ? items[items.length - 2].version : latest
    setDiffFrom(previous)
    setDiffTo(latest)
  }, [versionsQ.data])

  // 当前版本载入完成才允许阶段动作
  const versionLoaded =
    Boolean(detail && selectedCaseId && selectedVersion !== null) &&
    detail?.case_id === selectedCaseId &&
    detail?.version === selectedVersion
  const canActOnVersion = versionLoaded && busy === null
  const currentCompile =
    selectedCaseId && selectedVersion !== null
      ? compileResults[specKey(selectedCaseId, selectedVersion)]
      : undefined
  const currentDryRun =
    selectedCaseId && selectedVersion !== null
      ? dryRunResults[specKey(selectedCaseId, selectedVersion)]
      : undefined
  const currentCommit =
    selectedCaseId && selectedVersion !== null
      ? commitResults[specKey(selectedCaseId, selectedVersion)]
      : undefined
  const isViewingLatest =
    selectedVersion !== null && latestVersion !== null && selectedVersion === latestVersion
  const canEdit =
    Boolean(draft) &&
    (draft?.isNew === true ||
      (draft?.caseId === selectedCaseId && (isViewingLatest || draftDirty)))
  const draftBuild = draft ? buildSpecFromDraft(draft, actorSafe) : null
  const emptyAssertionKeys = draft
    ? draft.assertions.filter((item) => textToExpected(item.expected) === null).map((item) => item.key.trim() || '（空）')
    : []
  const candidates = candidatesQ.data?.items ?? []
  const points = pointsQ.data?.items ?? []
  const candidateById = new Map(candidates.map((item) => [item.id, item]))
  const proposedCandidates = candidates.filter((item) => item.status === 'proposed')
  const selectedBatchIds = proposedCandidates
    .filter((item) => batchSel[item.id] !== false)
    .map((item) => item.id)
  const orderedPoints = [...points.filter((p) => p.status === 'open'), ...points.filter((p) => p.status !== 'open')]
  const statusCounts: Record<CandidateStatus, number> = { proposed: 0, adopted: 0, merged: 0, ignored: 0 }
  for (const item of candidates) statusCounts[item.status] += 1
  const adoptTargetsAll = candidates.filter((item) => item.status === 'adopted')

  // 当前编辑器的状态说明
  let editorModeHint = ''
  if (draft) {
    if (draft.isNew) {
      editorModeHint = '新建草稿：保存调用 POST /specs，创建用例 + v1 draft（空断言允许保存为 draft）。'
    } else if (!canEdit) {
      editorModeHint = `历史版本 v${draft.version} 只读（仅最新版本 v${latestVersion ?? '?'} 可编辑）；可点「基于此版本派生草稿」。`
    } else if (draft.baseStatus && draft.baseStatus !== 'draft') {
      editorModeHint = `当前基于 v${draft.version}（${draft.baseStatus}）；保存调用 PUT /draft，将新建 v${draft.version + 1} 草稿并把旧版本标 stale、重置下游（compile / dry_run / commit → stale），关联任务回 waiting_human。`
    } else {
      editorModeHint = `当前编辑最新 draft v${draft.version}；保存调用 PUT /draft 原地更新（version 不变、review_status 重置为 pending）。`
    }
  }

  // ---------------------------------------------------------------- 顶部操作

  function applyProject() {
    const next = projectInput.trim()
    if (!PROJECT_ID_RE.test(next)) {
      toast('warn', '项目 slug 不合法（小写字母开头，2–40 位 a-z0-9_-）')
      setProjectInput(projectId)
      return
    }
    if (next === projectId) return
    setProjectId(next)
    setSelectedCaseId(null)
    setSelectedVersion(null)
    setDraft(null)
    setDraftDirty(false)
    setSyncedKey(null)
    setFeedback({})
    setSaveDownstream(null)
    setDiffResult(null)
    setBatchResult(null)
    setBatchSel({})
    setEditingId(null)
    setEditModel(null)
    setMergeFor(null)
    setCompileResults({})
    setDryRunResults({})
    setCommitResults({})
    setDecomposeInfo(null)
    setSourceId('')
    setTaskIdInput('')
    toast('info', `已切换项目：${next}`)
  }

  function handleToggleMock(enabled: boolean) {
    setMockEnabled(enabled)
    resetMockState()
    setMockEnabledState(enabled)
    setMockScenarioState(getMockScenario())
    setTaskIdInput(enabled ? 'TASK-261226-001' : '')
    setSourceId('')
    setDraft(null)
    setDraftDirty(false)
    setSyncedKey(null)
    setSelectedCaseId(null)
    setSelectedVersion(null)
    setCompileResults({})
    setDryRunResults({})
    setCommitResults({})
    setFeedback({})
    setSaveDownstream(null)
    setDiffResult(null)
    setDiffFrom(null)
    setDiffTo(null)
    setBatchSel({})
    setBatchResult(null)
    setEditingId(null)
    setEditModel(null)
    setMergeFor(null)
    setRollbackSha('')
    setIncludeMerged(false)
    setDecomposeInfo(null)
    reloadAll()
    toast('info', enabled ? '已切换到 mock 模式（内存演示态，刷新页面会重置）' : '已切换到真实后端模式')
  }

  function handleScenarioChange(next: MockScenario) {
    setMockScenario(next)
    setMockScenarioState(next)
    const hint = MOCK_SCENARIOS.find((item) => item.value === next)?.hint ?? ''
    toast('info', `mock 场景：${next}${hint ? ` · ${hint}` : ''}`)
  }

  // ---------------------------------------------------------------- 步骤 1：拆解

  async function handleDecompose() {
    if (!projectId) return
    if (!sourceId) {
      toast('warn', '请先选择来源（mock 模式内置两条示例来源）')
      return
    }
    const task = taskIdInput.trim()
    if (task && !TASK_ID_RE.test(task)) {
      const info: ApiErrorInfo = {
        code: 'invalid_input',
        message: 'task_id 格式不合法（如 TASK-261226-001）',
        status: 422,
        kind: 'http',
      }
      setStageFeedback('decompose', { tone: 'fail', text: info.message, info })
      toast('err', info.message)
      return
    }
    setBusy('decompose')
    setStageFeedback('decompose', undefined)
    setBatchResult(null)
    try {
      const res = await decompose({
        project_id: projectId,
        source_id: sourceId,
        ...(task ? { task_id: task } : {}),
      })
      setDecomposeInfo({
        source_id: res.source_id,
        task_id: res.task_id,
        candidates: res.candidates.length,
        points: res.confirmation_points.length,
      })
      setTaskIdInput(res.task_id ?? '')
      setBatchSel({})
      setEditingId(null)
      setEditModel(null)
      setMergeFor(null)
      setStageFeedback('decompose', {
        tone: 'ok',
        text: `拆解完成：${res.candidates.length} 张候选卡 / ${res.confirmation_points.length} 个确认点`,
        hint: res.task_id ? `已挂到任务 ${res.task_id}` : '未传 task_id：仅按来源生成，不关联任务',
      })
      toast('ok', `拆解完成：${res.candidates.length} 张候选卡`)
      reloadAll()
    } catch (error) {
      const info = readApiError(error)
      const hint =
        info.code === 'budget_exceeded'
          ? '模型预算触顶不重试、不继续调用（I10）；mock 场景切回「正常流程」后可重试。'
          : info.code === 'model_not_configured'
            ? '未配置模型 / 网关（503 model_not_configured）；可切到 mock 模式演示页面。'
            : undefined
      setStageFeedback('decompose', { tone: 'fail', text: `${info.message}（${info.code}）`, info, hint })
      toast('err', `${info.message}（${info.code}）`)
    } finally {
      setBusy(null)
    }
  }

  // ---------------------------------------------------------------- 步骤 2：确认点 / 候选

  async function handleResolve(point: ConfirmationPointOut, body: Omit<Parameters<typeof resolveConfirmationPoint>[1], 'actor'> & { actor?: string }) {
    const key = `resolve:${point.candidate_id}`
    setBusy(key)
    setStageFeedback('resolve', undefined)
    try {
      const res = await resolveConfirmationPoint(point.id, { ...body, actor: body.actor ?? actorSafe })
      setStageFeedback('resolve', {
        tone: 'ok',
        text: `确认点 ${point.id} 已处理：${ACTION_LABEL[body.action]} → 候选 ${res.candidate.id} 状态 ${res.candidate.status}（决策 ${res.decision.id}）`,
        hint:
          body.action === 'edit'
            ? 'edit 已把候选标为 adopted 并标记 expected_edited；整批采用时该候选会被跳过（expected_edited），需逐条确认。'
            : body.action === 'merge'
              ? `已合并到 ${res.decision.merge_target_id ?? '—'}；目标候选权威级取二者较高值。`
              : undefined,
      })
      setEditingId(null)
      setEditModel(null)
      setMergeFor(null)
      setMergeTarget('')
      toast('ok', `已${ACTION_LABEL[body.action]}：${res.candidate.title}`)
      reloadAll()
    } catch (error) {
      const info = readApiError(error)
      const hint =
        info.code === 'invalid_input' && info.details && typeof info.details === 'object'
          ? `details.reason = ${String((info.details as JsonRecord).reason ?? '—')}`
          : info.code === 'invalid_state'
            ? '确认点已 closed（403/409）；刷新列表查看最新状态。'
            : undefined
      setStageFeedback('resolve', { tone: 'fail', text: `${info.message}（${info.code}）`, info, hint })
      toast('err', `${info.message}（${info.code}）`)
    } finally {
      setBusy(null)
    }
  }

  function startMerge(candidate: CandidateOut) {
    if (mergeFor === candidate.id) {
      setMergeFor(null)
      setMergeTarget('')
      return
    }
    setEditingId(null)
    setEditModel(null)
    setMergeFor(candidate.id)
    setMergeTarget('')
  }

  function startEdit(candidate: CandidateOut) {
    if (editingId === candidate.id) {
      setEditingId(null)
      setEditModel(null)
      return
    }
    setMergeFor(null)
    setEditingId(candidate.id)
    setEditModel({
      title: candidate.title,
      scenarioType: candidate.scenario_type,
      preconditions: candidate.preconditions.join('\n'),
      stepsJson: JSON.stringify(candidate.steps, null, 2),
      dataJson: JSON.stringify(candidate.data ?? {}, null, 2),
      suggestedExpected: expectedToText(candidate.suggested_expected),
    })
  }

  function submitEdit(point: ConfirmationPointOut, candidate: CandidateOut) {
    if (!editModel) return
    const built = buildCandidateEdit(editModel)
    if (!built.edited) {
      const info: ApiErrorInfo = {
        code: 'invalid_input',
        message: `候选编辑校验失败：${built.errors[0] ?? ''}`,
        status: 422,
        kind: 'http',
        details: built.errors,
      }
      setStageFeedback('resolve', { tone: 'fail', text: info.message, info })
      toast('err', info.message)
      return
    }
    if (isBlankValue(built.edited.suggested_expected) && !isBlankValue(candidate.suggested_expected)) {
      // 清空 expected 属于显式修改：仍提交（后端清空 expected 且标 expected_edited）
    }
    void handleResolve(point, { action: 'edit', edited: built.edited })
  }

  async function handleBatchAdopt() {
    if (selectedBatchIds.length === 0) {
      toast('warn', '没有可整批采用的候选（仅 proposed 可入池）')
      return
    }
    setBusy('batch')
    setStageFeedback('batch', undefined)
    try {
      const res = await batchAdoptCandidates(projectId, {
        candidate_ids: selectedBatchIds,
        actor: actorSafe,
      })
      setBatchResult(res)
      const skippedText = res.skipped.length
        ? `跳过 ${res.skipped.length} 张（${res.skipped.map((item) => `${item.candidate_id}: ${item.reason}`).join('、')}）`
        : '无跳过'
      setStageFeedback('batch', {
        tone: res.skipped.length > 0 ? 'warn' : 'ok',
        text: `整批采用完成：入池 ${res.adopted.length} 张，${skippedText}`,
        hint:
          res.skipped.length > 0
            ? '跳过原因见下方列表；跳过项可回到确认点逐条 adopt / merge / ignore / edit。整批采用不会关闭仍 open 的确认点。'
            : '可到「候选池」为题卡生成 CaseSpec 草稿。',
      })
      toast('ok', `整批采用：入池 ${res.adopted.length} 张${res.skipped.length ? `，跳过 ${res.skipped.length} 张` : ''}`)
      reloadAll()
    } catch (error) {
      const info = readApiError(error)
      setStageFeedback('batch', { tone: 'fail', text: `${info.message}（${info.code}）`, info })
      toast('err', `${info.message}（${info.code}）`)
    } finally {
      setBusy(null)
    }
  }

  // ---------------------------------------------------------------- 步骤 4：草稿 / 版本

  function discardDirtyIfNeeded(action: string): boolean {
    if (!draftDirty) return true
    return window.confirm(`当前有未保存的草稿修改，${action}将丢弃这些修改。继续？`)
  }

  function pickCase(caseId: string, version: number) {
    if (selectedCaseId === caseId && selectedVersion === version) return
    if (!discardDirtyIfNeeded('切换用例')) return
    setDraftDirty(false)
    setSelectedCaseId(caseId)
    setSelectedVersion(version)
    setDiffResult(null)
    setSaveDownstream(null)
    setReviewComment('')
    clearStageFeedback(['review', 'compile', 'dryRun', 'commit', 'rollback', 'diff', 'save'])
  }

  function pickVersion(version: number) {
    if (selectedVersion === version) return
    if (!discardDirtyIfNeeded('切换版本')) return
    setDraftDirty(false)
    setSelectedVersion(version)
    setDiffResult(null)
    setSaveDownstream(null)
    setReviewComment('')
    clearStageFeedback(['review', 'compile', 'dryRun', 'commit', 'rollback', 'diff', 'save'])
  }

  function handleDraftFromCandidate(candidate: CandidateOut) {
    if (!discardDirtyIfNeeded('从候选生成新草稿')) return
    const spec = candidateToSpec(candidate, actorSafe)
    setDraft(draftFromSpec(spec, { isNew: true, baseStatus: null, baseVersion: 1 }))
    setDraftDirty(true)
    setSaveDownstream(null)
    setStageFeedback('save', undefined)
    toast('info', `已从候选 ${candidate.id} 生成草稿（未保存）：${spec.case_id}`)
    editorRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  function handleNewDraft() {
    if (!discardDirtyIfNeeded('新建草稿')) return
    setDraft(blankDraft(actorSafe))
    setDraftDirty(true)
    setSaveDownstream(null)
    setStageFeedback('save', undefined)
    toast('info', '已创建空白草稿（未保存）')
    editorRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  function resetDraftFromVersion() {
    if (!detail) return
    if (draftDirty && !window.confirm('重置将丢弃未保存的修改，继续？')) return
    setDraft(
      draftFromSpec(detail.spec, {
        isNew: false,
        baseStatus: detail.status,
        baseVersion: detail.version,
      }),
    )
    setDraftDirty(false)
    setSyncedKey(`${detail.case_id}@${detail.version}@${detail.updated_at}`)
    setStageFeedback('save', undefined)
    setSaveDownstream(null)
  }

  function deriveDraftFromCurrent() {
    if (!detail) return
    if (draftDirty && !window.confirm('派生将覆盖当前未保存的修改，继续？')) return
    setDraft(
      draftFromSpec(detail.spec, {
        isNew: false,
        baseStatus: detail.status,
        baseVersion: detail.version,
      }),
    )
    setDraftDirty(true)
    setSaveDownstream(null)
    setStageFeedback('save', undefined)
    toast('info', `已基于 v${detail.version} 载入可编辑草稿（未保存）：保存将新建 v${detail.version + 1} 并重置下游`)
  }

  function updateDraft(patch: Partial<DraftModel>) {
    setDraft((prev) => (prev ? { ...prev, ...patch } : prev))
    setDraftDirty(true)
  }

  function updateStep(index: number, patch: Partial<StepDraft>) {
    setDraft((prev) =>
      prev ? { ...prev, steps: prev.steps.map((step, i) => (i === index ? { ...step, ...patch } : step)) } : prev,
    )
    setDraftDirty(true)
  }

  function addStep() {
    setDraft((prev) => {
      if (!prev) return prev
      const max = prev.steps.reduce((acc, step) => {
        const matched = /^s(\d+)$/.exec(step.key.trim())
        return matched ? Math.max(acc, Number(matched[1])) : acc
      }, 0)
      return { ...prev, steps: [...prev.steps, { key: `s${max + 1}`, action: '', target: '', input: '{}' }] }
    })
    setDraftDirty(true)
  }

  function removeStep(index: number) {
    setDraft((prev) =>
      prev && prev.steps.length > 1 ? { ...prev, steps: prev.steps.filter((_, i) => i !== index) } : prev,
    )
    setDraftDirty(true)
  }

  function updateAssertion(index: number, patch: Partial<AssertionDraft>) {
    setDraft((prev) =>
      prev
        ? {
            ...prev,
            assertions: prev.assertions.map((item, i) => (i === index ? { ...item, ...patch } : item)),
          }
        : prev,
    )
    setDraftDirty(true)
  }

  function addAssertion() {
    setDraft((prev) => {
      if (!prev) return prev
      const max = prev.assertions.reduce((acc, item) => {
        const matched = /^a(\d+)$/.exec(item.key.trim())
        return matched ? Math.max(acc, Number(matched[1])) : acc
      }, 0)
      const fallbackStep = prev.steps[prev.steps.length - 1]?.key ?? ''
      return {
        ...prev,
        assertions: [
          ...prev.assertions,
          {
            key: `a${max + 1}`,
            kind: 'ui_text',
            target: '',
            stepKey: fallbackStep,
            comparator: 'eq',
            expected: '',
            basis: 'human_confirmed',
            confirmedBy: actorSafe,
            citSection: '',
            citLineStart: '',
            citLineEnd: '',
            citQuote: '',
          },
        ],
      }
    })
    setDraftDirty(true)
  }

  function removeAssertion(index: number) {
    setDraft((prev) =>
      prev ? { ...prev, assertions: prev.assertions.filter((_, i) => i !== index) } : prev,
    )
    setDraftDirty(true)
  }

  async function handleSaveDraft() {
    if (!draft) return
    const built = buildSpecFromDraft(draft, actorSafe)
    if (!built.spec) {
      const info: ApiErrorInfo = {
        code: 'invalid_input',
        message: `草稿校验失败（${built.errors.length} 项）：${built.errors[0] ?? ''}`,
        status: 0,
        kind: 'unknown',
        details: built.errors,
      }
      setStageFeedback('save', { tone: 'fail', text: info.message, info })
      toast('err', info.message)
      return
    }
    setBusy('save')
    setStageFeedback('save', undefined)
    const spec = built.spec
    try {
      if (draft.isNew) {
        const res = await createSpecDraft(projectId, { spec, actor: actorSafe })
        setDraftDirty(false)
        setSaveDownstream(null)
        setSelectedCaseId(res.case_id)
        setSelectedVersion(res.version)
        setStageFeedback('save', {
          tone: 'ok',
          text: `已创建草稿：${res.case_id}@v${res.version}（status=${res.status} · review_status=${res.review_status}）`,
          hint: 'POST /specs 归一化 spec.version=1、status=draft；空断言允许保存为 draft。',
        })
        toast('ok', `草稿已创建：${res.case_id}@v${res.version}`)
      } else {
        const res = await updateSpecDraft(projectId, draft.caseId, { spec, actor: actorSafe })
        setDraftDirty(false)
        setSaveDownstream(res.downstream)
        setSelectedVersion(res.spec_version.version)
        const resetText = res.downstream.reset_stages.length
          ? res.downstream.reset_stages.map((stage) => STAGE_LABEL[stage] ?? stage).join(' / ')
          : '无'
        setStageFeedback('save', {
          tone: res.downstream.reset_stages.length > 0 ? 'warn' : 'ok',
          text: `已保存草稿：${res.spec_version.case_id}@v${res.spec_version.version}（status=${res.spec_version.status} · review_status=${res.spec_version.review_status}）`,
          hint: `下游重置：${resetText}；artifacts_marked_stale=${res.downstream.artifacts_marked_stale}；task_status=${res.downstream.task_status ?? 'null'}`,
        })
        toast(
          'ok',
          res.downstream.reset_stages.length > 0
            ? `已保存并生成新草稿版本 v${res.spec_version.version}（下游已重置 / stale）`
            : `草稿已保存：${res.spec_version.case_id}@v${res.spec_version.version}`,
        )
      }
      reloadAll()
    } catch (error) {
      const info = readApiError(error)
      const hint =
        info.code === 'conflict'
          ? 'case_id 已存在：可在上方用例列表选择该用例编辑，或修改新建草稿的 case_id。'
          : info.code === 'invalid_input' || info.code === 'invalid_state'
            ? '字段校验失败：对照 details.field / details 修正后再保存。'
            : undefined
      setStageFeedback('save', { tone: 'fail', text: `${info.message}（${info.code}）`, info, hint })
      toast('err', `${info.message}（${info.code}）`)
    } finally {
      setBusy(null)
    }
  }

  // ---------------------------------------------------------------- 步骤 4：下游动作

  function handleReview(action: ReviewAction) {
    if (!selectedCaseId || selectedVersion === null) return
    const comment = reviewComment.trim()
    if (draft && draft.isNew && draftDirty) {
      const info: ApiErrorInfo = {
        code: 'draft_unsaved',
        message: '当前有新草稿未保存：请先保存草稿（或重置为版本内容）再评审',
        status: 0,
        kind: 'unknown',
      }
      setStageFeedback('review', { tone: 'fail', text: info.message, info })
      toast('warn', info.message)
      return
    }
    if (draftDirty && draft && !draft.isNew && draft.caseId === selectedCaseId) {
      const info: ApiErrorInfo = {
        code: 'draft_unsaved',
        message: '当前编辑器有未保存的草稿修改：请先保存草稿（或重置为版本内容）再评审，避免评审内容与界面不一致',
        status: 0,
        kind: 'unknown',
      }
      setStageFeedback('review', { tone: 'fail', text: info.message, info })
      toast('warn', info.message)
      return
    }
    if (action === 'reject' && !comment) {
      const info: ApiErrorInfo = {
        code: 'invalid_input',
        message: 'reject 必须填写 comment',
        status: 422,
        kind: 'http',
        details: { field: 'comment' },
      }
      setStageFeedback('review', { tone: 'fail', text: info.message, info })
      toast('err', info.message)
      return
    }
    const run = async () => {
      setBusy(`review:${action}`)
      setStageFeedback('review', undefined)
      try {
        const res = await reviewSpecVersion(projectId, selectedCaseId, selectedVersion, {
          action,
          version: selectedVersion,
          comment: comment || null,
          actor: actorSafe,
        })
        setReviewComment('')
        setStageFeedback('review', {
          tone: action === 'approve' ? 'ok' : 'warn',
          text: `${action === 'approve' ? '评审通过' : '评审驳回'}：${res.spec_version.case_id}@v${res.spec_version.version}（status=${res.spec_version.status} · review_status=${res.spec_version.review_status}）`,
          hint: `评审记录 ${res.review.id}${res.review.comment ? ` · comment：${res.review.comment}` : ''}`,
        })
        toast(
          'ok',
          action === 'approve'
            ? '评审已通过（status=reviewed，可继续编译）'
            : '评审已驳回（保持 draft，可修订后重新保存 / 评审）',
        )
        reloadAll()
      } catch (error) {
        const info = readApiError(error)
        const hint =
          info.code === 'empty_assertion'
            ? '空断言被评审守卫阻断：补 expected 并声明依据（l1_source + citation 或 human_confirmed + confirmed_by）后保存，再评审。'
            : info.code === 'invalid_state'
              ? '仅 draft 且 review_status=pending/rejected 的版本可评审；已 stale 的版本请基于最新版本派生。'
              : undefined
        setStageFeedback('review', { tone: 'fail', text: `${info.message}（${info.code}）`, info, hint })
        toast('err', `${info.message}（${info.code}）`)
      } finally {
        setBusy(null)
      }
    }
    void run()
  }

  function handleCompile() {
    if (!selectedCaseId || selectedVersion === null) return
    const caseId = selectedCaseId
    const version = selectedVersion
    const run = async () => {
      setBusy('compile')
      setStageFeedback('compile', undefined)
      try {
        const res = await compileSpecVersion(projectId, caseId, version, { version, actor: actorSafe })
        setCompileResults((prev) => ({ ...prev, [specKey(caseId, version)]: res }))
        setStageFeedback('compile', {
          tone: 'ok',
          text: `编译${res.status === 'already_compiled' ? '命中已有同 hash 产物（already_compiled）' : '完成（compiled）'}：${res.case_id}@v${res.version}`,
          hint: `spec: ${res.spec_path} · test: ${res.test_path}（仅写工作区，不提交）`,
        })
        toast('ok', res.status === 'already_compiled' ? '编译：already_compiled' : '编译完成')
      } catch (error) {
        const info = readApiError(error)
        const hint =
          info.code === 'empty_assertion'
            ? '空断言被编译守卫阻断（stage=compile）：补全 expected / 依据后保存并重新评审。'
            : info.code === 'invalid_state'
              ? '仅 review_status=approved 且非 stale 的版本可编译；先通过评审。'
              : undefined
        setStageFeedback('compile', { tone: 'fail', text: `${info.message}（${info.code}）`, info, hint })
        toast('err', `${info.message}（${info.code}）`)
      } finally {
        setBusy(null)
      }
    }
    void run()
  }

  function handleDryRun() {
    if (!selectedCaseId || selectedVersion === null) return
    const caseId = selectedCaseId
    const version = selectedVersion
    const run = async () => {
      setBusy('dryRun')
      setStageFeedback('dryRun', undefined)
      try {
        const res = await dryRunSpecVersion(projectId, caseId, version, { version, attempts: dryAttempts })
        setDryRunResults((prev) => ({ ...prev, [specKey(caseId, version)]: res }))
        const text = `dry-run ${res.status}：${res.case_id}@v${res.version}（attempts=${res.attempts.length}${res.flaky ? ' · flaky=true' : ''}${res.needs_revision ? ' · needs_revision=true' : ''}）`
        const hint = res.flaky
          ? '两次尝试结果不一致：flaky=true 仅作标签；needs_revision=true 表示失败进入修订（不自动改 spec），修订前不能入库。'
          : res.needs_revision
            ? 'dry-run 未通过：进入修订（不自动改 spec）；修订保存新版本后需重新评审 / 编译 / dry-run。'
            : 'dry-run 通过：可执行 commit 入库。'
        setStageFeedback('dryRun', { tone: res.status === 'passed' ? 'ok' : 'warn', text, hint })
        toast(
          res.status === 'passed' ? 'ok' : 'warn',
          res.flaky ? 'dry-run 结果不一致：flaky + needs_revision' : res.status === 'passed' ? 'dry-run 通过' : 'dry-run 失败：需修订',
        )
      } catch (error) {
        const info = readApiError(error)
        const hint =
          info.code === 'empty_assertion'
            ? '空断言被 dry-run 守卫阻断（stage=dry_run）。'
            : info.code === 'invalid_state'
              ? 'dry-run 需要已有编译产物（先 compile）；stale 版本不能运行。'
              : undefined
        setStageFeedback('dryRun', { tone: 'fail', text: `${info.message}（${info.code}）`, info, hint })
        toast('err', `${info.message}（${info.code}）`)
      } finally {
        setBusy(null)
      }
    }
    void run()
  }

  function handleCommit() {
    if (!selectedCaseId || selectedVersion === null) return
    const caseId = selectedCaseId
    const version = selectedVersion
    const run = async () => {
      setBusy('commit')
      setStageFeedback('commit', undefined)
      try {
        const res = await commitSpecVersion(projectId, caseId, version, { version, actor: actorSafe })
        setCommitResults((prev) => ({ ...prev, [specKey(caseId, version)]: res }))
        setRollbackSha(res.commit_sha)
        setStageFeedback('commit', {
          tone: 'ok',
          text: `已入库：${res.case_id}@v${res.version} → commit ${shortHash(res.commit_sha, 14)}`,
          hint: `${res.commit_message ?? ''} · spec: ${res.spec_path} · test: ${res.test_path}`,
        })
        toast('ok', `已入库：commit ${shortHash(res.commit_sha, 10)}（status=active）`)
        reloadAll()
      } catch (error) {
        const info = readApiError(error)
        const hint =
          info.code === 'empty_assertion'
            ? '空断言被入库守卫阻断（stage=commit）。'
            : info.code === 'invalid_state'
              ? '入库需评审通过 + 已编译 + dry-run 通过 + 非 stale；检查阶段条。'
              : undefined
        setStageFeedback('commit', { tone: 'fail', text: `${info.message}（${info.code}）`, info, hint })
        toast('err', `${info.message}（${info.code}）`)
      } finally {
        setBusy(null)
      }
    }
    void run()
  }

  function handleRollback() {
    if (!selectedCaseId) return
    const caseId = selectedCaseId
    const sha = rollbackSha.trim()
    if (sha.length < 7) {
      const info: ApiErrorInfo = {
        code: 'invalid_input',
        message: 'commit_sha 至少 7 位（入库成功后自动填入）',
        status: 422,
        kind: 'http',
        details: { field: 'commit_sha' },
      }
      setStageFeedback('rollback', { tone: 'fail', text: info.message, info })
      toast('err', info.message)
      return
    }
    const run = async () => {
      setBusy('rollback')
      setStageFeedback('rollback', undefined)
      try {
        const res: RollbackResponse = await rollbackSpec(projectId, caseId, {
          commit_sha: sha,
          reason: rollbackReason.trim() || null,
          actor: actorSafe,
        })
        setStageFeedback('rollback', {
          tone: 'ok',
          text: `已回滚：reverted ${shortHash(res.reverted_commit, 14)} → new commit ${shortHash(res.new_commit_sha, 14)}`,
          hint: `status=${res.status}；版本已标 deprecated；历史不改写（新增 revert 提交）。`,
        })
        toast('ok', '回滚完成（新增 revert 提交，版本 deprecated）')
        reloadAll()
      } catch (error) {
        const info = readApiError(error)
        const hint =
          info.code === 'not_found'
            ? 'commit_sha 不属于任何已入库提交；从入库结果 / 阶段条复制 commit_sha。'
            : info.code === 'invalid_state'
              ? '该提交不属于当前用例，或版本已不是 active（已回滚 / 已弃用）。'
              : undefined
        setStageFeedback('rollback', { tone: 'fail', text: `${info.message}（${info.code}）`, info, hint })
        toast('err', `${info.message}（${info.code}）`)
      } finally {
        setBusy(null)
      }
    }
    void run()
  }

  async function handleDiff() {
    if (!selectedCaseId || diffFrom === null || diffTo === null) return
    setBusy('diff')
    setStageFeedback('diff', undefined)
    try {
      const res = await diffSpecVersions(projectId, selectedCaseId, diffFrom, diffTo)
      setDiffResult(res)
      setStageFeedback('diff', {
        tone: 'ok',
        text: `diff v${res.from_version} → v${res.to_version}：${res.changes.length} 处字段级差异`,
      })
    } catch (error) {
      const info = readApiError(error)
      setStageFeedback('diff', { tone: 'fail', text: `${info.message}（${info.code}）`, info })
      toast('err', `${info.message}（${info.code}）`)
    } finally {
      setBusy(null)
    }
  }

  async function handleDecomposeSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    await handleSaveDraft()
  }

  // ---------------------------------------------------------------- 渲染

  const mockScenarioOption = MOCK_SCENARIOS.find((item) => item.value === mockScenario)

  return (
    <div className="wb-page">
      <header className="page-head">
        <div>
          <h1 className="page-title">生成工作台</h1>
          <p className="page-sub">
            {taskDetail
              ? [
                  `任务 ${taskDetail.task.id}`,
                  taskDetail.task.source ? `来源 ${taskDetail.task.source}` : null,
                  taskDetail.task.type,
                  taskDetail.task.status,
                  taskDetail.task.journey ? `旅程「${taskDetail.task.journey}」` : null,
                ]
                  .filter(Boolean)
                  .join(' · ')
              : '从 PRD / 口述创建生成任务，进入候选拆解、评审、编译与 dry-run'}
          </p>
        </div>
        <div className="head-actions wb-head-actions">
          <button
            type="button"
            className="btn sm primary"
            onClick={() => {
              requestCreateTask('prd')
            }}
          >
            ＋ 新建生成任务
          </button>
          <label className="wb-switch" title="mock 模式使用页面内置内存数据，不请求后端">
            <input
              type="checkbox"
              checked={mockEnabled}
              onChange={(event) => handleToggleMock(event.target.checked)}
            />
            <span>mock 模式</span>
          </label>
          {mockEnabled && (
            <label className="wb-inline-field">
              <span>场景</span>
              <select
                className="wb-inp wb-inp-sm"
                value={mockScenario}
                onChange={(event) => handleScenarioChange(event.target.value as MockScenario)}
                aria-label="mock 场景"
              >
                {MOCK_SCENARIOS.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="wb-inline-field">
            <span>项目</span>
            <input
              className="wb-inp wb-inp-sm wb-inp-mono"
              value={projectInput}
              onChange={(event) => setProjectInput(event.target.value)}
              onBlur={applyProject}
              onKeyDown={(event) => {
                if (event.key === 'Enter') event.currentTarget.blur()
              }}
              aria-label="项目 slug"
              placeholder="demo"
            />
          </label>
          <label className="wb-inline-field">
            <span>actor</span>
            <input
              className="wb-inp wb-inp-sm wb-inp-mono"
              value={actor}
              onChange={(event) => setActor(event.target.value)}
              onBlur={() => setActor(actor.trim() || 'local')}
              aria-label="actor"
            />
          </label>
          <button
            type="button"
            className="btn sm"
            onClick={() => {
              reloadAll()
              toast('info', '已刷新全部列表')
            }}
            disabled={busy !== null}
          >
            刷新
          </button>
        </div>
      </header>

      {mockEnabled && (
        <div className="callout wb-callout">
          <span className="k">mock</span>
          <span>
            当前为页面内置 mock 模式（不请求后端）：全部接口按契约形状在内存返回，可演示空断言 422 阻断、预算触顶 409、
            无依据选留空、编辑 reviewed/active 后新版本 + 下游 stale / reset、dry-run flaky 等路径。刷新页面后 mock
            状态重置；URL 加 <code>?mock=1</code> 强制开启、<code>?mock=0</code> 强制关闭。
            {mockScenarioOption ? ` 当前场景：${mockScenarioOption.label} — ${mockScenarioOption.hint}。` : ''}
          </span>
        </div>
      )}

      {/* ------------------------------------------------------------ 入口与阶段范围 */}
      <section className="card wb-entry-scope" aria-labelledby="wb-entry-title">
        <div className="card-h">
          <div>
            <h2 className="card-title" id="wb-entry-title">
              生成入口与阶段范围
            </h2>
            <p className="card-sub">
              五类来源入口的阶段标注；P0 入口可经下方来源拆解使用，P1 入口仅保留范围声明。
            </p>
          </div>
          <div className="more">
            <span className="tagx">范围声明</span>
          </div>
        </div>
        <div className="card-b">
          <p className="wb-entry-lead">
            范围说明：P0 先交付 PRD / 口述 → 草稿；PR / 文档 / CI 失败标为 P1 · 规划中，仅保留入口声明，暂不提供操作。所有入口先
            AI 拆解 + 确认点，再按去向分岔：PRD / 口述 → 生成工作台；PR / CI → 待执行诊断；用例文档 → 对账确认。创建任务不会自动执行。
          </p>
          <div className="wb-entry-grid" role="list" aria-label="五类生成入口与阶段">
            <article className="wb-entry-card" role="listitem">
              <div className="wb-entry-top">
                <h3 className="wb-entry-name">PRD / 验收标准</h3>
                <span className="badge b-info">P0</span>
              </div>
              <p className="wb-entry-desc">
                按 AC 拆解，每条候选带原句引用；原文没有的单列「无原文依据」。
              </p>
              <span className="wb-entry-out">默认产出：草稿 1–3 条 / AC</span>
              <button
                type="button"
                className="btn sm wb-entry-cta"
                onClick={() => requestCreateTask('prd')}
              >
                新建 PRD 生成任务
              </button>
            </article>
            <article className="wb-entry-card" role="listitem">
              <div className="wb-entry-top">
                <h3 className="wb-entry-name">口述 / 贴一段文字</h3>
                <span className="badge b-info">P0</span>
              </div>
              <p className="wb-entry-desc">
                说几件事拆几条；缺的要素变成选项让你点，不用手写测试点。
              </p>
              <span className="wb-entry-out">默认产出：草稿按拆出条数</span>
              <button
                type="button"
                className="btn sm wb-entry-cta"
                onClick={() => requestCreateTask('dictation')}
              >
                新建口述生成任务
              </button>
            </article>
            <article className="wb-entry-card wb-entry-card-p1" role="listitem" aria-disabled="true">
              <div className="wb-entry-top">
                <h3 className="wb-entry-name">PR 问题 / 评审意见</h3>
                <span className="badge b-cv">P1 · 规划中</span>
              </div>
              <p className="wb-entry-desc">
                拆质疑点 → 匹配已有用例 → 建议动作（复测 / 入池 / 忽略）。
              </p>
              <span className="wb-entry-out">默认产出：0 条草稿</span>
              <span className="wb-entry-disabled">暂不可用：P1，PR 诊断链路尚未实现</span>
            </article>
            <article className="wb-entry-card wb-entry-card-p1" role="listitem" aria-disabled="true">
              <div className="wb-entry-top">
                <h3 className="wb-entry-name">用例文档</h3>
                <span className="badge b-cv">P1 · 规划中</span>
              </div>
              <p className="wb-entry-desc">
                猜列映射 → 语义去重 → 每行给状态与去向；旧预期只对照不采纳。
              </p>
              <span className="wb-entry-out">默认产出：0 条草稿（勾选才转）</span>
              <span className="wb-entry-disabled">暂不可用：P1，文档对账链路尚未实现</span>
            </article>
            <article className="wb-entry-card wb-entry-card-p1" role="listitem" aria-disabled="true">
              <div className="wb-entry-top">
                <h3 className="wb-entry-name">CI 流水线失败</h3>
                <span className="badge b-cv">P1 · 规划中</span>
              </div>
              <p className="wb-entry-desc">
                匹配已有用例 → 复现 → 归因四选一 → 断言提案 diff。
              </p>
              <span className="wb-entry-out">默认产出：0 条新用例</span>
              <span className="wb-entry-disabled">暂不可用：P1，CI 复现与归因链路尚未实现</span>
            </article>
          </div>
          <div className="callout wb-entry-scope-note" role="note">
            <span className="k">范围约定</span>
            <span className="grow">
              本期只交付 P0（PRD / 口述 → 草稿）；PR / 文档 / CI 标为 P1 · 规划中，入口保留仅作范围示意，不代表当前排期承诺。
            </span>
          </div>
        </div>
      </section>

      {/* ------------------------------------------------------------ 生成任务列表 / 新建（B3） */}
      <WorkbenchTaskBoard
        projectId={projectId}
        selectedTaskId={taskId}
        refreshKey={reloadToken}
        mockEnabled={mockEnabled}
        createRequest={createRequest}
        createEntry={createEntry}
        onSelectTask={(id) => setTaskIdInput(id)}
      />

      {/* ------------------------------------------------------------ 1 拆解 */}
      <section className="card" aria-labelledby="wb-sec-decompose">
        <div className="card-h">
          <div>
            <h2 className="card-title" id="wb-sec-decompose">
              <span className="wb-step-num">1</span>来源与 AI 拆解
            </h2>
            <p className="card-sub">
              POST /api/generate/decompose：按来源拆解候选卡与确认点；task_id 非空时挂到任务
            </p>
          </div>
          <div className="more">
            <span className="tagx">{mockEnabled ? 'mock 数据' : '真实 API'}</span>
          </div>
        </div>
        <div className="card-b wb-stack">
          <QueryError info={sourcesQ.error} onRetry={sourcesQ.reload} />
          <div className="wb-grid wb-grid-decompose">
            <label className="wb-field">
              <span className="wb-label">来源 source（{sourcesQ.data?.items.length ?? 0}）</span>
              <select
                className="wb-inp"
                value={sourceId}
                onChange={(event) => setSourceId(event.target.value)}
                disabled={sourcesQ.loading}
              >
                <option value="">{sourcesQ.loading ? '加载来源中…' : '请选择来源'}</option>
                {(sourcesQ.data?.items ?? []).map((source) => (
                  <option key={source.id} value={source.id}>
                    {source.title}（{source.kind} · {source.id} · {source.anchor_count} 锚点）
                  </option>
                ))}
              </select>
            </label>
            <label className="wb-field">
              <span className="wb-label">关联任务 task_id（可选）</span>
              <input
                className="wb-inp wb-inp-mono"
                value={taskIdInput}
                onChange={(event) => setTaskIdInput(event.target.value)}
                placeholder="TASK-261226-001"
              />
              <span className="wb-hint">
                格式 TASK-YYMMDD-NNN；可在上方「生成任务」列表点击选中，也可手填。非空时在下方「任务详情」回读任务与阶段产物。
              </span>
            </label>
            <div className="wb-field wb-field-action">
              <span className="wb-label">&nbsp;</span>
              <button
                type="button"
                className="btn primary"
                onClick={() => void handleDecompose()}
                disabled={busy !== null || !sourceId || !projectId}
              >
                {busy === 'decompose' ? '拆解中…' : '拆解为候选卡'}
              </button>
            </div>
          </div>
          {sourcesQ.data && sourcesQ.data.items.length === 0 && !sourcesQ.loading && (
            <div className="wb-empty">
              项目 <span className="mono">{projectId}</span> 下还没有来源。请到「数据源」页创建 PRD 来源，或在右上角打开{' '}
              <b>mock 模式</b> 用内置示例来源演示完整流程。新建任务后可先在上方选中它，再回来选择来源拆解。
            </div>
          )}
          <FeedbackView value={feedback.decompose} />
          {decomposeInfo && (
            <div className="wb-kv-row">
              <span className="tagx">source {decomposeInfo.source_id}</span>
              <span className="tagx">task {decomposeInfo.task_id ?? '未关联'}</span>
              <span className="tagx">候选 {decomposeInfo.candidates}</span>
              <span className="tagx">确认点 {decomposeInfo.points}</span>
              <span className="wb-hint">mock 模式重新拆解会重置演示候选集（真实后端追加候选）。</span>
            </div>
          )}
        </div>
      </section>

      {/* ------------------------------------------------------------ 2 确认点与候选卡 */}
      <section className="card" aria-labelledby="wb-sec-candidates">
        <div className="card-h">
          <div>
            <h2 className="card-title" id="wb-sec-candidates">
              <span className="wb-step-num">2</span>确认点与候选卡
            </h2>
            <p className="card-sub">
              确认点 resolve：adopt / merge / ignore / edit；整批采用 POST /candidate-pool/batch-adopt（部分跳过仍 200）
            </p>
          </div>
          <div className="more wb-badges">
            <span className="badge b-info">待确认 {statusCounts.proposed}</span>
            <span className="badge b-pass">已采用 {statusCounts.adopted}</span>
            <span className="badge b-brand">已合并 {statusCounts.merged}</span>
            <span className="badge b-draft">已忽略 {statusCounts.ignored}</span>
          </div>
        </div>
        <div className="card-b wb-stack">
          <QueryError info={pointsQ.error} onRetry={pointsQ.reload} />
          <QueryError info={candidatesQ.error} onRetry={candidatesQ.reload} />
          {pointsQ.loading && !pointsQ.data && <div className="muted">加载确认点…</div>}

          <div className="callout wb-constraint-callout" role="note">
            <span className="k">批量采用约束</span>
            <span className="grow">
              批量采用前必须满足：每条都有可追溯引用与 expected 来源；涉及金额 / 权限 / 幂等的高风险断言逐条确认；已被人工编辑过的卡片不得被
              AI 覆盖；同一断言命中多张卡时以人工选择为准。不满足者留待逐卡确认，不提供“一键全信”。
            </span>
          </div>
          <div className="wb-batch">
            <div className="wb-batch-main">
              <b>整批采用</b>
              <span className="muted">
                仅 proposed 可入池；已覆盖场景 / 多处匹配 / 已手工编辑 expected 的候选会被跳过并给出原因（skipped）。
              </span>
            </div>
            <button
              type="button"
              className="btn sm"
              onClick={() => void handleBatchAdopt()}
              disabled={busy !== null || proposedCandidates.length === 0}
            >
              {busy === 'batch' ? '整批采用中…' : `整批采用所选（${selectedBatchIds.length}）`}
            </button>
          </div>
          <FeedbackView value={feedback.batch} />
          {batchResult && (
            <div className="wb-batch-result">
              <div className="wb-kv-row">
                <span className="wb-block-label">adopted（{batchResult.adopted.length}）</span>
                {batchResult.adopted.length === 0 ? (
                  <span className="muted">无</span>
                ) : (
                  batchResult.adopted.map((id) => (
                    <span key={id} className="tagx">
                      {id}
                    </span>
                  ))
                )}
              </div>
              {batchResult.skipped.length > 0 && (
                <ul className="wb-skip-list">
                  {batchResult.skipped.map((item) => (
                    <li key={item.candidate_id}>
                      <span className="tagx">{item.candidate_id}</span>
                      <span className="wb-skip-reason">{BATCH_SKIP_LABEL[item.reason] ?? item.reason}</span>
                      <span className="muted mono">({item.reason})</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <FeedbackView value={feedback.resolve} />

          {!pointsQ.loading && points.length === 0 && (
            <div className="wb-empty">
              还没有候选卡与确认点：在步骤 1 选择来源并点「拆解为候选卡」（mock 模式直接可用）。
            </div>
          )}

          <div className="wb-cand-list">
            {orderedPoints.map((point) => {
              const candidate = candidateById.get(point.candidate_id)
              if (!candidate) {
                return (
                  <article key={point.id} className="wb-cand-card is-missing">
                    <div className="wb-cand-head">
                      <h3 className="wb-cand-title">确认点 {point.id} 引用的候选 {point.candidate_id} 未在列表中找到</h3>
                      <span className={`badge ${point.status === 'open' ? 'b-info' : 'b-draft'}`}>
                        确认点 {point.status}
                      </span>
                    </div>
                  </article>
                )
              }
              const isOpen = point.status === 'open'
              const cardBusy = busy === `resolve:${candidate.id}`
              const editing = editingId === candidate.id
              const merging = mergeFor === candidate.id
              const mergeTargets = adoptTargetsAll.filter((item) => item.id !== candidate.id)
              const isNoBasis = isBlankValue(candidate.suggested_expected) || !candidate.citation
              return (
                <article
                  key={point.id}
                  className={`wb-cand-card${isOpen ? '' : ' is-resolved'}${candidate.status === 'ignored' ? ' is-ignored' : ''}`}
                >
                  <div className="wb-cand-head">
                    <div className="wb-cand-title-wrap">
                      {isOpen && candidate.status === 'proposed' && (
                        <label className="wb-check" title="选入整批采用">
                          <input
                            type="checkbox"
                            checked={batchSel[candidate.id] !== false}
                            onChange={(event) => {
                              const checked = event.target.checked
                              setBatchSel((prev) => ({ ...prev, [candidate.id]: checked }))
                            }}
                            disabled={busy !== null}
                            aria-label={`选入整批采用：${candidate.title}`}
                          />
                        </label>
                      )}
                      <h3 className="wb-cand-title">{candidate.title}</h3>
                    </div>
                    <div className="wb-badges">
                      <span className={`badge ${candidateStatusBadge(candidate.status)}`}>
                        {CANDIDATE_STATUS_LABEL[candidate.status]}（{candidate.status}）
                      </span>
                      <span className={`badge ${isOpen ? 'b-info' : 'b-draft'}`}>
                        确认点 {point.status === 'open' ? 'open' : 'resolved'}
                      </span>
                      <span className="tagx">场景 {candidate.scenario_type}</span>
                      <span className="tagx">权威 {candidate.authority_level}</span>
                      {candidate.task_id && <span className="tagx">任务 {candidate.task_id}</span>}
                      <span className="tagx">{candidate.id}</span>
                    </div>
                  </div>
                  {point.prompt && <p className="wb-cand-prompt muted">{point.prompt}</p>}
                  <div className="wb-cand-grid">
                    <div className="wb-cand-col">
                      <div className="wb-block-label">前置条件</div>
                      {candidate.preconditions.length > 0 ? (
                        <ul className="wb-bullets">
                          {candidate.preconditions.map((item, index) => (
                            <li key={index}>{item}</li>
                          ))}
                        </ul>
                      ) : (
                        <span className="muted">—</span>
                      )}
                      <div className="wb-block-label">步骤（{candidate.steps.length}）</div>
                      {candidate.steps.length > 0 ? (
                        <ol className="wb-steps">
                          {candidate.steps.map((step, index) => (
                            <li key={index}>
                              <span className="wb-step-action">{step.action}</span>
                              {step.target && <span className="tagx mono">{step.target}</span>}
                              {step.input && Object.keys(step.input).length > 0 && (
                                <code className="wb-inline-code">{compactJson(step.input)}</code>
                              )}
                            </li>
                          ))}
                        </ol>
                      ) : (
                        <span className="muted">—</span>
                      )}
                      <div className="wb-block-label">数据 data</div>
                      <pre className="wb-pre wb-pre-sm">{jsonPretty(candidate.data ?? {})}</pre>
                    </div>
                    <div className="wb-cand-col">
                      <div className="wb-block-label">建议 expected</div>
                      {isBlankValue(candidate.suggested_expected) ? (
                        <div className="wb-nobasis">
                          无依据 · expected 留空（需人工补 expected，或保留空断言占位；评审 / 编译 / dry-run / 入库四道守卫会
                          422 阻断）
                        </div>
                      ) : (
                        <div className="wb-expected">
                          <code className="wb-inline-code">{fmtExpected(candidate.suggested_expected)}</code>
                          <span
                            className={`badge ${
                              candidate.expected_basis === 'l1_source'
                                ? 'b-brand'
                                : candidate.expected_basis === 'human_confirmed'
                                  ? 'b-info'
                                  : 'b-draft'
                            }`}
                          >
                            {candidate.expected_basis === 'l1_source'
                              ? 'l1_source 原文依据'
                              : candidate.expected_basis === 'human_confirmed'
                                ? 'human_confirmed 人工确认'
                                : '未声明依据'}
                          </span>
                        </div>
                      )}
                      <div className="wb-block-label">引用依据（citation）</div>
                      {candidate.citation ? (
                        <CitationMini citation={candidate.citation} />
                      ) : (
                        <div className="wb-nobasis">无依据（citation 为空）</div>
                      )}
                      {(candidate.dedupe_key || candidate.merged_into_id) && (
                        <div className="wb-cite-meta">
                          {candidate.dedupe_key && (
                            <>
                              <span className="muted">dedupe_key</span>
                              <span className="mono">{candidate.dedupe_key}</span>
                            </>
                          )}
                          {candidate.merged_into_id && (
                            <>
                              <span className="muted">merged_into</span>
                              <span className="mono">{candidate.merged_into_id}</span>
                            </>
                          )}
                        </div>
                      )}
                      {isNoBasis && candidate.expected_basis === 'l1_source' && candidate.citation && (
                        <div className="wb-hint wb-hint-warn">expected 非空但缺少 citation：不满足 l1_source 依据。</div>
                      )}
                    </div>
                  </div>

                  {isOpen ? (
                    <div className="wb-cand-actions">
                      <button
                        type="button"
                        className="btn sm primary"
                        disabled={busy !== null}
                        onClick={() => void handleResolve(point, { action: 'adopt' })}
                      >
                        {cardBusy ? '处理中…' : 'adopt 采用'}
                      </button>
                      <button
                        type="button"
                        className="btn sm"
                        disabled={busy !== null}
                        onClick={() => startMerge(candidate)}
                        aria-expanded={merging}
                      >
                        merge 合并…
                      </button>
                      <button
                        type="button"
                        className="btn sm"
                        disabled={busy !== null}
                        onClick={() => void handleResolve(point, { action: 'ignore' })}
                      >
                        ignore 忽略
                      </button>
                      <button
                        type="button"
                        className="btn sm"
                        disabled={busy !== null}
                        onClick={() => startEdit(candidate)}
                        aria-expanded={editing}
                      >
                        {editing ? '收起 edit 编辑' : 'edit 编辑…'}
                      </button>
                    </div>
                  ) : (
                    <div className="wb-cand-resolved">
                      已处理：
                      <b>{point.action ? `${ACTION_LABEL[point.action]}（${point.action}）` : '—'}</b>
                      {point.actor && (
                        <>
                          {' · '}actor <span className="mono">{point.actor}</span>
                        </>
                      )}
                      {point.resolved_at && <>{' · '}{fmtTime(point.resolved_at)}</>}
                      {point.merged_into_id && (
                        <>
                          {' · '}merged_into <span className="mono">{point.merged_into_id}</span>
                        </>
                      )}
                      {point.comment && <>{' · '}备注：{point.comment}</>}
                    </div>
                  )}

                  {merging && isOpen && (
                    <div className="wb-subpanel">
                      <div className="wb-block-label">merge 目标（必须为已 adopted 的同项目候选）</div>
                      {mergeTargets.length === 0 ? (
                        <div className="wb-hint wb-hint-warn">
                          暂无可合并目标：merge 目标必须是已采用（adopted）候选，请先对目标候选执行 adopt（或整批采用）。
                        </div>
                      ) : (
                        <div className="wb-inline-row">
                          <select
                            className="wb-inp wb-inp-sm"
                            value={mergeTarget}
                            onChange={(event) => setMergeTarget(event.target.value)}
                            aria-label="合并目标候选"
                          >
                            <option value="">选择已采用候选…</option>
                            {mergeTargets.map((target) => (
                              <option key={target.id} value={target.id}>
                                {target.id} · {target.title}
                              </option>
                            ))}
                          </select>
                          <button
                            type="button"
                            className="btn sm primary"
                            disabled={busy !== null || !mergeTarget}
                            onClick={() => void handleResolve(point, { action: 'merge', merged_into_id: mergeTarget })}
                          >
                            确认合并
                          </button>
                          <span className="wb-hint">合并后本候选 status=merged，目标权威级取较高者。</span>
                        </div>
                      )}
                    </div>
                  )}

                  {editing && isOpen && editModel && (
                    <div className="wb-subpanel">
                      <div className="wb-grid wb-grid-2">
                        <label className="wb-field">
                          <span className="wb-label">标题 title</span>
                          <input
                            className="wb-inp"
                            value={editModel.title}
                            onChange={(event) => setEditModel({ ...editModel, title: event.target.value })}
                          />
                        </label>
                        <label className="wb-field">
                          <span className="wb-label">场景 scenario_type</span>
                          <select
                            className="wb-inp"
                            value={editModel.scenarioType}
                            onChange={(event) =>
                              setEditModel({ ...editModel, scenarioType: event.target.value as ScenarioType })
                            }
                          >
                            {SCENARIO_TYPES.map((value) => (
                              <option key={value} value={value}>
                                {value} · {SCENARIO_LABELS[value]}
                              </option>
                            ))}
                          </select>
                        </label>
                      </div>
                      <div className="wb-grid wb-grid-2">
                        <label className="wb-field">
                          <span className="wb-label">前置条件（每行一条）</span>
                          <textarea
                            className="wb-textarea"
                            rows={2}
                            value={editModel.preconditions}
                            onChange={(event) =>
                              setEditModel({ ...editModel, preconditions: event.target.value })
                            }
                          />
                        </label>
                        <label className="wb-field">
                          <span className="wb-label">建议 expected（留空 = 无依据 / 空断言）</span>
                          <input
                            className="wb-inp"
                            value={editModel.suggestedExpected}
                            onChange={(event) =>
                              setEditModel({ ...editModel, suggestedExpected: event.target.value })
                            }
                            placeholder="如 ¥169.20 / 169.2 / true"
                          />
                          <span className="wb-hint">
                            edit 后候选标为 adopted，expected 非空时 basis=human_confirmed（不再引用原文）。
                          </span>
                        </label>
                      </div>
                      <div className="wb-grid wb-grid-2">
                        <label className="wb-field">
                          <span className="wb-label">步骤 steps（JSON 数组：action / target / input）</span>
                          <textarea
                            className="wb-textarea wb-mono"
                            rows={4}
                            value={editModel.stepsJson}
                            onChange={(event) => setEditModel({ ...editModel, stepsJson: event.target.value })}
                          />
                        </label>
                        <label className="wb-field">
                          <span className="wb-label">数据 data（JSON 对象）</span>
                          <textarea
                            className="wb-textarea wb-mono"
                            rows={4}
                            value={editModel.dataJson}
                            onChange={(event) => setEditModel({ ...editModel, dataJson: event.target.value })}
                          />
                        </label>
                      </div>
                      <div className="wb-inline-row">
                        <button
                          type="button"
                          className="btn sm primary"
                          disabled={busy !== null}
                          onClick={() => submitEdit(point, candidate)}
                        >
                          保存编辑（action=edit）
                        </button>
                        <button
                          type="button"
                          className="btn sm"
                          disabled={busy !== null}
                          onClick={() => {
                            setEditingId(null)
                            setEditModel(null)
                          }}
                        >
                          取消
                        </button>
                        <span className="wb-hint">edit 会把候选置为 adopted 并标记 meta.expected_edited。</span>
                      </div>
                    </div>
                  )}
                </article>
              )
            })}
          </div>
        </div>
      </section>

      {/* ------------------------------------------------------------ 3 候选池 */}
      <section className="card" aria-labelledby="wb-sec-pool">
        <div className="card-h">
          <div>
            <h2 className="card-title" id="wb-sec-pool">
              <span className="wb-step-num">3</span>候选池（adopted）
            </h2>
            <p className="card-sub">
              GET /api/projects/{projectId}/candidate-pool：adopted 代表卡（同 dedupe_key 保留最高权威级），可选包含 merged
            </p>
          </div>
          <div className="more wb-inline-row">
            <label className="wb-check">
              <input
                type="checkbox"
                checked={includeMerged}
                onChange={(event) => setIncludeMerged(event.target.checked)}
              />
              <span>包含 merged</span>
            </label>
            <button type="button" className="btn sm" onClick={poolQ.reload} disabled={poolQ.loading}>
              刷新池
            </button>
          </div>
        </div>
        <div className="card-b wb-stack">
          <QueryError info={poolQ.error} onRetry={poolQ.reload} />
          {poolQ.loading && !poolQ.data && <div className="muted">加载候选池…</div>}
          {poolQ.data && poolQ.data.items.length === 0 && (
            <div className="wb-empty">
              候选池为空：先在「确认点与候选卡」里 adopt / edit / 整批采用；merge 目标候选必须先 adopt。
            </div>
          )}
          <div className="wb-pool-grid">
            {(poolQ.data?.items ?? []).map((item) => (
              <article key={item.id} className="wb-pool-card">
                <div className="wb-cand-head">
                  <h3 className="wb-cand-title">{item.title}</h3>
                  <div className="wb-badges">
                    <span className={`badge ${candidateStatusBadge(item.status)}`}>
                      {CANDIDATE_STATUS_LABEL[item.status]}
                    </span>
                    <span className="tagx">场景 {item.scenario_type}</span>
                    <span className="tagx">权威 {item.authority_level}</span>
                  </div>
                </div>
                <div className="wb-cite-meta">
                  <span className="tagx">{item.id}</span>
                  {item.dedupe_key && <span className="tagx">dedupe {shortHash(item.dedupe_key, 12)}</span>}
                  {item.merged_into_id && <span className="tagx">merged_into {item.merged_into_id}</span>}
                </div>
                {item.preconditions.length > 0 && (
                  <ul className="wb-bullets">
                    {item.preconditions.map((line, index) => (
                      <li key={index}>{line}</li>
                    ))}
                  </ul>
                )}
                {isBlankValue(item.suggested_expected) ? (
                  <div className="wb-nobasis">无依据 · expected 留空</div>
                ) : (
                  <div className="wb-expected">
                    <code className="wb-inline-code">{fmtExpected(item.suggested_expected)}</code>
                    <span
                      className={`badge ${item.expected_basis === 'l1_source' ? 'b-brand' : 'b-info'}`}
                    >
                      {item.expected_basis === 'l1_source' ? 'l1_source 原文依据' : 'human_confirmed 人工确认'}
                    </span>
                  </div>
                )}
                {item.citation ? (
                  <CitationMini citation={item.citation} />
                ) : (
                  <div className="wb-nobasis">无依据（citation 为空）</div>
                )}
                <div className="wb-pool-actions">
                  <button
                    type="button"
                    className="btn sm primary"
                    onClick={() => handleDraftFromCandidate(item)}
                    disabled={item.status !== 'adopted' || busy !== null}
                  >
                    生成 CaseSpec 草稿 →
                  </button>
                  {item.status === 'merged' && <span className="muted wb-small">merged 仅展示，不生成草稿</span>}
                </div>
              </article>
            ))}
          </div>
        </div>
      </section>

      {/* ------------------------------------------------------------ 4 CaseSpec 草稿 / 版本 / 阶段 */}
      <section className="card" ref={editorRef} aria-labelledby="wb-sec-spec">
        <div className="card-h">
          <div>
            <h2 className="card-title" id="wb-sec-spec">
              <span className="wb-step-num">4</span>CaseSpec 草稿 / 版本 / 评审 / 编译 / dry-run / 入库 / 回滚
            </h2>
            <p className="card-sub">
              POST /specs · PUT /specs/{'{case_id}'}/draft · POST .../versions/{'{version}'}/review · GET .../diff ·
              POST .../compile · .../dry-run · .../commit · POST .../rollback
            </p>
          </div>
          <div className="more wb-inline-row">
            <button type="button" className="btn sm" onClick={handleNewDraft} disabled={busy !== null}>
              新建草稿
            </button>
            <button type="button" className="btn sm" onClick={specsQ.reload} disabled={specsQ.loading}>
              刷新列表
            </button>
          </div>
        </div>
        <div className="card-b wb-stack">
          <QueryError info={specsQ.error} onRetry={specsQ.reload} />
          {specsQ.loading && !specsQ.data && <div className="muted">加载用例列表…</div>}
          {specsQ.data && specsQ.data.items.length === 0 && (
            <div className="wb-empty">
              还没有 CaseSpec 草稿：从候选池「生成 CaseSpec 草稿 →」，或点右上「新建草稿」。
            </div>
          )}
          {(specsQ.data?.items ?? []).length > 0 && (
            <div className="wb-spec-list" aria-label="用例列表（最新版本）">
              {(specsQ.data?.items ?? []).map((item) => (
                <button
                  key={item.case_id}
                  type="button"
                  className={`wb-spec-row${item.case_id === selectedCaseId ? ' on' : ''}`}
                  onClick={() => pickCase(item.case_id, item.version)}
                  aria-current={item.case_id === selectedCaseId}
                >
                  <span className="wb-spec-row-main">
                    <span className="wb-spec-row-title">
                      <span className="mono">{item.case_id}</span> <span className="muted">v{item.version}</span>
                    </span>
                    <span className="muted wb-small">
                      更新 {fmtTime(item.updated_at)} · by {item.created_by} · hash {shortHash(item.spec_hash, 8)}
                    </span>
                  </span>
                  <span className="wb-badges">
                    <span className={`badge ${versionStatusBadge(item.status)}`}>{item.status}</span>
                    <span className={`badge ${reviewBadge(item.review_status)}`}>
                      review {item.review_status}
                    </span>
                    {item.stale && (
                      <span className="badge b-cv" title={item.stale_reason ?? undefined}>
                        stale
                      </span>
                    )}
                  </span>
                </button>
              ))}
            </div>
          )}

          {!selectedCaseId && (
            <div className="wb-hint">
              点击上方用例行选择用例；或新建草稿 / 从候选生成草稿。选中后显示版本列表、阶段条、评审 / 编译 / dry-run / 入库 /
              回滚与版本 diff。
            </div>
          )}

          {selectedCaseId && (
            <div className="wb-spec-detail">
              <div className="wb-spec-detail-head">
                <div className="wb-section-title">
                  用例 <span className="mono">{selectedCaseId}</span> 的版本
                </div>
                <div className="wb-inline-row">
                  {versionsQ.loading && <span className="muted wb-small">加载版本…</span>}
                  {latestVersion !== null && <span className="tagx">最新 v{latestVersion}</span>}
                </div>
              </div>
              <QueryError info={versionsQ.error} onRetry={versionsQ.reload} />
              <div className="wb-version-tabs" role="tablist" aria-label="版本列表">
                {versionItems.map((item) => (
                  <button
                    key={item.version}
                    type="button"
                    role="tab"
                    aria-selected={selectedVersion === item.version}
                    className={`wb-version-tab${selectedVersion === item.version ? ' on' : ''}`}
                    onClick={() => pickVersion(item.version)}
                  >
                    <span className="wb-version-tab-title">
                      v{item.version}
                      {item.version === latestVersion ? ' · 最新' : ''}
                    </span>
                    <span className="wb-badges">
                      <span className={`badge ${versionStatusBadge(item.status)}`}>{item.status}</span>
                      <span className={`badge ${reviewBadge(item.review_status)}`}>{item.review_status}</span>
                      {item.stale && <span className="badge b-cv">stale</span>}
                    </span>
                  </button>
                ))}
              </div>
              <QueryError info={versionDetailQ.error} onRetry={versionDetailQ.reload} />
              {versionDetailQ.loading && !detail && <div className="muted">加载版本内容…</div>}
              {detail && detail.case_id === selectedCaseId && detail.version === selectedVersion && (
                <>
                  <StageBar
                    version={detail}
                    compile={currentCompile}
                    dryRun={currentDryRun}
                    commit={currentCommit}
                  />
                </>
              )}

              <div className="wb-grid wb-grid-2 wb-stage-actions">
                {/* 评审 */}
                <div className="wb-panel">
                  <div className="wb-section-title">评审（approve / reject）</div>
                  <p className="muted wb-small">
                    POST .../review：仅 draft 且 review_status=pending/rejected；先跑空断言守卫（422{' '}
                    <code>empty_assertion</code>）；reject 必须填写 comment。
                  </p>
                  <textarea
                    className="wb-textarea"
                    rows={2}
                    value={reviewComment}
                    onChange={(event) => setReviewComment(event.target.value)}
                    placeholder="评审意见 comment（reject 必填；approve 可选）"
                    aria-label="评审意见"
                  />
                  <div className="wb-inline-row">
                    <button
                      type="button"
                      className="btn sm primary"
                      disabled={!canActOnVersion}
                      onClick={() => handleReview('approve')}
                    >
                      {busy === 'review:approve' ? '提交中…' : 'approve 通过'}
                    </button>
                    <button
                      type="button"
                      className="btn sm danger"
                      disabled={!canActOnVersion}
                      onClick={() => handleReview('reject')}
                    >
                      {busy === 'review:reject' ? '提交中…' : 'reject 驳回'}
                    </button>
                    <span className="wb-hint">reject 留空 comment → 422 invalid_input。</span>
                  </div>
                  <FeedbackView value={feedback.review} />
                </div>

                {/* 编译 */}
                <div className="wb-panel">
                  <div className="wb-section-title">编译（compile）</div>
                  <p className="muted wb-small">
                    POST .../compile：需 review_status=approved 且非 stale；空断言守卫（stage=compile）；同 hash 重复编译
                    返回 already_compiled。
                  </p>
                  <div className="wb-inline-row">
                    <button
                      type="button"
                      className="btn sm primary"
                      disabled={!canActOnVersion}
                      onClick={handleCompile}
                    >
                      {busy === 'compile' ? '编译中…' : 'compile 编译'}
                    </button>
                    {currentCompile && (
                      <span className={`badge ${currentCompile.status === 'compiled' ? 'b-pass' : 'b-info'}`}>
                        {currentCompile.status}
                      </span>
                    )}
                  </div>
                  {currentCompile && (
                    <div className="wb-result">
                      <div className="wb-kv-row">
                        <span className="tagx">spec {currentCompile.spec_path}</span>
                        <span className="tagx">test {currentCompile.test_path}</span>
                      </div>
                    </div>
                  )}
                  <FeedbackView value={feedback.compile} />
                </div>

                {/* dry-run */}
                <div className="wb-panel">
                  <div className="wb-section-title">dry-run</div>
                  <p className="muted wb-small">
                    POST .../dry-run：需已有编译产物；attempts 1–2；两次结果不一致 → flaky=true（仅标签）且
                    needs_revision=true（失败进入修订，不自动改 spec）。
                  </p>
                  <div className="wb-inline-row">
                    <label className="wb-inline-field">
                      <span>attempts</span>
                      <select
                        className="wb-inp wb-inp-sm"
                        value={dryAttempts}
                        onChange={(event) =>
                          setDryAttempts(Number(event.target.value) === 2 ? 2 : 1)
                        }
                        aria-label="dry-run attempts"
                      >
                        <option value={1}>1</option>
                        <option value={2}>2</option>
                      </select>
                    </label>
                    <button
                      type="button"
                      className="btn sm primary"
                      disabled={!canActOnVersion}
                      onClick={handleDryRun}
                    >
                      {busy === 'dryRun' ? '执行中…' : 'dry-run 运行'}
                    </button>
                    {mockEnabled && mockScenario === 'flaky' && (
                      <span className="tagx">mock 场景 flaky：固定返回 failed + passed</span>
                    )}
                  </div>
                  {currentDryRun && (
                    <div className="wb-result">
                      <div className="wb-kv-row">
                        <span className={`badge ${runOutcomeBadge(currentDryRun.status)}`}>
                          {currentDryRun.status}
                        </span>
                        {currentDryRun.flaky && <span className="badge b-cv">flaky</span>}
                        {currentDryRun.needs_revision && <span className="badge b-fail">needs_revision</span>}
                      </div>
                      <ul className="wb-attempts">
                        {currentDryRun.attempts.map((attempt) => (
                          <li key={attempt.attempt}>
                            <span className="tagx">#{attempt.attempt}</span>
                            <span className={`badge ${runOutcomeBadge(attempt.status)}`}>{attempt.status}</span>
                            {attempt.duration_ms != null && (
                              <span className="muted">{attempt.duration_ms} ms</span>
                            )}
                            <code className="wb-inline-code">{compactJson(attempt.summary)}</code>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  <FeedbackView value={feedback.dryRun} />
                </div>

                {/* commit + rollback */}
                <div className="wb-panel">
                  <div className="wb-section-title">入库（commit）与回滚（rollback）</div>
                  <p className="muted wb-small">
                    POST .../commit：需评审通过 + 已编译 + dry-run 通过 + 非 stale；单写者提交 spec.json + test_case.py。
                    POST .../rollback：对已入库 commit 生成新的 revert 提交，版本标 deprecated。
                  </p>
                  <div className="wb-inline-row">
                    <button
                      type="button"
                      className="btn sm primary"
                      disabled={!canActOnVersion}
                      onClick={handleCommit}
                    >
                      {busy === 'commit' ? '入库中…' : 'commit 入库'}
                    </button>
                    {currentCommit && (
                      <span className="badge b-pass">active · {shortHash(currentCommit.commit_sha, 10)}</span>
                    )}
                  </div>
                  {currentCommit && (
                    <div className="wb-result">
                      <div className="wb-kv-row">
                        <span className="tagx">commit {shortHash(currentCommit.commit_sha, 18)}</span>
                        <span className="tagx">{currentCommit.spec_path}</span>
                        <span className="tagx">{currentCommit.test_path}</span>
                      </div>
                      {currentCommit.commit_message && (
                        <div className="muted wb-small">{currentCommit.commit_message}</div>
                      )}
                    </div>
                  )}
                  <FeedbackView value={feedback.commit} />
                  <div className="wb-rollback">
                    <label className="wb-field">
                      <span className="wb-label">回滚目标 commit_sha（7–64 位）</span>
                      <input
                        className="wb-inp wb-inp-mono"
                        value={rollbackSha}
                        onChange={(event) => setRollbackSha(event.target.value)}
                        placeholder="入库成功后自动填入；也可粘贴历史 commit_sha"
                      />
                    </label>
                    <label className="wb-field">
                      <span className="wb-label">回滚原因 reason（可选）</span>
                      <input
                        className="wb-inp"
                        value={rollbackReason}
                        onChange={(event) => setRollbackReason(event.target.value)}
                        placeholder="如：断言误判 / 回归失败"
                      />
                    </label>
                    <div className="wb-inline-row">
                      <button
                        type="button"
                        className="btn sm danger"
                        disabled={!canActOnVersion || !rollbackSha.trim()}
                        onClick={handleRollback}
                      >
                        {busy === 'rollback' ? '回滚中…' : 'rollback 回滚'}
                      </button>
                      <span className="wb-hint">仅当前用例的 active 入库提交可回滚。</span>
                    </div>
                  </div>
                  <FeedbackView value={feedback.rollback} />
                </div>
              </div>

              {/* diff */}
              <div className="wb-panel wb-diff">
                <div className="wb-section-title">版本 diff</div>
                <p className="muted wb-small">
                  GET /diff?from_version&amp;to_version：字段级差异（JSON pointer 路径 + before / after）。
                </p>
                <div className="wb-inline-row">
                  <label className="wb-inline-field">
                    <span>from</span>
                    <select
                      className="wb-inp wb-inp-sm"
                      value={diffFrom ?? ''}
                      onChange={(event) => {
                        setDiffFrom(event.target.value ? Number(event.target.value) : null)
                        setDiffResult(null)
                        setStageFeedback('diff', undefined)
                      }}
                      aria-label="diff from 版本"
                    >
                      <option value="">—</option>
                      {versionItems.map((item) => (
                        <option key={item.version} value={item.version}>
                          v{item.version}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="wb-inline-field">
                    <span>to</span>
                    <select
                      className="wb-inp wb-inp-sm"
                      value={diffTo ?? ''}
                      onChange={(event) => {
                        setDiffTo(event.target.value ? Number(event.target.value) : null)
                        setDiffResult(null)
                        setStageFeedback('diff', undefined)
                      }}
                      aria-label="diff to 版本"
                    >
                      <option value="">—</option>
                      {versionItems.map((item) => (
                        <option key={item.version} value={item.version}>
                          v{item.version}
                        </option>
                      ))}
                    </select>
                  </label>
                  <button
                    type="button"
                    className="btn sm"
                    disabled={busy !== null || diffFrom === null || diffTo === null}
                    onClick={() => void handleDiff()}
                  >
                    {busy === 'diff' ? '计算中…' : '计算 diff'}
                  </button>
                </div>
                <FeedbackView value={feedback.diff} />
                {diffResult && (
                  <div className="wb-diff-result">
                    <div className="wb-kv-row">
                      <span className="tagx">{diffResult.case_id}</span>
                      <span className="tagx">
                        v{diffResult.from_version} → v{diffResult.to_version}
                      </span>
                      <span className="tagx">
                        hash {shortHash(diffResult.from_hash, 8)} → {shortHash(diffResult.to_hash, 8)}
                      </span>
                      <span className="badge b-info">{diffResult.changes.length} 处变更</span>
                    </div>
                    {diffResult.changes.length === 0 ? (
                      <div className="wb-empty">两个版本 spec 完全一致（无字段级差异）。</div>
                    ) : (
                      <ul className="wb-changes">
                        {diffResult.changes.map((change, index) => (
                          <li key={`${change.path}-${index}`} className={`wb-change is-${change.change}`}>
                            <div className="wb-change-head">
                              <span className={`badge ${changeBadge(change.change)}`}>{change.change}</span>
                              <code className="wb-inline-code">{change.path}</code>
                            </div>
                            <div className="wb-change-body">
                              {change.change !== 'added' && (
                                <pre className="wb-pre wb-pre-sm wb-change-before">{jsonPretty(change.before)}</pre>
                              )}
                              {change.change !== 'removed' && (
                                <pre className="wb-pre wb-pre-sm wb-change-after">{jsonPretty(change.after)}</pre>
                              )}
                            </div>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* 草稿编辑器 */}
          <div className="wb-editor">
            {!draft ? (
              <div className="wb-empty">
                选择上方用例版本以载入草稿，或点「新建草稿」/ 在候选池「生成 CaseSpec 草稿 →」。
              </div>
            ) : (
              <form className="wb-stack" onSubmit={(event) => void handleDecomposeSubmit(event)}>
                <div className="wb-editor-head">
                  <div>
                    <div className="wb-section-title">
                      {draft.isNew
                        ? '新建 CaseSpec 草稿（未保存）'
                        : `CaseSpec 草稿 ${draft.caseId}（基于 v${draft.version}${draft.baseStatus ? ` · ${draft.baseStatus}` : ''}）`}
                    </div>
                    <div className="muted wb-small">{editorModeHint}</div>
                  </div>
                  <div className="wb-badges">
                    {draftDirty && <span className="badge b-cv">未保存修改</span>}
                    {!canEdit && <span className="badge b-draft">历史版本只读</span>}
                    {emptyAssertionKeys.length > 0 && (
                      <span className="badge b-cv">空断言 {emptyAssertionKeys.length}</span>
                    )}
                  </div>
                </div>

                {emptyAssertionKeys.length > 0 && (
                  <div className="wb-feedback warn" role="status">
                    <span className="wb-feedback-mark" aria-hidden="true">
                      !
                    </span>
                    <div className="wb-feedback-main">
                      <div className="wb-feedback-title">
                        空断言（{emptyAssertionKeys.join('、')}）：允许保存为 draft，但不会通过四道守卫
                      </div>
                      <div className="wb-feedback-sub">
                        评审 / 编译 / dry-run / 入库任一动作都会 422 返回 <code>empty_assertion</code>
                        （details.missing_assertions 列出空断言 key）。请补 expected 并声明依据（l1_source + citation 或
                        human_confirmed + confirmed_by）后再进入下游。
                      </div>
                    </div>
                  </div>
                )}

                {draftBuild && draftBuild.errors.length > 0 && (
                  <div className="wb-feedback fail" role="alert">
                    <span className="wb-feedback-mark" aria-hidden="true">
                      ×
                    </span>
                    <div className="wb-feedback-main">
                      <div className="wb-feedback-title">
                        草稿校验未通过（{draftBuild.errors.length} 项）— 修正后才能保存
                      </div>
                      <ul className="wb-error-list">
                        {draftBuild.errors.map((message, index) => (
                          <li key={index}>{message}</li>
                        ))}
                      </ul>
                    </div>
                  </div>
                )}

                <fieldset className="wb-fieldset" disabled={!canEdit || busy === 'save'}>
                  <legend className="wb-sr-only">CaseSpec 字段</legend>
                  <div className="wb-grid wb-grid-form">
                    <label className="wb-field">
                      <span className="wb-label">case_id</span>
                      <input
                        className="wb-inp wb-inp-mono"
                        value={draft.caseId}
                        onChange={(event) => updateDraft({ caseId: event.target.value })}
                        disabled={!draft.isNew}
                        placeholder="TC-SAMPLE-01"
                      />
                      <span className="wb-hint">{draft.isNew ? '形如 TC-0142 / TC-SAMPLE-01' : '已存在用例的 case_id 不可改'}</span>
                    </label>
                    <label className="wb-field wb-span-2">
                      <span className="wb-label">title</span>
                      <input
                        className="wb-inp"
                        value={draft.title}
                        onChange={(event) => updateDraft({ title: event.target.value })}
                        placeholder="用例标题（≤200 字符）"
                      />
                    </label>
                    <label className="wb-field">
                      <span className="wb-label">priority</span>
                      <select
                        className="wb-inp"
                        value={draft.priority}
                        onChange={(event) => updateDraft({ priority: event.target.value as CasePriority })}
                      >
                        {CASE_PRIORITIES.map((value) => (
                          <option key={value} value={value}>
                            {value}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>

                  <div className="wb-grid wb-grid-form">
                    <label className="wb-field">
                      <span className="wb-label">scenario_type</span>
                      <select
                        className="wb-inp"
                        value={draft.scenarioType}
                        onChange={(event) => updateDraft({ scenarioType: event.target.value as ScenarioType })}
                      >
                        {SCENARIO_TYPES.map((value) => (
                          <option key={value} value={value}>
                            {value} · {SCENARIO_LABELS[value]}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="wb-field">
                      <span className="wb-label">authority</span>
                      <select
                        className="wb-inp"
                        value={draft.authority}
                        onChange={(event) => updateDraft({ authority: event.target.value as AuthorityLevel })}
                      >
                        {AUTHORITY_LEVELS.map((value) => (
                          <option key={value} value={value}>
                            {value}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="wb-field">
                      <span className="wb-label">journey（可选）</span>
                      <input
                        className="wb-inp"
                        value={draft.journey}
                        onChange={(event) => updateDraft({ journey: event.target.value })}
                        placeholder="如 J1 结算主路径"
                      />
                    </label>
                    <label className="wb-field">
                      <span className="wb-label">tags（逗号分隔）</span>
                      <input
                        className="wb-inp"
                        value={draft.tags}
                        onChange={(event) => updateDraft({ tags: event.target.value })}
                        placeholder="如 settlement, coupon"
                      />
                    </label>
                  </div>

                  <div className="wb-subsection">
                    <div className="wb-subsection-head">
                      <div className="wb-section-title">origin 与 citation（原文锚点）</div>
                    </div>
                    <div className="wb-grid wb-grid-form">
                      <label className="wb-field">
                        <span className="wb-label">origin.source_type</span>
                        <select
                          className="wb-inp"
                          value={draft.sourceType}
                          onChange={(event) => updateDraft({ sourceType: event.target.value as SourceType })}
                        >
                          {SOURCE_TYPES.map((value) => (
                            <option key={value} value={value}>
                              {value}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="wb-field">
                        <span className="wb-label">origin.source_id</span>
                        <input
                          className="wb-inp wb-inp-mono"
                          value={draft.originSourceId}
                          onChange={(event) => updateDraft({ originSourceId: event.target.value })}
                          placeholder="来源 id（如 SRC-… / PR-88）"
                        />
                      </label>
                      <label className="wb-field">
                        <span className="wb-label">citation.section</span>
                        <input
                          className="wb-inp"
                          value={draft.originSection}
                          onChange={(event) => updateDraft({ originSection: event.target.value })}
                          placeholder="如 R2"
                        />
                      </label>
                      <div className="wb-grid wb-grid-lines">
                        <label className="wb-field">
                          <span className="wb-label">line_start</span>
                          <input
                            className="wb-inp wb-inp-mono"
                            value={draft.originLineStart}
                            onChange={(event) => updateDraft({ originLineStart: event.target.value })}
                            placeholder="7"
                            inputMode="numeric"
                          />
                        </label>
                        <label className="wb-field">
                          <span className="wb-label">line_end</span>
                          <input
                            className="wb-inp wb-inp-mono"
                            value={draft.originLineEnd}
                            onChange={(event) => updateDraft({ originLineEnd: event.target.value })}
                            placeholder="8"
                            inputMode="numeric"
                          />
                        </label>
                      </div>
                    </div>
                    <div className="wb-grid wb-grid-2">
                      <label className="wb-field">
                        <span className="wb-label">citation.quote（原句；PRD 来源必填）</span>
                        <textarea
                          className="wb-textarea"
                          rows={2}
                          value={draft.originQuote}
                          onChange={(event) => updateDraft({ originQuote: event.target.value })}
                          placeholder="原文原句（可点击回原文的锚点）"
                        />
                      </label>
                      <label className="wb-field">
                        <span className="wb-label">origin.note（可选）</span>
                        <textarea
                          className="wb-textarea"
                          rows={2}
                          value={draft.originNote}
                          onChange={(event) => updateDraft({ originNote: event.target.value })}
                          placeholder="来源备注"
                        />
                      </label>
                    </div>
                  </div>

                  <div className="wb-grid wb-grid-2">
                    <label className="wb-field">
                      <span className="wb-label">preconditions（每行一条）</span>
                      <textarea
                        className="wb-textarea"
                        rows={3}
                        value={draft.preconditions}
                        onChange={(event) => updateDraft({ preconditions: event.target.value })}
                        placeholder="如：买家已登录"
                      />
                    </label>
                    <label className="wb-field">
                      <span className="wb-label">data（JSON 对象，测试数据模板）</span>
                      <textarea
                        className="wb-textarea wb-mono"
                        rows={3}
                        value={draft.data}
                        onChange={(event) => updateDraft({ data: event.target.value })}
                        placeholder='{"coupon": "CUT30"}'
                      />
                    </label>
                  </div>
                  <label className="wb-field">
                    <span className="wb-label">notes（可选，≤2000 字符）</span>
                    <textarea
                      className="wb-textarea"
                      rows={2}
                      value={draft.notes}
                      onChange={(event) => updateDraft({ notes: event.target.value })}
                    />
                  </label>

                  {/* steps */}
                  <div className="wb-subsection">
                    <div className="wb-subsection-head">
                      <div className="wb-section-title">steps（{draft.steps.length}）</div>
                      <button
                        type="button"
                        className="btn sm"
                        onClick={addStep}
                        disabled={!canEdit || busy !== null}
                      >
                        + 添加步骤
                      </button>
                    </div>
                    <div className="wb-table-wrap">
                      <table className="wb-table">
                        <thead>
                          <tr>
                            <th>key</th>
                            <th>action（动作意图）</th>
                            <th>target（路由 / 定位）</th>
                            <th>input（JSON 对象）</th>
                            <th aria-label="操作" />
                          </tr>
                        </thead>
                        <tbody>
                          {draft.steps.map((step, index) => (
                            <tr key={index}>
                              <td className="wb-cell-key">
                                <input
                                  className="wb-inp wb-inp-sm wb-inp-mono"
                                  value={step.key}
                                  onChange={(event) => updateStep(index, { key: event.target.value })}
                                  aria-label={`步骤 ${index + 1} key`}
                                />
                              </td>
                              <td>
                                <input
                                  className="wb-inp wb-inp-sm"
                                  value={step.action}
                                  onChange={(event) => updateStep(index, { action: event.target.value })}
                                  aria-label={`步骤 ${index + 1} action`}
                                  placeholder="如 打开结算页"
                                />
                              </td>
                              <td>
                                <input
                                  className="wb-inp wb-inp-sm wb-inp-mono"
                                  value={step.target}
                                  onChange={(event) => updateStep(index, { target: event.target.value })}
                                  aria-label={`步骤 ${index + 1} target`}
                                  placeholder="/checkout 或 POST /api/orders"
                                />
                              </td>
                              <td>
                                <input
                                  className="wb-inp wb-inp-sm wb-inp-mono"
                                  value={step.input}
                                  onChange={(event) => updateStep(index, { input: event.target.value })}
                                  aria-label={`步骤 ${index + 1} input`}
                                />
                              </td>
                              <td className="wb-cell-op">
                                <button
                                  type="button"
                                  className="btn mini"
                                  onClick={() => removeStep(index)}
                                  disabled={draft.steps.length <= 1}
                                  aria-label={`删除步骤 ${step.key || index + 1}`}
                                >
                                  删除
                                </button>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>

                  {/* assertions */}
                  <div className="wb-subsection">
                    <div className="wb-subsection-head">
                      <div className="wb-section-title">assertions（{draft.assertions.length}）</div>
                      <button
                        type="button"
                        className="btn sm"
                        onClick={addAssertion}
                        disabled={!canEdit || busy !== null}
                      >
                        + 添加断言
                      </button>
                    </div>
                    {draft.assertions.length === 0 && (
                      <div className="wb-empty">
                        当前没有任何断言（零断言）：允许保存为 draft，但评审 / 编译 / dry-run / 入库都会 422
                        被 <code>empty_assertion</code> 阻断。
                      </div>
                    )}
                    <div className="wb-assert-list">
                      {draft.assertions.map((assertion, index) => {
                        const expectedEmpty = textToExpected(assertion.expected) === null
                        return (
                          <div
                            key={index}
                            className={`wb-assert-card${expectedEmpty ? ' is-empty-expected' : ''}`}
                          >
                            <div className="wb-assert-head">
                              <span className="wb-assert-index">断言 #{index + 1}</span>
                              {expectedEmpty && (
                                <span className="badge b-cv">空断言 · expected 留空，四道守卫将阻断</span>
                              )}
                              {!expectedEmpty && (
                                <span
                                  className={`badge ${assertion.basis === 'l1_source' ? 'b-brand' : 'b-info'}`}
                                >
                                  {assertion.basis === 'l1_source'
                                    ? 'basis=l1_source（原文依据）'
                                    : 'basis=human_confirmed（人工确认）'}
                                </span>
                              )}
                              <span className="wb-actions-spacer" />
                              <button
                                type="button"
                                className="btn mini"
                                onClick={() => removeAssertion(index)}
                                aria-label={`删除断言 ${assertion.key || index + 1}`}
                              >
                                删除
                              </button>
                            </div>
                            <div className="wb-assert-grid">
                              <label className="wb-field">
                                <span className="wb-label">key</span>
                                <input
                                  className="wb-inp wb-inp-sm wb-inp-mono"
                                  value={assertion.key}
                                  onChange={(event) => updateAssertion(index, { key: event.target.value })}
                                />
                              </label>
                              <label className="wb-field">
                                <span className="wb-label">kind</span>
                                <select
                                  className="wb-inp wb-inp-sm"
                                  value={assertion.kind}
                                  onChange={(event) =>
                                    updateAssertion(index, { kind: event.target.value as AssertionKind })
                                  }
                                >
                                  {ASSERTION_KINDS.map((value) => (
                                    <option key={value} value={value}>
                                      {value}
                                    </option>
                                  ))}
                                </select>
                              </label>
                              <label className="wb-field">
                                <span className="wb-label">comparator</span>
                                <select
                                  className="wb-inp wb-inp-sm"
                                  value={assertion.comparator}
                                  onChange={(event) =>
                                    updateAssertion(index, { comparator: event.target.value as Comparator })
                                  }
                                >
                                  {COMPARATORS.map((value) => (
                                    <option key={value} value={value}>
                                      {value}
                                    </option>
                                  ))}
                                </select>
                              </label>
                              <label className="wb-field">
                                <span className="wb-label">step_key</span>
                                <select
                                  className="wb-inp wb-inp-sm"
                                  value={assertion.stepKey}
                                  onChange={(event) => updateAssertion(index, { stepKey: event.target.value })}
                                >
                                  <option value="">（不关联）</option>
                                  {draft.steps.map((step) => (
                                    <option key={step.key} value={step.key}>
                                      {step.key}
                                    </option>
                                  ))}
                                </select>
                              </label>
                              <label className="wb-field wb-span-2">
                                <span className="wb-label">target（检查对象）</span>
                                <input
                                  className="wb-inp wb-inp-sm"
                                  value={assertion.target}
                                  onChange={(event) => updateAssertion(index, { target: event.target.value })}
                                  placeholder="如 实付金额 / POST /api/orders"
                                />
                              </label>
                              <label className="wb-field wb-span-2">
                                <span className="wb-label">expected（留空 = 空断言；数字/布尔/JSON 会按字面解析，其余按字符串）</span>
                                <input
                                  className="wb-inp wb-inp-sm"
                                  value={assertion.expected}
                                  onChange={(event) => updateAssertion(index, { expected: event.target.value })}
                                  placeholder="如 ¥169.20 / 169.2 / true"
                                />
                              </label>
                              <label className="wb-field">
                                <span className="wb-label">basis（expected 非空必填）</span>
                                <select
                                  className="wb-inp wb-inp-sm"
                                  value={assertion.basis}
                                  onChange={(event) =>
                                    updateAssertion(index, { basis: event.target.value as ExpectedBasis })
                                  }
                                  disabled={expectedEmpty}
                                >
                                  <option value="human_confirmed">human_confirmed（人工确认）</option>
                                  <option value="l1_source">l1_source（原文依据）</option>
                                </select>
                              </label>
                              {!expectedEmpty && assertion.basis === 'human_confirmed' && (
                                <label className="wb-field">
                                  <span className="wb-label">confirmed_by</span>
                                  <input
                                    className="wb-inp wb-inp-sm wb-inp-mono"
                                    value={assertion.confirmedBy}
                                    onChange={(event) =>
                                      updateAssertion(index, { confirmedBy: event.target.value })
                                    }
                                    placeholder={actorSafe}
                                  />
                                </label>
                              )}
                            </div>
                            {!expectedEmpty && assertion.basis === 'l1_source' && (
                              <div className="wb-assert-cite">
                                <div className="wb-block-label">
                                  citation（l1_source 必填；留空字段沿用 origin citation）
                                </div>
                                <div className="wb-grid wb-grid-form">
                                  <label className="wb-field">
                                    <span className="wb-label">section</span>
                                    <input
                                      className="wb-inp wb-inp-sm"
                                      value={assertion.citSection}
                                      onChange={(event) =>
                                        updateAssertion(index, { citSection: event.target.value })
                                      }
                                      placeholder={draft.originSection || '如 R2'}
                                    />
                                  </label>
                                  <div className="wb-grid wb-grid-lines">
                                    <label className="wb-field">
                                      <span className="wb-label">line_start</span>
                                      <input
                                        className="wb-inp wb-inp-sm wb-inp-mono"
                                        value={assertion.citLineStart}
                                        onChange={(event) =>
                                          updateAssertion(index, { citLineStart: event.target.value })
                                        }
                                        placeholder={draft.originLineStart || '7'}
                                        inputMode="numeric"
                                      />
                                    </label>
                                    <label className="wb-field">
                                      <span className="wb-label">line_end</span>
                                      <input
                                        className="wb-inp wb-inp-sm wb-inp-mono"
                                        value={assertion.citLineEnd}
                                        onChange={(event) =>
                                          updateAssertion(index, { citLineEnd: event.target.value })
                                        }
                                        placeholder={draft.originLineEnd || '8'}
                                        inputMode="numeric"
                                      />
                                    </label>
                                  </div>
                                  <label className="wb-field wb-span-2">
                                    <span className="wb-label">quote（原句）</span>
                                    <input
                                      className="wb-inp wb-inp-sm"
                                      value={assertion.citQuote}
                                      onChange={(event) => updateAssertion(index, { citQuote: event.target.value })}
                                      placeholder={draft.originQuote || '原文原句'}
                                    />
                                  </label>
                                </div>
                              </div>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </div>
                </fieldset>

                <div className="wb-inline-row wb-editor-actions">
                  <button
                    type="submit"
                    className="btn primary"
                    disabled={busy !== null || !canEdit}
                  >
                    {busy === 'save'
                      ? '保存中…'
                      : draft.isNew
                        ? '创建 draft（POST /specs）'
                        : '保存 draft（PUT /draft）'}
                  </button>
                  {!draft.isNew && detail && (
                    <button
                      type="button"
                      className="btn"
                      onClick={resetDraftFromVersion}
                      disabled={busy !== null || !canEdit}
                    >
                      重置为版本内容
                    </button>
                  )}
                  {!canEdit && detail && (
                    <button
                      type="button"
                      className="btn sm"
                      onClick={deriveDraftFromCurrent}
                      disabled={busy !== null}
                    >
                      基于此版本派生草稿
                    </button>
                  )}
                  <span className="wb-hint">
                    保存只写 draft；review / compile / dry-run / commit 在版本面板按上述顺序执行。
                  </span>
                </div>
                <FeedbackView value={feedback.save} />
                {saveDownstream && (
                  <div className="wb-result">
                    <div className="wb-kv-row">
                      <span className="tagx">
                        reset_stages:{' '}
                        {saveDownstream.reset_stages.length
                          ? saveDownstream.reset_stages.map((stage) => STAGE_LABEL[stage] ?? stage).join(' / ')
                          : '无'}
                      </span>
                      <span className="tagx">
                        artifacts_marked_stale: {saveDownstream.artifacts_marked_stale}
                      </span>
                      <span className="tagx">task_status: {saveDownstream.task_status ?? 'null'}</span>
                    </div>
                    {saveDownstream.reset_stages.length > 0 && (
                      <div className="wb-hint wb-hint-warn">
                        编辑已评审 / 已入库版本：下游阶段已重置并标 stale；需重新评审 → 编译 → dry-run → 入库。
                      </div>
                    )}
                  </div>
                )}
              </form>
            )}
          </div>
        </div>
      </section>

      {/* ------------------------------------------------------------ 5 任务详情 / 阶段产物 */}
      <section className="card" aria-labelledby="wb-sec-task">
        <div className="card-h">
          <div>
            <h2 className="card-title" id="wb-sec-task">
              <span className="wb-step-num">5</span>任务详情与阶段产物
            </h2>
            <p className="card-sub">
              GET /api/tasks/{'{task_id}'}：任务 + stages / runs / artifacts / events / report；只渲染真实返回内容
            </p>
          </div>
          <div className="more wb-inline-row">
            {taskDetail && TASK_POLL_STATUSES.has(taskDetail.task.status) && (
              <span className="tagx">自动轮询 · {TASK_POLL_INTERVAL_MS / 1000}s</span>
            )}
            <span className="tagx mono">{taskId || '未设置 task_id'}</span>
            <button
              type="button"
              className="btn sm"
              onClick={taskQ.reload}
              disabled={!taskIdValid || taskQ.loading}
            >
              {taskQ.loading ? '刷新中…' : '刷新任务'}
            </button>
          </div>
        </div>
        <div className="card-b wb-stack">
          {!taskId && (
            <div className="wb-empty">
              未关联任务：点击上方「生成任务」列表中的任务，或在步骤 1 的「关联任务 task_id」手填 TASK-YYMMDD-NNN（mock
              模式默认 TASK-261226-001）后拆解，本卡片会自动回读任务详情。
            </div>
          )}
          {taskId && !taskIdValid && (
            <div className="wb-hint wb-hint-warn">
              task_id 格式不合法（需形如 TASK-261226-001）；暂不请求任务接口。
            </div>
          )}
          {taskIdValid && taskQ.error && <QueryError info={taskQ.error} onRetry={taskQ.reload} />}
          {taskIdValid && taskQ.loading && !taskDetail && <div className="muted">加载任务详情…</div>}
          {taskIdValid && taskDetail && (
            <div className="wb-task">
              <div className="wb-kv-row">
                <span className={`badge ${taskStatusBadge(taskDetail.task.status)}`}>
                  {TASK_STATUS_LABEL[taskDetail.task.status] ?? taskDetail.task.status}（{taskDetail.task.status}）
                </span>
                <span className="tagx">type {taskDetail.task.type}</span>
                <span className="tagx">entry {taskDetail.task.entry ?? '—'}</span>
                <span className="tagx">stage {taskDetail.task.current_stage ?? '—'}</span>
                <span className="tagx">priority {taskDetail.task.priority}</span>
                <span className="tagx">env {taskDetail.task.env}</span>
                <span className="tagx">by {taskDetail.task.created_by}</span>
              </div>
              <div className="wb-task-grid">
                <div>
                  <span className="wb-label">goal</span>
                  <div>{taskDetail.task.goal}</div>
                </div>
                <div>
                  <span className="wb-label">项目 / 时间</span>
                  <div className="muted wb-small">
                    <span className="mono">{taskDetail.task.project_id}</span> · created{' '}
                    {fmtTime(taskDetail.task.created_at)} · updated {fmtTime(taskDetail.task.updated_at)} · ended{' '}
                    {fmtTime(taskDetail.task.ended_at)}
                  </div>
                </div>
                {taskDetail.task.error && (
                  <div className="wb-feedback fail" role="alert">
                    <span className="wb-feedback-mark" aria-hidden="true">
                      ×
                    </span>
                    <div className="wb-feedback-main">
                      <div className="wb-feedback-title">
                        {taskDetail.task.error.code}：{taskDetail.task.error.message}
                      </div>
                      <div className="wb-feedback-meta">
                        <span className="tagx">retryable: {String(taskDetail.task.error.retryable)}</span>
                      </div>
                      <pre className="wb-pre wb-pre-sm">{jsonPretty(taskDetail.task.error.details)}</pre>
                    </div>
                  </div>
                )}
              </div>
              <div className="wb-kv-row">
                <span className="tagx">stages {taskDetail.stages.length}</span>
                <span className="tagx">runs {taskDetail.runs.length}</span>
                <span className="tagx">artifacts {taskDetail.artifacts.length}</span>
                <span className="tagx">events {taskDetail.events.length}</span>
                <span className="tagx">report {taskDetail.report ? '已返回' : '无'}</span>
              </div>
              <TaskStagePanel detail={taskDetail} />
              <div className="wb-detail-grid">
                <ExploreTrajectoryPanel detail={taskDetail} />
                <AiPreReviewPanel detail={taskDetail} />
              </div>
              <CompileArtifactsPanel
                detail={taskDetail}
                currentCompile={currentCompile}
                currentDryRun={currentDryRun}
              />
            </div>
          )}
          <div className="wb-hint">
            状态语义：waiting_human = 等待人工确认 / 修订；pending_execution / queued / running = 执行中（每{' '}
            {TASK_POLL_INTERVAL_MS / 1000}s 轮询任务详情，终态或等待人工时停止）；succeeded = 已完成；failed =
            终态（budget_exceeded 时 error.details.blocked=true）。AI 预审（pre_review）为 P1，未接入真实执行器，此处不展示
            任何伪造结果。
          </div>
        </div>
      </section>

      <footer className="wb-foot muted wb-small">
        契约：docs/contracts/ms3-api-contract.md §3–§5 · 模型：backend/traceproof/core/contracts/ms3.py · API 模块：
        web/src/api/generation.ts（真实与 mock 同签名）
      </footer>
    </div>
  )
}
