/**
 * MS3 生成工作台 API（G3-7 / T3-9）：拆解 / 候选池 / 确认点 / CaseSpec 草稿 / 评审 / diff / 编译 / dry-run / 入库 / 回滚。
 *
 * - 契约：`docs/contracts/ms3-api-contract.md` §3–§5；模型：`backend/traceproof/core/contracts/ms3.py`（字段名 / 可空性 / 枚举一致）。
 * - 真实模式：所有请求走 `api/client.ts`（`/api` 前缀 + 统一错误信封 `ApiError`）。
 * - mock 模式（`?mock=1` 或页面开关，状态仅内存）：同一导出函数按同一形状返回，并复刻 4xx 失败路径
 *   （空断言 `empty_assertion`、预算触顶 `budget_exceeded`、dry-run flaky / 需修订、编辑后下游 stale / reset 等）。
 */

import { ApiError, api } from './client'
import { listSources } from './projects'
import type { SourceSummary, SourceSummaryList } from './projects'

// ---------------------------------------------------------------- 枚举

export const SCENARIO_TYPES = [
  'normal',
  'boundary',
  'state',
  'combination',
  'validation',
  'exception',
  'permission',
  'data_state',
  'idempotency',
  'session',
  'display',
  'a11y',
] as const
export type ScenarioType = (typeof SCENARIO_TYPES)[number]

export const AUTHORITY_LEVELS = ['L1', 'L2', 'L3', 'L4'] as const
export type AuthorityLevel = (typeof AUTHORITY_LEVELS)[number]

export const SOURCE_TYPES = [
  'prd',
  'dictation',
  'pr_issue',
  'case_doc',
  'ci_failure',
  'explore',
  'manual',
] as const
export type SourceType = (typeof SOURCE_TYPES)[number]

export const ASSERTION_KINDS = [
  'ui_text',
  'ui_state',
  'network',
  'api_json',
  'db',
  'log',
  'visual',
] as const
export type AssertionKind = (typeof ASSERTION_KINDS)[number]

export const COMPARATORS = [
  'eq',
  'neq',
  'contains',
  'not_contains',
  'regex',
  'gte',
  'lte',
  'exists',
] as const
export type Comparator = (typeof COMPARATORS)[number]

export const CASE_PRIORITIES = ['P0', 'P1', 'P2', 'P3'] as const
export type CasePriority = (typeof CASE_PRIORITIES)[number]

export const CASE_STATUSES = ['draft', 'reviewed', 'active', 'deprecated'] as const
export type CaseStatus = (typeof CASE_STATUSES)[number]

export type ExpectedBasis = 'l1_source' | 'human_confirmed'
export type CandidateStatus = 'proposed' | 'adopted' | 'merged' | 'ignored'
export type ConfirmationAction = 'adopt' | 'merge' | 'ignore' | 'edit'
export type ReviewAction = 'approve' | 'reject'
export type ReviewStatus = 'pending' | 'approved' | 'rejected'
export type RunOutcome = 'passed' | 'failed' | 'error'
export type GuardStage = 'review' | 'compile' | 'dry_run' | 'commit'
export type JsonRecord = Record<string, unknown>

// ---------------------------------------------------------------- 契约模型（ms3.py）

export interface Citation {
  source_type: SourceType
  source_id: string
  section?: string | null
  line_start?: number | null
  line_end?: number | null
  quote: string
}

export interface CandidateStep {
  action: string
  target?: string | null
  input: JsonRecord
}

export interface CandidateOut {
  id: string
  project_id: string
  task_id: string | null
  source_id: string | null
  origin_anchor_id: string | null
  title: string
  scenario_type: ScenarioType
  authority_level: AuthorityLevel
  preconditions: string[]
  steps: CandidateStep[]
  data: JsonRecord
  suggested_expected: unknown
  expected_basis: ExpectedBasis | null
  citation: Citation | null
  source_type: SourceType
  status: CandidateStatus
  dedupe_key: string
  merged_into_id: string | null
  meta: JsonRecord
  created_at: string
  updated_at: string
}

export interface CandidateList {
  items: CandidateOut[]
}

export interface CandidatePoolOut {
  items: CandidateOut[]
}

export interface ConfirmationPointOut {
  id: string
  task_id: string | null
  project_id: string
  candidate_id: string
  kind: string
  prompt: string
  options: ConfirmationAction[]
  status: 'open' | 'resolved'
  action: ConfirmationAction | null
  actor: string | null
  comment: string | null
  merged_into_id: string | null
  resolved_at: string | null
  created_at: string
  updated_at: string
}

export interface ConfirmationPointList {
  items: ConfirmationPointOut[]
}

export interface CandidateEdit {
  title?: string | null
  scenario_type?: ScenarioType | null
  preconditions?: string[] | null
  steps?: CandidateStep[] | null
  data?: JsonRecord | null
  suggested_expected?: unknown
}

export interface ConfirmationResolveRequest {
  action: ConfirmationAction
  actor?: string
  comment?: string | null
  merged_into_id?: string | null
  edited?: CandidateEdit | null
}

export interface CandidateDecisionOut {
  id: string
  candidate_id: string
  confirmation_point_id: string | null
  task_id: string | null
  action: ConfirmationAction
  actor: string
  comment: string | null
  merge_target_id: string | null
  edited: JsonRecord | null
  created_at: string
}

export interface ConfirmationResolveResponse {
  candidate: CandidateOut
  decision: CandidateDecisionOut
}

export interface BatchAdoptRequest {
  candidate_ids: string[]
  actor?: string
}

export interface BatchAdoptSkipped {
  candidate_id: string
  reason: string
}

export interface BatchAdoptResponse {
  adopted: string[]
  skipped: BatchAdoptSkipped[]
}

export interface DecomposeRequest {
  project_id: string
  source_id: string
  task_id?: string | null
}

export interface DecomposeResponse {
  task_id: string | null
  project_id: string
  source_id: string
  candidates: CandidateOut[]
  confirmation_points: ConfirmationPointOut[]
}

export interface CaseOrigin {
  source_type: SourceType
  source_id?: string | null
  citation?: Citation | null
  note?: string | null
}

export interface CaseStep {
  key: string
  action: string
  target?: string | null
  input: JsonRecord
}

export interface Assertion {
  key: string
  kind: AssertionKind
  target: string
  step_key?: string | null
  comparator: Comparator
  expected?: unknown
  basis?: ExpectedBasis | null
  citation?: Citation | null
  confirmed_by?: string | null
}

export interface CaseSpec {
  case_id: string
  version: number
  status: CaseStatus
  title: string
  priority: CasePriority
  scenario_type: ScenarioType
  authority: AuthorityLevel
  origin: CaseOrigin
  tags: string[]
  journey?: string | null
  preconditions: string[]
  data: JsonRecord
  steps: CaseStep[]
  assertions: Assertion[]
  notes?: string | null
  created_at: string
  created_by: string
}

export interface SpecDraftCreate {
  spec: CaseSpec
  actor: string
}

export interface SpecDraftUpdate {
  spec: CaseSpec
  actor: string
}

export interface SpecVersionOut {
  case_id: string
  version: number
  status: CaseStatus
  review_status: ReviewStatus
  stale: boolean
  stale_reason: string | null
  spec: CaseSpec
  spec_hash: string
  created_by: string
  created_at: string
  updated_at: string
}

export interface SpecVersionSummary {
  case_id: string
  version: number
  status: CaseStatus
  review_status: ReviewStatus
  stale: boolean
  stale_reason: string | null
  spec_hash: string
  created_by: string
  created_at: string
  updated_at: string
}

export interface SpecVersionList {
  items: SpecVersionSummary[]
}

export interface SpecReviewRequest {
  action: ReviewAction
  version?: number | null
  comment?: string | null
  actor: string
}

export interface SpecReviewOut {
  id: string
  case_id: string
  version: number
  action: ReviewAction
  comment: string | null
  actor: string
  created_at: string
}

export interface DownstreamResetOut {
  reset_stages: string[]
  artifacts_marked_stale: number
  task_status: string | null
}

export interface SpecSaveResponse {
  spec_version: SpecVersionOut
  downstream: DownstreamResetOut
}

export interface SpecReviewResponse {
  spec_version: SpecVersionOut
  review: SpecReviewOut
}

export interface SpecChange {
  path: string
  change: 'added' | 'removed' | 'changed'
  before: unknown
  after: unknown
}

export interface SpecDiffResponse {
  case_id: string
  from_version: number
  to_version: number
  from_hash: string
  to_hash: string
  changes: SpecChange[]
}

export interface CompileRequest {
  version?: number | null
  actor?: string
}

export interface CompileResponse {
  case_id: string
  version: number
  status: 'compiled' | 'already_compiled'
  commit_sha: string | null
  spec_path: string
  test_path: string
}

export interface DryRunRequest {
  version?: number | null
  attempts?: 1 | 2 | null
}

export interface DryRunAttempt {
  attempt: number
  status: RunOutcome
  duration_ms: number | null
  summary: JsonRecord
}

export interface DryRunResponse {
  case_id: string
  version: number
  status: RunOutcome
  attempts: DryRunAttempt[]
  flaky: boolean
  needs_revision: boolean
}

export interface CommitRequest {
  version?: number | null
  actor?: string
}

export interface CommitResponse {
  case_id: string
  version: number
  status: 'active'
  commit_sha: string
  spec_path: string
  test_path: string
  commit_message: string | null
}

export interface RollbackRequest {
  commit_sha: string
  reason?: string | null
  actor?: string
}

export interface RollbackResponse {
  case_id: string
  reverted_commit: string
  new_commit_sha: string
  status: 'rolled_back'
}

/** 关联任务（裁剪自 `core/contracts/orchestration.py::Task`，仅用于工作台状态展示）。 */
export interface TaskErrorOut {
  code: string
  message: string
  retryable: boolean
  details: JsonRecord
}

export interface TaskOut {
  id: string
  type: string
  entry: string | null
  goal: string
  project_id: string
  app_id: string | null
  env: string
  journey: string | null
  priority: string
  tags: string[]
  source: string | null
  status: string
  current_stage: string | null
  auto_start: boolean
  budget: JsonRecord | null
  idempotency_key: string | null
  created_by: string
  created_at: string
  ended_at: string | null
  error: TaskErrorOut | null
  /** 仅任务列表 / 任务详情返回（数据库行补充字段）。 */
  updated_at?: string | null
  lease_owner?: string | null
  lease_until?: string | null
}

