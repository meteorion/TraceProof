/**
 * 数据源配置 API（MS3 / G3-2，T3-4）：项目 / 应用 / 环境 / 密钥引用 / 来源。
 *
 * 契约：`docs/contracts/ms3-api-contract.md` §0（错误信封）与 §2（端点表）；
 * 字段名、可空性、枚举以 `backend/traceproof/core/contracts/ms3.py` 为准。
 *
 * 说明：`web/src/api/client.ts` 当前导出的是 `api` / `request`（契约 §7 提到的 `apiFetch`
 * 尚未落地），本模块统一经 `api` 发请求。HTTP 错误由 client 归一化为 `ApiError`，已读取
 * 错误信封 `{error:{code,message,details?}, trace_id?}`；需要 code / details 时用
 * `readApiError`，只需要可展示消息时用 `errorMessage`。
 */

import { ApiError, api, errorMessage } from './client'
import type { ApiErrorKind } from './client'

export { ApiError, errorMessage }

// ---------------------------------------------------------------- 基础类型

/** 项目 / 应用 / 环境主键：`^[a-z][a-z0-9_-]{1,39}$`。 */
export type Slug = string
/** 其余资源 ID（`SRC-…` / `CRD-…` / `ANC-…`），契约层为 str。 */
export type ResourceId = string
/** UTC ISO 8601 带 Z。 */
export type UtcDatetime = string

export type HealthStatus = 'unknown' | 'ok' | 'unreachable' | 'degraded'
export type SourceKind = 'prd' | 'dictation' | 'upload' | 'manual' | 'url'
export type EnvironmentKind = 'demo' | 'test' | 'staging' | 'prod'

export type JsonRecord = Record<string, unknown>

// ---------------------------------------------------------------- 项目 / 应用 / 环境

export interface ProjectCreate {
  id: Slug
  name: string
  description?: string | null
}

export interface ProjectUpdate {
  name?: string | null
  description?: string | null
}

export interface ProjectOut {
  id: Slug
  name: string
  description: string | null
  created_at: UtcDatetime
  updated_at: UtcDatetime
}

export interface ProjectList {
  items: ProjectOut[]
}

export interface ApplicationCreate {
  id: Slug
  name: string
  description?: string | null
}

export interface ApplicationUpdate {
  name?: string | null
  description?: string | null
}

export interface ApplicationOut {
  id: Slug
  project_id: Slug
  name: string
  description: string | null
  created_at: UtcDatetime
  updated_at: UtcDatetime
}

export interface ApplicationList {
  items: ApplicationOut[]
}

export interface EnvironmentCreate {
  id: Slug
  name: string
  base_url?: string
  kind?: EnvironmentKind
}

export interface EnvironmentUpdate {
  name?: string | null
  base_url?: string | null
  kind?: EnvironmentKind | null
}

export interface EnvironmentOut {
  id: Slug
  application_id: Slug
  name: string
  base_url: string
  /** ms3.py 为 `str`；契约取值范围是 demo | test | staging | prod。 */
  kind: string
  health_status: HealthStatus
  health_detail: JsonRecord
  health_checked_at: UtcDatetime | null
  created_at: UtcDatetime
  updated_at: UtcDatetime
}

export interface EnvironmentList {
  items: EnvironmentOut[]
}

export interface HealthCheckOut {
  environment_id: Slug
  status: HealthStatus
  checked_at: UtcDatetime
  latency_ms: number | null
  detail: JsonRecord
}

// ---------------------------------------------------------------- 密钥引用 / 来源

export interface CredentialCreate {
  name: string
  secret: string
  kind?: string
}

export interface CredentialRefOut {
  id: ResourceId
  project_id: Slug
  name: string
  kind: string
  provider: string
  secret_ref: string
  created_at: UtcDatetime
  updated_at: UtcDatetime
}

export interface CredentialList {
  items: CredentialRefOut[]
}

export interface SourceCreate {
  kind?: SourceKind
  title: string
  content: string
  meta?: JsonRecord
}

export interface SourceAnchorOut {
  id: ResourceId
  anchor_key: string
  section: string | null
  line_start: number | null
  line_end: number | null
  quote: string
}

export interface SourceOut {
  id: ResourceId
  project_id: Slug
  kind: SourceKind
  title: string
  content: string
  content_hash: string
  meta: JsonRecord
  anchors: SourceAnchorOut[]
  created_at: UtcDatetime
  updated_at: UtcDatetime
}

/** 列表视图：不含 content / anchors。 */
export interface SourceSummary {
  id: ResourceId
  project_id: Slug
  kind: SourceKind
  title: string
  content_hash: string
  anchor_count: number
  created_at: UtcDatetime
  updated_at: UtcDatetime
}

export interface SourceSummaryList {
  items: SourceSummary[]
}

// ---------------------------------------------------------------- 错误读取

export interface ApiErrorInfo {
  code: string
  message: string
  status: number
  kind: ApiErrorKind | 'unknown'
  details?: unknown
  traceId?: string
}

