/** 报告 / 证据 / 人工确认 API 类型与调用（MS2 / G2-4）。 */

import { api, request } from './client'

export type VerdictOutcome = 'pass' | 'fail' | 'blocked' | 'cannot_verify' | 'error'

export interface TaskListEntry {
  id: string
  type: string
  status: string
  entry: string | null
  goal: string | null
  env: string
  project_id: string
  priority: string
  created_at?: string | null
  updated_at?: string | null
}

export interface TaskListResponse {
  tasks: TaskListEntry[]
  total: number
}

export interface Verdict {
  id: string
  run_id: string
  manifest_id: string
  case_id: string
  case_version: number
  attempt: number
  outcome: VerdictOutcome
  evidence_pack_id: string
  evidence_hash: string
  evidence_completeness: number
  labels: string[]
  reason_codes: string[]
  summary: string | null
  engine_version: string
  computed_at: string
}

export interface Evaluation {
  key: string | null
  kind: string | null
  target: string | null
  step_key: string | null
  comparator: string
  expected: unknown
  actual: unknown
  extract: string | null
  status: 'matched' | 'mismatched' | 'unresolved' | string
  reason_code: string | null
  reason: string | null
  /** 断言级必需证据（v0.7 新增；旧后端缺失时页面回退展示）。 */
  required_evidence?: RequiredEvidence[]
  evidence_required?: number
  evidence_satisfied?: number
}

export interface RequiredEvidence {
  kind: string
  label: string
  satisfied: boolean
}

export interface AssertionEvidenceSummary {
  required: number
  satisfied: number
  rate: number | null
}

export interface EvidenceItem {
  key: string
  kind: string
  sha256: string
  size_bytes: number
  content_type: string
  required: boolean
  truncated: boolean
  redacted: boolean
  step_key: string | null
  label: string | null
  url: string
}

export interface EvidencePack {
  id: string
  manifest_hash: string
  completeness: number
  missing_required: string[]
  captured_at: string | null
  items: EvidenceItem[]
  raw_result_hash: string | null
}

export interface AuditRecord {
  id?: string
  actor: string
  action: string
  decision: string
  resource?: string
  evidence_hash?: string
  timestamp: string
  before?: unknown
  after?: Record<string, unknown> | null
  hash?: string
  prev_hash?: string
}

export interface VerdictHistoryItem {
  verdict: Verdict
  evaluations: Evaluation[]
  supersedes_id: string | null
  is_current: boolean
  is_override: boolean
  actor: string
  engine_version: string
  created_at: string
}

export interface RunManifestInfo {
  id: string
  hash: string
  mode: string
  env: Record<string, unknown> | null
  entries: { case_id: string; case_version: number; priority: string }[]
  created_at: string
}

/** 运行级五态判定计数（新契约；旧后端缺失时由页面按 case_results 推导）。 */
export interface RunVerdictCounts {
  pass: number
  fail: number
  error: number
  blocked: number
  cannot_verify: number
}

/**
 * 运行级汇总。`/api/runs`、`/api/runs/{id}` 与任务报告的 `runs[].summary`
 * 均保留六项用例计数（total / passed / failed / error / blocked / cannot_verify），
 * 新后端追加 verdicts（五态判定数）与 verdict（单用例运行的当前判定）；
 * 任务报告另追加 effective_pass_rate / assertion_evidence。
 */
export interface RunSummary {
  total: number
  passed: number
  failed: number
  error: number
  blocked: number
  cannot_verify: number
  verdicts?: RunVerdictCounts | null
  verdict?: string | null
  /** 任务报告附加字段：有效通过率（旧后端缺失时为 undefined）。 */
  effective_pass_rate?: number | null
  /** 任务报告附加字段：断言级证据覆盖。 */
  assertion_evidence?: AssertionEvidenceSummary | null
  flaky?: number
  [key: string]: unknown
}

