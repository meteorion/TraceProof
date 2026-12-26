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

export interface RunReport {
  run_id: string
  status: string
  env: string | null
  manifest_id: string | null
  manifest: RunManifestInfo | null
  cost_usd: number | null
  summary: Record<string, unknown> | null
  created_at: string | null
  ended_at: string | null
  verdict: Verdict | null
  verdict_history: VerdictHistoryItem[]
  evaluations: Evaluation[]
  evidence_pack: EvidencePack | null
  raw_result: Record<string, unknown> | null
  confirmations: AuditRecord[]
}

export interface Issue {
  run_id: string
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
  status: string
  kind: string
  title: string
  options: unknown[]
  payload: Record<string, unknown>
  decision: string | null
  comment: string | null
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

export function listTasks(): Promise<TaskListResponse> {
  return api.get<TaskListResponse>('/api/tasks', { query: { limit: 100 } })
}

export function getTaskReport(taskId: string, signal?: AbortSignal): Promise<TaskReport> {
  return api.get<TaskReport>(`/api/tasks/${encodeURIComponent(taskId)}/report`, { signal })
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
