/**
 * 数据源配置页（MS3 / G3-2，T3-4 最小版）。
 *
 * 覆盖 `docs/contracts/ms3-api-contract.md` §2：
 * - 项目：列表 / 新建 / 选择 / 改名与描述 / 删除（级联）
 * - 应用：列表 / 新建 / 选择 / 删除
 * - 环境：列表 / 新建 / 编辑（name / base_url / kind）/ 删除 / 健康检查
 *   （展示 health_status / health_detail / health_checked_at）
 * - 密钥引用：只写输入（名称 / kind / secret，provider 服务端固定 keyring）；提交后清空且不回显；
 *   列表只展示 name / kind / secret_ref
 * - 来源：粘贴正文或本地文件读取为 content；创建后刷新摘要列表；查看详情（正文 + anchors）；删除
 *
 * 错误信封 `{error:{code,message,details?}, trace_id?}` 由 `api/client.ts` 归一化为 `ApiError`，
 * 本页统一展示 message（+ code / trace），无后端时给出连接错误而不是白屏。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChangeEvent, Dispatch, FormEvent, SetStateAction } from 'react'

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
  HealthStatus,
  ProjectOut,
  SourceAnchorOut,
  SourceKind,
  SourceOut,
  SourceSummary,
} from '../api/projects'
import { useToast } from '../components/Toast'
import { useProject } from '../context/ProjectContext'

import '../styles/sources.css'

// ---------------------------------------------------------------- 常量 / 小工具

const SLUG_RE = /^[a-z][a-z0-9_-]{1,39}$/

const SOURCE_KINDS: SourceKind[] = ['prd', 'dictation', 'upload', 'manual', 'url']
const ENVIRONMENT_KINDS: EnvironmentKind[] = ['demo', 'test', 'staging', 'prod']

const HEALTH_LABEL: Record<HealthStatus, string> = {
  unknown: '未知',
  ok: '正常',
  unreachable: '不可达',
  degraded: '降级',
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
          info.traceId ? `${info.message}（${info.code} · trace ${info.traceId}）` : `${info.message}（${info.code}）`,
        )
      } finally {
        setBusy(null)
      }
    },
    [busy, toast],
  )

  // ---- 项目（列表与当前选择均来自全局上下文，不再在页面内独立选择 / 加载）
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
  const [envFormOpen, setEnvFormOpen] = useState(false)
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
    setEnvFormOpen(false)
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

  const refreshAll = () => {
    void reloadProjects()
    applications.reload()
    environments.reload()
    credentials.reload()
    sources.reload()
    setDetailTick((value) => value + 1)
  }

  const selectProject = (projectId: string) => {
    selectContextProject(projectId)
    setSelectedApplicationId(null)
    setProjectEditId(null)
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
      setEnvFormOpen(false)
      environments.reload()
      toast('ok', `已创建环境 ${id}`)
    })
  }

  const startEditEnvironment = (env: EnvironmentOut) => {
    setEnvEditId(env.id)
    setEnvEditName(env.name)
    setEnvEditBaseUrl(env.base_url)
    setEnvEditKind((ENVIRONMENT_KINDS as string[]).includes(env.kind) ? (env.kind as EnvironmentKind) : 'demo')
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
      setEnvEditId(null)
      environments.reload()
      toast('ok', `环境 ${envEditId} 已更新`)
    })
  }

  const probeEnvironment = async (env: EnvironmentOut) => {
    const result = await healthCheckEnvironment(env.id)
    environments.setItems((prev) =>
      prev.map((item) =>
        item.id === env.id
          ? {
              ...item,
              health_status: result.status,
              health_detail: result.detail ?? {},
              health_checked_at: result.checked_at,
            }
          : item,
      ),
    )
    toast(
      result.status === 'ok' ? 'ok' : 'warn',
      `健康检查 ${env.id}：${HEALTH_LABEL[result.status] ?? result.status}${
        typeof result.latency_ms === 'number' ? ` · ${result.latency_ms} ms` : ''
      }`,
    )
  }

  const removeEnvironment = (env: EnvironmentOut) => {
    if (anyBusy) return
    if (!window.confirm(`删除环境 ${env.id}？`)) return
    void run('environment-delete', async () => {
      await deleteEnvironment(env.id)
      environments.reload()
      toast('ok', `已删除环境 ${env.id}`)
    })
  }

  // ---- 密钥动作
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
      credentials.reload()
      toast('ok', `已写入 keyring：${created.secret_ref}`)
    })
  }

  const removeCredential = (cred: CredentialRefOut) => {
    if (anyBusy) return
    if (!window.confirm(`删除密钥引用 ${cred.name}（${cred.secret_ref}）？`)) return
    void run('credential-delete', async () => {
      await deleteCredential(cred.id)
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
      toast('ok', `已创建来源 ${created.title}（${created.anchors.length} 个锚点）`)
    })
  }

  const removeSource = (source: SourceSummary) => {
    if (anyBusy) return
    if (!window.confirm(`删除来源 ${source.title}（${source.id}）？引用它的候选 source_id 会置空。`)) return
    void run('source-delete', async () => {
      await deleteSource(source.id)
      if (detailId === source.id) setDetailId(null)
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
            项目 / 应用 / 环境、密钥引用（只写）与来源（PRD 等）· MS3 / G3-2 最小版
            {currentProject ? ` · 当前项目 ${currentProject.name}` : ''}
          </p>
        </div>
        <div className="head-actions">
          <button className="btn sm" type="button" onClick={refreshAll} disabled={anyBusy}>
            刷新
          </button>
        </div>
      </header>

      {projectStatus === 'error' && projectError && (
        <div className="sources-error">
          <span className="sources-error-msg">无法加载项目：{projectError}</span>
          <button className="btn sm" type="button" onClick={() => void reloadProjects()}>
            重试
          </button>
        </div>
      )}

      <div className="sources-cols">
        {/* ---------------- 项目 ---------------- */}
        <div className="sources-col">
          <div className="card">
            <div className="card-h">
              <div>
                <h2 className="card-title">项目</h2>
                <p className="card-sub">
                  slug 主键，创建后不可改；删除会级联清理下游数据。当前项目与全局项目上下文共用，切换后下方数据同步重载
                </p>
              </div>
              <span className="more">{projects.length} 个</span>
              <button
                className="btn sm"
                type="button"
                onClick={() => setProjectFormOpen((open) => !open)}
                disabled={anyBusy}
              >
                {projectFormOpen ? '收起' : '新建项目'}
              </button>
            </div>
            <div className="card-b">
              {projectFormOpen && (
                <form className="sources-form" onSubmit={submitProjectCreate}>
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
                      {busy === 'project-create' ? '提交中…' : '创建'}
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
                        <button
                          className="sources-row-main"
                          type="button"
                          disabled={anyBusy}
                          onClick={() => selectProject(project.id)}
                        >
                          <div className="sources-row-title">
                            <span className="mono">{project.id}</span>
                            <span className="sources-row-name">{project.name}</span>
                          </div>
                          <div className="sources-row-meta">
                            {project.description ? (
                              <span>{truncate(project.description, 80)}</span>
                            ) : (
                              <span className="muted">（无描述）</span>
                            )}
                            <span className="muted">更新于 {fmtTime(project.updated_at)}</span>
                          </div>
                        </button>
                        <div className="sources-row-side">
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
            </div>
          </div>

          {/* ---------------- 应用 ---------------- */}
          <div className="card">
            <div className="card-h">
              <div>
                <h2 className="card-title">应用</h2>
                <p className="card-sub">
                  {selectedProject ? `当前项目 ${selectedProject.id} 下的应用` : '先选择左侧项目'}
                </p>
              </div>
              <span className="more">{projectApplications.length} 个</span>
              <button
                className="btn sm"
                type="button"
                onClick={() => setAppFormOpen((open) => !open)}
                disabled={anyBusy || selectedProjectId === null}
              >
                {appFormOpen ? '收起' : '新建应用'}
              </button>
            </div>
            <div className="card-b">
              {appFormOpen && (
                <form className="sources-form" onSubmit={submitApplicationCreate}>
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
                      {busy === 'application-create' ? '提交中…' : '创建'}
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
                      </div>
                      <div className="sources-row-meta">
                        {app.description ? (
                          <span>{truncate(app.description, 80)}</span>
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
            </div>
          </div>
        </div>

        {/* ---------------- 环境 + 密钥 ---------------- */}
        <div className="sources-col">
          <div className="card">
            <div className="card-h">
              <div>
                <h2 className="card-title">环境</h2>
                <p className="card-sub">
                  {selectedApplication ? `当前应用 ${selectedApplication.id}` : '先选择一个应用'}
                </p>
              </div>
              <span className="more">{applicationEnvironments.length} 个</span>
              <button
                className="btn sm"
                type="button"
                onClick={() => setEnvFormOpen((open) => !open)}
                disabled={anyBusy || selectedApplicationId === null}
              >
                {envFormOpen ? '收起' : '新建环境'}
              </button>
            </div>
            <div className="card-b">
              {envFormOpen && (
                <form className="sources-form" onSubmit={submitEnvironmentCreate}>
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
                      {busy === 'environment-create' ? '提交中…' : '创建'}
                    </button>
                    <span className="sources-hint">Phase 0 仅 demo 环境可用于 Runner</span>
                  </div>
                </form>
              )}

              {selectedApplicationId === null ? (
                <div className="sources-empty">先选择一个应用。</div>
              ) : environments.loading ? (
                <div className="sources-empty">正在加载环境…</div>
              ) : environments.error ? (
                <ErrorBanner message={environments.error} onRetry={environments.reload} />
              ) : applicationEnvironments.length === 0 ? (
                <div className="sources-empty">该应用还没有环境。</div>
              ) : null}

              <div className="sources-list">
                {applicationEnvironments.map((env) => (
                  <div key={env.id} className="sources-row">
                    {envEditId === env.id ? (
                      <form className="sources-form sources-form-inline" onSubmit={submitEnvironmentEdit}>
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
                            保存
                          </button>
                          <button
                            className="btn sm"
                            type="button"
                            disabled={anyBusy}
                            onClick={() => setEnvEditId(null)}
                          >
                            取消
                          </button>
                        </div>
                      </form>
                    ) : (
                      <>
                        <div className="sources-row-main">
                          <div className="sources-row-title">
                            <span className="mono">{env.id}</span>
                            <span className="sources-row-name">{env.name}</span>
                            <span className="badge b-draft">{env.kind}</span>
                            <span className={`badge ${healthBadgeClass(env.health_status)}`}>
                              {HEALTH_LABEL[env.health_status] ?? env.health_status}
                            </span>
                          </div>
                          <div className="sources-row-meta">
                            <span className="mono">{env.base_url || '（空 base_url）'}</span>
                            <span className="muted">检查于 {fmtTime(env.health_checked_at)}</span>
                          </div>
                          {Object.keys(env.health_detail).length > 0 && (
                            <div className="sources-row-meta">
                              <span className="muted mono">{truncate(compact(env.health_detail), 200)}</span>
                            </div>
                          )}
                        </div>
                        <div className="sources-row-side">
                          <button
                            className="btn sm"
                            type="button"
                            disabled={anyBusy}
                            onClick={() => void run(`health-${env.id}`, () => probeEnvironment(env))}
                          >
                            {busy === `health-${env.id}` ? '探测中…' : '健康检查'}
                          </button>
                          <button
                            className="btn sm"
                            type="button"
                            disabled={anyBusy}
                            onClick={() => startEditEnvironment(env)}
                          >
                            编辑
                          </button>
                          <button
                            className="btn sm danger"
                            type="button"
                            disabled={anyBusy}
                            onClick={() => removeEnvironment(env)}
                          >
                            删除
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="card">
            <div className="card-h">
              <div>
                <h2 className="card-title">密钥引用</h2>
                <p className="card-sub">只写：secret 仅提交一次，写入 OS keychain 后只保留引用，永不回显</p>
              </div>
              <span className="more">{projectCredentials.length} 个</span>
            </div>
            <div className="card-b">
              <form className="sources-form" onSubmit={submitCredentialCreate}>
                <label className="sources-field">
                  <span className="sources-label">名称</span>
                  <input
                    className="sources-inp"
                    value={credNameInput}
                    placeholder="模型 API Key"
                    maxLength={120}
                    autoComplete="off"
                    disabled={anyBusy || selectedProjectId === null}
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
                      disabled={anyBusy || selectedProjectId === null}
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
                    disabled={anyBusy || selectedProjectId === null}
                    onChange={(event) => setCredSecretInput(event.target.value)}
                  />
                </label>
                <div className="sources-actions">
                  <button
                    className="btn sm primary"
                    type="submit"
                    disabled={anyBusy || selectedProjectId === null}
                  >
                    {busy === 'credential-create' ? '写入中…' : '写入密钥'}
                  </button>
                  <span className="sources-hint">provider 由服务端固定为 keyring</span>
                </div>
              </form>

              {selectedProjectId === null ? (
                <div className="sources-empty">先创建 / 选择一个项目。</div>
              ) : credentials.loading ? (
                <div className="sources-empty">正在加载密钥引用…</div>
              ) : credentials.error ? (
                <ErrorBanner message={credentials.error} onRetry={credentials.reload} />
              ) : projectCredentials.length === 0 ? (
                <div className="sources-empty">还没有密钥引用。</div>
              ) : null}

              <div className="sources-list">
                {projectCredentials.map((cred) => (
                  <div key={cred.id} className="sources-row">
                    <div className="sources-row-main">
                      <div className="sources-row-title">
                        <span className="sources-row-name">{cred.name}</span>
                        <span className="badge b-draft">{cred.kind}</span>
                        <span className="badge b-info">{cred.provider}</span>
                      </div>
                      <div className="sources-row-meta">
                        <span className="mono">{cred.secret_ref}</span>
                      </div>
                      <div className="sources-row-meta">
                        <span className="muted">创建于 {fmtTime(cred.created_at)} · 不含 secret 明文</span>
                      </div>
                    </div>
                    <div className="sources-row-side">
                      <button
                        className="btn sm danger"
                        type="button"
                        disabled={anyBusy}
                        onClick={() => removeCredential(cred)}
                      >
                        删除
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* ---------------- 来源 ---------------- */}
      <div className="card">
        <div className="card-h">
          <div>
            <h2 className="card-title">来源（PRD 等）</h2>
            <p className="card-sub">
              粘贴正文或选择本地文件（读取为 content）；创建后由服务端解析锚点并刷新摘要列表
            </p>
          </div>
          <span className="more">{projectSources.length} 个</span>
        </div>
        <div className="card-b">
          <div className="sources-split">
            <form className="sources-form" onSubmit={submitSourceCreate}>
              <div className="sources-grid-2">
                <label className="sources-field">
                  <span className="sources-label">kind</span>
                  <select
                    className="sources-inp"
                    value={sourceKindInput}
                    disabled={anyBusy || selectedProjectId === null}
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
                    disabled={anyBusy || selectedProjectId === null}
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
                  disabled={anyBusy || selectedProjectId === null}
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
                  disabled={anyBusy || selectedProjectId === null}
                  onChange={handleSourceFile}
                />
              </label>
              {sourceFileName && <div className="sources-hint">已读取文件：{sourceFileName}</div>}
              <div className="sources-actions">
                <button
                  className="btn sm primary"
                  type="submit"
                  disabled={anyBusy || selectedProjectId === null}
                >
                  {busy === 'source-create' ? '创建中…' : '创建来源'}
                </button>
                <span className="sources-hint">内容超长时请优先上传文件</span>
              </div>
            </form>

            <div className="sources-detail">
              <div className="sources-detail-h">
                <span className="sources-detail-title">{detail?.title ?? '来源详情'}</span>
                {detailId && (
                  <button
                    className="btn sm"
                    type="button"
                    onClick={() => {
                      setDetailId(null)
                      setDetail(null)
                    }}
                  >
                    关闭
                  </button>
                )}
              </div>

              {selectedProjectId === null ? (
                <div className="sources-empty">先创建 / 选择一个项目。</div>
              ) : sources.loading ? (
                <div className="sources-empty">正在加载来源…</div>
              ) : sources.error ? (
                <ErrorBanner message={sources.error} onRetry={sources.reload} />
              ) : projectSources.length === 0 ? (
                <div className="sources-empty">该项目还没有来源。左侧创建第一个 PRD / 上传文件。</div>
              ) : null}

              <div className="sources-list sources-list-scroll">
                {projectSources.map((source) => (
                  <div
                    key={source.id}
                    className={detailId === source.id ? 'sources-row on' : 'sources-row'}
                  >
                    <button
                      className="sources-row-main"
                      type="button"
                      disabled={anyBusy}
                      onClick={() => setDetailId(source.id)}
                    >
                      <div className="sources-row-title">
                        <span className="sources-row-name">{source.title}</span>
                        <span className="badge b-draft">{source.kind}</span>
                      </div>
                      <div className="sources-row-meta">
                        <span className="mono">{source.id}</span>
                        <span className="muted">{source.anchor_count} 个锚点</span>
                        <span className="muted mono">sha256 {truncate(source.content_hash, 12)}</span>
                        <span className="muted">创建于 {fmtTime(source.created_at)}</span>
                      </div>
                    </button>
                    <div className="sources-row-side">
                      <button
                        className="btn sm"
                        type="button"
                        disabled={anyBusy}
                        onClick={() => setDetailId(source.id)}
                      >
                        查看
                      </button>
                      <button
                        className="btn sm danger"
                        type="button"
                        disabled={anyBusy}
                        onClick={() => removeSource(source)}
                      >
                        删除
                      </button>
                    </div>
                  </div>
                ))}
              </div>

              {detailId && (
                <div className="sources-detail-body">
                  {detailLoading && <div className="sources-empty">正在加载详情…</div>}
                  {detailError && (
                    <ErrorBanner message={detailError} onRetry={() => setDetailTick((value) => value + 1)} />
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
                    </>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