export type GenerationEntry = 'prd' | 'dictation'

export interface TaskStageOut {
  id: string
  task_id: string
  key: string
  name: string
  seq: number
  kind: string
  executor: string | null
  status: string
  attempt: number
  input: JsonRecord
  output: JsonRecord
  error: TaskErrorOut | null
  started_at: string | null
  ended_at: string | null
}

export interface TaskArtifactOut {
  id: string
  task_id: string
  stage_id: string | null
  kind: string
  name: string
  sha256: string | null
  status: string
  meta: JsonRecord
  created_at: string
}

export interface TaskRunOut {
  id: string
  task_id: string
  manifest_id: string | null
  env: string | null
  status: string
  summary: JsonRecord
  cost_usd: number | null
  created_at: string | null
  started_at: string | null
  ended_at: string | null
}

export interface HumanTaskOut {
  id: string
  task_id: string
  stage_id: string | null
  kind: string
  status: string
  title: string | null
  assignee: string | null
  options: string[]
  payload: JsonRecord
  decision: string | null
  comment: string | null
  evidence_hash: string | null
  created_at: string
  resolved_at: string | null
  resolved_by: string | null
}

export interface TaskEventOut {
  seq: number
  id: string
  type: string
  task_id: string | null
  run_id: string | null
  actor: string
  payload: JsonRecord
  created_at: string
  prev_hash: string | null
  hash: string
}

export interface StageRunOut {
  id: string
  task_id: string
  stage_id: string
  stage_key: string
  attempt: number
  owner: string | null
  outcome: string | null
  started_at: string | null
  ended_at: string | null
}

/** GET /api/tasks/{task_id} 返回：任务 + 阶段输出 + 运行 + 产物元数据 + 事件 + 报告。 */
export interface TaskDetail {
  task: TaskOut
  stages: TaskStageOut[]
  runs: TaskRunOut[]
  run_summary: JsonRecord
  human_tasks: HumanTaskOut[]
  artifacts: TaskArtifactOut[]
  events: TaskEventOut[]
  stage_runs: StageRunOut[]
  report: JsonRecord | null
}

/** GET /api/tasks?project_id=&type=generate 返回：tasks 为按 limit 截断后的列表。 */
export interface GenerationTaskListResponse {
  tasks: TaskOut[]
  total: number
}

export interface GenerationTaskListOptions {
  status?: string
  limit?: number
}

/** POST /api/tasks 的生成任务请求体（字段与后端口径一致，未知字段会被 422 拒绝）。 */
export interface CreateGenerationTaskBody {
  type: 'generate'
  entry: GenerationEntry
  project_id: string
  goal?: string
  env: string
  auto_start: false
  source?: string
  priority?: 'P0' | 'P1' | 'P2' | 'P3'
  tags?: string[]
}

export interface CreateTaskResponse {
  task_id: string
  status: string
  type: string
  entry: string | null
  env: string
  project_id: string
  priority: string
  created: boolean
  idempotency_key: string | null
  stages: TaskStageOut[]
  artifacts: TaskArtifactOut[]
}

export interface CandidateQuery {
  task_id?: string
  source_id?: string
  status?: CandidateStatus
}

export interface ConfirmationPointQuery {
  status?: 'open' | 'resolved'
  task_id?: string
}

export interface SpecQuery {
  status?: CaseStatus
  stale?: boolean
}

// ---------------------------------------------------------------- 请求函数（真实 / mock 同签名）

const enc = (value: string): string => encodeURIComponent(value)

export function decompose(body: DecomposeRequest, signal?: AbortSignal): Promise<DecomposeResponse> {
  return withMock(
    () => api.post<DecomposeResponse>('/api/generate/decompose', body, { signal, timeoutMs: 60000 }),
    () => mockDecompose(body),
  )
}

export function listCandidates(
  projectId: string,
  query: CandidateQuery = {},
  signal?: AbortSignal,
): Promise<CandidateList> {
  return withMock(
    () =>
      api.get<CandidateList>(`/api/projects/${enc(projectId)}/candidates`, {
        signal,
        query: { task_id: query.task_id, source_id: query.source_id, status: query.status },
      }),
    () => mockListCandidates(projectId, query),
  )
}

export function getCandidate(candidateId: string, signal?: AbortSignal): Promise<CandidateOut> {
  return withMock(
    () => api.get<CandidateOut>(`/api/candidates/${enc(candidateId)}`, { signal }),
    () => mockGetCandidate(candidateId),
  )
}

export function getCandidatePool(
  projectId: string,
  includeMerged = false,
  signal?: AbortSignal,
): Promise<CandidatePoolOut> {
  return withMock(
    () =>
      api.get<CandidatePoolOut>(`/api/projects/${enc(projectId)}/candidate-pool`, {
        signal,
        query: { include_merged: includeMerged },
      }),
    () => mockCandidatePool(projectId, includeMerged),
  )
}

export function batchAdoptCandidates(
  projectId: string,
  body: BatchAdoptRequest,
): Promise<BatchAdoptResponse> {
  return withMock(
    () => api.post<BatchAdoptResponse>(`/api/projects/${enc(projectId)}/candidate-pool/batch-adopt`, body),
    () => mockBatchAdopt(projectId, body),
  )
}

export function listConfirmationPoints(
  projectId: string,
  query: ConfirmationPointQuery = {},
  signal?: AbortSignal,
): Promise<ConfirmationPointList> {
  return withMock(
    () =>
      api.get<ConfirmationPointList>(`/api/projects/${enc(projectId)}/confirmation-points`, {
        signal,
        query: { status: query.status, task_id: query.task_id },
      }),
    () => mockListConfirmationPoints(projectId, query),
  )
}

export function getConfirmationPoint(
  pointId: string,
  signal?: AbortSignal,
): Promise<ConfirmationPointOut> {
  return withMock(
    () => api.get<ConfirmationPointOut>(`/api/confirmation-points/${enc(pointId)}`, { signal }),
    () => mockGetConfirmationPoint(pointId),
  )
}

export function resolveConfirmationPoint(
  pointId: string,
  body: ConfirmationResolveRequest,
): Promise<ConfirmationResolveResponse> {
  return withMock(
    () => api.post<ConfirmationResolveResponse>(`/api/confirmation-points/${enc(pointId)}/resolve`, body),
    () => mockResolveConfirmationPoint(pointId, body),
  )
}

export function createSpecDraft(projectId: string, body: SpecDraftCreate): Promise<SpecVersionOut> {
  return withMock(
    () => api.post<SpecVersionOut>(`/api/projects/${enc(projectId)}/specs`, body),
    () => mockCreateSpecDraft(projectId, body),
  )
}

export function listSpecs(
  projectId: string,
  query: SpecQuery = {},
  signal?: AbortSignal,
): Promise<SpecVersionList> {
  return withMock(
    () =>
      api.get<SpecVersionList>(`/api/projects/${enc(projectId)}/specs`, {
        signal,
        query: { status: query.status, stale: query.stale },
      }),
    () => mockListSpecs(projectId, query),
  )
}

export function listSpecVersions(
  projectId: string,
  caseId: string,
  signal?: AbortSignal,
): Promise<SpecVersionList> {
  return withMock(
    () => api.get<SpecVersionList>(`/api/projects/${enc(projectId)}/specs/${enc(caseId)}/versions`, { signal }),
    () => mockListSpecVersions(caseId),
  )
}

export function getSpecVersion(
  projectId: string,
  caseId: string,
  version: number,
  signal?: AbortSignal,
): Promise<SpecVersionOut> {
  return withMock(
    () =>
      api.get<SpecVersionOut>(
        `/api/projects/${enc(projectId)}/specs/${enc(caseId)}/versions/${encodeURIComponent(String(version))}`,
        { signal },
      ),
    () => mockGetSpecVersion(caseId, version),
  )
}

export function updateSpecDraft(
  projectId: string,
  caseId: string,
  body: SpecDraftUpdate,
): Promise<SpecSaveResponse> {
  return withMock(
    () => api.put<SpecSaveResponse>(`/api/projects/${enc(projectId)}/specs/${enc(caseId)}/draft`, body),
    () => mockUpdateSpecDraft(projectId, caseId, body),
  )
}

export function reviewSpecVersion(
  projectId: string,
  caseId: string,
  version: number,
  body: SpecReviewRequest,
): Promise<SpecReviewResponse> {
  return withMock(
    () =>
      api.post<SpecReviewResponse>(
        `/api/projects/${enc(projectId)}/specs/${enc(caseId)}/versions/${encodeURIComponent(String(version))}/review`,
        body,
      ),
    () => mockReviewSpecVersion(projectId, caseId, version, body),
  )
}

export function diffSpecVersions(
  projectId: string,
  caseId: string,
  fromVersion: number,
  toVersion: number,
  signal?: AbortSignal,
): Promise<SpecDiffResponse> {
  return withMock(
    () =>
      api.get<SpecDiffResponse>(`/api/projects/${enc(projectId)}/specs/${enc(caseId)}/diff`, {
        signal,
        query: { from_version: fromVersion, to_version: toVersion },
      }),
    () => mockDiffSpecVersions(caseId, fromVersion, toVersion),
  )
}

export function compileSpecVersion(
  projectId: string,
  caseId: string,
  version: number,
  body: CompileRequest = {},
): Promise<CompileResponse> {
  return withMock(
    () =>
      api.post<CompileResponse>(
        `/api/projects/${enc(projectId)}/specs/${enc(caseId)}/versions/${encodeURIComponent(String(version))}/compile`,
        { ...body, version },
      ),
    () => mockCompileSpecVersion(caseId, version, body),
  )
}

export function dryRunSpecVersion(
  projectId: string,
  caseId: string,
  version: number,
  body: DryRunRequest = {},
): Promise<DryRunResponse> {
  return withMock(
    () =>
      api.post<DryRunResponse>(
        `/api/projects/${enc(projectId)}/specs/${enc(caseId)}/versions/${encodeURIComponent(String(version))}/dry-run`,
        { ...body, version },
      ),
    () => mockDryRunSpecVersion(caseId, version, body),
  )
}

export function commitSpecVersion(
  projectId: string,
  caseId: string,
  version: number,
  body: CommitRequest = {},
): Promise<CommitResponse> {
  return withMock(
    () =>
      api.post<CommitResponse>(
        `/api/projects/${enc(projectId)}/specs/${enc(caseId)}/versions/${encodeURIComponent(String(version))}/commit`,
        { ...body, version },
      ),
    () => mockCommitSpecVersion(caseId, version, body),
  )
}