/** 任务报告 `runs[].case_results[]`（单用例/多用例粒度一致，字段可能为 null）。 */
export interface RunCaseResult {
  case_execution_id?: string | null
  case_id: string
  case_version: number
  case_version_id?: string | null
  status: string
  flaky: boolean
  priority?: string | null
  cost_usd?: number | null
  duration_ms?: number | null
  verdict?: Verdict | null
  verdict_history?: VerdictHistoryItem[] | null
  evaluations?: Evaluation[] | null
  evidence_pack?: EvidencePack | null
  raw_result?: Record<string, unknown> | null
  confirmations?: AuditRecord[] | null
}

export interface RunReport {
  run_id: string
  status: string
  env: string | null
  manifest_id: string | null
  manifest: RunManifestInfo | null
  cost_usd: number | null
  summary: RunSummary | null
  created_at: string | null
  ended_at: string | null
  verdict: Verdict | null
  verdict_history: VerdictHistoryItem[]
  evaluations: Evaluation[]
  evidence_pack: EvidencePack | null
  raw_result: Record<string, unknown> | null
  confirmations: AuditRecord[]
  /** 逐用例执行结果（新契约；旧后端/运行未解析用例时可能缺失）。 */
  case_results?: RunCaseResult[] | null
}

export interface Issue {
  run_id: string
  case_execution_id?: string | null
  verdict_id: string | null
  outcome: VerdictOutcome
  case_id: string
  case_version: number
  reason_codes: string[]
  summary: string | null
  evidence_pack_id: string | null
  assertions: Evaluation[]
}

export interface HumanTaskSummary {
  id: string
  /** 所属任务；`/api/human-tasks` 列表项包含，任务报告内嵌项可能缺省。 */
  task_id?: string
  /** 流程阶段；列表与报告内嵌项均由后端返回，旧数据可能缺省。 */
  stage_id?: string | null
  status: string
  kind: string
  title: string
  assignee?: string | null
  options: unknown[]
  payload: Record<string, unknown>
  decision: string | null
  comment: string | null
  evidence_hash?: string | null
  created_at: string | null
  resolved_at: string | null
  resolved_by: string | null
}

export interface ReportTask {
  id: string
  type: string
  status: string
  entry: string | null
  goal: string | null
  env: string
  project_id: string
  priority: string
  source: string | null
  current_stage: string | null
  created_at: string | null
  ended_at: string | null
  updated_at: string | null
}

export interface TaskReport {
  task: ReportTask
  structured_summary: {
    stages: { key: string; name: string; status: string; attempt: number }[]
    artifacts: Record<string, unknown>[]
    events: number
  }
  generated_at: string | null
  focus_run_id: string | null
  summary: {
    total_runs: number
    total_verdicts: number
    by_outcome: Record<string, number>
    flaky: number
    min_evidence_completeness: number | null
    issues: number
    confirmations: Record<string, number>
    human_tasks_pending: number
    /** 有效通过率（pass ÷ 五态判定总数；旧后端缺失时为 undefined）。 */
    effective_pass_rate?: number | null
    /** 断言级证据覆盖（v0.7 新增；旧后端缺失时页面显示 —）。 */
    assertion_evidence?: AssertionEvidenceSummary | null
  }
  runs: RunReport[]
  issues: Issue[]
  human_tasks: HumanTaskSummary[]
}

export interface VerdictDecisionResponse {
  verdict_id: string
  run_id: string
  outcome: VerdictOutcome
  decision: 'confirm' | 'reject'
  comment: string | null
  actor: string
  evidence_hash: string
  audit_id: string
  action: string
  timestamp: string
}

export interface VerdictOverrideResponse {
  verdict_id: string
  outcome: VerdictOutcome
  supersedes_id: string
  is_override: boolean
  evidence_hash: string
  [key: string]: unknown
}

export interface ListTasksOptions {
  /** 项目过滤；传空则返回全部项目（仅用于跨项目视图，常规页面必须传当前项目）。 */
  project_id?: string
  status?: string
  limit?: number
}

/** `GET /api/tasks`：支持 project_id / status / limit 查询参数，默认 limit=100。 */
export function listTasks(options: ListTasksOptions = {}): Promise<TaskListResponse> {
  const { project_id, status, limit = 100 } = options
  return api.get<TaskListResponse>('/api/tasks', {
    query: {
      project_id,
      status,
      limit,
    },
  })
}

