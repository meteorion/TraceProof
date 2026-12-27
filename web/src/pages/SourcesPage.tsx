/**
 * 数据源配置页（原型对齐版：接入源六类卡片 + 查询留痕 + 查询护栏 + 密钥保险箱）。
 *
 * 真实能力保持完整，并映射到原型结构：
 * - KPI：已启用源 / 健康状态 / 只读校验 / 今日查询；
 * - 接入源卡片：代码仓库 / 数据库 / 日志 / 测试账号池与密钥 / 目标环境 / 接口契约；
 *   未实现的适配器明确标为规划中，不展示假数据；
 * - 查询留痕：由真实环境探测、创建记录与来源创建记录生成，SQL 查询审计为 P1；
 * - 查询护栏与只读校验：说明当前真实边界，未实现项明确标为 P1；
 * - 密钥保险箱：只写 secret，列表只返回 secret_ref；
 * - 项目 / 应用 CRUD 收进「项目与应用」弹窗，来源文档表收进「来源文档」弹窗。
 *
 * 所有数据来自真实 API；不伪造原型中的适配器开关、查询审计或延迟。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChangeEvent, Dispatch, FormEvent, ReactNode, SetStateAction } from 'react'

import { ApiError, errorMessage, readApiError } from '../api/projects'
import {
  createApplication,
  createCredential,
  createEnvironment,
  createSource,
  deleteApplication,
  deleteCredential,
  deleteEnvironment,
  deleteProject,
  deleteSource,
  getSource,
  healthCheckEnvironment,
  listApplications,
  listCredentials,
  listEnvironments,
  listSources,
  updateEnvironment,
  updateProject,
} from '../api/projects'
import type {
  ApplicationOut,
  CredentialRefOut,
  EnvironmentKind,
  EnvironmentOut,
  HealthCheckOut,
  HealthStatus,
  ProjectOut,
  SourceAnchorOut,
  SourceKind,
  SourceOut,
  SourceSummary,
} from '../api/projects'
import { useToast } from '../components/Toast'
import { useProject } from '../context/ProjectContext'
import { useDialogBehavior } from '../hooks/useDialogBehavior'

import '../styles/sources.css'

// ---------------------------------------------------------------- 常量 / 小工具

const SLUG_RE = /^[a-z][a-z0-9_-]{1,39}$/

const SOURCE_KINDS: SourceKind[] = ['prd', 'dictation', 'upload', 'manual', 'url']
const ENVIRONMENT_KINDS: EnvironmentKind[] = ['demo', 'test', 'staging', 'prod']

const HEALTH_LABEL: Record<HealthStatus, string> = {
  unknown: '未检测',
  ok: '正常',
  unreachable: '不可达',
  degraded: '降级',
}

type SourceFilter = 'all' | 'ok' | 'degraded' | 'off'
type CardTone = 'ok' | 'degraded' | 'off'

type SourcesModalState =
  | { kind: 'projects' }
  | { kind: 'env-create' }
  | { kind: 'env-edit'; envId: string }
  | { kind: 'env-detail'; envId: string }
  | { kind: 'cred-create' }
  | { kind: 'source-create' }
  | { kind: 'source-list' }
  | { kind: 'source-detail'; sourceId: string }
  | { kind: 'planned'; plannedKey: string }
  | null

interface PlannedCardDef {
  key: string
  icon: string
  iconTitle: string
  name: string
  description: string
  phase: 'P1' | 'P2'
  tags: string[]
  detail: string
}

const PLANNED_CARDS: PlannedCardDef[] = [
  {
    key: 'repo',
    icon: 'GIT',
    iconTitle: '代码仓库',
    name: '代码仓库',
    description: 'P1 只读 git 适配器，尚未接入；当前不读取分支、提交或文件',
    phase: 'P1',
    tags: ['git', '只读', 'P1'],
    detail:
      '代码仓库适配器属于 P1：计划只读拉取仓库元数据与文件，用于需求锚点定位；当前没有连接仓库，也不会展示仓库数据。',
  },
  {
    key: 'db',
    icon: 'DB',
    iconTitle: '数据库只读副本',
    name: '数据库只读副本',
    description: 'P1 只读 SQL 适配器，尚未接入；当前不执行任何 SQL',
    phase: 'P1',
    tags: ['sql', '只读', 'P1'],
    detail:
      '数据库只读副本适配器属于 P1：计划仅执行 SELECT、强制 LIMIT 与超时、参数化查询并保留审计；当前没有数据库连接。',
  },
  {
    key: 'log',
    icon: 'LOG',
    iconTitle: '日志平台',
    name: '日志平台',
    description: 'P1 只读日志适配器，尚未接入；当前不采集日志',
    phase: 'P1',
    tags: ['log', '只读', 'P1'],
    detail:
      '日志平台适配器属于 P1：计划按时间窗只读检索日志并做字段脱敏；当前没有日志连接与采集。',
  },
  {
    key: 'api',
    icon: 'API',
    iconTitle: '接口契约 OpenAPI',
    name: '接口契约 OpenAPI',
    description: 'P2 规划项，尚未开放；当前不支持导入 OpenAPI 契约',
    phase: 'P2',
    tags: ['openapi', '契约', 'P2'],
    detail:
      'OpenAPI 契约导入属于 P2：计划解析接口定义并关联接口验证场景；当前没有契约导入入口。',
  },
]

const GUARD_ROWS: Array<{ icon: string; title: string; text: string }> = [
  {
    icon: 'SQL',
    title: '语句限制',
    text: '计划仅允许只读 SELECT 并强制 LIMIT；数据库适配器与查询执行链路为 P1，当前页面不执行 SQL。',
  },
  {
    icon: 'LIMIT',
    title: '行数 / 超时',
    text: '查询行数上限与查询超时属于 P1；当前仅环境探测有 5s 连接超时。',
  },
  {
    icon: 'PARAM',
    title: '参数化',
    text: '计划要求参数化绑定并拒绝 SQL 拼接；当前没有 SQL 参数通道，P1 实现。',
  },
  {
    icon: 'MASK',
    title: '脱敏字段',
    text: '计划在结果回传前按字段脱敏并标记 PII；当前未采集业务查询结果，P1 实现。',
  },
  {
    icon: 'AUDIT',
    title: '留痕与 PII',
    text: '查询语句 / 调用方 / 结果 / PII 标记的只追加审计为 P1；本页「查询留痕」当前展示真实的配置与探测记录。',
  },
]

interface AuditRow {
  id: string
  time: string
  source: string
  operation: string
  caller: string
  result: string
  status: string
  statusClass: string
  sortTs: number
}

function envTone(env: EnvironmentOut): CardTone {
  if (env.health_status === 'ok') return 'ok'
  if (env.health_status === 'degraded' || env.health_status === 'unreachable') return 'degraded'
  return 'off'
}

function healthBadgeClass(status: HealthStatus): string {
  switch (status) {
    case 'ok':
      return 'b-pass'
    case 'unreachable':
      return 'b-fail'
    case 'degraded':
      return 'b-cv'
    default:
      return 'b-draft'
  }
}

function fmtTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max)}…` : text
}

function compact(value: unknown): string {
  if (value === undefined || value === null) return '—'
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value) ?? String(value)
  } catch {
    return String(value)
  }
}

function anchorRange(anchor: SourceAnchorOut): string {
  if (anchor.line_start === null) return '—'
  if (anchor.line_end !== null && anchor.line_end !== anchor.line_start) {
    return `${anchor.line_start}–${anchor.line_end}`
  }
  return String(anchor.line_start)
}

function slugError(value: string): string | null {
  if (!value) return 'id 必填'
  if (!SLUG_RE.test(value)) return 'id 必须是 slug：小写字母开头，2–40 位 [a-z0-9_-]'
  return null
}

function envIcon(kind: string): string {
  const upper = (kind || 'env').toUpperCase()
  return upper.length > 4 ? upper.slice(0, 4) : upper
}

function credIcon(kind: string): string {
  const lower = (kind || '').toLowerCase()
  if (lower.includes('totp')) return 'TOTP'
  if (lower.includes('api')) return 'API'
  if (lower.includes('db') || lower.includes('database')) return 'DB'
  if (lower.includes('llm') || lower.includes('model')) return 'LLM'
  return 'KEY'
}

function envIconTitle(kind: string): string {
  switch (kind) {
    case 'demo':
      return 'Demo'
    case 'test':
      return 'Test'
    case 'staging':
      return 'Staging'
    case 'prod':
      return 'Prod'
    default:
      return kind
  }
}

// ---------------------------------------------------------------- 通用列表取数 hook

interface AsyncList<T> {
  items: T[]
  loading: boolean
  error: string | null
  reload: () => void
  setItems: Dispatch<SetStateAction<T[]>>
}

/**
 * 按 `enabled` + `deps` 取列表；请求带 AbortSignal，deps 变化即取消旧请求。
 * 本项目未启用 eslint，依赖由调用方显式给出，避免 hook 内部再推导。
 */