export function rollbackSpec(
  projectId: string,
  caseId: string,
  body: RollbackRequest,
): Promise<RollbackResponse> {
  return withMock(
    () => api.post<RollbackResponse>(`/api/projects/${enc(projectId)}/specs/${enc(caseId)}/rollback`, body),
    () => mockRollbackSpec(caseId, body),
  )
}

/** 读取任务详情：任务 + 阶段输出 + 运行 + 产物元数据 + 事件 + 报告（GET /api/tasks/{task_id}）。 */
export function getTask(taskId: string, signal?: AbortSignal): Promise<TaskDetail> {
  return withMock(
    () => api.get<TaskDetail>(`/api/tasks/${enc(taskId)}`, { signal }),
    () => mockGetTask(taskId),
  )
}

/**
 * 生成任务列表（GET /api/tasks?project_id=&type=generate&limit=50）。
 * 真实后端把 `type` 作为 task_type 别名；未知 type 返回空列表，total 为 limit 截断后的条数。
 */
export function listGenerationTasks(
  projectId: string,
  options: GenerationTaskListOptions = {},
  signal?: AbortSignal,
): Promise<GenerationTaskListResponse> {
  return withMock(
    () =>
      api.get<GenerationTaskListResponse>('/api/tasks', {
        signal,
        query: {
          project_id: projectId,
          type: 'generate',
          ...(options.status ? { status: options.status } : {}),
          limit: options.limit ?? 50,
        },
      }),
    () => mockListGenerationTasks(projectId, options),
  )
}

/**
 * 创建生成任务（POST /api/tasks）。固定 auto_start:false —— 创建后停在等待人工确认，
 * 由页面显式拆解/入池，不会自动执行。
 */
export function createGenerationTask(
  body: CreateGenerationTaskBody,
  signal?: AbortSignal,
): Promise<CreateTaskResponse> {
  return withMock(
    () => api.post<CreateTaskResponse>('/api/tasks', body, { signal }),
    () => mockCreateGenerationTask(body),
  )
}

/** 工作台来源下拉：真实模式复用 projects.ts 的 `listSources`，mock 模式返回内置示例来源。 */
export function listWorkbenchSources(projectId: string, signal?: AbortSignal): Promise<SourceSummaryList> {
  return withMock(
    () => listSources(projectId, signal),
    () => ({ items: MOCK_SOURCES.map((item) => ({ ...item, project_id: projectId })) }),
  )
}

// ---------------------------------------------------------------- mock 开关 / 场景

export type MockScenario = 'normal' | 'budget_exceeded' | 'flaky'

export const MOCK_SCENARIOS: { value: MockScenario; label: string; hint: string }[] = [
  { value: 'normal', label: '正常流程', hint: '拆解成功；dry-run 默认全部通过' },
  { value: 'budget_exceeded', label: '预算触顶', hint: '拆解返回 409 budget_exceeded（不重试）' },
  { value: 'flaky', label: 'dry-run flaky', hint: 'dry-run 两次结果不一致：flaky=true / needs_revision=true' },
]

const MOCK_STORAGE_KEY = 'tp.workbench.mock'
const MOCK_SCENARIO_KEY = 'tp.workbench.mock_scenario'
const MOCK_LATENCY_MS = 110
const TASK_ID_RE = /^TASK-\d{6}-\d{3}$/
const CASE_ID_RE = /^TC-[A-Z0-9][A-Z0-9-]{2,}$/
const STEP_KEY_RE = /^s\d+$/
const ASSERTION_KEY_RE = /^a\d+$/
const PRIORITY_RE = /^P[0-3]$/

let mockOverride: boolean | null = null
let mockScenarioValue: MockScenario | null = null
let mockState: MockState | null = null

/** 是否处于 mock 模式：`?mock=1` 强制开、`?mock=0` 强制关，否则读 localStorage（页面开关写入）。 */
export function isMockEnabled(): boolean {
  if (mockOverride !== null) return mockOverride
  try {
    if (typeof window === 'undefined') {
      mockOverride = false
      return false
    }
    const param = new URLSearchParams(window.location.search).get('mock')
    if (param === '1' || param === 'true') {
      mockOverride = true
      return true
    }
    if (param === '0' || param === 'false') {
      mockOverride = false
      return false
    }
    mockOverride = window.localStorage.getItem(MOCK_STORAGE_KEY) === '1'
  } catch {
    mockOverride = false
  }
  return mockOverride
}

export function setMockEnabled(enabled: boolean): void {
  mockOverride = enabled
  try {
    window.localStorage.setItem(MOCK_STORAGE_KEY, enabled ? '1' : '0')
  } catch {
    /* localStorage 不可用时只影响持久化 */
  }
  if (!enabled) mockState = null
}

export function getMockScenario(): MockScenario {
  if (mockScenarioValue !== null) return mockScenarioValue
  try {
    const stored = window.localStorage.getItem(MOCK_SCENARIO_KEY)
    if (stored === 'normal' || stored === 'budget_exceeded' || stored === 'flaky') {
      mockScenarioValue = stored
      return stored
    }
  } catch {
    /* ignore */
  }
  mockScenarioValue = 'normal'
  return mockScenarioValue
}

export function setMockScenario(scenario: MockScenario): void {
  mockScenarioValue = scenario
  try {
    window.localStorage.setItem(MOCK_SCENARIO_KEY, scenario)
  } catch {
    /* ignore */
  }
}

/** 清空 mock 内存态（切换 mock 开关 / 手动重置演示时调用）。 */
export function resetMockState(): void {
  mockState = null
}

// ---------------------------------------------------------------- mock 实现（同一契约形状）

interface MockState {
  candidates: CandidateOut[]
  points: ConfirmationPointOut[]
  specs: Map<string, SpecVersionOut[]>
  reviews: SpecReviewOut[]
  compiles: Map<string, CompileResponse>
  dryRuns: Map<string, DryRunResponse>
  /** commit_sha -> 归属 */
  commitOwners: Map<string, { caseId: string; version: number }>
  commitResults: Map<string, CommitResponse>
  rollbacks: RollbackResponse[]
  task: TaskOut | null
  /** 生成任务列表（mock 模式跨刷新保留到 resetMockState 为止）。 */
  tasks: TaskOut[]
  seq: Record<string, number>
}

const MOCK_SEED_TIME = '2026-12-26T08:00:00.000Z'
const MOCK_SOURCES: SourceSummary[] = [
  {
    id: 'SRC-MOCK-0001',
    project_id: 'demo',
    kind: 'prd',
    title: '会员结算 PRD（mock 示例）',
    content_hash: mockSha('mock-prd'),
    anchor_count: 3,
    created_at: MOCK_SEED_TIME,
    updated_at: MOCK_SEED_TIME,
  },
  {
    id: 'SRC-MOCK-0002',
    project_id: 'demo',
    kind: 'dictation',
    title: '结算场景口述（mock 示例）',
    content_hash: mockSha('mock-dictation'),
    anchor_count: 1,
    created_at: MOCK_SEED_TIME,
    updated_at: MOCK_SEED_TIME,
  },
]

const nowIso = (): string => new Date().toISOString()

const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T

function mockError(status: number, code: string, message: string, details?: unknown): ApiError {
  return new ApiError(message, {
    status,
    code,
    kind: 'http',
    details,
    traceId: `mock-${code}-${status}`,
  })
}

function ensureMock(): MockState {
  if (mockState === null) {
    mockState = {
      candidates: [],
      points: [],
      specs: new Map<string, SpecVersionOut[]>(),
      reviews: [],
      compiles: new Map<string, CompileResponse>(),
      dryRuns: new Map<string, DryRunResponse>(),
      commitOwners: new Map<string, { caseId: string; version: number }>(),
      commitResults: new Map<string, CommitResponse>(),
      rollbacks: [],
      task: null,
      tasks: [],
      seq: {},
    }
  }
  return mockState
}

function nextSeq(state: MockState, key: string): number {
  state.seq[key] = (state.seq[key] ?? 0) + 1
  return state.seq[key]
}

function pad(value: number, width: number): string {
  return String(value).padStart(width, '0')
}

function fnv1a(text: string, seed = 0x811c9dc5): number {
  let hash = seed >>> 0
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i)
    hash = Math.imul(hash, 0x01000193) >>> 0
  }
  return hash >>> 0
}

function hex8(value: number): string {
  return (value >>> 0).toString(16).padStart(8, '0')
}

function mockSha(label: string): string {
  const parts: string[] = []
  for (let i = 0; i < 5; i += 1) {
    parts.push(hex8(fnv1a(`${label}#${i}`, (0x811c9dc5 ^ Math.imul(i + 1, 0x9e3779b1)) >>> 0)))
  }
  return parts.join('')
}

function isBlankExpected(value: unknown): boolean {
  if (value === null || value === undefined) return true
  if (typeof value === 'string') return value.trim() === ''
  if (Array.isArray(value)) return value.length === 0
  if (typeof value === 'object') return Object.keys(value as object).length === 0
  return false
}

function authorityRank(level: AuthorityLevel): number {
  switch (level) {
    case 'L1':
      return 4
    case 'L2':
      return 3
    case 'L3':
      return 2
    case 'L4':
      return 1
  }
}

function higherAuthority(a: AuthorityLevel, b: AuthorityLevel): AuthorityLevel {
  return authorityRank(a) >= authorityRank(b) ? a : b
}

function normalizeDedupeKey(title: string, steps: CandidateStep[]): string {
  const text = `${title.trim().toLowerCase()}|${steps
    .map((step) => `${(step.action ?? '').trim().toLowerCase()}|${(step.target ?? '').trim().toLowerCase()}`)
    .join('|')}`
  return mockSha(text).slice(0, 12)
}

function withMock<T>(real: () => Promise<T>, mock: () => T | Promise<T>): Promise<T> {
  if (!isMockEnabled()) return real()
  return new Promise<T>((resolve, reject) => {
    window.setTimeout(() => {
      try {
        Promise.resolve(mock()).then(resolve, reject)
      } catch (error) {
        reject(error)
      }
    }, MOCK_LATENCY_MS)
  })
}

// ---------------------------------------------------------------- mock：拆解 / 候选 / 确认点

