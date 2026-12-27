/**
 * 生成任务列表 + 新建生成任务（B3 / Phase 1）。
 *
 * - 列表：GET /api/tasks?project_id=&type=generate&limit=50（真实契约；total 为分页后条数）。
 * - 新建：POST /api/tasks（type=generate / entry=prd|dictation / env / auto_start=false），
 *   创建后停在 waiting_human，不自动执行；创建成功把 task_id 回填到步骤 1 的拆解流程。
 * - 切换 projectId / mock 开关时中止旧请求并清空旧列表，避免竞态串数据。
 * - mock 模式走 generation.ts 的内存实现，不请求真实后端（环境列表回退为可手填的 demo）。
 */
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'

import { createGenerationTask, listGenerationTasks } from '../api/generation'
import type { GenerationEntry, GenerationTaskListResponse } from '../api/generation'
import { listApplications, listEnvironments, readApiError } from '../api/projects'
import type { ApiErrorInfo } from '../api/projects'
import { useToast } from '../components/Toast'
import { useProject } from '../context/ProjectContext'

const PROJECT_ID_RE = /^[a-z][a-z0-9_-]{1,39}$/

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

const ENTRY_LABEL: Record<string, string> = {
  prd: 'PRD / 验收标准',
  dictation: '口述 / 贴一段文字',
  pr_issue: 'PR 问题 / 评审意见',
  ci_failure: 'CI 流水线失败',
  case_doc: '用例文档',
  explore: '探索',
  test_set: '测试集',
  eval: '评测',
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

export interface WorkbenchTaskBoardProps {
  projectId: string
  selectedTaskId: string
  refreshKey: number
  mockEnabled: boolean
  /** 父级“新建生成任务”/入口卡片请求：递增即打开创建表单并预选 entry。 */
  createRequest: number
  createEntry: GenerationEntry
  onSelectTask: (taskId: string) => void
}

interface TaskListState {
  data: GenerationTaskListResponse | null
  loading: boolean
  error: ApiErrorInfo | null
}

export function WorkbenchTaskBoard({
  projectId,
  selectedTaskId,
  refreshKey,
  mockEnabled,
  createRequest,
  createEntry,
  onSelectTask,
}: WorkbenchTaskBoardProps) {
  const { toast } = useToast()
  const { currentProject } = useProject()

  const [list, setList] = useState<TaskListState>({ data: null, loading: false, error: null })
  const [listTick, setListTick] = useState(0)

  const [createOpen, setCreateOpen] = useState(false)
  const [entry, setEntry] = useState<GenerationEntry>('prd')
  const [env, setEnv] = useState('demo')
  const [envs, setEnvs] = useState<string[]>([])
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState<ApiErrorInfo | null>(null)

  // 入口卡片 / 顶部按钮请求打开创建表单。
  useEffect(() => {
    if (createRequest <= 0) return
    setEntry(createEntry)
    setCreateOpen(true)
    // 仅在父级发起新请求时触发；createEntry 随请求一起更新。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [createRequest])

  // 切换项目：清空表单状态（父级同时清空选中的 task_id）。
  useEffect(() => {
    setCreateOpen(false)
    setCreateError(null)
    setEntry('prd')
    setEnv('demo')
  }, [projectId])

  // 任务列表：切换项目 / mock / 刷新时中止旧请求并先清空旧列表。
  useEffect(() => {
    if (!PROJECT_ID_RE.test(projectId)) {
      setList({ data: null, loading: false, error: null })
      return
    }
    const controller = new AbortController()
    setList({ data: null, loading: true, error: null })
    listGenerationTasks(projectId, { limit: 50 }, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return
        setList({ data, loading: false, error: null })
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        const info = readApiError(error)
        if (info.kind === 'aborted') return
        setList({ data: null, loading: false, error: info })
      })
    return () => controller.abort()
  }, [projectId, mockEnabled, refreshKey, listTick])

  // 环境候选：项目应用 → 应用环境（env.id 作为 env 值）；mock 或失败时回退为可手填的 demo。
  useEffect(() => {
    if (mockEnabled || !PROJECT_ID_RE.test(projectId)) {
      setEnvs([])
      return
    }
    let cancelled = false
    const controller = new AbortController()
    void (async () => {
      const ids: string[] = []
      try {
        const apps = await listApplications(projectId, controller.signal)
        await Promise.all(
          apps.items.map(async (app) => {
            try {
              const res = await listEnvironments(app.id, controller.signal)
              for (const item of res.items) {
                if (item.id && !ids.includes(item.id)) ids.push(item.id)
              }
            } catch {
              // 单个应用的环境读取失败不阻塞其余应用；用户仍可手填 env。
            }
          }),
        )
      } catch {
        // 应用列表读取失败时保持空候选，表单仍可手填 env。
      }
      if (!cancelled) setEnvs(ids.sort())
    })()
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [projectId, mockEnabled])

  const blockedReason = !currentProject
    ? '未选择项目：请先在“数据源”页创建并选择项目'
    : !projectId || !PROJECT_ID_RE.test(projectId)
      ? '未选择有效项目：无法创建生成任务'
      : null

  const tasks = list.data?.tasks ?? []
  const total = list.data?.total ?? 0

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (blockedReason || creating) return
    const envValue = env.trim()
    if (!envValue || envValue.length > 80) {
      const info: ApiErrorInfo = {
        code: 'invalid_input',
        message: 'env 必填且不超过 80 字符（默认 demo）',
        status: 422,
        kind: 'http',
      }
      setCreateError(info)
      toast('warn', info.message)
      return
    }
    setCreating(true)
    setCreateError(null)
    try {
      const res = await createGenerationTask({
        type: 'generate',
        entry,
        project_id: projectId,
        env: envValue,
        auto_start: false,
      })
      toast('ok', `已创建生成任务 ${res.task_id}（等待人工确认，不会自动执行）`)
      onSelectTask(res.task_id)
      setCreateOpen(false)
      setListTick((value) => value + 1)
    } catch (error) {
      const info = readApiError(error)
      setCreateError(info)
      toast('err', `${info.message}（${info.code}）`)
    } finally {
      setCreating(false)
    }
  }

  return (
    <section className="card wb-task-board" aria-labelledby="wb-sec-task-board">
      <div className="card-h">
        <div>
          <h2 className="card-title" id="wb-sec-task-board">
            生成任务
          </h2>
          <p className="card-sub">
            当前项目 <span className="mono">{projectId || '—'}</span> 的生成任务（GET /api/tasks?type=generate&amp;limit=50）；
            点击任务选中并加载下方任务详情，创建后自动回填步骤 1 的 task_id。
          </p>
        </div>
        <div className="more wb-inline-row">
          <span className="tagx">{mockEnabled ? 'mock 数据' : '真实 API'}</span>
          <span className="tagx">共 {total}</span>
          <button
            type="button"
            className="btn sm primary"
            onClick={() => setCreateOpen((value) => !value)}
            aria-expanded={createOpen}
            aria-controls="wb-create-form"
          >
            ＋ 新建生成任务
          </button>
          <button
            type="button"
            className="btn sm"
            onClick={() => setListTick((value) => value + 1)}
            disabled={list.loading}
          >
            {list.loading ? '刷新中…' : '刷新列表'}
          </button>
        </div>
      </div>
      <div className="card-b wb-stack">
        {createOpen && (
          <form id="wb-create-form" className="wb-create-form" onSubmit={(event) => void handleCreate(event)}>
            <div className="wb-grid wb-grid-create">
              <label className="wb-field">
                <span className="wb-label">入口 entry</span>
                <select
                  className="wb-inp"
                  value={entry}
                  onChange={(event) => setEntry(event.target.value as GenerationEntry)}
                  disabled={creating}
                >
                  <option value="prd">PRD / 验收标准（prd）</option>
                  <option value="dictation">口述 / 贴一段文字（dictation）</option>
                </select>
              </label>
              <label className="wb-field">
                <span className="wb-label">环境 env</span>
                <input
                  className="wb-inp wb-inp-mono"
                  value={env}
                  onChange={(event) => setEnv(event.target.value)}
                  list="wb-env-options"
                  placeholder="demo"
                  disabled={creating}
                  maxLength={80}
                />
                <datalist id="wb-env-options">
                  {envs.map((item) => (
                    <option key={item} value={item} />
                  ))}
                </datalist>
                <span className="wb-hint">
                  默认 demo，可手填；{envs.length > 0 ? `项目已登记环境：${envs.join(' / ')}` : '项目暂无已登记环境，仍可手填 env'}
                  （mock 模式固定回退为 demo）。
                </span>
              </label>
              <div className="wb-field wb-field-action">
                <span className="wb-label">&nbsp;</span>
                <button type="submit" className="btn primary" disabled={Boolean(blockedReason) || creating}>
                  {creating ? '创建中…' : '创建生成任务'}
                </button>
              </div>
            </div>
            <div className="wb-hint">
              POST /api/tasks：type=generate · entry=<span className="mono">{entry}</span> · env=
              <span className="mono">{env.trim() || '（空）'}</span> · auto_start=false。创建后任务停在 waiting_human
              （等待人工确认），不会自动执行；入口卡片选 PRD / 口述后仍需在步骤 1 选择来源并拆解。
            </div>
            {blockedReason && (
              <div className="wb-hint wb-hint-warn" role="status">
                无法创建：{blockedReason}
              </div>
            )}
            {createError && (
              <div className="wb-feedback fail" role="alert">
                <span className="wb-feedback-mark" aria-hidden="true">
                  ×
                </span>
                <div className="wb-feedback-main">
                  <div className="wb-feedback-title">
                    创建任务失败：{createError.message}（{createError.code}）
                  </div>
                </div>
              </div>
            )}
          </form>
        )}

        {list.loading && !list.data && <div className="muted">加载生成任务列表…</div>}
        {list.error && (
          <div className="wb-feedback fail" role="alert">
            <span className="wb-feedback-mark" aria-hidden="true">
              ×
            </span>
            <div className="wb-feedback-main">
              <div className="wb-feedback-title">
                任务列表加载失败：{list.error.message}（{list.error.code}）
              </div>
              <button
                type="button"
                className="btn sm"
                onClick={() => setListTick((value) => value + 1)}
              >
                重试
              </button>
            </div>
          </div>
        )}
        {!list.loading && !list.error && tasks.length === 0 && (
          <div className="wb-empty">
            {projectId && PROJECT_ID_RE.test(projectId)
              ? `项目 ${projectId} 下还没有生成任务。点击“＋ 新建生成任务”创建后即可在此选择并进入拆解。`
              : '未选择有效项目，暂无任务列表。'}
          </div>
        )}
        {tasks.length > 0 && (
          <div className="wb-task-scroll">
            <div className="wb-task-row wb-task-row-head" aria-hidden="true">
              <span>任务</span>
              <span>入口</span>
              <span>状态</span>
              <span>当前阶段</span>
              <span>创建</span>
              <span>更新</span>
            </div>
            <div className="wb-task-list" role="group" aria-label="生成任务列表">
              {tasks.map((task) => {
                const selected = task.id === selectedTaskId
                return (
                  <button
                    key={task.id}
                    type="button"
                    className={`wb-task-row wb-task-pick${selected ? ' selected' : ''}`}
                    aria-pressed={selected}
                    onClick={() => onSelectTask(task.id)}
                    title={task.goal}
                  >
                    <span className="mono wb-task-id">{task.id}</span>
                    <span>{task.entry ? (ENTRY_LABEL[task.entry] ?? task.entry) : '—'}</span>
                    <span>
                      <span className={`badge ${taskStatusBadge(task.status)}`}>
                        {TASK_STATUS_LABEL[task.status] ?? task.status}
                      </span>
                    </span>
                    <span className="mono">{task.current_stage ?? '—'}</span>
                    <span className="wb-task-time">{fmtTime(task.created_at)}</span>
                    <span className="wb-task-time">{fmtTime(task.updated_at ?? task.created_at)}</span>
                  </button>
                )
              })}
            </div>
            {selectedTaskId && (
              <div className="wb-hint">
                已选中 <span className="mono">{selectedTaskId}</span>，已同步到步骤 1 的「关联任务 task_id」；
                <a className="wb-inline-link" href="#wb-sec-task">
                  查看任务详情 / 阶段产物
                </a>
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  )
}