/** 把任意异常读成错误信封字段；`ApiError` 之外的异常归为 `unknown_error`。 */
export function readApiError(error: unknown): ApiErrorInfo {
  if (error instanceof ApiError) {
    return {
      code: error.code,
      message: error.message,
      status: error.status,
      kind: error.kind,
      details: error.details,
      traceId: error.traceId,
    }
  }
  if (error instanceof Error) {
    return { code: 'unknown_error', message: error.message, status: 0, kind: 'unknown' }
  }
  return { code: 'unknown_error', message: String(error), status: 0, kind: 'unknown' }
}

// ---------------------------------------------------------------- 端点封装（契约 §2）

const seg = (id: string): string => encodeURIComponent(id)

// 项目

export function listProjects(signal?: AbortSignal): Promise<ProjectList> {
  return api.get<ProjectList>('/projects', { signal })
}

export function createProject(body: ProjectCreate): Promise<ProjectOut> {
  return api.post<ProjectOut>('/projects', body)
}

export function getProject(projectId: Slug, signal?: AbortSignal): Promise<ProjectOut> {
  return api.get<ProjectOut>(`/projects/${seg(projectId)}`, { signal })
}

export function updateProject(projectId: Slug, patch: ProjectUpdate): Promise<ProjectOut> {
  return api.patch<ProjectOut>(`/projects/${seg(projectId)}`, patch)
}

export function deleteProject(projectId: Slug): Promise<void> {
  return api.del<void>(`/projects/${seg(projectId)}`)
}

// 应用

export function listApplications(projectId: Slug, signal?: AbortSignal): Promise<ApplicationList> {
  return api.get<ApplicationList>(`/projects/${seg(projectId)}/applications`, { signal })
}

export function createApplication(projectId: Slug, body: ApplicationCreate): Promise<ApplicationOut> {
  return api.post<ApplicationOut>(`/projects/${seg(projectId)}/applications`, body)
}

export function getApplication(applicationId: Slug, signal?: AbortSignal): Promise<ApplicationOut> {
  return api.get<ApplicationOut>(`/applications/${seg(applicationId)}`, { signal })
}

export function updateApplication(applicationId: Slug, patch: ApplicationUpdate): Promise<ApplicationOut> {
  return api.patch<ApplicationOut>(`/applications/${seg(applicationId)}`, patch)
}

export function deleteApplication(applicationId: Slug): Promise<void> {
  return api.del<void>(`/applications/${seg(applicationId)}`)
}

// 环境

export function listEnvironments(applicationId: Slug, signal?: AbortSignal): Promise<EnvironmentList> {
  return api.get<EnvironmentList>(`/applications/${seg(applicationId)}/environments`, { signal })
}

export function createEnvironment(applicationId: Slug, body: EnvironmentCreate): Promise<EnvironmentOut> {
  return api.post<EnvironmentOut>(`/applications/${seg(applicationId)}/environments`, body)
}

export function getEnvironment(environmentId: Slug, signal?: AbortSignal): Promise<EnvironmentOut> {
  return api.get<EnvironmentOut>(`/environments/${seg(environmentId)}`, { signal })
}

export function updateEnvironment(environmentId: Slug, patch: EnvironmentUpdate): Promise<EnvironmentOut> {
  return api.patch<EnvironmentOut>(`/environments/${seg(environmentId)}`, patch)
}

export function deleteEnvironment(environmentId: Slug): Promise<void> {
  return api.del<void>(`/environments/${seg(environmentId)}`)
}

/** 探测 base_url（服务端超时 5s）；空 base_url → `unknown`。 */
export function healthCheckEnvironment(environmentId: Slug): Promise<HealthCheckOut> {
  return api.post<HealthCheckOut>(`/environments/${seg(environmentId)}/health-check`, undefined, {
    timeoutMs: 20000,
  })
}

// 密钥引用（只写；响应永不含 secret）

export function listCredentials(projectId: Slug, signal?: AbortSignal): Promise<CredentialList> {
  return api.get<CredentialList>(`/projects/${seg(projectId)}/credentials`, { signal })
}

export function createCredential(projectId: Slug, body: CredentialCreate): Promise<CredentialRefOut> {
  return api.post<CredentialRefOut>(`/projects/${seg(projectId)}/credentials`, body)
}

export function deleteCredential(projectId: Slug, credentialId: ResourceId): Promise<void> {
  return api.del<void>(`/projects/${seg(projectId)}/credentials/${seg(credentialId)}`)
}

// 来源

export function listSources(projectId: Slug, signal?: AbortSignal): Promise<SourceSummaryList> {
  return api.get<SourceSummaryList>(`/projects/${seg(projectId)}/sources`, { signal })
}

export function createSource(projectId: Slug, body: SourceCreate): Promise<SourceOut> {
  return api.post<SourceOut>(`/projects/${seg(projectId)}/sources`, body)
}

export function getSource(sourceId: ResourceId, signal?: AbortSignal): Promise<SourceOut> {
  return api.get<SourceOut>(`/sources/${seg(sourceId)}`, { signal })
}

export function deleteSource(sourceId: ResourceId): Promise<void> {
  return api.del<void>(`/sources/${seg(sourceId)}`)
}