function mockDecompose(body: DecomposeRequest): DecomposeResponse {
  const state = ensureMock()
  if (getMockScenario() === 'budget_exceeded') {
    throw mockError(409, 'budget_exceeded', '模型预算触顶：任务预算 0.50 USD 已用尽，不重试、不继续调用', {
      limit_type: 'task',
      spent_usd: 0.52,
      limit_usd: 0.5,
      blocked: true,
    })
  }
  const source = MOCK_SOURCES.find((item) => item.id === body.source_id)
  if (!source) {
    throw mockError(404, 'not_found', `来源不存在：${body.source_id}`)
  }
  const taskId = body.task_id ? body.task_id.trim() : null
  if (taskId !== null && !TASK_ID_RE.test(taskId)) {
    throw mockError(422, 'invalid_input', 'task_id 格式不合法（如 TASK-261226-001）', { field: 'task_id' })
  }
  const now = nowIso()
  const sourceId = body.source_id

  const seeds: {
    title: string
    scenario: ScenarioType
    authority: AuthorityLevel
    preconditions: string[]
    steps: CandidateStep[]
    data: JsonRecord
    expected: unknown
    citation: Citation | null
    dedupeKey: string
    meta: JsonRecord
  }[] = [
    {
      title: '会员使用 CUT30 券后按 9 折结算',
      scenario: 'normal',
      authority: 'L1',
      preconditions: ['买家已登录'],
      steps: [
        { action: '打开结算页', target: '/checkout', input: {} },
        { action: '选择 CUT30 券并提交订单', target: 'POST /api/orders', input: { coupon: 'CUT30' } },
      ],
      data: { coupon: 'CUT30', order_amount: 188 },
      expected: '¥169.20',
      citation: {
        source_type: 'prd',
        source_id: sourceId,
        section: 'R2',
        line_start: 7,
        line_end: 8,
        quote: '使用 CUT30 券后，实付金额为 ¥169.20。',
      },
      dedupeKey: 'cut30-settle-discount',
      meta: {},
    },
    {
      title: '会员券后应付金额在订单详情展示为 ¥169.20',
      scenario: 'display',
      authority: 'L2',
      preconditions: ['买家已登录', '订单已选择 CUT30 券'],
      steps: [{ action: '进入订单详情页', target: '/orders/:id', input: {} }],
      data: { coupon: 'CUT30' },
      expected: '¥169.20',
      citation: {
        source_type: 'prd',
        source_id: sourceId,
        section: 'R2',
        line_start: 7,
        line_end: 8,
        quote: '使用 CUT30 券后，实付金额为 ¥169.20。',
      },
      dedupeKey: 'cut30-order-detail-display',
      meta: { covered_scenario: true },
    },
    {
      title: '无库存时提交订单被拒绝',
      scenario: 'exception',
      authority: 'L3',
      preconditions: ['购物车商品库存为 0'],
      steps: [
        { action: '将商品库存改为 0', target: 'admin /inventory', input: { sku: 'SKU-001', stock: 0 } },
        { action: '提交订单', target: 'POST /api/orders', input: {} },
      ],
      data: { sku: 'SKU-001', stock: 0 },
      expected: null,
      citation: null,
      dedupeKey: 'stock-empty-reject',
      meta: {},
    },
    {
      title: '会员使用 CUT30 券后实付 ¥169.20（重复候选）',
      scenario: 'normal',
      authority: 'L2',
      preconditions: ['买家已登录'],
      steps: [
        { action: '打开结算页', target: '/checkout', input: {} },
        { action: '选择 CUT30 券并提交订单', target: 'POST /api/orders', input: { coupon: 'CUT30' } },
      ],
      data: { coupon: 'CUT30', order_amount: 188 },
      expected: '¥169.20',
      citation: {
        source_type: 'prd',
        source_id: sourceId,
        section: 'R2',
        line_start: 7,
        line_end: 8,
        quote: '使用 CUT30 券后，实付金额为 ¥169.20。',
      },
      dedupeKey: 'cut30-settle-duplicate',
      meta: {},
    },
  ]

  const candidates: CandidateOut[] = seeds.map((seed, index) => {
    const num = nextSeq(state, 'cnd')
    return {
      id: `CND-${pad(num, 6)}`,
      project_id: body.project_id,
      task_id: taskId,
      source_id: sourceId,
      origin_anchor_id: seed.citation ? `ANC-${pad(index + 1, 6)}` : null,
      title: seed.title,
      scenario_type: seed.scenario,
      authority_level: seed.authority,
      preconditions: slice(seed.preconditions),
      steps: slice(seed.steps),
      data: slice(seed.data),
      suggested_expected: seed.expected,
      expected_basis: seed.expected === null ? null : 'l1_source',
      citation: seed.citation ? slice(seed.citation) : null,
      source_type: source.kind === 'prd' ? 'prd' : 'dictation',
      status: 'proposed',
      dedupe_key: seed.dedupeKey,
      merged_into_id: null,
      meta: slice(seed.meta),
      created_at: now,
      updated_at: now,
    }
  })

  const points: ConfirmationPointOut[] = candidates.map((candidate) => {
    const num = nextSeq(state, 'cpt')
    return {
      id: `CPT-${pad(num, 6)}`,
      task_id: taskId,
      project_id: body.project_id,
      candidate_id: candidate.id,
      kind: 'candidate_review',
      prompt: `请确认候选卡：${candidate.title}`,
      options: ['adopt', 'merge', 'ignore', 'edit'],
      status: 'open',
      action: null,
      actor: null,
      comment: null,
      merged_into_id: null,
      resolved_at: null,
      created_at: now,
      updated_at: now,
    }
  })

  state.candidates = candidates
  state.points = points
  const mockTask: TaskOut | null = taskId
    ? {
        id: taskId,
        type: 'generate',
        entry: 'prd',
        goal: `根据来源 ${sourceId} 生成可执行用例（${source.title}）`,
        project_id: body.project_id,
        app_id: null,
        env: 'demo',
        journey: null,
        priority: 'P1',
        tags: [],
        source: sourceId,
        status: 'waiting_human',
        current_stage: null,
        auto_start: false,
        budget: { limit_usd: 0.5, spent_usd: 0.02 },
        idempotency_key: null,
        created_by: 'local',
        created_at: now,
        ended_at: null,
        error: null,
        updated_at: now,
      }
    : null
  state.task = mockTask
  if (mockTask) {
    state.tasks = [mockTask, ...state.tasks.filter((item) => item.id !== mockTask.id)]
  }

  return clone({
    task_id: taskId,
    project_id: body.project_id,
    source_id: sourceId,
    candidates,
    confirmation_points: points,
  })
}

/** 浅/深拷贝使用：mock 内避免把内部对象引用直接交给调用方。 */
function slice<T>(value: T): T {
  return clone(value)
}

function mockListCandidates(projectId: string, query: CandidateQuery): CandidateList {
  const state = ensureMock()
  const items = state.candidates
    .filter((item) => item.project_id === projectId)
    .filter((item) => (query.task_id ? item.task_id === query.task_id : true))
    .filter((item) => (query.source_id ? item.source_id === query.source_id : true))
    .filter((item) => (query.status ? item.status === query.status : true))
    .sort((a, b) => a.created_at.localeCompare(b.created_at))
  return clone({ items })
}

function mockGetCandidate(candidateId: string): CandidateOut {
  const state = ensureMock()
  const candidate = state.candidates.find((item) => item.id === candidateId)
  if (!candidate) throw mockError(404, 'not_found', `候选不存在：${candidateId}`)
  return clone(candidate)
}

function mockCandidatePool(projectId: string, includeMerged: boolean): CandidatePoolOut {
  const state = ensureMock()
  const adopted = state.candidates.filter(
    (item) => item.project_id === projectId && item.status === 'adopted',
  )
  const groups = new Map<string, CandidateOut[]>()
  for (const row of adopted) {
    const key = row.dedupe_key || row.id
    const members = groups.get(key) ?? []
    members.push(row)
    groups.set(key, members)
  }
  const items: CandidateOut[] = []
  for (const members of groups.values()) {
    const best = [...members].sort(
      (a, b) => authorityRank(b.authority_level) - authorityRank(a.authority_level),
    )[0]
    items.push(best)
  }
  if (includeMerged) {
    for (const row of state.candidates) {
      if (row.project_id === projectId && row.status === 'merged') items.push(row)
    }
  }
  return clone({ items })
}

const COVERED_STATUSES: CandidateStatus[] = ['adopted', 'merged']

function metaStringList(meta: JsonRecord, key: string): Set<string> {
  const value = meta[key]
  const result = new Set<string>()
  if (Array.isArray(value)) {
    for (const item of value) if (typeof item === 'string') result.add(item)
  }
  return result
}

function batchSkipReason(
  row: CandidateOut,
  group: CandidateOut[],
  initialProposed: Set<string>,
): string | null {
  if (row.status === 'ignored') return 'ignored'
  if (row.meta.expected_edited) return 'expected_edited'
  if (row.status !== 'proposed') return 'already_decided'
  const others = group.filter((other) => other.id !== row.id && other.status !== 'ignored')
  if (row.meta.multi_match || others.some((other) => Boolean(other.meta.multi_match))) return 'multi_match'
  const anchorIds = metaStringList(row.meta, 'matched_anchor_ids')
  const acRefs = metaStringList(row.meta, 'ac_refs')
  for (const other of others) {
    for (const item of metaStringList(other.meta, 'matched_anchor_ids')) anchorIds.add(item)
    for (const item of metaStringList(other.meta, 'ac_refs')) acRefs.add(item)
  }
  if (anchorIds.size > 1 || acRefs.size > 1) return 'multi_match'
  const sourcePairs = new Set<string>([`${row.source_id ?? ''}|${row.origin_anchor_id ?? ''}`])
  for (const other of others) sourcePairs.add(`${other.source_id ?? ''}|${other.origin_anchor_id ?? ''}`)
  if (sourcePairs.size > 1) return 'multi_match'
  if (row.meta.covered_scenario || others.some((other) => COVERED_STATUSES.includes(other.status))) {
    return 'conflict'
  }
  if (others.some((other) => initialProposed.has(other.id))) return 'conflict'
  return null
}