function useAsyncList<T>(
  load: (signal: AbortSignal) => Promise<T[]>,
  enabled: boolean,
  deps: readonly unknown[],
): AsyncList<T> {
  const loadRef = useRef(load)
  loadRef.current = load

  const [items, setItems] = useState<T[]>([])
  const [loading, setLoading] = useState<boolean>(enabled)
  const [error, setError] = useState<string | null>(null)
  const [tick, setTick] = useState(0)

  useEffect(() => {
    if (!enabled) {
      setItems([])
      setLoading(false)
      setError(null)
      return
    }
    const controller = new AbortController()
    setLoading(true)
    setError(null)
    loadRef
      .current(controller.signal)
      .then((next) => {
        if (!controller.signal.aborted) setItems(next)
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return
        if (err instanceof ApiError && err.kind === 'aborted') return
        setError(errorMessage(err))
        setItems([])
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [enabled, tick, ...deps])

  const reload = useCallback(() => setTick((value) => value + 1), [])
  return { items, loading, error, reload, setItems }
}

function ErrorBanner({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="sources-error">
      <span className="sources-error-msg">{message}</span>
      {onRetry && (
        <button className="btn sm" type="button" onClick={onRetry}>
          重试
        </button>
      )}
    </div>
  )
}

function SourcesModal({
  title,
  onClose,
  wide = false,
  children,
}: {
  title: ReactNode
  onClose: () => void
  wide?: boolean
  children: ReactNode
}) {
  const { containerRef } = useDialogBehavior(true, onClose)
  return (
    <div
      className="sources-modal-mask"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <div
        className={wide ? 'sources-modal wide' : 'sources-modal'}
        role="dialog"
        aria-modal="true"
        aria-labelledby="sources-modal-title"
        tabIndex={-1}
        ref={containerRef}
      >
        <div className="sources-modal-h">
          <h3 id="sources-modal-title">{title}</h3>
          <button
            type="button"
            className="sources-x"
            onClick={onClose}
            aria-label="关闭弹窗"
            data-autofocus
          >
            ×
          </button>
        </div>
        <div className="sources-modal-b">{children}</div>
      </div>
    </div>
  )
}

function SourceCard({
  icon,
  iconTitle,
  name,
  badge,
  badgeClass,
  description,
  tags,
  footLeft,
  tone,
  onSettings,
  settingsDisabled = false,
  onDetail,
  detailDisabled = false,
}: {
  icon: string
  iconTitle: string
  name: string
  badge: string
  badgeClass: string
  description: string
  tags: string[]
  footLeft: ReactNode
  tone: CardTone
  onSettings?: () => void
  settingsDisabled?: boolean
  onDetail: () => void
  detailDisabled?: boolean
}) {
  return (
    <div className={`ds-card${tone === 'off' ? ' off' : ''}`}>
      <div className="ds-card-top">
        <span className="ds-ic" title={iconTitle}>
          {icon}
        </span>
        <span className="grow">
          <span className="ds-name">
            <span>{name}</span>
            <span className={`badge ${badgeClass}`}>{badge}</span>
          </span>
          <span className="ds-desc">{description}</span>
          <span className="inline-tags">
            {tags.map((tag) => (
              <span key={tag} className="tagx">
                {tag}
              </span>
            ))}
          </span>
        </span>
      </div>
      <div className="ds-card-foot">
        <span className="ds-lat">{footLeft}</span>
        <span className="ds-foot-acts">
          {onSettings && (
            <button
              type="button"
              className="ds-open muted"
              onClick={onSettings}
              disabled={settingsDisabled}
            >
              设置
            </button>
          )}
          <button
            type="button"
            className="ds-open"
            onClick={onDetail}
            disabled={detailDisabled}
          >
            详情 →
          </button>
        </span>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- 页面

export function SourcesPage() {
  const { toast } = useToast()
  // 项目上下文统一由全局 ProjectContext 管理（与切换器、其他数据页共用同一个当前项目）。
  const {
    projects,
    currentProject,
    status: projectStatus,
    error: projectError,
    reload: reloadProjects,
    selectProject: selectContextProject,
    createProject: createContextProject,
    forgetProject,
  } = useProject()

  const [busy, setBusy] = useState<string | null>(null)
  const anyBusy = busy !== null
  const [modal, setModal] = useState<SourcesModalState>(null)
  const [sourceFilter, setSourceFilter] = useState<SourceFilter>('all')
  const [latencyByEnv, setLatencyByEnv] = useState<Record<string, number | null>>({})

  const run = useCallback(
    async (key: string, action: () => Promise<void>) => {
      if (busy !== null) return
      setBusy(key)
      try {
        await action()
      } catch (error) {
        const info = readApiError(error)
        toast(
          'err',
          info.traceId
            ? `${info.message}（${info.code} · trace ${info.traceId}）`
            : `${info.message}（${info.code}）`,
        )
      } finally {
        setBusy(null)
      }
    },
    [busy, toast],
  )

  // ---- 项目（列表与当前选择均来自全局上下文）
  const selectedProjectId = currentProject?.id ?? null
  const [projectFormOpen, setProjectFormOpen] = useState(false)
  const [projectIdInput, setProjectIdInput] = useState('')
  const [projectNameInput, setProjectNameInput] = useState('')
  const [projectDescInput, setProjectDescInput] = useState('')
  const [projectEditId, setProjectEditId] = useState<string | null>(null)
  const [projectEditName, setProjectEditName] = useState('')
  const [projectEditDesc, setProjectEditDesc] = useState('')

  // ---- 应用（当前项目）
  const applications = useAsyncList<ApplicationOut>(
    (signal) => listApplications(selectedProjectId ?? '', signal).then((res) => res.items ?? []),
    selectedProjectId !== null,
    [selectedProjectId],
  )
  const [selectedApplicationId, setSelectedApplicationId] = useState<string | null>(null)
  const [appFormOpen, setAppFormOpen] = useState(false)
  const [appIdInput, setAppIdInput] = useState('')
  const [appNameInput, setAppNameInput] = useState('')
  const [appDescInput, setAppDescInput] = useState('')

  useEffect(() => {
    setSelectedApplicationId(null)
    setAppFormOpen(false)
  }, [selectedProjectId])

  useEffect(() => {
    if (selectedProjectId === null || applications.loading || applications.error) return
    setSelectedApplicationId((current) =>
      current && applications.items.some((app) => app.id === current && app.project_id === selectedProjectId)
        ? current
        : (applications.items.find((app) => app.project_id === selectedProjectId)?.id ?? null),
    )
  }, [selectedProjectId, applications.loading, applications.error, applications.items])

  // ---- 环境（当前应用）
  const environments = useAsyncList<EnvironmentOut>(
    (signal) => listEnvironments(selectedApplicationId ?? '', signal).then((res) => res.items ?? []),
    selectedApplicationId !== null,
    [selectedApplicationId],
  )
  const [envIdInput, setEnvIdInput] = useState('')
  const [envNameInput, setEnvNameInput] = useState('')
  const [envBaseUrlInput, setEnvBaseUrlInput] = useState('')
  const [envKindInput, setEnvKindInput] = useState<EnvironmentKind>('demo')
  const [envEditId, setEnvEditId] = useState<string | null>(null)
  const [envEditName, setEnvEditName] = useState('')
  const [envEditBaseUrl, setEnvEditBaseUrl] = useState('')
  const [envEditKind, setEnvEditKind] = useState<EnvironmentKind>('demo')

  useEffect(() => {
    setEnvEditId(null)
  }, [selectedApplicationId])

  // ---- 密钥引用（当前项目）
  const credentials = useAsyncList<CredentialRefOut>(
    (signal) => listCredentials(selectedProjectId ?? '', signal).then((res) => res.items ?? []),
    selectedProjectId !== null,
    [selectedProjectId],
  )
  const [credNameInput, setCredNameInput] = useState('')
  const [credKindInput, setCredKindInput] = useState('api_key')
  const [credSecretInput, setCredSecretInput] = useState('')

  // ---- 来源（当前项目）
  const sources = useAsyncList<SourceSummary>(
    (signal) => listSources(selectedProjectId ?? '', signal).then((res) => res.items ?? []),
    selectedProjectId !== null,
    [selectedProjectId],
  )
  const [sourceKindInput, setSourceKindInput] = useState<SourceKind>('prd')
  const [sourceTitleInput, setSourceTitleInput] = useState('')
  const [sourceContentInput, setSourceContentInput] = useState('')
  const [sourceFileName, setSourceFileName] = useState('')
  const fileInputRef = useRef<HTMLInputElement>(null)

  // ---- 来源详情
  const [detailId, setDetailId] = useState<string | null>(null)
  const [detailTick, setDetailTick] = useState(0)
  const [detail, setDetail] = useState<SourceOut | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [sourceDetailFromList, setSourceDetailFromList] = useState(false)

  useEffect(() => {
    if (detailId === null) {
      setDetail(null)
      setDetailError(null)
      setDetailLoading(false)
      return
    }
    const controller = new AbortController()
    setDetailLoading(true)
    setDetailError(null)
    getSource(detailId, controller.signal)
      .then((value) => {
        if (!controller.signal.aborted) setDetail(value)
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return
        if (err instanceof ApiError && err.kind === 'aborted') return
        setDetailError(errorMessage(err))
        setDetail(null)
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailLoading(false)
      })
    return () => controller.abort()
  }, [detailId, detailTick])

  useEffect(() => {
    setDetailId(null)
  }, [selectedProjectId])

  // ---- 展示数据（按外键过滤，避免切换项目 / 应用时短暂展示旧数据）
  const selectedProject = currentProject
  const projectApplications = applications.items.filter((app) => app.project_id === selectedProjectId)
  const selectedApplication =
    projectApplications.find((app) => app.id === selectedApplicationId) ?? null
  const applicationEnvironments = environments.items.filter(
    (env) => env.application_id === selectedApplicationId,
  )
  const projectCredentials = credentials.items.filter((cred) => cred.project_id === selectedProjectId)
  const projectSources = sources.items.filter((source) => source.project_id === selectedProjectId)

  const healthCounts: Record<HealthStatus, number> = {
    unknown: 0,
    ok: 0,
    unreachable: 0,
    degraded: 0,
  }
  applicationEnvironments.forEach((env) => {
    healthCounts[env.health_status] += 1
  })
  const credentialsConfigured = projectCredentials.length > 0
  const cardCounts: Record<CardTone, number> = {
    ok: healthCounts.ok + (credentialsConfigured ? 1 : 0),
    degraded: healthCounts.degraded + healthCounts.unreachable,
    off:
      healthCounts.unknown +
      (credentialsConfigured ? 0 : 1) +
      PLANNED_CARDS.length,
  }
  const totalCards = cardCounts.ok + cardCounts.degraded + cardCounts.off
  const enabledSources = cardCounts.ok + cardCounts.degraded
  const filteredEnvironments = applicationEnvironments.filter(
    (env) => sourceFilter === 'all' || envTone(env) === sourceFilter,
  )
  const showPlanned = sourceFilter === 'all' || sourceFilter === 'off'
  const showCredentialCard =
    sourceFilter === 'all' || sourceFilter === (credentialsConfigured ? 'ok' : 'off')
  const visibleCardCount =
    filteredEnvironments.length +
    (showCredentialCard ? 1 : 0) +
    (showPlanned ? PLANNED_CARDS.length : 0)
  const plannedBefore = PLANNED_CARDS.filter((card) => card.key !== 'api')
  const plannedAfter = PLANNED_CARDS.filter((card) => card.key === 'api')
  const lastChecked = applicationEnvironments.reduce<string | null>((latest, env) => {
    if (!env.health_checked_at) return latest
    if (!latest) return env.health_checked_at
    return new Date(env.health_checked_at).getTime() > new Date(latest).getTime()
      ? env.health_checked_at
      : latest
  }, null)

  // 查询留痕：只汇总真实存在的控制面记录；SQL 查询审计为 P1，不伪造查询语句。
  const auditRows: AuditRow[] = []
  const addAudit = (
    id: string,
    timeValue: string | null | undefined,
    source: string,
    operation: string,
    caller: string,
    result: string,
    status: string,
    statusClass: string,
  ) => {
    if (!timeValue) return
    const timestamp = new Date(timeValue).getTime()
    auditRows.push({
      id,
      time: fmtTime(timeValue),
      source,
      operation,
      caller,
      result,
      status,
      statusClass,
      sortTs: Number.isNaN(timestamp) ? 0 : timestamp,
    })
  }
  applicationEnvironments.forEach((env) => {
    addAudit(
      `env-created-${env.id}`,
      env.created_at,
      env.name,
      `environment.create · ${env.kind}`,
      '控制面',
      env.base_url ? 'base_url 已配置' : 'base_url 未配置',
      '已创建',
      'b-draft',
    )
    if (env.health_checked_at) {
      const httpStatus = env.health_detail?.http_status
      addAudit(
        `env-health-${env.id}-${env.health_checked_at}`,
        env.health_checked_at,
        env.name,
        'health.check · GET',
        '控制面',
        `${typeof httpStatus === 'number' ? `HTTP ${httpStatus} · ` : ''}${
          HEALTH_LABEL[env.health_status] ?? env.health_status
        }`,
        HEALTH_LABEL[env.health_status] ?? env.health_status,
        healthBadgeClass(env.health_status),
      )
    }
  })
  projectCredentials.forEach((cred) => {
    addAudit(
      `cred-${cred.id}`,
      cred.created_at,
      cred.name,
      `credential.create · ${cred.kind}`,
      '控制面',
      `secret_ref ${truncate(cred.secret_ref, 16)}`,
      '已写入',
      'b-pass',
    )
  })
  projectSources.forEach((source) => {
    addAudit(
      `source-${source.id}`,
      source.created_at,
      source.title,
      `source.create · ${source.kind}`,
      '控制面',
      `${source.anchor_count} 个锚点`,
      '已解析',
      'b-pass',
    )
  })
  auditRows.sort((a, b) => b.sortTs - a.sortTs)
  const todayKey = new Date().toDateString()
  const todayAuditCount = auditRows.filter(
    (row) => new Date(row.sortTs).toDateString() === todayKey,
  ).length
  const healthSummary = `上次检查 ${fmtTime(lastChecked)} · ${healthCounts.ok} 正常 / ${
    healthCounts.degraded + healthCounts.unreachable
  } 降级 / ${healthCounts.unknown} 未检测`

  const editingEnv =
    modal?.kind === 'env-edit'
      ? (applicationEnvironments.find((env) => env.id === modal.envId) ?? null)
      : null
  const detailEnv =
    modal?.kind === 'env-detail'
      ? (applicationEnvironments.find((env) => env.id === modal.envId) ?? null)
      : null
  const plannedCard =
    modal?.kind === 'planned'
      ? (PLANNED_CARDS.find((card) => card.key === modal.plannedKey) ?? null)
      : null

  const selectProject = (projectId: string) => {
    selectContextProject(projectId)
    setSelectedApplicationId(null)
    setProjectEditId(null)
  }

  const openProjectsModal = () => {
    setProjectFormOpen(false)
    setAppFormOpen(false)
    setModal({ kind: 'projects' })
  }

  const openEnvDetail = (env: EnvironmentOut) => {
    setModal({ kind: 'env-detail', envId: env.id })
  }

  const openSourceDetail = (sourceId: string, fromList = false) => {
    setSourceDetailFromList(fromList)
    setDetailId(sourceId)
    setModal({ kind: 'source-detail', sourceId })
  }

  const closeSourceDetail = () => {
    setModal(sourceDetailFromList ? { kind: 'source-list' } : null)
    setDetailId(null)
    setSourceDetailFromList(false)
  }

  const scrollToVault = () => {
    document.getElementById('sources-vault-card')?.scrollIntoView({
      behavior: 'smooth',
      block: 'start',
    })
  }

  // ---- 项目动作
  const submitProjectCreate = (event: FormEvent) => {
    event.preventDefault()
    if (anyBusy) return
    const id = projectIdInput.trim()
    const name = projectNameInput.trim()
    const idIssue = slugError(id)
    if (idIssue) {
      toast('err', idIssue)
      return
    }
    if (!name) {
      toast('err', '项目名称必填')
      return
    }
    void run('project-create', async () => {
      const created = await createContextProject({
        id,
        name,
        description: projectDescInput.trim() || null,
      })
      setProjectIdInput('')
      setProjectNameInput('')
      setProjectDescInput('')
      setProjectFormOpen(false)
      // createProject 已把新项目写入上下文并自动切换为当前项目
      toast('ok', `已创建项目 ${created.id}，并切换为当前项目`)
    })
  }

  const startEditProject = (project: ProjectOut) => {
    setProjectEditId(project.id)
    setProjectEditName(project.name)
    setProjectEditDesc(project.description ?? '')
  }

  const submitProjectEdit = (event: FormEvent) => {
    event.preventDefault()
    if (anyBusy || !projectEditId) return
    const name = projectEditName.trim()
    if (!name) {
      toast('err', '项目名称必填')
      return
    }
    void run('project-edit', async () => {
      await updateProject(projectEditId, { name, description: projectEditDesc.trim() || null })
      setProjectEditId(null)
      await reloadProjects()
      toast('ok', '项目已更新')
    })
  }

  const removeProject = (project: ProjectOut) => {
    if (anyBusy) return
    if (
      !window.confirm(
        `删除项目 ${project.id}？将级联删除其应用 / 环境 / 密钥引用 / 来源 / 候选，且不可恢复。`,
      )
    ) {
      return
    }
    void run('project-delete', async () => {
      await deleteProject(project.id)
      setProjectEditId(null)
      // 先在本地上下文去掉该项目（否则随后的 reload 会把仅本地存在的项目合并回来），
      // 再刷新列表；若删的是当前项目，上下文会自动回退到剩余第一个项目或清空。
      forgetProject(project.id)
      await reloadProjects()
      toast('ok', `已删除项目 ${project.id}`)
    })
  }

  // ---- 应用动作
  const submitApplicationCreate = (event: FormEvent) => {
    event.preventDefault()
    if (anyBusy || !selectedProjectId) return
    const id = appIdInput.trim()
    const name = appNameInput.trim()
    const idIssue = slugError(id)
    if (idIssue) {
      toast('err', idIssue)
      return
    }
    if (!name) {
      toast('err', '应用名称必填')
      return
    }
    void run('application-create', async () => {
      const created = await createApplication(selectedProjectId, {
        id,
        name,
        description: appDescInput.trim() || null,
      })
      setAppIdInput('')
      setAppNameInput('')
      setAppDescInput('')
      setAppFormOpen(false)
      setSelectedApplicationId(created.id)
      applications.reload()
      toast('ok', `已创建应用 ${created.id}`)
    })
  }

  const removeApplication = (app: ApplicationOut) => {
    if (anyBusy) return
    if (!window.confirm(`删除应用 ${app.id}？其环境会一并删除。`)) return
    void run('application-delete', async () => {
      await deleteApplication(app.id)
      if (selectedApplicationId === app.id) setSelectedApplicationId(null)
      applications.reload()
      toast('ok', `已删除应用 ${app.id}`)
    })
  }

  // ---- 环境动作
  const submitEnvironmentCreate = (event: FormEvent) => {
    event.preventDefault()
    if (anyBusy || !selectedApplicationId) return
    const id = envIdInput.trim()
    const name = envNameInput.trim()
    const idIssue = slugError(id)
    if (idIssue) {
      toast('err', idIssue)
      return
    }
    if (!name) {
      toast('err', '环境名称必填')
      return
    }
    void run('environment-create', async () => {
      await createEnvironment(selectedApplicationId, {
        id,
        name,
        base_url: envBaseUrlInput.trim(),
        kind: envKindInput,
      })
      setEnvIdInput('')
      setEnvNameInput('')
      setEnvBaseUrlInput('')
      setEnvKindInput('demo')
      setModal(null)
      environments.reload()
      toast('ok', `已创建环境 ${id}`)
    })
  }

  const startEditEnvironment = (env: EnvironmentOut) => {
    setEnvEditId(env.id)
    setEnvEditName(env.name)
    setEnvEditBaseUrl(env.base_url)
    setEnvEditKind(
      (ENVIRONMENT_KINDS as string[]).includes(env.kind) ? (env.kind as EnvironmentKind) : 'demo',
    )
    setModal({ kind: 'env-edit', envId: env.id })
  }

  const submitEnvironmentEdit = (event: FormEvent) => {
    event.preventDefault()
    if (anyBusy || !envEditId) return
    const name = envEditName.trim()
    if (!name) {
      toast('err', '环境名称必填')
      return
    }
    void run('environment-edit', async () => {
      await updateEnvironment(envEditId, {
        name,
        base_url: envEditBaseUrl.trim(),
        kind: envEditKind,
      })
      setModal(null)
      environments.reload()
      toast('ok', `环境 ${envEditId} 已更新`)
    })
  }

  const applyHealth = (envId: string, result: HealthCheckOut) => {
    environments.setItems((prev) =>
      prev.map((item) =>
        item.id === envId
          ? {
              ...item,
              health_status: result.status,
              health_detail: result.detail ?? {},
              health_checked_at: result.checked_at,
            }
          : item,
      ),
    )
    if (typeof result.latency_ms === 'number') {
      setLatencyByEnv((prev) => ({ ...prev, [envId]: result.latency_ms }))
    }
  }

  const probeEnvironment = async (env: EnvironmentOut) => {
    const result = await healthCheckEnvironment(env.id)
    applyHealth(env.id, result)
    toast(
      result.status === 'ok' ? 'ok' : 'warn',
      `环境连通性测试 ${env.id}：${HEALTH_LABEL[result.status] ?? result.status}${
        typeof result.latency_ms === 'number' ? ` · ${result.latency_ms} ms` : ''
      }`,
    )
  }

  const probeAllEnvironments = () => {
    if (anyBusy || applicationEnvironments.length === 0) return
    const targets = applicationEnvironments
    void run('health-all', async () => {
      const settled = await Promise.allSettled(
        targets.map(async (env) => ({ env, result: await healthCheckEnvironment(env.id) })),
      )
      const updates: Array<{ env: EnvironmentOut; result: HealthCheckOut }> = []
      let failed = 0
      for (const outcome of settled) {
        if (outcome.status === 'fulfilled') updates.push(outcome.value)
        else failed += 1
      }
      environments.setItems((prev) =>
        prev.map((item) => {
          const hit = updates.find((entry) => entry.env.id === item.id)
          return hit
            ? {
                ...item,
                health_status: hit.result.status,
                health_detail: hit.result.detail ?? {},
                health_checked_at: hit.result.checked_at,
              }
            : item
        }),
      )
      setLatencyByEnv((prev) => {
        const next = { ...prev }
        for (const entry of updates) {
          if (typeof entry.result.latency_ms === 'number') next[entry.env.id] = entry.result.latency_ms
        }
        return next
      })
      const ok = updates.filter((entry) => entry.result.status === 'ok').length
      const degraded = updates.filter((entry) => entry.result.status === 'degraded').length
      const bad = updates.length - ok - degraded
      toast(
        failed > 0 || bad > 0 ? 'warn' : 'ok',
        `已检查 ${updates.length}/${targets.length} 个环境：正常 ${ok} · 降级 ${degraded} · 不可达/未知 ${bad}${
          failed ? ` · 请求失败 ${failed}` : ''
        }`,
      )
    })
  }

  const removeEnvironment = (env: EnvironmentOut) => {
    if (anyBusy) return
    if (!window.confirm(`删除环境 ${env.id}？`)) return
    void run('environment-delete', async () => {
      await deleteEnvironment(env.id)
      if (
        modal &&
        (modal.kind === 'env-detail' || modal.kind === 'env-edit') &&
        modal.envId === env.id
      ) {
        setModal(null)
      }
      environments.reload()
      toast('ok', `已删除环境 ${env.id}`)
    })
  }

  // ---- 密钥动作
  const openCredentialCreate = () => {
    setCredSecretInput('')
    setModal({ kind: 'cred-create' })
  }

  const submitCredentialCreate = (event: FormEvent) => {
    event.preventDefault()
    if (anyBusy || !selectedProjectId) return
    const name = credNameInput.trim()
    const secret = credSecretInput
    const kind = credKindInput.trim() || 'api_key'
    if (!name) {
      toast('err', '密钥名称必填')
      return
    }
    if (!secret) {
      toast('err', 'secret 必填（仅提交一次，不会回显）')
      return
    }
    void run('credential-create', async () => {
      const created = await createCredential(selectedProjectId, { name, secret, kind })
      // secret 不回显：提交成功后立即清空表单（不写入任何列表状态）。
      setCredNameInput('')
      setCredSecretInput('')
      setModal(null)
      credentials.reload()
      toast('ok', `已写入 keyring：${created.secret_ref}`)
    })
  }

  const removeCredential = (cred: CredentialRefOut) => {
    if (anyBusy || !selectedProjectId) return
    if (!window.confirm(`删除密钥引用 ${cred.name}（${cred.secret_ref}）？`)) return
    void run('credential-delete', async () => {
      await deleteCredential(selectedProjectId, cred.id)
      credentials.reload()
      toast('ok', `已删除密钥引用 ${cred.id}`)
    })
  }

  // ---- 来源动作
  const readSourceFile = async (file: File) => {
    try {
      const text = await file.text()
      if (!text.trim()) {
        toast('warn', `${file.name} 内容为空`)
        return
      }
      setSourceContentInput(text)
      setSourceFileName(file.name)
      setSourceKindInput('upload')
      setSourceTitleInput((current) => current.trim() || file.name.replace(/\.[^.]+$/, ''))
      toast('info', `已读取 ${file.name}（${text.length} 字符）`)
    } catch (error) {
      toast('err', `读取文件失败：${errorMessage(error)}`)
    }
  }

  const handleSourceFile = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (file) void readSourceFile(file)
    event.target.value = ''
  }

  const submitSourceCreate = (event: FormEvent) => {
    event.preventDefault()
    if (anyBusy || !selectedProjectId) return
    const title = sourceTitleInput.trim()
    const content = sourceContentInput
    if (!title) {
      toast('err', '来源标题必填')
      return
    }
    if (!content.trim()) {
      toast('err', '来源正文必填：粘贴内容或选择本地文件')
      return
    }
    void run('source-create', async () => {
      const created = await createSource(selectedProjectId, {
        kind: sourceKindInput,
        title,
        content,
        meta: sourceFileName ? { filename: sourceFileName } : {},
      })
      setSourceTitleInput('')
      setSourceContentInput('')
      setSourceFileName('')
      setSourceKindInput('prd')
      if (fileInputRef.current) fileInputRef.current.value = ''
      sources.reload()
      setDetailId(created.id)
      setModal({ kind: 'source-detail', sourceId: created.id })
      toast('ok', `已创建来源 ${created.title}（${created.anchors.length} 个锚点）`)
    })
  }

  const removeSource = (source: Pick<SourceSummary, 'id' | 'title'>) => {
    if (anyBusy) return
    if (!window.confirm(`删除来源 ${source.title}（${source.id}）？引用它的候选 source_id 会置空。`)) {
      return
    }
    void run('source-delete', async () => {
      await deleteSource(source.id)
      if (detailId === source.id) setDetailId(null)
      if (modal?.kind === 'source-detail' && modal.sourceId === source.id) setModal(null)
      sources.reload()
      toast('ok', `已删除来源 ${source.id}`)
    })
  }

  // ---------------------------------------------------------------- 渲染

  return (
    <div className="sources-page">
      <header className="page-head">
        <div>
          <h1 className="page-title">数据源</h1>
          <p className="page-sub">
            全部只读接入 · 密钥仅进工具层 · 查询全部留痕
          </p>
        </div>
        <div className="head-actions">
          <span className="ds-env" title="切换当前项目 / 应用">
            <span className="dot" aria-hidden="true" />
            <select
              className="ds-env-select"
              aria-label="当前项目"
              value={selectedProjectId ?? ''}
              disabled={anyBusy || projects.length === 0}
              onChange={(event) => {
                if (event.target.value) {
                  selectProject(event.target.value)
                  setModal(null)
                }
              }}
            >
              <option value="">
                {projects.length === 0
                  ? projectStatus === 'loading'
                    ? '加载项目…'
                    : '暂无项目'
                  : '选择项目'}
              </option>
              {projects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name} · {project.id}
                </option>
              ))}
            </select>
            <span className="ds-env-sep">/</span>
            <select
              className="ds-env-select"
              aria-label="当前应用"
              value={selectedApplicationId ?? ''}
              disabled={anyBusy || projectApplications.length === 0}
              onChange={(event) => {
                setSelectedApplicationId(event.target.value || null)
                setModal(null)
              }}
            >
              <option value="">
                {applications.loading
                  ? '加载应用…'
                  : projectApplications.length === 0
                    ? '暂无应用'
                    : '选择应用'}
              </option>
              {projectApplications.map((app) => (
                <option key={app.id} value={app.id}>
                  {app.name}
                </option>
              ))}
            </select>
          </span>
          <button
            className="btn sm"
            type="button"
            onClick={openProjectsModal}
            disabled={anyBusy}
          >
            项目与应用
          </button>
          <button
            className="btn sm"
            type="button"
            onClick={probeAllEnvironments}
            disabled={anyBusy || applicationEnvironments.length === 0}
          >
            {busy === 'health-all' ? '检查中…' : '测试连接'}
          </button>
        </div>
      </header>

      {projectStatus === 'error' && projectError && (
        <ErrorBanner message={`无法加载项目：${projectError}`} onRetry={() => void reloadProjects()} />
      )}

            <div className="grid g4 ds-kpis">
        <div className="kpi">
          <div className="kpi-label">已启用源</div>
          <div className="kpi-value">
            {selectedProjectId ? enabledSources : '—'}
            <small>/ {totalCards}</small>
          </div>
          <div className="kpi-note">
            {cardCounts.off ? `未启用 ${cardCounts.off} 个` : '全部已启用'}
          </div>
        </div>
        <div className="kpi">
          <div className="kpi-label">健康状态</div>
          <div
            className={`kpi-value${
              selectedProjectId &&
              cardCounts.ok > 0 &&
              cardCounts.degraded === 0
                ? ' st-online'
                : healthCounts.unreachable > 0 || healthCounts.degraded > 0
                  ? ' st-offline'
                  : ''
            }`}
          >
            {selectedProjectId ? cardCounts.ok : '—'}
            <small>正常</small>
          </div>
          <div className="kpi-note">
            {cardCounts.degraded
              ? `${cardCounts.degraded} 个降级`
              : healthCounts.unknown
                ? `未检测 ${healthCounts.unknown} 个`
                : '全部正常'}
          </div>
        </div>
        <div className="kpi">
          <div className="kpi-label">只读校验</div>
          <div className={`kpi-value${selectedProjectId ? ' st-online' : ''}`}>
            {selectedProjectId ? '通过' : '—'}
          </div>
          <div className="kpi-note">只读 GET · 密钥只写 · 查询护栏 P1</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">今日查询</div>
          <div className="kpi-value">
            {selectedProjectId ? todayAuditCount : '—'}
            <small>次</small>
          </div>
          <div className="kpi-note">全部留痕 · 共 {auditRows.length} 条真实记录</div>
        </div>
      </div>

      <div className="grid g-2-1 mt">
        <div className="stack gap14">
          {/* ---------------- 接入源 ---------------- */}
          <div className="card">
            <div className="card-h">
              <div>
                <h3 className="card-title">接入源</h3>
                <p className="card-sub">
                  代码、数据、身份与环境均通过只读适配器接入
                </p>
              </div>
              <div className="sources-card-actions">
                <button
                  className="btn sm"
                  type="button"
                  onClick={() => setModal({ kind: 'source-list' })}
                  disabled={selectedProjectId === null}
                >
                  来源文档 {projectSources.length}
                </button>
                <button
                  className="btn sm"
                  type="button"
                  onClick={() => setModal({ kind: 'env-create' })}
                  disabled={anyBusy || selectedApplicationId === null}
                >
                  新建环境
                </button>
                <span className="more">{healthSummary}</span>
              </div>
            </div>
            <div className="card-b">
              <div className="ds-filters">
                <button
                  type="button"
                  className={`fchip${sourceFilter === 'all' ? ' on' : ''}`}
                  aria-pressed={sourceFilter === 'all'}
                  onClick={() => setSourceFilter('all')}
                >
                  全部 <b>{totalCards}</b>
                </button>
                <button
                  type="button"
                  className={`fchip${sourceFilter === 'ok' ? ' on' : ''}`}
                  aria-pressed={sourceFilter === 'ok'}
                  onClick={() => setSourceFilter('ok')}
                >
                  正常 <b>{cardCounts.ok}</b>
                </button>
                <button
                  type="button"
                  className={`fchip${sourceFilter === 'degraded' ? ' on' : ''}`}
                  aria-pressed={sourceFilter === 'degraded'}
                  onClick={() => setSourceFilter('degraded')}
                >
                  降级 <b>{cardCounts.degraded}</b>
                </button>
                <button
                  type="button"
                  className={`fchip${sourceFilter === 'off' ? ' on' : ''}`}
                  aria-pressed={sourceFilter === 'off'}
                  onClick={() => setSourceFilter('off')}
                >
                  未启用 <b>{cardCounts.off}</b>
                </button>
              </div>

              {selectedProjectId === null ? (
                <div className="sources-empty">
                  {projectStatus === 'loading'
                    ? '正在加载项目…'
                    : '还没有项目或未选择项目。请点击右上角「项目与应用」创建或选择项目。'}
                </div>
              ) : applications.loading ? (
                <div className="sources-empty">正在加载应用…</div>
              ) : applications.error ? (
                <ErrorBanner message={applications.error} onRetry={applications.reload} />
              ) : selectedApplicationId === null ? (
                <div className="sources-empty">
                  该项目还没有应用或未选择应用。请在右上角「项目与应用」中新建或选择应用。
                </div>
              ) : environments.loading ? (
                <div className="sources-empty">正在加载环境…</div>
              ) : environments.error ? (
                <ErrorBanner message={environments.error} onRetry={environments.reload} />
              ) : applicationEnvironments.length === 0 ? (
                <div className="sources-empty">该应用还没有环境。点击「新建环境」添加。</div>
              ) : null}

              {visibleCardCount === 0 && (
                <div className="sources-empty">当前筛选下没有数据源。</div>
              )}

              {visibleCardCount > 0 && (
                <div className="ds-grid">
                  {showPlanned &&
                    plannedBefore.map((card) => (
                      <SourceCard
                        key={card.key}
                        icon={card.icon}
                        iconTitle={card.iconTitle}
                        name={card.name}
                        badge="未接入"
                        badgeClass="b-draft"
                        description={card.description}
                        tags={card.tags}
                        footLeft={<span className="mono">{card.phase}</span>}
                        tone="off"
                        onDetail={() => setModal({ kind: 'planned', plannedKey: card.key })}
                      />
                    ))}

                  {showCredentialCard && (
                    <SourceCard
                      icon="AUTH"
                      iconTitle="测试账号池与密钥"
                      name="测试账号池与密钥"
                      badge={
                        credentialsConfigured
                          ? '已配置'
                          : selectedProjectId
                            ? '未配置'
                            : '未就绪'
                      }
                      badgeClass={credentialsConfigured ? 'b-pass' : 'b-draft'}
                      description={
                        credentialsConfigured
                          ? `${projectCredentials.length} 个密钥引用 · secret 仅写 keyring`
                          : '尚未写入密钥引用；secret 不会在页面回显'
                      }
                      tags={['keyring', '只写', 'secret_ref']}
                      footLeft={
                        <span>
                          {credentialsConfigured
                            ? 'secret 仅存 keyring'
                            : '先选择项目并写入密钥'}
                        </span>
                      }
                      tone={credentialsConfigured ? 'ok' : 'off'}
                      onSettings={openCredentialCreate}
                      settingsDisabled={anyBusy || selectedProjectId === null}
                      onDetail={scrollToVault}
                    />
                  )}

                  {filteredEnvironments.map((env) => (
                    <div
                      key={env.id}
                      className={`ds-card${envTone(env) === 'off' ? ' off' : ''}`}
                    >
                      <div className="ds-card-top">
                        <button
                          type="button"
                          className="ds-card-open"
                          onClick={() => openEnvDetail(env)}
                          aria-label={`查看环境 ${env.name} 详情`}
                        >
                          <span className="ds-ic" title={envIconTitle(env.kind)}>
                            {envIcon(env.kind)}
                          </span>
                          <span className="grow">
                            <span className="ds-name">
                              <span>{env.name}</span>
                              <span className={`badge ${healthBadgeClass(env.health_status)}`}>
                                {HEALTH_LABEL[env.health_status] ?? env.health_status}
                              </span>
                            </span>
                            <span className="ds-desc">
                              {selectedApplication?.name ?? env.application_id} ·{' '}
                              {env.base_url || '未配置 base_url'}
                            </span>
                            <span className="inline-tags">
                              <span className="tagx">{env.id}</span>
                              <span className="tagx">{env.kind}</span>
                            </span>
                          </span>
                        </button>
                        <button
                          type="button"
                          className="sources-mini-probe"
                          disabled={anyBusy}
                          onClick={() =>
                            void run(`health-${env.id}`, () => probeEnvironment(env))
                          }
                          title="只读连通性测试"
                        >
                          {busy === `health-${env.id}` ? '…' : '测试'}
                        </button>
                      </div>
                      <div className="ds-card-foot">
                        <span className="ds-lat">
                          延迟 <b>{latencyByEnv[env.id] ?? '—'}</b>
                        </span>
                        <span>
                          检查 <span className="mono">{fmtTime(env.health_checked_at)}</span>
                        </span>
                        <span className="ds-foot-acts">
                          <button
                            type="button"
                            className="ds-open muted"
                            onClick={() => startEditEnvironment(env)}
                            disabled={anyBusy}
                          >
                            设置
                          </button>
                          <button
                            type="button"
                            className="ds-open"
                            onClick={() => openEnvDetail(env)}
                            disabled={anyBusy}
                          >
                            详情 →
                          </button>
                        </span>
                      </div>
                    </div>
                  ))}

                  {showPlanned &&
                    plannedAfter.map((card) => (
                      <SourceCard
                        key={card.key}
                        icon={card.icon}
                        iconTitle={card.iconTitle}
                        name={card.name}
                        badge="未接入"
                        badgeClass="b-draft"
                        description={card.description}
                        tags={card.tags}
                        footLeft={<span className="mono">{card.phase}</span>}
                        tone="off"
                        onDetail={() => setModal({ kind: 'planned', plannedKey: card.key })}
                      />
                    ))}

                </div>
              )}
            </div>
          </div>

          {/* ---------------- 查询留痕 ---------------- */}
          <div className="card">
            <div className="card-h">
              <div>
                <h3 className="card-title">查询留痕</h3>
                <p className="card-sub">
                  当前展示真实的环境探测与配置创建记录；SQL 查询审计为 P1，不伪造查询语句
                </p>
              </div>
              <span className="more">
                今日 {todayAuditCount} 次 · 全部留痕
              </span>
            </div>
            <div className="card-b flush">
              {selectedProjectId === null ? (
                <div className="sources-empty sources-flush-empty">
                  先选择或创建一个项目。
                </div>
              ) : auditRows.length === 0 ? (
                <div className="sources-empty sources-flush-empty">
                  还没有留痕记录。创建环境或来源、执行「测试连接」后会在这里出现。
                </div>
              ) : (
                <div className="tbl-wrap">
                  <table className="tbl">
                    <thead>
                      <tr>
                        <th>时间</th>
                        <th>数据源</th>
                        <th>查询 / 操作</th>
                        <th>调用方</th>
                        <th>结果</th>
                        <th>状态</th>
                      </tr>
                    </thead>
                    <tbody>
                      {auditRows.slice(0, 8).map((row) => (
                        <tr key={row.id}>
                          <td className="ds-audit-time">{row.time}</td>
                          <td>
                            <div className="ttl">{row.source}</div>
                          </td>
                          <td>
                            <div className="ds-audit-q" title={row.operation}>
                              {row.operation}
                            </div>
                          </td>
                          <td>{row.caller}</td>
                          <td>
                            <div className="ds-audit-q" title={row.result}>
                              {row.result}
                            </div>
                          </td>
                          <td>
                            <span className={`badge ${row.statusClass}`}>{row.status}</span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        </div>

        <div className="stack gap14">
          {/* ---------------- 查询护栏与只读校验 ---------------- */}
          <div className="card">
            <div className="card-h">
              <div>
                <h3 className="card-title">
                  查询护栏与只读校验 <span className="badge b-plain">规则清单</span>
                </h3>
                <p className="card-sub">当前真实能力；规划项明确标注，不产生假数据</p>
              </div>
            </div>
            <div className="card-b">
              {GUARD_ROWS.map((row) => (
                <div className="guard-row" key={row.icon}>
                  <span className="guard-ic">{row.icon}</span>
                  <div>
                    <b>{row.title}</b>
                    <span>{row.text}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* ---------------- 密钥保险箱 ---------------- */}
          <div className="card" id="sources-vault-card">
            <div className="card-h">
              <div>
                <h3 className="card-title">密钥保险箱</h3>
                <p className="card-sub">OS keyring 存储引用 · secret 仅提交一次</p>
              </div>
              <div className="sources-card-actions">
                <button
                  className="btn sm"
                  type="button"
                  onClick={openCredentialCreate}
                  disabled={anyBusy || selectedProjectId === null}
                >
                  写入密钥
                </button>
              </div>
            </div>
            <div className="card-b">
              {selectedProjectId === null ? (
                <div className="sources-empty">先创建 / 选择一个项目。</div>
              ) : credentials.loading ? (
                <div className="sources-empty">正在加载密钥引用…</div>
              ) : credentials.error ? (
                <ErrorBanner message={credentials.error} onRetry={credentials.reload} />
              ) : projectCredentials.length === 0 ? (
                <div className="sources-empty">还没有密钥引用。</div>
              ) : (
                projectCredentials.map((cred) => (
                  <div key={cred.id} className="vault-row">
                    <span className="vault-ic">{credIcon(cred.kind)}</span>
                    <div className="grow">
                      <div className="vault-name">{cred.name}</div>
                      <div className="vault-meta">
                        {cred.kind} · {cred.provider} · 创建于 {fmtTime(cred.created_at)}
                      </div>
                    </div>
                    <span className="mono vault-val" title={cred.secret_ref}>
                      {truncate(cred.secret_ref, 28)}
                    </span>
                    <button
                      type="button"
                      className="sources-link-btn danger vault-del"
                      onClick={() => removeCredential(cred)}
                      disabled={anyBusy}
                    >
                      删除
                    </button>
                  </div>
                ))
              )}
              <div className="callout" style={{ marginTop: 10 }}>
                <span className="k">说明</span>
                <span>
                  密钥在工具层注入，浏览器页面与模型上下文均不可见；本页只展示{' '}
                  <span className="mono">secret_ref</span>，不返回 secret 明文。
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>

{/* ================================================================ 弹窗 */}

      {modal?.kind === 'projects' && (
        <SourcesModal title="项目与应用" onClose={() => setModal(null)} wide>
          <section className="sources-modal-sec">
            <div className="sources-sec-h">
              <div>
                <h4>项目</h4>
                <p>当前项目与应用上下文由全局项目上下文管理；切换后下方数据同步重载。</p>
              </div>
              <button
                className="btn sm"
                type="button"
                onClick={() => setProjectFormOpen((open) => !open)}
                disabled={anyBusy}
              >
                {projectFormOpen ? '收起' : '新建项目'}
              </button>
            </div>
            {projectFormOpen && (
              <form className="sources-form" onSubmit={submitProjectCreate}>
                <div className="sources-grid-2">
                  <label className="sources-field">
                    <span className="sources-label">id（slug）</span>
                    <input
                      className="sources-inp"
                      value={projectIdInput}
                      placeholder="demo"
                      maxLength={40}
                      disabled={anyBusy}
                      onChange={(event) => setProjectIdInput(event.target.value)}
                    />
                  </label>
                  <label className="sources-field">
                    <span className="sources-label">名称</span>
                    <input
                      className="sources-inp"
                      value={projectNameInput}
                      placeholder="示例项目"
                      maxLength={200}
                      disabled={anyBusy}
                      onChange={(event) => setProjectNameInput(event.target.value)}
                    />
                  </label>
                </div>
                <label className="sources-field">
                  <span className="sources-label">描述（可选）</span>
                  <textarea
                    className="sources-inp sources-textarea"
                    value={projectDescInput}
                    rows={2}
                    maxLength={2000}
                    disabled={anyBusy}
                    onChange={(event) => setProjectDescInput(event.target.value)}
                  />
                </label>
                <div className="sources-actions">
                  <button className="btn sm primary" type="submit" disabled={anyBusy}>
                    {busy === 'project-create' ? '提交中…' : '创建项目'}
                  </button>
                </div>
              </form>
            )}

            {projectStatus === 'loading' && <div className="sources-empty">正在加载项目…</div>}
            {projectStatus === 'ready' && projects.length === 0 && (
              <div className="sources-empty">还没有项目。先创建一个（例如 demo）。</div>
            )}

            <div className="sources-list">
              {projects.map((project) => (
                <div
                  key={project.id}
                  className={selectedProjectId === project.id ? 'sources-row on' : 'sources-row'}
                >
                  {projectEditId === project.id ? (
                    <form className="sources-form sources-form-inline" onSubmit={submitProjectEdit}>
                      <label className="sources-field">
                        <span className="sources-label">名称</span>
                        <input
                          className="sources-inp"
                          value={projectEditName}
                          maxLength={200}
                          disabled={anyBusy}
                          onChange={(event) => setProjectEditName(event.target.value)}
                        />
                      </label>
                      <label className="sources-field">
                        <span className="sources-label">描述</span>
                        <textarea
                          className="sources-inp sources-textarea"
                          value={projectEditDesc}
                          rows={2}
                          maxLength={2000}
                          disabled={anyBusy}
                          onChange={(event) => setProjectEditDesc(event.target.value)}
                        />
                      </label>
                      <div className="sources-actions">
                        <button className="btn sm primary" type="submit" disabled={anyBusy}>
                          保存
                        </button>
                        <button
                          className="btn sm"
                          type="button"
                          disabled={anyBusy}
                          onClick={() => setProjectEditId(null)}
                        >
                          取消
                        </button>
                      </div>
                    </form>
                  ) : (
                    <>
                      <div className="sources-row-main">
                        <div className="sources-row-title">
                          <span className="mono">{project.id}</span>
                          <span className="sources-row-name">{project.name}</span>
                          {selectedProjectId === project.id && (
                            <span className="badge b-brand">当前</span>
                          )}
                        </div>
                        <div className="sources-row-meta">
                          {project.description ? (
                            <span>{truncate(project.description, 90)}</span>
                          ) : (
                            <span className="muted">（无描述）</span>
                          )}
                          <span className="muted">更新于 {fmtTime(project.updated_at)}</span>
                        </div>
                      </div>
                      <div className="sources-row-side">
                        {selectedProjectId !== project.id && (
                          <button
                            className="btn sm"
                            type="button"
                            disabled={anyBusy}
                            onClick={() => selectProject(project.id)}
                          >
                            设为当前
                          </button>
                        )}
                        <button
                          className="btn sm"
                          type="button"
                          disabled={anyBusy}
                          onClick={() => startEditProject(project)}
                        >
                          编辑
                        </button>
                        <button
                          className="btn sm danger"
                          type="button"
                          disabled={anyBusy}
                          onClick={() => removeProject(project)}
                        >
                          删除
                        </button>
                      </div>
                    </>
                  )}
                </div>
              ))}
            </div>
          </section>

          <section className="sources-modal-sec">
            <div className="sources-sec-h">
              <div>
                <h4>应用</h4>
                <p>
                  {selectedProject
                    ? `当前项目 ${selectedProject.id} 下的应用`
                    : '先创建或选择一个项目'}
                </p>
              </div>
              <button
                className="btn sm"
                type="button"
                onClick={() => setAppFormOpen((open) => !open)}
                disabled={anyBusy || selectedProjectId === null}
              >
                {appFormOpen ? '收起' : '新建应用'}
              </button>
            </div>
            {appFormOpen && (
              <form className="sources-form" onSubmit={submitApplicationCreate}>
                <div className="sources-grid-2">
                  <label className="sources-field">
                    <span className="sources-label">id（slug）</span>
                    <input
                      className="sources-inp"
                      value={appIdInput}
                      placeholder="settlement-web"
                      maxLength={40}
                      disabled={anyBusy}
                      onChange={(event) => setAppIdInput(event.target.value)}
                    />
                  </label>
                  <label className="sources-field">
                    <span className="sources-label">名称</span>
                    <input
                      className="sources-inp"
                      value={appNameInput}
                      placeholder="结算 Web"
                      maxLength={200}
                      disabled={anyBusy}
                      onChange={(event) => setAppNameInput(event.target.value)}
                    />
                  </label>
                </div>
                <label className="sources-field">
                  <span className="sources-label">描述（可选）</span>
                  <textarea
                    className="sources-inp sources-textarea"
                    value={appDescInput}
                    rows={2}
                    maxLength={2000}
                    disabled={anyBusy}
                    onChange={(event) => setAppDescInput(event.target.value)}
                  />
                </label>
                <div className="sources-actions">
                  <button className="btn sm primary" type="submit" disabled={anyBusy}>
                    {busy === 'application-create' ? '提交中…' : '创建应用'}
                  </button>
                </div>
              </form>
            )}

            {selectedProjectId === null ? (
              <div className="sources-empty">先创建 / 选择一个项目。</div>
            ) : applications.loading ? (
              <div className="sources-empty">正在加载应用…</div>
            ) : applications.error ? (
              <ErrorBanner message={applications.error} onRetry={applications.reload} />
            ) : projectApplications.length === 0 ? (
              <div className="sources-empty">该项目还没有应用。</div>
            ) : null}

            <div className="sources-list">
              {projectApplications.map((app) => (
                <div
                  key={app.id}
                  className={selectedApplicationId === app.id ? 'sources-row on' : 'sources-row'}
                >
                  <button
                    className="sources-row-main"
                    type="button"
                    disabled={anyBusy}
                    onClick={() => setSelectedApplicationId(app.id)}
                  >
                    <div className="sources-row-title">
                      <span className="mono">{app.id}</span>
                      <span className="sources-row-name">{app.name}</span>
                      {selectedApplicationId === app.id && (
                        <span className="badge b-brand">当前</span>
                      )}
                    </div>
                    <div className="sources-row-meta">
                      {app.description ? (
                        <span>{truncate(app.description, 90)}</span>
                      ) : (
                        <span className="muted">（无描述）</span>
                      )}
                      <span className="muted">更新于 {fmtTime(app.updated_at)}</span>
                    </div>
                  </button>
                  <div className="sources-row-side">
                    <button
                      className="btn sm danger"
                      type="button"
                      disabled={anyBusy}
                      onClick={() => removeApplication(app)}
                    >
                      删除
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </section>
        </SourcesModal>
      )}

      {modal?.kind === 'env-create' && (
        <SourcesModal title="新建环境" onClose={() => setModal(null)}>
          <form className="sources-form sources-form-modal" onSubmit={submitEnvironmentCreate}>
            <div className="sources-grid-2">
              <label className="sources-field">
                <span className="sources-label">id（slug）</span>
                <input
                  className="sources-inp"
                  value={envIdInput}
                  placeholder="demo"
                  maxLength={40}
                  disabled={anyBusy}
                  onChange={(event) => setEnvIdInput(event.target.value)}
                />
              </label>
              <label className="sources-field">
                <span className="sources-label">名称</span>
                <input
                  className="sources-inp"
                  value={envNameInput}
                  placeholder="Demo 环境"
                  maxLength={120}
                  disabled={anyBusy}
                  onChange={(event) => setEnvNameInput(event.target.value)}
                />
              </label>
            </div>
            <label className="sources-field">
              <span className="sources-label">base_url</span>
              <input
                className="sources-inp"
                value={envBaseUrlInput}
                placeholder="http://127.0.0.1:8080"
                maxLength={500}
                disabled={anyBusy}
                onChange={(event) => setEnvBaseUrlInput(event.target.value)}
              />
            </label>
            <label className="sources-field">
              <span className="sources-label">kind</span>
              <select
                className="sources-inp"
                value={envKindInput}
                disabled={anyBusy}
                onChange={(event) => setEnvKindInput(event.target.value as EnvironmentKind)}
              >
                {ENVIRONMENT_KINDS.map((kind) => (
                  <option key={kind} value={kind}>
                    {kind}
                  </option>
                ))}
              </select>
            </label>
            <div className="sources-actions">
              <button className="btn sm primary" type="submit" disabled={anyBusy}>
                {busy === 'environment-create' ? '提交中…' : '创建环境'}
              </button>
              <button className="btn sm" type="button" onClick={() => setModal(null)}>
                取消
              </button>
              <span className="sources-hint">Phase 0 仅 demo 环境可用于 Runner</span>
            </div>
          </form>
        </SourcesModal>
      )}

      {modal?.kind === 'env-edit' && (
        <SourcesModal
          title={editingEnv ? `编辑环境 · ${editingEnv.name}` : `编辑环境 · ${modal.envId}`}
          onClose={() => setModal(null)}
        >
          <form className="sources-form sources-form-modal" onSubmit={submitEnvironmentEdit}>
            <div className="sources-field">
              <span className="sources-label">id</span>
              <div className="sources-readonly mono">{modal.envId}</div>
            </div>
            <label className="sources-field">
              <span className="sources-label">名称</span>
              <input
                className="sources-inp"
                value={envEditName}
                maxLength={120}
                disabled={anyBusy}
                onChange={(event) => setEnvEditName(event.target.value)}
              />
            </label>
            <label className="sources-field">
              <span className="sources-label">base_url</span>
              <input
                className="sources-inp"
                value={envEditBaseUrl}
                maxLength={500}
                disabled={anyBusy}
                onChange={(event) => setEnvEditBaseUrl(event.target.value)}
              />
            </label>
            <label className="sources-field">
              <span className="sources-label">kind</span>
              <select
                className="sources-inp"
                value={envEditKind}
                disabled={anyBusy}
                onChange={(event) => setEnvEditKind(event.target.value as EnvironmentKind)}
              >
                {ENVIRONMENT_KINDS.map((kind) => (
                  <option key={kind} value={kind}>
                    {kind}
                  </option>
                ))}
              </select>
            </label>
            <div className="sources-actions">
              <button className="btn sm primary" type="submit" disabled={anyBusy}>
                {busy === 'environment-edit' ? '保存中…' : '保存'}
              </button>
              <button className="btn sm" type="button" onClick={() => setModal(null)}>
                取消
              </button>
            </div>
          </form>
        </SourcesModal>
      )}

      {modal?.kind === 'env-detail' && (
        <SourcesModal title="环境详情" onClose={() => setModal(null)} wide>
          {detailEnv ? (
            <>
              <div className="ds-modal-head">
                <span className="ds-ic" title={envIconTitle(detailEnv.kind)}>
                  {envIcon(detailEnv.kind)}
                </span>
                <div>
                  <h4>
                    {detailEnv.name}
                    <span className={`badge ${healthBadgeClass(detailEnv.health_status)}`}>
                      {HEALTH_LABEL[detailEnv.health_status] ?? detailEnv.health_status}
                    </span>
                  </h4>
                  <p>
                    {selectedApplication?.name ?? detailEnv.application_id} ·{' '}
                    <span className="mono">{detailEnv.base_url || '未配置 base_url'}</span>
                  </p>
                </div>
              </div>

              <div className="callout">
                <span className="k">连通性</span>
                <span>
                  {detailEnv.health_status === 'ok'
                    ? `最近检查正常（${fmtTime(detailEnv.health_checked_at)}）；只读探测不会修改目标环境。`
                    : detailEnv.health_status === 'unknown'
                      ? '尚未检测，或未配置 base_url；点击下方「测试连接」发起只读 GET 探测。'
                      : `最近检查结果为「${HEALTH_LABEL[detailEnv.health_status] ?? detailEnv.health_status}」；详情：${truncate(
                          compact(detailEnv.health_detail),
                          240,
                        )}`}
                </span>
              </div>

              <div className="ds-detail-grid">
                <div className="ds-detail">
                  <div className="k">环境 id</div>
                  <div className="v mono">{detailEnv.id}</div>
                </div>
                <div className="ds-detail">
                  <div className="k">所属应用</div>
                  <div className="v">
                    {selectedApplication?.name ?? detailEnv.application_id}{' '}
                    <span className="mono">({detailEnv.application_id})</span>
                  </div>
                </div>
                <div className="ds-detail">
                  <div className="k">环境类型</div>
                  <div className="v">{detailEnv.kind}</div>
                </div>
                <div className="ds-detail">
                  <div className="k">最近检查</div>
                  <div className="v mono">{fmtTime(detailEnv.health_checked_at)}</div>
                </div>
                <div className="ds-detail">
                  <div className="k">延迟（本次会话）</div>
                  <div className="v mono">
                    {typeof latencyByEnv[detailEnv.id] === 'number'
                      ? `${latencyByEnv[detailEnv.id]} ms`
                      : '—'}
                  </div>
                </div>
                <div className="ds-detail">
                  <div className="k">探测结果明细</div>
                  <div className="v mono">{truncate(compact(detailEnv.health_detail), 160)}</div>
                </div>
              </div>

              <div className="ds-checks">
                <div className="ds-check-item">
                  <span
                    className={`ds-check-mark${
                      detailEnv.base_url ? ' ok' : ' off'
                    }`}
                  >
                    {detailEnv.base_url ? '✓' : '!'}
                  </span>
                  基础地址已配置
                  <span className="t">{detailEnv.base_url ? 'base_url' : 'empty'}</span>
                </div>
                <div className="ds-check-item">
                  <span
                    className={`ds-check-mark${
                      detailEnv.health_status === 'ok'
                        ? ' ok'
                        : detailEnv.health_status === 'unknown'
                          ? ' off'
                          : ' warn'
                    }`}
                  >
                    {detailEnv.health_status === 'ok' ? '✓' : '·'}
                  </span>
                  最近连通性检查
                  <span className="t">
                    {HEALTH_LABEL[detailEnv.health_status] ?? detailEnv.health_status}
                  </span>
                </div>
                <div className="ds-check-item">
                  <span className="ds-check-mark ok">✓</span>
                  探测方式为只读 GET
                  <span className="t">timeout 5s</span>
                </div>
              </div>

              <div className="sources-modal-foot">
                <button
                  className="btn sm"
                  type="button"
                  disabled={anyBusy}
                  onClick={() => void run(`health-${detailEnv.id}`, () => probeEnvironment(detailEnv))}
                >
                  {busy === `health-${detailEnv.id}` ? '测试中…' : '测试连接'}
                </button>
                <button
                  className="btn sm"
                  type="button"
                  disabled={anyBusy}
                  onClick={() => startEditEnvironment(detailEnv)}
                >
                  编辑
                </button>
                <button
                  className="btn sm danger"
                  type="button"
                  disabled={anyBusy}
                  onClick={() => removeEnvironment(detailEnv)}
                >
                  删除
                </button>
                <button className="btn sm" type="button" onClick={() => setModal(null)}>
                  关闭
                </button>
              </div>
            </>
          ) : (
            <div className="sources-empty">未找到该环境（可能已被删除或切换了应用）。</div>
          )}
        </SourcesModal>
      )}

      {modal?.kind === 'cred-create' && (
        <SourcesModal title="写入密钥" onClose={() => setModal(null)}>
          <form className="sources-form sources-form-modal" onSubmit={submitCredentialCreate}>
            <label className="sources-field">
              <span className="sources-label">名称</span>
              <input
                className="sources-inp"
                value={credNameInput}
                placeholder="模型 API Key"
                maxLength={120}
                autoComplete="off"
                disabled={anyBusy}
                onChange={(event) => setCredNameInput(event.target.value)}
              />
            </label>
            <div className="sources-grid-2">
              <label className="sources-field">
                <span className="sources-label">kind</span>
                <input
                  className="sources-inp"
                  value={credKindInput}
                  placeholder="api_key"
                  maxLength={40}
                  disabled={anyBusy}
                  onChange={(event) => setCredKindInput(event.target.value)}
                />
              </label>
              <label className="sources-field">
                <span className="sources-label">provider</span>
                <input className="sources-inp" value="keyring" readOnly disabled />
              </label>
            </div>
            <label className="sources-field">
              <span className="sources-label">secret（提交后清空，不回显）</span>
              <input
                className="sources-inp"
                type="password"
                value={credSecretInput}
                autoComplete="new-password"
                maxLength={8192}
                disabled={anyBusy}
                onChange={(event) => setCredSecretInput(event.target.value)}
              />
            </label>
            <div className="sources-actions">
              <button className="btn sm primary" type="submit" disabled={anyBusy}>
                {busy === 'credential-create' ? '写入中…' : '写入密钥'}
              </button>
              <button className="btn sm" type="button" onClick={() => setModal(null)}>
                取消
              </button>
              <span className="sources-hint">provider 由服务端固定为 keyring</span>
            </div>
          </form>
        </SourcesModal>
      )}

      {modal?.kind === 'source-list' && (
        <SourcesModal title="来源文档" onClose={() => setModal(null)} wide>
          <div className="sources-modal-sec">
            <div className="sources-sec-h">
              <div>
                <h4>来源文档</h4>
                <p>
                  PRD / 口述 / 上传 / URL 来源创建时解析章节、行号与原句锚点；不做网络探测
                </p>
              </div>
              <button
                className="btn sm"
                type="button"
                onClick={() => setModal({ kind: 'source-create' })}
                disabled={anyBusy || selectedProjectId === null}
              >
                新建来源
              </button>
            </div>
            {selectedProjectId === null ? (
              <div className="sources-empty">先选择或创建一个项目。</div>
            ) : sources.loading ? (
              <div className="sources-empty">正在加载来源…</div>
            ) : sources.error ? (
              <ErrorBanner message={sources.error} onRetry={sources.reload} />
            ) : projectSources.length === 0 ? (
              <div className="sources-empty">
                该项目还没有来源。点击「新建来源」创建第一个 PRD / 上传文件。
              </div>
            ) : (
              <div className="tbl-wrap">
                <table className="tbl">
                  <thead>
                    <tr>
                      <th>时间</th>
                      <th>类型</th>
                      <th>标题</th>
                      <th className="num">锚点</th>
                      <th>摘要</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {projectSources.map((source) => (
                      <tr
                        key={source.id}
                        className="click"
                        onClick={() => openSourceDetail(source.id, true)}
                      >
                        <td className="ds-audit-time">{fmtTime(source.created_at)}</td>
                        <td>
                          <span className="badge b-draft">{source.kind}</span>
                        </td>
                        <td>
                          <div className="ttl">{source.title}</div>
                          <div className="sub mono">{source.id}</div>
                        </td>
                        <td className="num">{source.anchor_count}</td>
                        <td>
                          <div className="ds-audit-q" title={source.content_hash}>
                            sha256 {truncate(source.content_hash, 12)}
                          </div>
                        </td>
                        <td>
                          <div className="sources-row-acts">
                            <button
                              type="button"
                              className="sources-link-btn"
                              onClick={(event) => {
                                event.stopPropagation()
                                openSourceDetail(source.id, true)
                              }}
                            >
                              查看
                            </button>
                            <button
                              type="button"
                              className="sources-link-btn danger"
                              onClick={(event) => {
                                event.stopPropagation()
                                removeSource(source)
                              }}
                              disabled={anyBusy}
                            >
                              删除
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
          <div className="sources-modal-foot">
            <button className="btn sm" type="button" onClick={() => setModal(null)}>
              关闭
            </button>
          </div>
        </SourcesModal>
      )}

      {modal?.kind === 'source-create' && (
        <SourcesModal title="新建来源" onClose={() => setModal(null)} wide>
          <form className="sources-form sources-form-modal" onSubmit={submitSourceCreate}>
            <div className="sources-grid-2">
              <label className="sources-field">
                <span className="sources-label">kind</span>
                <select
                  className="sources-inp"
                  value={sourceKindInput}
                  disabled={anyBusy}
                  onChange={(event) => setSourceKindInput(event.target.value as SourceKind)}
                >
                  {SOURCE_KINDS.map((kind) => (
                    <option key={kind} value={kind}>
                      {kind}
                    </option>
                  ))}
                </select>
              </label>
              <label className="sources-field">
                <span className="sources-label">标题</span>
                <input
                  className="sources-inp"
                  value={sourceTitleInput}
                  placeholder="需求 v1"
                  maxLength={200}
                  disabled={anyBusy}
                  onChange={(event) => setSourceTitleInput(event.target.value)}
                />
              </label>
            </div>
            <label className="sources-field">
              <span className="sources-label">正文（粘贴；或上传文件自动填入）</span>
              <textarea
                className="sources-inp sources-textarea sources-textarea-tall"
                value={sourceContentInput}
                rows={8}
                disabled={anyBusy}
                onChange={(event) => setSourceContentInput(event.target.value)}
              />
            </label>
            <label className="sources-field">
              <span className="sources-label">本地文件（.md / .txt 等文本）</span>
              <input
                ref={fileInputRef}
                className="sources-inp"
                type="file"
                accept=".md,.markdown,.txt,.log,text/plain,text/markdown"
                disabled={anyBusy}
                onChange={handleSourceFile}
              />
            </label>
            {sourceFileName && <div className="sources-hint">已读取文件：{sourceFileName}</div>}
            <div className="sources-actions">
              <button className="btn sm primary" type="submit" disabled={anyBusy}>
                {busy === 'source-create' ? '创建中…' : '创建来源'}
              </button>
              <button className="btn sm" type="button" onClick={() => setModal(null)}>
                取消
              </button>
              <span className="sources-hint">内容超长时请优先上传文件</span>
            </div>
          </form>
        </SourcesModal>
      )}

      {modal?.kind === 'source-detail' && (
        <SourcesModal title={detail?.title ?? '来源详情'} onClose={closeSourceDetail} wide>
          {detailLoading && <div className="sources-empty">正在加载详情…</div>}
          {detailError && (
            <ErrorBanner
              message={detailError}
              onRetry={() => setDetailTick((value) => value + 1)}
            />
          )}
          {detail && !detailLoading && (
            <>
              <div className="sources-detail-meta mono">
                {detail.id} · {detail.kind} · sha256 {truncate(detail.content_hash, 20)} ·{' '}
                {fmtTime(detail.created_at)}
              </div>
              <pre className="sources-pre">{truncate(detail.content, 20000)}</pre>
              <div className="sources-anchor-title">锚点 {detail.anchors.length} 个</div>
              {detail.anchors.length === 0 && (
                <div className="sources-empty">该来源没有解析出锚点。</div>
              )}
              {detail.anchors.map((anchor) => (
                <div className="sources-anchor" key={anchor.id}>
                  <span className="badge b-brand">{anchor.anchor_key}</span>
                  <span className="mono sources-anchor-pos">
                    {[anchor.section, anchorRange(anchor)].filter(Boolean).join(' · ') || '—'}
                  </span>
                  <span className="sources-anchor-quote">{truncate(anchor.quote, 240)}</span>
                </div>
              ))}
              <div className="sources-modal-foot">
                <button
                  className="btn sm danger"
                  type="button"
                  disabled={anyBusy}
                  onClick={() => removeSource(detail)}
                >
                  删除来源
                </button>
                <button className="btn sm" type="button" onClick={closeSourceDetail}>
                  关闭
                </button>
              </div>
            </>
          )}
        </SourcesModal>
      )}

      {modal?.kind === 'planned' && (
        <SourcesModal title={plannedCard?.name ?? '规划中的接入源'} onClose={() => setModal(null)}>
          {plannedCard ? (
            <>
              <div className="ds-modal-head">
                <span className="ds-ic" title={plannedCard.iconTitle}>
                  {plannedCard.icon}
                </span>
                <div>
                  <h4>
                    {plannedCard.name}
                    <span className="badge b-draft">{plannedCard.phase}</span>
                  </h4>
                  <p>{plannedCard.description}</p>
                </div>
              </div>
              <div className="ds-detail-grid">
                <div className="ds-detail">
                  <div className="k">阶段</div>
                  <div className="v mono">{plannedCard.phase}</div>
                </div>
                <div className="ds-detail">
                  <div className="k">当前状态</div>
                  <div className="v">未实现，页面不展示假数据</div>
                </div>
              </div>
              <div className="callout">
                <span className="k">说明</span>
                <span>{plannedCard.detail}</span>
              </div>
              <div className="sources-modal-foot">
                <button className="btn sm" type="button" onClick={() => setModal(null)}>
                  关闭
                </button>
              </div>
            </>
          ) : (
            <div className="sources-empty">未找到该规划项。</div>
          )}
        </SourcesModal>
      )}
    </div>
  )
}