/** `/api/human-tasks` 列表项：始终带上所属任务 id，便于页面直接生成报告深链。 */
export interface HumanTaskListItem extends HumanTaskSummary {
  task_id: string
}

export interface HumanTaskListResponse {
  human_tasks: HumanTaskListItem[]
  /** 过滤后、limit 之前的总数；KPI 计数使用该值，而不是当前页长度。 */
  total: number
}

export interface ListHumanTasksOptions {
  /** 项目过滤（经任务归属）；常规页面必须传当前项目。 */
  project_id?: string
  status?: string
  limit?: number
}

/**
 * `GET /api/human-tasks`：项目级人工待办队列（支持 project_id / status / limit）。
 * `total` 为过滤后的总数，不受 limit 影响；列表按创建时间倒序。
 */
export function listHumanTasks(
  options: ListHumanTasksOptions = {},
  requestOptions: { signal?: AbortSignal } = {},
): Promise<HumanTaskListResponse> {
  const { project_id, status, limit = 100 } = options
  return api.get<HumanTaskListResponse>('/api/human-tasks', {
    query: { project_id, status, limit },
    signal: requestOptions.signal,
  })
}

/** `GET /api/runs/{run_id}` 的最小响应；用于把纯 runId 深链解析到所属任务。 */
export interface RunRefResponse {
  run_id: string
  task_id: string | null
}

/** `GET /api/runs/{run_id}`：只提取运行归属任务（报告内容仍由任务报告接口聚合）。 */
export function getRunRef(runId: string, signal?: AbortSignal): Promise<RunRefResponse> {
  return api.get<RunRefResponse>(`/api/runs/${encodeURIComponent(runId)}`, { signal })
}

export function getTaskReport(taskId: string, signal?: AbortSignal): Promise<TaskReport> {
  return api.get<TaskReport>(`/api/tasks/${encodeURIComponent(taskId)}/report`, { signal })
}

function assertJUnitXml(value: unknown): string {
  if (typeof value !== 'string' || !value.trim()) {
    throw new Error('JUnit 响应不是有效的 XML 文本')
  }
  return value
}

/** 获取任务的 JUnit XML 文本（可带 run_id 限定单次运行）。 */
export async function getTaskJUnitReport(
  taskId: string,
  runId?: string | null,
  signal?: AbortSignal,
): Promise<string> {
  const body = await request<unknown>(`/api/tasks/${encodeURIComponent(taskId)}/report/junit`, {
    query: runId ? { run_id: runId } : undefined,
    headers: { Accept: 'application/xml, text/xml, */*' },
    signal,
  })
  return assertJUnitXml(body)
}

/** 获取单次运行的 JUnit XML 文本。 */
export async function getRunJUnitReport(runId: string, signal?: AbortSignal): Promise<string> {
  const body = await request<unknown>(`/api/runs/${encodeURIComponent(runId)}/report/junit`, {
    headers: { Accept: 'application/xml, text/xml, */*' },
    signal,
  })
  return assertJUnitXml(body)
}

export function confirmVerdict(
  verdictId: string,
  comment?: string,
  actor = 'local',
): Promise<VerdictDecisionResponse> {
  return api.post<VerdictDecisionResponse>(`/api/verdicts/${encodeURIComponent(verdictId)}/confirm`, {
    comment: comment || undefined,
    actor,
  })
}

export function rejectVerdict(
  verdictId: string,
  comment?: string,
  actor = 'local',
): Promise<VerdictDecisionResponse> {
  return api.post<VerdictDecisionResponse>(`/api/verdicts/${encodeURIComponent(verdictId)}/reject`, {
    comment: comment || undefined,
    actor,
  })
}

export function overrideVerdict(
  verdictId: string,
  outcome: VerdictOutcome,
  comment: string,
  actor = 'local',
): Promise<VerdictOverrideResponse> {
  return api.post<VerdictOverrideResponse>(
    `/api/verdicts/${encodeURIComponent(verdictId)}/override`,
    { outcome, comment, actor },
  )
}

export function fetchEvidenceJson<T>(url: string): Promise<T> {
  return request<T>(url)
}

export function fetchEvidenceText(url: string): Promise<string> {
  return request<string>(url)
}