function mockBatchAdopt(projectId: string, body: BatchAdoptRequest): BatchAdoptResponse {
  const state = ensureMock()
  const orderedIds = Array.from(new Set(body.candidate_ids))
  const rows = new Map<string, CandidateOut>()
  for (const id of orderedIds) {
    const row = state.candidates.find((item) => item.id === id && item.project_id === projectId)
    if (!row) throw mockError(404, 'not_found', `候选不存在：${id}`)
    rows.set(id, row)
  }
  const dedupeKeys = new Set<string>()
  for (const row of rows.values()) if (row.dedupe_key) dedupeKeys.add(row.dedupe_key)
  const siblings = state.candidates.filter(
    (item) =>
      item.project_id === projectId &&
      dedupeKeys.has(item.dedupe_key) &&
      item.status !== 'ignored' &&
      Boolean(item.dedupe_key),
  )
  const groups = new Map<string, CandidateOut[]>()
  for (const sibling of siblings) {
    const list = groups.get(sibling.dedupe_key) ?? []
    list.push(sibling)
    groups.set(sibling.dedupe_key, list)
  }
  const initialProposed = new Set(
    siblings.filter((item) => item.status === 'proposed').map((item) => item.id),
  )
  const now = nowIso()
  const adopted: string[] = []
  const skipped: BatchAdoptSkipped[] = []
  for (const candidateId of orderedIds) {
    const row = rows.get(candidateId)
    if (!row) continue
    const group = groups.get(row.dedupe_key) ?? []
    const reason = batchSkipReason(row, group, initialProposed)
    if (reason !== null) {
      skipped.push({ candidate_id: candidateId, reason })
      continue
    }
    row.status = 'adopted'
    row.merged_into_id = null
    row.updated_at = now
    adopted.push(candidateId)
  }
  return clone({ adopted, skipped })
}

function mockListConfirmationPoints(
  projectId: string,
  query: ConfirmationPointQuery,
): ConfirmationPointList {
  const state = ensureMock()
  const items = state.points
    .filter((item) => item.project_id === projectId)
    .filter((item) => (query.status ? item.status === query.status : true))
    .filter((item) => (query.task_id ? item.task_id === query.task_id : true))
  return clone({ items })
}

function mockGetConfirmationPoint(pointId: string): ConfirmationPointOut {
  const state = ensureMock()
  const point = state.points.find((item) => item.id === pointId)
  if (!point) throw mockError(404, 'not_found', `确认点不存在：${pointId}`)
  return clone(point)
}

function validateMergeTarget(candidate: CandidateOut, target: CandidateOut, projectId: string): void {
  if (target.id === candidate.id) {
    throw mockError(422, 'invalid_input', 'merge 目标不能是候选自身', {
      merged_into_id: target.id,
      reason: 'self',
    })
  }
  if (target.project_id !== projectId) {
    throw mockError(422, 'invalid_input', 'merge 目标必须与候选在同一项目', {
      merged_into_id: target.id,
      reason: 'cross_project',
    })
  }
  if (target.status === 'ignored') {
    throw mockError(422, 'invalid_input', 'merge 目标不能是已忽略的候选', {
      merged_into_id: target.id,
      reason: 'target_ignored',
    })
  }
  if (target.status !== 'adopted') {
    throw mockError(422, 'invalid_input', `merge 目标必须是已采用候选（当前 status=${target.status}）`, {
      merged_into_id: target.id,
      status: target.status,
      reason: 'target_not_adopted',
    })
  }
}

function applyMockEdit(candidate: CandidateOut, edited: CandidateEdit): JsonRecord {
  const fields = Object.keys(edited) as (keyof CandidateEdit)[]
  if (fields.length === 0) {
    throw mockError(422, 'invalid_input', 'action=edit 时 edited 不能为空（至少提供一个字段）', {
      reason: 'empty_edited',
    })
  }
  const changes: JsonRecord = {}
  if ('title' in edited) {
    if (edited.title === null || edited.title === undefined) {
      throw mockError(422, 'invalid_input', 'edited.title 不能为 null', { field: 'title', reason: 'null' })
    }
    candidate.title = edited.title
    changes.title = edited.title
  }
  if ('scenario_type' in edited) {
    if (edited.scenario_type === null || edited.scenario_type === undefined) {
      throw mockError(422, 'invalid_input', 'edited.scenario_type 不能为 null', {
        field: 'scenario_type',
        reason: 'null',
      })
    }
    candidate.scenario_type = edited.scenario_type
    changes.scenario_type = edited.scenario_type
  }
  if ('preconditions' in edited) {
    if (edited.preconditions === null || edited.preconditions === undefined) {
      throw mockError(422, 'invalid_input', 'edited.preconditions 不能为 null', {
        field: 'preconditions',
        reason: 'null',
      })
    }
    candidate.preconditions = slice(edited.preconditions)
    changes.preconditions = slice(edited.preconditions)
  }
  if ('steps' in edited) {
    if (edited.steps === null || edited.steps === undefined) {
      throw mockError(422, 'invalid_input', 'edited.steps 不能为 null', { field: 'steps', reason: 'null' })
    }
    candidate.steps = slice(edited.steps)
    changes.steps = slice(edited.steps)
  }
  if ('data' in edited) {
    if (edited.data === null || edited.data === undefined) {
      throw mockError(422, 'invalid_input', 'edited.data 不能为 null', { field: 'data', reason: 'null' })
    }
    candidate.data = slice(edited.data)
    changes.data = slice(edited.data)
  }
  if ('suggested_expected' in edited) {
    const value = edited.suggested_expected
    if (isBlankExpected(value)) {
      candidate.suggested_expected = null
      candidate.expected_basis = null
      changes.suggested_expected = null
    } else {
      candidate.suggested_expected = slice(value)
      candidate.expected_basis = 'human_confirmed'
      changes.suggested_expected = slice(value)
    }
    candidate.meta = { ...candidate.meta, expected_edited: true }
  }
  candidate.status = 'adopted'
  candidate.merged_into_id = null
  if ('title' in edited || 'steps' in edited) {
    candidate.dedupe_key = normalizeDedupeKey(candidate.title, candidate.steps)
  }
  return changes
}

function mockResolveConfirmationPoint(
  pointId: string,
  body: ConfirmationResolveRequest,
): ConfirmationResolveResponse {
  const state = ensureMock()
  const point = state.points.find((item) => item.id === pointId)
  if (!point) throw mockError(404, 'not_found', `确认点不存在：${pointId}`)
  if (point.status !== 'open') {
    throw mockError(409, 'invalid_state', `确认点已关闭：${point.id}（status=${point.status}）`, {
      confirmation_point_id: point.id,
      status: point.status,
    })
  }
  if (!point.options.includes(body.action)) {
    throw mockError(422, 'invalid_input', `确认点不支持该动作：${body.action}`, {
      confirmation_point_id: point.id,
      options: point.options,
    })
  }
  const candidate = state.candidates.find((item) => item.id === point.candidate_id)
  if (!candidate) throw mockError(404, 'not_found', `候选不存在：${point.candidate_id}`)
  const now = nowIso()
  let mergeTargetId: string | null = null
  let editedChanges: JsonRecord | null = null

  if (body.action === 'adopt') {
    candidate.status = 'adopted'
    candidate.merged_into_id = null
  } else if (body.action === 'ignore') {
    candidate.status = 'ignored'
    candidate.merged_into_id = null
  } else if (body.action === 'merge') {
    if (!body.merged_into_id) {
      throw mockError(422, 'invalid_input', 'action=merge 时必须提供 merged_into_id', {
        confirmation_point_id: point.id,
        reason: 'missing_target',
      })
    }
    const target = state.candidates.find((item) => item.id === body.merged_into_id)
    if (!target) throw mockError(404, 'not_found', `候选不存在：${body.merged_into_id}`)
    validateMergeTarget(candidate, target, point.project_id)
    candidate.status = 'merged'
    candidate.merged_into_id = target.id
    target.authority_level = higherAuthority(target.authority_level, candidate.authority_level)
    target.updated_at = now
    mergeTargetId = target.id
  } else if (body.action === 'edit') {
    if (!body.edited || Object.keys(body.edited).length === 0) {
      throw mockError(422, 'invalid_input', 'action=edit 时必须提供 edited', {
        confirmation_point_id: point.id,
        reason: body.edited ? 'empty_edited' : 'missing_edited',
      })
    }
    editedChanges = applyMockEdit(candidate, body.edited)
  }

  candidate.updated_at = now
  point.status = 'resolved'
  point.action = body.action
  point.actor = body.actor ?? 'local'
  point.comment = body.comment ?? null
  point.merged_into_id = mergeTargetId
  point.resolved_at = now
  point.updated_at = now

  const decision: CandidateDecisionOut = {
    id: `CND-DEC-${pad(nextSeq(state, 'dec'), 6)}`,
    candidate_id: candidate.id,
    confirmation_point_id: point.id,
    task_id: point.task_id,
    action: body.action,
    actor: body.actor ?? 'local',
    comment: body.comment ?? null,
    merge_target_id: mergeTargetId,
    edited: editedChanges,
    created_at: now,
  }
  return clone({ candidate, decision })
}

// ---------------------------------------------------------------- mock：CaseSpec 草稿 / 版本 / 评审 / diff

function specKey(caseId: string, version: number): string {
  return `${caseId}@v${version}`
}

function fail422(field: string, message: string): never {
  throw mockError(422, 'invalid_input', message, { field })
}

function validateSpecForSave(spec: CaseSpec): void {
  if (!CASE_ID_RE.test(spec.case_id ?? '')) {
    fail422('case_id', `case_id 格式不合法：${spec.case_id}（如 TC-0142 / TC-SAMPLE-01）`)
  }
  if (!spec.title || !spec.title.trim()) fail422('title', 'title 不能为空')
  if (spec.title.length > 200) fail422('title', 'title 不能超过 200 字符')
  if (!PRIORITY_RE.test(spec.priority)) fail422('priority', 'priority 必须是 P0–P3')
  if (!SCENARIO_TYPES.includes(spec.scenario_type)) fail422('scenario_type', 'scenario_type 不在允许枚举内')
  if (!AUTHORITY_LEVELS.includes(spec.authority)) fail422('authority', 'authority 必须是 L1–L4')
  if (!SOURCE_TYPES.includes(spec.origin?.source_type)) {
    fail422('origin.source_type', 'origin.source_type 不在允许枚举内')
  }
  if (spec.origin.source_type === 'prd' && !spec.origin.citation) {
    fail422('origin.citation', 'PRD 来源的用例必须带 citation（章节 / 行号 / 原句锚点）')
  }
  const citation = spec.origin.citation
  if (citation) {
    if (!citation.source_id || !citation.quote || !citation.quote.trim()) {
      fail422('origin.citation', 'citation 必须包含 source_id 与非空 quote')
    }
    if (
      citation.line_start !== null &&
      citation.line_start !== undefined &&
      citation.line_end !== null &&
      citation.line_end !== undefined &&
      citation.line_end < citation.line_start
    ) {
      fail422('origin.citation', 'line_end 不得小于 line_start')
    }
  }
  if (!Array.isArray(spec.steps) || spec.steps.length === 0) fail422('steps', 'steps 至少 1 个步骤')
  const stepKeys = new Set<string>()
  spec.steps.forEach((step, index) => {
    if (!STEP_KEY_RE.test(step.key ?? '')) fail422(`steps/${index}/key`, `步骤 key 必须形如 s1：${step.key}`)
    if (stepKeys.has(step.key)) fail422(`steps/${index}/key`, `步骤 key 不得重复：${step.key}`)
    stepKeys.add(step.key)
    if (!step.action || !step.action.trim()) fail422(`steps/${index}/action`, '步骤 action 不能为空')
    if (step.input !== undefined && step.input !== null) {
      if (typeof step.input !== 'object' || Array.isArray(step.input)) {
        fail422(`steps/${index}/input`, '步骤 input 必须是 JSON 对象')
      }
    }
  })
  const assertionKeys = new Set<string>()
  const assertions = spec.assertions ?? []
  assertions.forEach((assertion, index) => {
    if (!ASSERTION_KEY_RE.test(assertion.key ?? '')) {
      fail422(`assertions/${index}/key`, `断言 key 必须形如 a1：${assertion.key}`)
    }
    if (assertionKeys.has(assertion.key)) {
      fail422(`assertions/${index}/key`, `断言 key 不得重复：${assertion.key}`)
    }
    assertionKeys.add(assertion.key)
    if (!ASSERTION_KINDS.includes(assertion.kind)) {
      fail422(`assertions/${index}/kind`, `断言 kind 不在允许枚举内：${assertion.kind}`)
    }
    if (!assertion.target || !assertion.target.trim()) {
      fail422(`assertions/${index}/target`, '断言 target 不能为空')
    }
    if (!COMPARATORS.includes(assertion.comparator)) {
      fail422(`assertions/${index}/comparator`, `断言 comparator 不在允许枚举内：${assertion.comparator}`)
    }
    if (assertion.step_key && !stepKeys.has(assertion.step_key)) {
      fail422(`assertions/${index}/step_key`, `断言 ${assertion.key} 引用了不存在的步骤：${assertion.step_key}`)
    }
    const emptyExpected = assertion.expected === null || assertion.expected === undefined
    if (emptyExpected) {
      if (assertion.basis || assertion.citation || assertion.confirmed_by) {
        fail422(
          `assertions/${index}/basis`,
          `断言 ${assertion.key} 的 expected 为空时不得填写 basis / citation / confirmed_by（空断言只留占位）`,
        )
      }
      return
    }
    if (!assertion.basis) {
      fail422(
        `assertions/${index}/basis`,
        `断言 ${assertion.key} 的 expected 非空时必须声明依据：basis=l1_source（带 citation）或 human_confirmed（带 confirmed_by）`,
      )
    }
    if (assertion.basis === 'l1_source' && !assertion.citation) {
      fail422(`assertions/${index}/citation`, `断言 ${assertion.key} basis=l1_source 时必须提供 citation`)
    }
    if (assertion.basis === 'human_confirmed' && !assertion.confirmed_by) {
      fail422(`assertions/${index}/confirmed_by`, `断言 ${assertion.key} basis=human_confirmed 时必须提供 confirmed_by`)
    }
  })
  const tags = spec.tags ?? []
  if (new Set(tags).size !== tags.length) fail422('tags', 'tags 不得重复')
}

function normalizeSpec(
  spec: CaseSpec,
  opts: { version: number; createdBy: string; createdAt: string },
): CaseSpec {
  const citation = spec.origin.citation ? clone(spec.origin.citation) : null
  return {
    case_id: spec.case_id,
    version: opts.version,
    status: 'draft',
    title: spec.title.trim(),
    priority: spec.priority,
    scenario_type: spec.scenario_type,
    authority: spec.authority,
    origin: {
      source_type: spec.origin.source_type,
      source_id: spec.origin.source_id || null,
      citation,
      note: spec.origin.note || null,
    },
    tags: Array.from(new Set(spec.tags ?? [])),
    journey: spec.journey ? spec.journey.trim() : null,
    preconditions: (spec.preconditions ?? []).map((item) => item.trim()).filter(Boolean),
    data: clone(spec.data ?? {}),
    steps: (spec.steps ?? []).map((step) => ({
      key: step.key,
      action: step.action.trim(),
      target: step.target ? step.target.trim() : null,
      input: clone(step.input ?? {}),
    })),
    assertions: (spec.assertions ?? []).map((assertion) => ({
      key: assertion.key,
      kind: assertion.kind,
      target: assertion.target.trim(),
      step_key: assertion.step_key || null,
      comparator: assertion.comparator,
      expected: assertion.expected === undefined ? null : clone(assertion.expected),
      basis: assertion.expected === null || assertion.expected === undefined ? null : assertion.basis ?? null,
      citation:
        assertion.expected === null || assertion.expected === undefined || assertion.basis !== 'l1_source'
          ? null
          : assertion.citation
            ? clone(assertion.citation)
            : null,
      confirmed_by:
        assertion.expected === null || assertion.expected === undefined || assertion.basis !== 'human_confirmed'
          ? null
          : assertion.confirmed_by ?? null,
    })),
    notes: spec.notes ? spec.notes : null,
    created_at: spec.created_at || opts.createdAt,
    created_by: spec.created_by || opts.createdBy,
  }
}

function specHash(spec: CaseSpec): string {
  return mockSha(JSON.stringify(spec))
}

function versionSummary(version: SpecVersionOut): SpecVersionSummary {
  return {
    case_id: version.case_id,
    version: version.version,
    status: version.status,
    review_status: version.review_status,
    stale: version.stale,
    stale_reason: version.stale_reason,
    spec_hash: version.spec_hash,
    created_by: version.created_by,
    created_at: version.created_at,
    updated_at: version.updated_at,
  }
}

function findVersion(state: MockState, caseId: string, version: number): SpecVersionOut {
  const versions = state.specs.get(caseId)
  if (!versions || versions.length === 0) throw mockError(404, 'not_found', `用例不存在：${caseId}`)
  const found = versions.find((item) => item.version === version)
  if (!found) throw mockError(404, 'not_found', `版本不存在：${caseId}@v${version}`)
  return found
}

function mockCreateSpecDraft(projectId: string, body: SpecDraftCreate): SpecVersionOut {
  void projectId
  const state = ensureMock()
  const incoming = clone(body.spec)
  validateSpecForSave(incoming)
  const existing = state.specs.get(incoming.case_id) ?? []
  if (existing.length > 0) {
    throw mockError(409, 'conflict', `case_id 已存在：${incoming.case_id}`, { case_id: incoming.case_id })
  }
  const now = nowIso()
  const spec = normalizeSpec(incoming, { version: 1, createdBy: body.actor, createdAt: now })
  const version: SpecVersionOut = {
    case_id: spec.case_id,
    version: 1,
    status: 'draft',
    review_status: 'pending',
    stale: false,
    stale_reason: null,
    spec,
    spec_hash: specHash(spec),
    created_by: body.actor,
    created_at: now,
    updated_at: now,
  }
  state.specs.set(spec.case_id, [version])
  return clone(version)
}

function mockUpdateSpecDraft(
  projectId: string,
  caseId: string,
  body: SpecDraftUpdate,
): SpecSaveResponse {
  void projectId
  const state = ensureMock()
  const incoming = clone(body.spec)
  if (incoming.case_id !== caseId) {
    throw mockError(422, 'invalid_input', `spec.case_id（${incoming.case_id}）与路径 case_id（${caseId}）不一致`, {
      field: 'case_id',
    })
  }
  validateSpecForSave(incoming)
  const now = nowIso()
  const versions = state.specs.get(caseId) ?? []

  if (versions.length === 0) {
    const spec = normalizeSpec(incoming, { version: 1, createdBy: body.actor, createdAt: now })
    const version: SpecVersionOut = {
      case_id: caseId,
      version: 1,
      status: 'draft',
      review_status: 'pending',
      stale: false,
      stale_reason: null,
      spec,
      spec_hash: specHash(spec),
      created_by: body.actor,
      created_at: now,
      updated_at: now,
    }
    state.specs.set(caseId, [version])
    return clone({
      spec_version: version,
      downstream: { reset_stages: [], artifacts_marked_stale: 0, task_status: null },
    })
  }

  const latest = versions[versions.length - 1]

  if (latest.status === 'draft') {
    const spec = normalizeSpec(incoming, {
      version: latest.version,
      createdBy: latest.created_by,
      createdAt: latest.spec.created_at,
    })
    latest.spec = spec
    latest.spec_hash = specHash(spec)
    latest.review_status = 'pending'
    latest.stale = false
    latest.stale_reason = null
    latest.updated_at = now
    return clone({
      spec_version: latest,
      downstream: { reset_stages: [], artifacts_marked_stale: 0, task_status: null },
    })
  }

  const prevKey = specKey(caseId, latest.version)
  const hadCompile = state.compiles.has(prevKey)
  const hadDryRun = state.dryRuns.has(prevKey)
  const hadCommit = latest.status === 'active' || state.commitResults.has(prevKey)
  const resetStages: string[] = []
  if (hadCompile) resetStages.push('compile')
  if (hadDryRun) resetStages.push('dry_run')
  if (hadCommit) resetStages.push('commit')
  const artifactsMarkedStale = (hadCompile ? 1 : 0) + (hadDryRun ? 1 : 0)

  latest.stale = true
  latest.stale_reason = `被 v${latest.version + 1} 取代`
  latest.updated_at = now

  const newVersion = latest.version + 1
  const spec = normalizeSpec(incoming, { version: newVersion, createdBy: body.actor, createdAt: now })
  const version: SpecVersionOut = {
    case_id: caseId,
    version: newVersion,
    status: 'draft',
    review_status: 'pending',
    stale: false,
    stale_reason: null,
    spec,
    spec_hash: specHash(spec),
    created_by: body.actor,
    created_at: now,
    updated_at: now,
  }
  versions.push(version)
  state.specs.set(caseId, versions)

  let taskStatus: string | null = null
  if (state.task) {
    state.task.status = 'waiting_human'
    state.task.current_stage = 'generate'
    state.task.ended_at = null
    state.task.error = null
    taskStatus = 'waiting_human'
  }
  return clone({
    spec_version: version,
    downstream: {
      reset_stages: resetStages,
      artifacts_marked_stale: artifactsMarkedStale,
      task_status: taskStatus,
    },
  })
}

function mockListSpecs(projectId: string, query: SpecQuery): SpecVersionList {
  void projectId
  const state = ensureMock()
  let items: SpecVersionSummary[] = []
  for (const versions of state.specs.values()) {
    if (versions.length === 0) continue
    items.push(versionSummary(versions[versions.length - 1]))
  }
  if (query.status) items = items.filter((item) => item.status === query.status)
  if (query.stale !== undefined) items = items.filter((item) => item.stale === query.stale)
  items.sort((a, b) => b.updated_at.localeCompare(a.updated_at))
  return clone({ items })
}

function mockListSpecVersions(caseId: string): SpecVersionList {
  const state = ensureMock()
  const versions = state.specs.get(caseId)
  if (!versions || versions.length === 0) throw mockError(404, 'not_found', `用例不存在：${caseId}`)
  const items = versions.map(versionSummary).sort((a, b) => a.version - b.version)
  return clone({ items })
}

function mockGetSpecVersion(caseId: string, version: number): SpecVersionOut {
  return clone(findVersion(ensureMock(), caseId, version))
}

function guardEmptyAssertions(spec: CaseSpec, stage: GuardStage): void {
  const assertions = spec.assertions ?? []
  const missing = assertions
    .filter((assertion) => assertion.expected === null || assertion.expected === undefined)
    .map((assertion) => assertion.key)
  const hasAssertions = assertions.length > 0
  if (!hasAssertions || missing.length > 0) {
    const detail = hasAssertions ? `断言 ${missing.join(', ')} 缺少 expected` : '没有任何断言'
    throw mockError(
      422,
      'empty_assertion',
      `${stage} 被阻断：用例 ${spec.case_id}@v${spec.version} ${detail}（I1：空断言草稿不得评审 / 编译 / dry-run / 入库）`,
      {
        stage,
        case_id: spec.case_id,
        version: spec.version,
        missing_assertions: missing,
        has_assertions: hasAssertions,
      },
    )
  }
}

function mockReviewSpecVersion(
  projectId: string,
  caseId: string,
  versionParam: number,
  body: SpecReviewRequest,
): SpecReviewResponse {
  void projectId
  const state = ensureMock()
  const version = findVersion(state, caseId, versionParam)
  if (version.stale) {
    throw mockError(409, 'invalid_state', `版本 ${caseId}@v${version.version} 已 stale，不能评审`, {
      case_id: caseId,
      version: version.version,
      stale_reason: version.stale_reason,
    })
  }
  if (version.status !== 'draft') {
    throw mockError(409, 'invalid_state', `仅 draft 版本可评审（当前 status=${version.status}）`, {
      case_id: caseId,
      version: version.version,
      status: version.status,
    })
  }
  if (version.review_status === 'approved') {
    throw mockError(409, 'invalid_state', `版本 ${caseId}@v${version.version} 已评审通过`, {
      case_id: caseId,
      version: version.version,
      review_status: version.review_status,
    })
  }
  guardEmptyAssertions(version.spec, 'review')
  const comment = body.comment?.trim() ? body.comment.trim() : null
  if (body.action === 'reject' && comment === null) {
    throw mockError(422, 'invalid_input', 'reject 必须填写 comment', { field: 'comment' })
  }
  const now = nowIso()
  const review: SpecReviewOut = {
    id: `CRV-${pad(nextSeq(state, 'crv'), 6)}`,
    case_id: caseId,
    version: version.version,
    action: body.action,
    comment,
    actor: body.actor,
    created_at: now,
  }
  state.reviews.push(review)
  version.review_status = body.action === 'approve' ? 'approved' : 'rejected'
  version.status = body.action === 'approve' ? 'reviewed' : 'draft'
  version.spec = { ...version.spec, status: body.action === 'approve' ? 'reviewed' : 'draft' }
  version.updated_at = now
  return clone({ spec_version: version, review })
}

function deepEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true
  if (typeof a === 'number' && typeof b === 'number' && Number.isNaN(a) && Number.isNaN(b)) return true
  if (a === null || a === undefined || b === null || b === undefined) return (a ?? null) === (b ?? null)
  if (Array.isArray(a) || Array.isArray(b)) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false
    return a.every((item, index) => deepEqual(item, b[index]))
  }
  if (typeof a === 'object' && typeof b === 'object') {
    const left = a as Record<string, unknown>
    const right = b as Record<string, unknown>
    const keys = new Set([...Object.keys(left), ...Object.keys(right)])
    for (const key of keys) if (!deepEqual(left[key], right[key])) return false
    return true
  }
  return false
}

function collectChanges(
  before: unknown,
  after: unknown,
  path: string,
  out: SpecChange[],
): void {
  if (deepEqual(before, after)) return
  const left = before ?? null
  const right = after ?? null
  const isObject = (value: unknown): value is Record<string, unknown> =>
    value !== null && typeof value === 'object' && !Array.isArray(value)
  if (Array.isArray(left) && Array.isArray(right)) {
    const max = Math.max(left.length, right.length)
    for (let i = 0; i < max; i += 1) {
      if (i >= left.length) {
        out.push({ path: `${path}/${i}`, change: 'added', before: null, after: right[i] ?? null })
      } else if (i >= right.length) {
        out.push({ path: `${path}/${i}`, change: 'removed', before: left[i] ?? null, after: null })
      } else {
        collectChanges(left[i], right[i], `${path}/${i}`, out)
      }
    }
    return
  }
  if (isObject(left) && isObject(right)) {
    const keys = new Set([...Object.keys(left), ...Object.keys(right)])
    for (const key of keys) {
      const childPath = `${path}/${key.replace(/~/g, '~0').replace(/\//g, '~1')}`
      if (!(key in left)) {
        out.push({ path: childPath, change: 'added', before: null, after: right[key] ?? null })
      } else if (!(key in right)) {
        out.push({ path: childPath, change: 'removed', before: left[key] ?? null, after: null })
      } else {
        collectChanges(left[key], right[key], childPath, out)
      }
    }
    return
  }
  out.push({ path: path || '/', change: 'changed', before: left, after: right })
}

function mockDiffSpecVersions(
  caseId: string,
  fromVersion: number,
  toVersion: number,
): SpecDiffResponse {
  const state = ensureMock()
  const from = findVersion(state, caseId, fromVersion)
  const to = findVersion(state, caseId, toVersion)
  const changes: SpecChange[] = []
  collectChanges(from.spec, to.spec, '', changes)
  return clone({
    case_id: caseId,
    from_version: from.version,
    to_version: to.version,
    from_hash: from.spec_hash,
    to_hash: to.spec_hash,
    changes,
  })
}

// ---------------------------------------------------------------- mock：编译 / dry-run / 入库 / 回滚

function mockCompileSpecVersion(
  caseId: string,
  versionParam: number,
  body: CompileRequest,
): CompileResponse {
  void body
  const state = ensureMock()
  const version = findVersion(state, caseId, versionParam)
  guardEmptyAssertions(version.spec, 'compile')
  if (version.stale) {
    throw mockError(409, 'invalid_state', `版本 ${caseId}@v${version.version} 已 stale，不能编译`, {
      case_id: caseId,
      version: version.version,
      stale_reason: version.stale_reason,
    })
  }
  if (version.review_status !== 'approved') {
    throw mockError(
      409,
      'invalid_state',
      `版本 ${caseId}@v${version.version} 尚未评审通过（review_status=${version.review_status}），不能编译`,
      { case_id: caseId, version: version.version, review_status: version.review_status },
    )
  }
  const key = specKey(caseId, version.version)
  const existing = state.compiles.get(key)
  if (existing) {
    return clone({ ...existing, status: 'already_compiled' as const })
  }
  const result: CompileResponse = {
    case_id: caseId,
    version: version.version,
    status: 'compiled',
    commit_sha: null,
    spec_path: `cases/${caseId}/v${version.version}/spec.json`,
    test_path: `cases/${caseId}/v${version.version}/test_case.py`,
  }
  state.compiles.set(key, result)
  return clone(result)
}

function mockDryRunSpecVersion(
  caseId: string,
  versionParam: number,
  body: DryRunRequest,
): DryRunResponse {
  const state = ensureMock()
  const version = findVersion(state, caseId, versionParam)
  guardEmptyAssertions(version.spec, 'dry_run')
  if (version.status === 'deprecated') {
    throw mockError(409, 'invalid_state', `版本 ${caseId}@v${version.version} 已弃用，不能 dry-run`, {
      case_id: caseId,
      version: version.version,
    })
  }
  if (version.stale) {
    throw mockError(409, 'invalid_state', `版本 ${caseId}@v${version.version} 已 stale，不能 dry-run`, {
      case_id: caseId,
      version: version.version,
      stale_reason: version.stale_reason,
    })
  }
  const key = specKey(caseId, version.version)
  if (!state.compiles.has(key) && version.status !== 'active') {
    throw mockError(409, 'invalid_state', `版本 ${caseId}@v${version.version} 尚无编译产物，请先编译`, {
      case_id: caseId,
      version: version.version,
    })
  }
  const requested = body.attempts ?? 1
  if (requested !== 1 && requested !== 2) {
    throw mockError(422, 'invalid_input', 'attempts 只能是 1 或 2', { field: 'attempts' })
  }
  const now = Date.now()
  let attempts: DryRunAttempt[]
  let status: RunOutcome
  let flaky = false
  let needsRevision = false
  if (getMockScenario() === 'flaky') {
    attempts = [
      {
        attempt: 1,
        status: 'failed',
        duration_ms: 1260,
        summary: { run_id: 'RUN-261226-001', verdict: 'fail', reason_code: 'assertion_mismatch' },
      },
      {
        attempt: 2,
        status: 'passed',
        duration_ms: 1180,
        summary: { run_id: 'RUN-261226-002', verdict: 'pass' },
      },
    ]
    status = 'failed'
    flaky = true
    needsRevision = true
  } else {
    attempts = Array.from({ length: requested }, (_, index) => ({
      attempt: index + 1,
      status: 'passed' as RunOutcome,
      duration_ms: 1100 + index * 140 + (now % 97),
      summary: { run_id: `RUN-261226-00${index + 1}`, verdict: 'pass' },
    }))
    status = 'passed'
  }
  const result: DryRunResponse = {
    case_id: caseId,
    version: version.version,
    status,
    attempts,
    flaky,
    needs_revision: needsRevision,
  }
  state.dryRuns.set(key, result)
  return clone(result)
}

function mockCommitSpecVersion(
  caseId: string,
  versionParam: number,
  body: CommitRequest,
): CommitResponse {
  void body
  const state = ensureMock()
  const version = findVersion(state, caseId, versionParam)
  guardEmptyAssertions(version.spec, 'commit')
  if (version.status === 'active') {
    throw mockError(409, 'invalid_state', `版本 ${caseId}@v${version.version} 已入库（active）`, {
      case_id: caseId,
      version: version.version,
      status: version.status,
    })
  }
  if (version.status === 'deprecated') {
    throw mockError(409, 'invalid_state', `版本 ${caseId}@v${version.version} 已弃用（deprecated），不能入库`, {
      case_id: caseId,
      version: version.version,
      status: version.status,
    })
  }
  if (version.stale) {
    throw mockError(409, 'invalid_state', `版本 ${caseId}@v${version.version} 已 stale，不能入库`, {
      case_id: caseId,
      version: version.version,
      stale_reason: version.stale_reason,
    })
  }
  if (version.review_status !== 'approved') {
    throw mockError(
      409,
      'invalid_state',
      `版本 ${caseId}@v${version.version} 尚未评审通过（review_status=${version.review_status}），不能入库`,
      { case_id: caseId, version: version.version, review_status: version.review_status },
    )
  }
  const key = specKey(caseId, version.version)
  if (!state.compiles.has(key)) {
    throw mockError(409, 'invalid_state', `版本 ${caseId}@v${version.version} 尚未编译，不能入库`, {
      case_id: caseId,
      version: version.version,
    })
  }
  const dry = state.dryRuns.get(key)
  if (!dry || dry.status !== 'passed') {
    throw mockError(409, 'invalid_state', `版本 ${caseId}@v${version.version} 的 dry-run 未通过，不能入库`, {
      case_id: caseId,
      version: version.version,
      dry_run_status: dry ? dry.status : null,
      flaky: dry ? dry.flaky : false,
      needs_revision: dry ? dry.needs_revision : true,
    })
  }
  const now = nowIso()
  const commitSha = mockSha(`${caseId}@v${version.version}@commit@${nextSeq(state, 'commit')}`)
  const result: CommitResponse = {
    case_id: caseId,
    version: version.version,
    status: 'active',
    commit_sha: commitSha,
    spec_path: `cases/${caseId}/v${version.version}/spec.json`,
    test_path: `cases/${caseId}/v${version.version}/test_case.py`,
    commit_message: `case: activate ${caseId}@v${version.version}`,
  }
  state.commitOwners.set(commitSha, { caseId, version: version.version })
  state.commitResults.set(key, result)
  version.status = 'active'
  version.review_status = 'approved'
  version.spec = { ...version.spec, status: 'active' }
  version.updated_at = now
  version.stale = false
  version.stale_reason = null
  if (state.task) {
    state.task.status = 'succeeded'
    state.task.current_stage = 'commit'
    state.task.ended_at = now
    state.task.error = null
  }
  return clone(result)
}

function mockRollbackSpec(caseId: string, body: RollbackRequest): RollbackResponse {
  const state = ensureMock()
  const sha = (body.commit_sha ?? '').trim()
  if (sha.length < 7 || sha.length > 64) {
    throw mockError(422, 'invalid_input', 'commit_sha 长度必须在 7–64 之间', { field: 'commit_sha' })
  }
  const owner = state.commitOwners.get(sha)
  if (!owner) throw mockError(404, 'not_found', `提交不存在：${sha}`)
  if (owner.caseId !== caseId) {
    throw mockError(409, 'invalid_state', `提交 ${sha} 不属于用例 ${caseId}`, {
      commit_sha: sha,
      case_id: owner.caseId,
    })
  }
  const version = findVersion(state, caseId, owner.version)
  if (version.status !== 'active') {
    throw mockError(409, 'invalid_state', `版本 ${caseId}@v${version.version} 当前状态不可回滚（status=${version.status}）`, {
      case_id: caseId,
      version: version.version,
      status: version.status,
    })
  }
  const now = nowIso()
  const newCommitSha = mockSha(`${caseId}@v${version.version}@rollback@${nextSeq(state, 'rollback')}`)
  version.status = 'deprecated'
  version.spec = { ...version.spec, status: 'deprecated' }
  version.updated_at = now
  const result: RollbackResponse = {
    case_id: caseId,
    reverted_commit: sha,
    new_commit_sha: newCommitSha,
    status: 'rolled_back',
  }
  state.rollbacks.push(clone(result))
  if (state.task) {
    state.task.status = 'waiting_human'
    state.task.current_stage = 'generate'
    state.task.ended_at = null
    state.task.error = null
  }
  return clone(result)
}

const MOCK_GENERATE_STAGE_TEMPLATES: Array<{
  key: string
  name: string
  kind: string
  executor: string | null
}> = [
  { key: 'intake', name: '输入解析 / AI 拆解 / 确认点', kind: 'ai', executor: 'ai' },
  { key: 'explore', name: '探索取证', kind: 'run', executor: 'explore' },
  { key: 'pre_review', name: 'AI 预审', kind: 'ai', executor: 'ai' },
  { key: 'review', name: '评审修订', kind: 'human', executor: 'human' },
  { key: 'compile', name: '编译为 Playwright', kind: 'compile', executor: 'compile' },
  { key: 'dry_run', name: 'dry-run 校准', kind: 'run', executor: 'dry_run' },
  { key: 'commit', name: '入库', kind: 'control', executor: 'control' },
]

/** mock 任务只暴露阶段骨架（全部 pending），不伪造探索步、截图或产物。 */
function mockStagesFor(task: TaskOut): TaskStageOut[] {
  return MOCK_GENERATE_STAGE_TEMPLATES.map((tpl, index) => ({
    id: `STG-MOCK-${task.id.slice(-3)}-${index + 1}`,
    task_id: task.id,
    key: tpl.key,
    name: tpl.name,
    seq: index,
    kind: tpl.kind,
    executor: tpl.executor,
    status: 'pending',
    attempt: 0,
    input: {},
    output: {},
    error: null,
    started_at: null,
    ended_at: null,
  }))
}

function mockListGenerationTasks(
  projectId: string,
  options: GenerationTaskListOptions,
): GenerationTaskListResponse {
  const state = ensureMock()
  const limit = options.limit ?? 50
  const tasks = state.tasks
    .filter(
      (item) =>
        item.project_id === projectId &&
        item.type === 'generate' &&
        (!options.status || item.status === options.status),
    )
    .sort(
      (a, b) =>
        (b.created_at ?? '').localeCompare(a.created_at ?? '') || b.id.localeCompare(a.id),
    )
    .slice(0, Math.max(0, limit))
  return clone({ tasks, total: tasks.length })
}

function mockCreateGenerationTask(body: CreateGenerationTaskBody): CreateTaskResponse {
  const state = ensureMock()
  const projectId = body.project_id.trim()
  if (!/^[a-z][a-z0-9_-]{1,39}$/.test(projectId)) {
    throw mockError(422, 'validation_error', 'project_id 不合法（小写字母开头，2–40 位 a-z0-9_-）', {
      field: 'project_id',
    })
  }
  if (body.entry !== 'prd' && body.entry !== 'dictation') {
    throw mockError(422, 'validation_error', 'entry 仅支持 prd / dictation', { field: 'entry' })
  }
  const env = body.env.trim()
  if (env.length < 1 || env.length > 80) {
    throw mockError(422, 'validation_error', 'env 长度需为 1–80', { field: 'env' })
  }
  const source = body.source?.trim() ?? ''
  if (source.length > 2000) {
    throw mockError(422, 'validation_error', 'source 不能超过 2000 字符', { field: 'source' })
  }
  const goal = body.goal?.trim() ?? ''
  if (goal.length > 500) {
    throw mockError(422, 'validation_error', 'goal 不能超过 500 字符', { field: 'goal' })
  }
  const now = nowIso()
  const datePart = now.slice(2, 10).replace(/-/g, '')
  let taskId = ''
  do {
    taskId = `TASK-${datePart}-${pad(nextSeq(state, `task:${datePart}`), 3)}`
  } while (state.tasks.some((item) => item.id === taskId))
  const task: TaskOut = {
    id: taskId,
    type: 'generate',
    entry: body.entry,
    goal: goal || `generate 任务（${projectId} / ${env}）`,
    project_id: projectId,
    app_id: null,
    env,
    journey: null,
    priority: body.priority ?? 'P1',
    tags: body.tags ?? [],
    source: source || null,
    status: 'waiting_human',
    current_stage: null,
    auto_start: body.auto_start,
    budget: null,
    idempotency_key: null,
    created_by: 'local',
    created_at: now,
    ended_at: null,
    error: null,
    updated_at: now,
  }
  state.tasks = [task, ...state.tasks.filter((item) => item.id !== taskId)]
  return clone({
    task_id: task.id,
    status: task.status,
    type: task.type,
    entry: task.entry,
    env: task.env,
    project_id: task.project_id,
    priority: task.priority,
    created: true,
    idempotency_key: null,
    stages: mockStagesFor(task),
    artifacts: [],
  })
}

function mockGetTask(taskId: string): TaskDetail {
  const state = ensureMock()
  const task =
    state.tasks.find((item) => item.id === taskId) ??
    (state.task && state.task.id === taskId ? state.task : null)
  if (!task) {
    throw mockError(404, 'not_found', `任务不存在：${taskId}`)
  }
  return clone({
    task,
    stages: mockStagesFor(task),
    runs: [],
    run_summary: { total_runs: 0, by_status: {}, verdicts: {}, cost_usd: 0 },
    human_tasks: [],
    artifacts: [],
    events: [],
    stage_runs: [],
    report: null,
  })
}
