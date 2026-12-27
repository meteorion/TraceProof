import { useEffect, useMemo, useState } from 'react'

import { errorMessage } from '../api/client'
import { fetchCases } from '../api/library'
import type { CaseEntity } from '../api/library'
import { getTaskReport, listHumanTasks, listTasks } from '../api/report'
import type {
  HumanTaskListItem,
  RunReport,
  TaskListEntry,
  TaskReport,
} from '../api/report'
import {
  listApplications,
  listCredentials,
  listEnvironments,
  listSources,
} from '../api/projects'
import type {
  ApplicationOut,
  CredentialRefOut,
  EnvironmentOut,
  SourceSummary,
} from '../api/projects'
import { useProject } from '../context/ProjectContext'
import type { HealthState } from '../hooks/useHealth'
import '../styles/overview.css'

interface OverviewPageProps {
  route: string
  health: HealthState
  onRefresh: () => void
}

interface OverviewLoadFlags {
  cases: boolean
  tasks: boolean
  sources: boolean
  credentials: boolean
  applications: boolean
  environments: boolean
}

interface ProjectOverviewData {
  cases: CaseEntity[]
  /** 服务端 `total`：即使只加载了前若干页，也保留项目真实总数用于提示截断范围。 */
  casesTotal: number
  casesTruncated: boolean
  /** 最近任务报告中加载失败（非“无报告”）的数量；用于就绪检查如实标注。 */
  reportFailures: number
  load: OverviewLoadFlags
  tasks: TaskListEntry[]
  reports: { task: TaskListEntry; report: TaskReport }[]
  applications: ApplicationOut[]
  environments: EnvironmentOut[]
  sources: SourceSummary[]
  credentials: CredentialRefOut[]
}

const EMPTY_LOAD: OverviewLoadFlags = {
  cases: false,
  tasks: false,
  sources: false,
  credentials: false,
  applications: false,
  environments: false,
}

const EMPTY_DATA: ProjectOverviewData = {
  cases: [],
  casesTotal: 0,
  casesTruncated: false,
  reportFailures: 0,
  load: EMPTY_LOAD,
  tasks: [],
  reports: [],
  applications: [],
  environments: [],
  sources: [],
  credentials: [],
}

const PAGE_LIMIT = 200
const MAX_CASE_PAGES = 10
const RECENT_TASK_LIMIT = 5
const RECENT_RUN_LIMIT = 5
const HUMAN_TASK_LIMIT = 5

const OUTCOMES = ['pass', 'fail', 'cannot_verify', 'blocked', 'error'] as const
type OutcomeKey = (typeof OUTCOMES)[number]

const OUTCOME_LABEL: Record<OutcomeKey, string> = {
  pass: 'pass',
  fail: 'fail',
  cannot_verify: 'cannot_verify',
  blocked: 'blocked',
  error: 'error',
}

const OUTCOME_BADGE: Record<OutcomeKey, string> = {
  pass: 'b-pass',
  fail: 'b-fail',
  cannot_verify: 'b-cv',
  blocked: 'b-blocked',
  error: 'b-error',
}

const OUTCOME_METER: Record<OutcomeKey, string> = {
  pass: 'pass',
  fail: 'fail',
  cannot_verify: 'cv',
  blocked: 'blocked',
  error: 'error',
}

const RUN_STATUS_LABEL: Record<string, string> = {
  queued: '排队中',
  running: '运行中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
  canceled: '已取消',
}

const HEALTH_LABEL: Record<string, string> = {
  ok: '健康',
  degraded: '降级',
  unreachable: '不可达',
  unknown: '未检查',
}

const SOURCE_KIND_LABEL: Record<string, string> = {
  prd: 'PRD',
  dictation: '口述',
  upload: '上传',
  manual: '手动',
  url: 'URL',
}

const UNGROUPED_JOURNEY = '未分组'

const HUMAN_KIND_LABEL: Record<string, string> = {
  confirm_cards: '确认拆解卡',
  review_spec: '评审规格',
  confirm_verdict: '确认判定',
  triage: '分诊',
  assertion_diff: '断言差异',
  reconcile_review: '对账复核',
  to_draft: '转草稿',
  eval_review: '评测复核',
}

type ReadinessState = 'ready' | 'not-ready' | 'unchecked' | 'no-data'

const READINESS_LABEL: Record<ReadinessState, string> = {
  ready: '已就绪',
  'not-ready': '未就绪',
  unchecked: '未检查',
  'no-data': '暂无数据',
}

const READINESS_BADGE: Record<ReadinessState, string> = {
  ready: 'b-pass',
  'not-ready': 'b-cv',
  unchecked: 'b-draft',
  'no-data': 'b-draft',
}

const READINESS_ICON: Record<ReadinessState, { tone: 'ok' | 'warn' | 'idle'; glyph: string }> = {
  ready: { tone: 'ok', glyph: '✓' },
  'not-ready': { tone: 'warn', glyph: '!' },
  unchecked: { tone: 'idle', glyph: '·' },
  'no-data': { tone: 'idle', glyph: '–' },
}

interface ReadinessCheck {
  key: string
  label: string
  scope: string
  state: ReadinessState
  detail: string
  href: string
}

interface PendingHumanTasksState {
  status: 'idle' | 'loading' | 'ok' | 'error'
  tasks: HumanTaskListItem[]
  total: number | null
  error: string | null
}

const EMPTY_HUMAN_TASKS: PendingHumanTasksState = {
  status: 'idle',
  tasks: [],
  total: null,
  error: null,
}

function describeEnvironmentHealth(environment: EnvironmentOut): {
  label: string
  tone: 'ok' | 'warn' | 'idle'
} {
  // health_checked_at 为空说明从未真正执行过健康检查，不能展示为“健康”或“未检查”以外的状态。
  if (!environment.health_checked_at) return { label: '未检查', tone: 'idle' }
  const status = environment.health_status
  if (status === 'ok') return { label: '健康', tone: 'ok' }
  if (status === 'unknown') return { label: '未知', tone: 'warn' }
  return { label: HEALTH_LABEL[status] ?? status, tone: 'warn' }
}

function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function formatDuration(createdAt: string | null, endedAt: string | null): string {
  if (!createdAt || !endedAt) return '—'
  const start = new Date(createdAt).getTime()
  const end = new Date(endedAt).getTime()
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return '—'
  const ms = end - start
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`
  const minutes = Math.floor(ms / 60_000)
  const seconds = Math.round((ms % 60_000) / 1000)
  return `${minutes}m${String(seconds).padStart(2, '0')}s`
}

function formatCost(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `$${value.toFixed(2)}`
}

function countOf(record: Record<string, number> | undefined, key: string): number {
  const value = record?.[key]
  return typeof value === 'number' && Number.isFinite(value) ? value : 0
}

function normalizeOutcome(value: unknown): OutcomeKey | null {
  return typeof value === 'string' && (OUTCOMES as readonly string[]).includes(value)
    ? (value as OutcomeKey)
    : null
}

interface CaseLoadResult {
  items: CaseEntity[]
  total: number
  truncated: boolean
}

async function loadAllCases(projectId: string): Promise<CaseLoadResult> {
  const items: CaseEntity[] = []
  let total = 0
  for (let page = 0; page < MAX_CASE_PAGES; page += 1) {
    const response = await fetchCases({ project_id: projectId, limit: PAGE_LIMIT, offset: page * PAGE_LIMIT })
    total = response.total
    items.push(...response.items)
    if (response.items.length < PAGE_LIMIT || items.length >= response.total) break
  }
  return { items, total, truncated: items.length < total }
}

function sortTasks(tasks: TaskListEntry[]): TaskListEntry[] {
  return [...tasks].sort((a, b) => {
    const aTime = new Date(a.updated_at ?? a.created_at ?? 0).getTime()
    const bTime = new Date(b.updated_at ?? b.created_at ?? 0).getTime()
    return bTime - aTime
  })
}

export function OverviewPage({ health, onRefresh }: OverviewPageProps) {
  const { currentProject, status: projectStatus, error: projectError } = useProject()
  const [data, setData] = useState<ProjectOverviewData>(EMPTY_DATA)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [reloadTick, setReloadTick] = useState(0)
  const [humanTasks, setHumanTasks] = useState<PendingHumanTasksState>(EMPTY_HUMAN_TASKS)

  const projectId = currentProject?.id ?? null

  // 切换项目时先清空上一项目的数据，避免旧项目数字残留到新项目。
  useEffect(() => {
    setData(EMPTY_DATA)
    setHumanTasks(EMPTY_HUMAN_TASKS)
  }, [projectId])

  // 项目级待人工队列：独立请求，只取 pending，limit=5，total 才是 KPI 计数。
  useEffect(() => {
    if (!projectId) {
      setHumanTasks(EMPTY_HUMAN_TASKS)
      return
    }
    let cancelled = false
    const controller = new AbortController()
    setHumanTasks({ status: 'loading', tasks: [], total: null, error: null })
    void listHumanTasks(
      { project_id: projectId, status: 'pending', limit: HUMAN_TASK_LIMIT },
      { signal: controller.signal },
    )
      .then((response) => {
        if (cancelled) return
        setHumanTasks({
          status: 'ok',
          tasks: response.human_tasks,
          total:
            typeof response.total === 'number' && Number.isFinite(response.total)
              ? response.total
              : response.human_tasks.length,
          error: null,
        })
      })
      .catch((err: unknown) => {
        if (cancelled || controller.signal.aborted) return
        setHumanTasks({ status: 'error', tasks: [], total: null, error: errorMessage(err) })
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [projectId, reloadTick])

  useEffect(() => {
    if (!projectId) {
      setData(EMPTY_DATA)
      setLoading(false)
      setError(null)
      return
    }
    let cancelled = false
    setLoading(true)
    setError(null)

    const run = async () => {
      const warnings: string[] = []
      const casesPromise = loadAllCases(projectId)
      const tasksPromise = listTasks({ project_id: projectId, limit: 200 })
      const applicationsPromise = listApplications(projectId)
      const sourcesPromise = listSources(projectId)
      const credentialsPromise = listCredentials(projectId)

      const [casesRes, tasksRes, appsRes, sourcesRes, credsRes] = await Promise.allSettled([
        casesPromise,
        tasksPromise,
        applicationsPromise,
        sourcesPromise,
        credentialsPromise,
      ])

      if (casesRes.status === 'rejected') warnings.push(`用例统计加载失败：${errorMessage(casesRes.reason)}`)
      if (tasksRes.status === 'rejected') warnings.push(`任务列表加载失败：${errorMessage(tasksRes.reason)}`)
      if (appsRes.status === 'rejected') warnings.push(`应用列表加载失败：${errorMessage(appsRes.reason)}`)
      if (sourcesRes.status === 'rejected') warnings.push(`数据源加载失败：${errorMessage(sourcesRes.reason)}`)
      if (credsRes.status === 'rejected') warnings.push(`密钥引用加载失败：${errorMessage(credsRes.reason)}`)

      const cases = casesRes.status === 'fulfilled' ? casesRes.value : null
      const allTasks = tasksRes.status === 'fulfilled' ? tasksRes.value.tasks : []
      const tasks = sortTasks(allTasks.filter((task) => !projectId || task.project_id === projectId))
      const applications = appsRes.status === 'fulfilled' ? appsRes.value.items : []

      const environmentLists = await Promise.allSettled(
        applications.map((application) => listEnvironments(application.id)),
      )
      const environments: EnvironmentOut[] = []
      for (const result of environmentLists) {
        if (result.status === 'fulfilled') environments.push(...result.value.items)
        else warnings.push(`环境列表加载失败：${errorMessage(result.reason)}`)
      }
      const applicationsLoaded = appsRes.status === 'fulfilled'
      const environmentsLoaded =
        applicationsLoaded && environmentLists.every((result) => result.status === 'fulfilled')

      const recentTasks = tasks.slice(0, RECENT_TASK_LIMIT)
      const reportResults = await Promise.allSettled(
        recentTasks.map((task) => getTaskReport(task.id)),
      )
      const reports: { task: TaskListEntry; report: TaskReport }[] = []
      let reportFailures = 0
      reportResults.forEach((result, index) => {
        if (result.status === 'fulfilled') reports.push({ task: recentTasks[index], report: result.value })
        else reportFailures += 1
      })

      if (cancelled) return
      setData({
        cases: cases?.items ?? [],
        casesTotal: cases?.total ?? 0,
        casesTruncated: cases?.truncated ?? false,
        reportFailures,
        load: {
          cases: cases !== null,
          tasks: tasksRes.status === 'fulfilled',
          sources: sourcesRes.status === 'fulfilled',
          credentials: credsRes.status === 'fulfilled',
          applications: applicationsLoaded,
          environments: environmentsLoaded,
        },
        tasks,
        reports,
        applications,
        environments,
        sources: sourcesRes.status === 'fulfilled' ? sourcesRes.value.items : [],
        credentials: credsRes.status === 'fulfilled' ? credsRes.value.items : [],
      })
      setError(warnings.length ? warnings.join('；') : null)
      setLoading(false)
    }

    void run().catch((err: unknown) => {
      if (cancelled) return
      setError(errorMessage(err))
      setLoading(false)
    })

    return () => {
      cancelled = true
    }
  }, [projectId, reloadTick])

  const caseCounts = useMemo(() => {
    const counts: Record<string, number> = { active: 0, draft: 0, reviewed: 0, deprecated: 0 }
    for (const item of data.cases) {
      counts[item.status] = (counts[item.status] ?? 0) + 1
    }
    return {
      total: data.cases.length,
      active: counts.active ?? 0,
      draft: counts.draft ?? 0,
      reviewed: counts.reviewed ?? 0,
      deprecated: counts.deprecated ?? 0,
    }
  }, [data.cases])

  const latestReport = useMemo(() => {
    let latest: { task: TaskListEntry; report: TaskReport } | null = null
    let latestTime = -1
    for (const entry of data.reports) {
      for (const run of entry.report.runs) {
        const time = new Date(run.ended_at ?? run.created_at ?? 0).getTime()
        if (Number.isFinite(time) && time > latestTime) {
          latestTime = time
          latest = entry
        }
      }
    }
    return latest ?? data.reports[0] ?? null
  }, [data.reports])

  const latestReportSummary = latestReport?.report.summary ?? null

  const passRate = useMemo(() => {
    if (!latestReportSummary) return null
    const direct = latestReportSummary.effective_pass_rate
    if (typeof direct === 'number' && Number.isFinite(direct)) return direct
    const byOutcome = latestReportSummary.by_outcome ?? {}
    const total = OUTCOMES.reduce((sum, outcome) => sum + countOf(byOutcome, outcome), 0)
    if (!total) return null
    return countOf(byOutcome, 'pass') / total
  }, [latestReportSummary])

  const outcomeCounts = latestReportSummary?.by_outcome ?? {}
  const outcomeTotal = OUTCOMES.reduce((sum, outcome) => sum + countOf(outcomeCounts, outcome), 0)

  const assertionEvidence = latestReportSummary?.assertion_evidence ?? null

  const latestRuns = useMemo(() => {
    const rows: { taskId: string; run: RunReport }[] = []
    for (const entry of data.reports) {
      for (const run of entry.report.runs) rows.push({ taskId: entry.task.id, run })
    }
    rows.sort((a, b) => {
      const aTime = new Date(a.run.ended_at ?? a.run.created_at ?? 0).getTime()
      const bTime = new Date(b.run.ended_at ?? b.run.created_at ?? 0).getTime()
      return bTime - aTime
    })
    return rows.slice(0, RECENT_RUN_LIMIT)
  }, [data.reports])

  const pendingIssues = useMemo(() => {
    const issues = latestReport?.report.issues ?? []
    return issues.filter((issue) => issue.outcome !== 'pass').slice(0, 5)
  }, [latestReport])

  const issuesByCase = useMemo(() => {
    const map = new Map<string, OutcomeKey>()
    for (const issue of latestReport?.report.issues ?? []) {
      const outcome = normalizeOutcome(issue.outcome)
      if (!outcome) continue
      if (!map.has(issue.case_id)) map.set(issue.case_id, outcome)
    }
    return map
  }, [latestReport])

  const journeys = useMemo(() => {
    const groups = new Map<string, CaseEntity[]>()
    for (const item of data.cases) {
      const journey = item.journey?.trim() || UNGROUPED_JOURNEY
      const list = groups.get(journey)
      if (list) list.push(item)
      else groups.set(journey, [item])
    }
    const hasVerdicts = Boolean(latestReport && (latestReport.report.issues.length || latestReport.report.runs.length))
    return [...groups.entries()]
      .map(([name, cases]) => {
        const counts: Partial<Record<OutcomeKey, number>> = {}
        let issueCount = 0
        for (const item of cases) {
          const outcome = issuesByCase.get(item.id)
          if (!outcome) continue
          counts[outcome] = (counts[outcome] ?? 0) + 1
          issueCount += 1
        }
        const passCount = hasVerdicts ? Math.max(0, cases.length - issueCount) : 0
        const total = passCount + issueCount
        const tone: 'fail' | 'cv' | 'pass' | 'idle' = !hasVerdicts
          ? 'idle'
          : (counts.fail ?? 0) + (counts.error ?? 0) + (counts.blocked ?? 0) > 0
            ? 'fail'
            : (counts.cannot_verify ?? 0) > 0
              ? 'cv'
              : issueCount > 0
                ? 'fail'
                : 'pass'
        return { name, cases: cases.length, counts, passCount, total, tone, hasVerdicts }
      })
      .sort((a, b) => b.cases - a.cases)
  }, [data.cases, issuesByCase, latestReport])

  const environments = data.environments
  const primaryEnv = environments[0] ?? null
  const projectName = currentProject?.name ?? '未选择项目'
  const latestRun = latestRuns[0]?.run ?? null

  const headerSub = [
    projectName,
    primaryEnv ? primaryEnv.name : '未配置环境',
    latestRun ? `最近运行 ${formatDateTime(latestRun.ended_at ?? latestRun.created_at)}` : '暂无运行',
  ].join(' · ')

  const reportHref = latestReport ? `#/report?task=${encodeURIComponent(latestReport.task.id)}` : '#/report'

  const sourceKinds = useMemo(() => {
    const counts = new Map<string, number>()
    for (const source of data.sources) counts.set(source.kind, (counts.get(source.kind) ?? 0) + 1)
    return [...counts.entries()]
  }, [data.sources])

  const hasProject = Boolean(currentProject)

  const sourceKindSummary = sourceKinds
    .map(([kind, count]) => `${SOURCE_KIND_LABEL[kind] ?? kind} ${count}`)
    .join(' / ')
  const anchorTotal = data.sources.reduce((sum, source) => sum + (source.anchor_count ?? 0), 0)
  const checkedEnvironments = environments.filter((environment) => Boolean(environment.health_checked_at))
  const unhealthyEnvironments = checkedEnvironments.filter(
    (environment) => environment.health_status !== 'ok',
  )
  const uncheckedEnvironmentCount = environments.length - checkedEnvironments.length
  const pendingHumanTotal = humanTasks.status === 'ok' ? humanTasks.total : null

  const readinessChecks: ReadinessCheck[] = [
    {
      key: 'control-plane',
      label: '控制面连接',
      scope: '平台级',
      state:
        health.status === 'online'
          ? 'ready'
          : health.status === 'checking'
            ? 'unchecked'
            : 'not-ready',
      detail:
        health.status === 'online'
          ? `控制进程在线${health.health?.version ? ` · v${health.health.version}` : ''}`
          : health.status === 'checking'
            ? '正在检查控制进程健康状态…'
            : health.error
              ? `控制进程不可达：${health.error}`
              : '控制进程不可达',
      href: '#/overview',
    },
  ]

  if (!projectId) {
    readinessChecks.push({
      key: 'project-config',
      label: '项目与应用配置',
      scope: '项目级',
      state: 'no-data',
      detail: '尚未创建或选择项目',
      href: '#/sources',
    })
  } else if (loading && !data.load.applications) {
    readinessChecks.push({
      key: 'project-config',
      label: '项目与应用配置',
      scope: '项目级',
      state: 'unchecked',
      detail: '正在加载应用与环境配置…',
      href: '#/sources',
    })
  } else if (!data.load.applications) {
    readinessChecks.push({
      key: 'project-config',
      label: '项目与应用配置',
      scope: '项目级',
      state: 'unchecked',
      detail: '应用列表加载失败，暂无法确认项目配置',
      href: '#/sources',
    })
  } else if (data.applications.length === 0) {
    readinessChecks.push({
      key: 'project-config',
      label: '项目与应用配置',
      scope: '项目级',
      state: 'not-ready',
      detail: '当前项目尚未创建应用',
      href: '#/sources',
    })
  } else if (loading && !data.load.environments) {
    readinessChecks.push({
      key: 'project-config',
      label: '项目与应用配置',
      scope: '项目级',
      state: 'unchecked',
      detail: `已配置 ${data.applications.length} 个应用；正在加载环境…`,
      href: '#/sources',
    })
  } else if (!data.load.environments) {
    readinessChecks.push({
      key: 'project-config',
      label: '项目与应用配置',
      scope: '项目级',
      state: 'unchecked',
      detail: `已配置 ${data.applications.length} 个应用；环境列表加载失败`,
      href: '#/sources',
    })
  } else if (environments.length === 0) {
    readinessChecks.push({
      key: 'project-config',
      label: '项目与应用配置',
      scope: '项目级',
      state: 'not-ready',
      detail: `已配置 ${data.applications.length} 个应用，但尚未配置应用环境`,
      href: '#/sources',
    })
  } else {
    readinessChecks.push({
      key: 'project-config',
      label: '项目与应用配置',
      scope: '项目级',
      state: 'ready',
      detail: `已配置 ${data.applications.length} 个应用 · ${environments.length} 个环境`,
      href: '#/sources',
    })
  }

  if (!projectId) {
    readinessChecks.push({
      key: 'environment-health',
      label: '环境连通性检查',
      scope: '环境级',
      state: 'no-data',
      detail: '尚未创建或选择项目',
      href: '#/sources',
    })
  } else if (loading && !data.load.environments) {
    readinessChecks.push({
      key: 'environment-health',
      label: '环境连通性检查',
      scope: '环境级',
      state: 'unchecked',
      detail: '正在加载环境…',
      href: '#/sources',
    })
  } else if (!data.load.environments) {
    readinessChecks.push({
      key: 'environment-health',
      label: '环境连通性检查',
      scope: '环境级',
      state: 'unchecked',
      detail: '环境列表加载失败，连通性状态未知',
      href: '#/sources',
    })
  } else if (environments.length === 0) {
    readinessChecks.push({
      key: 'environment-health',
      label: '环境连通性检查',
      scope: '环境级',
      state: 'no-data',
      detail: '尚未配置应用环境，无法检查连通性',
      href: '#/sources',
    })
  } else if (unhealthyEnvironments.length > 0) {
    const names = unhealthyEnvironments
      .slice(0, 3)
      .map((environment) => `${environment.name}（${describeEnvironmentHealth(environment).label}）`)
      .join('、')
    readinessChecks.push({
      key: 'environment-health',
      label: '环境连通性检查',
      scope: '环境级',
      state: 'not-ready',
      detail: `${unhealthyEnvironments.length} 个环境异常：${names}${
        unhealthyEnvironments.length > 3 ? ' 等' : ''
      }${
        uncheckedEnvironmentCount > 0 ? `；另有 ${uncheckedEnvironmentCount} 个未检查` : ''
      }`,
      href: '#/sources',
    })
  } else if (checkedEnvironments.length === 0) {
    readinessChecks.push({
      key: 'environment-health',
      label: '环境连通性检查',
      scope: '环境级',
      state: 'unchecked',
      detail: `${environments.length} 个环境均未执行健康检查（health_checked_at 为空）`,
      href: '#/sources',
    })
  } else if (uncheckedEnvironmentCount > 0) {
    readinessChecks.push({
      key: 'environment-health',
      label: '环境连通性检查',
      scope: '环境级',
      state: 'unchecked',
      detail: `${checkedEnvironments.length} 个环境已检查且健康 · ${uncheckedEnvironmentCount} 个未检查`,
      href: '#/sources',
    })
  } else {
    readinessChecks.push({
      key: 'environment-health',
      label: '环境连通性检查',
      scope: '环境级',
      state: 'ready',
      detail: `${environments.length} 个环境最近一次健康检查均为健康`,
      href: '#/sources',
    })
  }

  if (!projectId) {
    readinessChecks.push({
      key: 'sources',
      label: '数据源文档',
      scope: '项目级',
      state: 'no-data',
      detail: '尚未创建或选择项目',
      href: '#/sources',
    })
  } else if (loading && !data.load.sources) {
    readinessChecks.push({
      key: 'sources',
      label: '数据源文档',
      scope: '项目级',
      state: 'unchecked',
      detail: '正在加载数据源…',
      href: '#/sources',
    })
  } else if (!data.load.sources) {
    readinessChecks.push({
      key: 'sources',
      label: '数据源文档',
      scope: '项目级',
      state: 'unchecked',
      detail: '数据源列表加载失败，暂无法确认来源',
      href: '#/sources',
    })
  } else if (data.sources.length === 0) {
    readinessChecks.push({
      key: 'sources',
      label: '数据源文档',
      scope: '项目级',
      state: 'not-ready',
      detail: '尚未配置数据源文档',
      href: '#/sources',
    })
  } else {
    readinessChecks.push({
      key: 'sources',
      label: '数据源文档',
      scope: '项目级',
      state: 'ready',
      detail: `已存储 ${data.sources.length} 个来源文档${
        sourceKindSummary ? `（${sourceKindSummary}）` : ''
      }`,
      href: '#/sources',
    })
  }

  if (!projectId) {
    readinessChecks.push({
      key: 'cases',
      label: '基线用例',
      scope: '项目级',
      state: 'no-data',
      detail: '尚未创建或选择项目',
      href: '#/library',
    })
  } else if (loading && !data.load.cases) {
    readinessChecks.push({
      key: 'cases',
      label: '基线用例',
      scope: '项目级',
      state: 'unchecked',
      detail: '正在加载用例…',
      href: '#/library',
    })
  } else if (!data.load.cases) {
    readinessChecks.push({
      key: 'cases',
      label: '基线用例',
      scope: '项目级',
      state: 'unchecked',
      detail: '用例列表加载失败，暂无法确认 active 用例',
      href: '#/library',
    })
  } else if (caseCounts.active > 0) {
    readinessChecks.push({
      key: 'cases',
      label: '基线用例',
      scope: '项目级',
      state: 'ready',
      detail: data.casesTruncated
        ? `已加载 ${caseCounts.total} / 共 ${data.casesTotal} 条（仅取前 ${MAX_CASE_PAGES} 页）· 其中 active ${caseCounts.active} 条`
        : `active ${caseCounts.active} 条 · 共 ${data.casesTotal} 条`,
      href: '#/library',
    })
  } else if (data.casesTruncated) {
    readinessChecks.push({
      key: 'cases',
      label: '基线用例',
      scope: '项目级',
      state: 'unchecked',
      detail: `已加载 ${caseCounts.total} / 共 ${data.casesTotal} 条（仅取前 ${MAX_CASE_PAGES} 页），未加载范围可能有 active 用例`,
      href: '#/library',
    })
  } else {
    readinessChecks.push({
      key: 'cases',
      label: '基线用例',
      scope: '项目级',
      state: 'not-ready',
      detail: `当前项目暂无 active 用例（共 ${data.casesTotal} 条）`,
      href: '#/library',
    })
  }

  if (!projectId) {
    readinessChecks.push({
      key: 'latest-report',
      label: '最近报告',
      scope: `任务级 · 最近 ${RECENT_TASK_LIMIT} 个任务`,
      state: 'no-data',
      detail: '尚未创建或选择项目',
      href: '#/report',
    })
  } else if (loading && !data.load.tasks) {
    readinessChecks.push({
      key: 'latest-report',
      label: '最近报告',
      scope: `任务级 · 最近 ${RECENT_TASK_LIMIT} 个任务`,
      state: 'unchecked',
      detail: '正在加载任务与报告…',
      href: '#/report',
    })
  } else if (!data.load.tasks) {
    readinessChecks.push({
      key: 'latest-report',
      label: '最近报告',
      scope: `任务级 · 最近 ${RECENT_TASK_LIMIT} 个任务`,
      state: 'unchecked',
      detail: '任务列表加载失败，暂无法确认最近报告',
      href: '#/report',
    })
  } else if (latestReport) {
    readinessChecks.push({
      key: 'latest-report',
      label: '最近报告',
      scope: `任务级 · 最近 ${RECENT_TASK_LIMIT} 个任务`,
      state: 'ready',
      detail: `任务 ${latestReport.task.id} 的报告${
        latestReport.report.generated_at
          ? ` · 生成于 ${formatDateTime(latestReport.report.generated_at)}`
          : ''
      }${
        data.reportFailures > 0
          ? `（另有 ${data.reportFailures} 个最近任务报告加载失败）`
          : ''
      }`,
      href: `#/report?task=${encodeURIComponent(latestReport.task.id)}`,
    })
  } else if (data.reportFailures > 0) {
    readinessChecks.push({
      key: 'latest-report',
      label: '最近报告',
      scope: `任务级 · 最近 ${RECENT_TASK_LIMIT} 个任务`,
      state: 'unchecked',
      detail: `已检查最近 ${Math.min(data.tasks.length, RECENT_TASK_LIMIT)} 个任务，其中 ${data.reportFailures} 个报告加载失败，暂无法确认最近报告`,
      href: '#/report',
    })
  } else if (data.tasks.length === 0) {
    readinessChecks.push({
      key: 'latest-report',
      label: '最近报告',
      scope: `任务级 · 最近 ${RECENT_TASK_LIMIT} 个任务`,
      state: 'not-ready',
      detail: '当前项目暂无任务，尚无报告',
      href: '#/report',
    })
  } else {
    readinessChecks.push({
      key: 'latest-report',
      label: '最近报告',
      scope: `任务级 · 最近 ${RECENT_TASK_LIMIT} 个任务`,
      state: 'not-ready',
      detail: `已检查最近 ${Math.min(data.tasks.length, RECENT_TASK_LIMIT)} 个任务（共 ${data.tasks.length} 个），均未生成报告`,
      href: '#/report',
    })
  }

  return (
    <div className="overview-page">
      <header className="page-head">
        <div>
          <h1 className="page-title">项目总览</h1>
          <p className="page-sub">{headerSub}</p>
        </div>
        <div className="head-actions">
          <a className="btn sm" href={reportHref}>
            查看上次报告
          </a>
          <button
            type="button"
            className="btn sm"
            onClick={() => {
              setReloadTick((value) => value + 1)
              onRefresh()
            }}
            disabled={loading}
          >
            {loading ? '刷新中…' : '刷新'}
          </button>
        </div>
      </header>

      {!hasProject && projectStatus === 'ready' && (
        <div className="ov-warn-box" role="status">尚未创建项目。可在左侧项目切换器中新建项目后查看总览。</div>
      )}
      {projectStatus === 'error' && projectError && (
        <div className="ov-warn-box" role="alert">项目列表加载失败：{projectError}</div>
      )}
      {health.status === 'offline' && (
        <div className="ov-warn-box" role="alert">
          控制进程不可达：{health.error ?? '请检查服务状态'}
          <button type="button" className="linkbtn" onClick={onRefresh}>
            重新检查
          </button>
        </div>
      )}
      {error && (
        <div className="ov-warn-box" role="alert">
          {error}
          <button type="button" className="linkbtn" onClick={() => setReloadTick((value) => value + 1)}>
            重试
          </button>
        </div>
      )}

      <div className="grid g4">
        <div className="kpi">
          <div className="kpi-label">基线用例</div>
          <div className="kpi-value">
            {data.load.cases ? (
              <>
                {caseCounts.active} <small>active</small>
              </>
            ) : (
              '—'
            )}
          </div>
          <div className="kpi-note">
            {!data.load.cases ? (
              loading ? (
                '正在加载用例…'
              ) : (
                '用例列表加载失败，暂无法统计 active 用例'
              )
            ) : data.casesTruncated ? (
              <>
                已加载 {caseCounts.total} / 共 {data.casesTotal} 条（仅前 {MAX_CASE_PAGES} 页）· active{' '}
                {caseCounts.active}
              </>
            ) : (
              <>
                共 {caseCounts.total} 条 · draft {caseCounts.draft} / reviewed {caseCounts.reviewed} /
                deprecated {caseCounts.deprecated}
              </>
            )}
          </div>
        </div>

        <div className="kpi">
          <div className="kpi-label">有效通过率</div>
          <div className="kpi-value">
            {passRate === null ? '—' : (passRate * 100).toFixed(1)}
            {passRate !== null && <small>%</small>}
          </div>
          <div className="kpi-note">
            {latestReportSummary && outcomeTotal > 0 ? (
              <>
                {OUTCOMES.map((outcome) => `${countOf(outcomeCounts, outcome)} ${outcome}`).join(' / ')}
                <br />
                口径：pass ÷ (pass + fail + cannot_verify + blocked + error)
              </>
            ) : !data.load.tasks ? (
              '任务列表加载失败，暂无报告判定数据'
            ) : data.reportFailures > 0 ? (
              `最近 ${Math.min(data.tasks.length, RECENT_TASK_LIMIT)} 个任务中 ${data.reportFailures} 个报告加载失败，暂无报告判定数据`
            ) : (
              '暂无报告判定数据 · 产生运行并生成报告后显示'
            )}
          </div>
        </div>

        <div className="kpi">
          <div className="kpi-label">断言级证据完整率</div>
          <div className="kpi-value">
            {assertionEvidence?.rate === null || assertionEvidence?.rate === undefined
              ? '—'
              : (assertionEvidence.rate * 100).toFixed(1)}
            {assertionEvidence?.rate !== null && assertionEvidence?.rate !== undefined && <small>%</small>}
          </div>
          <div className="kpi-note">
            {assertionEvidence ? (
              <>
                <span className="ov-up">
                  {assertionEvidence.satisfied} / {assertionEvidence.required}
                </span>{' '}
                项断言所需证据 · 缺证{' '}
                {Math.max(0, assertionEvidence.required - assertionEvidence.satisfied)} 条 → cannot_verify
              </>
            ) : (
              !data.load.tasks
                ? '任务列表加载失败，暂无法显示断言级证据统计'
                : data.reportFailures > 0
                  ? `最近 ${Math.min(data.tasks.length, RECENT_TASK_LIMIT)} 个任务中 ${data.reportFailures} 个报告加载失败，暂无法显示断言级证据统计`
                  : latestReportSummary
                    ? '后端未返回断言级证据统计'
                    : '暂无报告数据 · 产生运行并生成报告后显示'
            )}
          </div>
        </div>

        <div className="kpi">
          <div className="kpi-label">待人工任务（本项目）</div>
          <div className="kpi-value">
            {pendingHumanTotal !== null ? pendingHumanTotal : '—'}
            {pendingHumanTotal !== null && <small>待处理</small>}
          </div>
          <div className="kpi-note">
            {!projectId
              ? '未选择项目'
              : humanTasks.status === 'error'
                ? `待人工任务加载失败：${humanTasks.error ?? '未知错误'}`
                : humanTasks.status === 'loading' || humanTasks.status === 'idle'
                  ? '正在加载本项目 pending 人工任务…'
                  : `项目级 status=pending 计数（列表仅取前 ${HUMAN_TASK_LIMIT} 条）· 无确认/否决操作`}
          </div>
        </div>
      </div>

      <div className="grid g-2-1 mt">
        <div className="stack">
          <section className="card" aria-labelledby="ov-journey-title">
            <div className="card-h">
              <div>
                <h2 className="card-title" id="ov-journey-title">
                  核心旅程状态
                </h2>
                <p className="card-sub">
                  {latestReport
                    ? `按旅程聚合最近一次报告（${latestReport.task.id}）`
                    : '按旅程聚合用例；产生运行后显示判定分布'}
                </p>
              </div>
              <span className="more">
                共 {journeys.length} 条旅程 · {caseCounts.total} 条用例
              </span>
            </div>
            <div className="card-b flush">
              {journeys.length === 0 ? (
                <div className="ov-empty" role="status">
                  {loading ? '正在加载用例…' : hasProject ? '当前项目暂无带旅程的用例。' : '请先选择项目。'}
                </div>
              ) : (
                <table className="ov-tbl">
                  <thead>
                    <tr>
                      <th>核心旅程</th>
                      <th className="num">用例</th>
                      <th>判定分布</th>
                      <th>最近判定</th>
                      <th>状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {journeys.map((journey) => (
                      <tr key={journey.name}>
                        <td className="ttl">
                          {journey.name === UNGROUPED_JOURNEY ? (
                            journey.name
                          ) : (
                            <a
                              className="ov-journey-link"
                              href={`#/library?journey=${encodeURIComponent(journey.name)}`}
                              title={`在用例库查看旅程「${journey.name}」的用例`}
                            >
                              {journey.name}
                            </a>
                          )}
                        </td>
                        <td className="num">{journey.cases}</td>
                        <td style={{ minWidth: 150 }}>
                          {journey.hasVerdicts && journey.total > 0 ? (
                            <div className="ov-meter" aria-hidden="true">
                              {OUTCOMES.map((outcome) => {
                                const count =
                                  outcome === 'pass'
                                    ? journey.passCount
                                    : (journey.counts[outcome] ?? 0)
                                if (!count) return null
                                return (
                                  <i
                                    key={outcome}
                                    className={`ov-m-${OUTCOME_METER[outcome]}`}
                                    style={{ width: `${(count / journey.total) * 100}%` }}
                                  />
                                )
                              })}
                            </div>
                          ) : (
                            <span className="ov-muted">暂无判定</span>
                          )}
                        </td>
                        <td>
                          {journey.hasVerdicts ? (
                            <span className="ov-badge-row">
                              {OUTCOMES.map((outcome) => {
                                if (outcome === 'pass') return null
                                const count = journey.counts[outcome] ?? 0
                                if (!count) return null
                                return (
                                  <span key={outcome} className={`badge ${OUTCOME_BADGE[outcome]}`}>
                                    {outcome === 'cannot_verify' ? 'cv' : outcome} {count}
                                  </span>
                                )
                              })}
                              {journey.tone === 'pass' && <span className="badge b-pass">全部通过</span>}
                            </span>
                          ) : (
                            <span className="ov-muted">未运行</span>
                          )}
                        </td>
                        <td>
                          {journey.tone === 'pass' && <span className="badge b-pass">正常</span>}
                          {journey.tone === 'fail' && <span className="badge b-fail">需处理</span>}
                          {journey.tone === 'cv' && <span className="badge b-cv">待确认</span>}
                          {journey.tone === 'idle' && <span className="badge b-draft">未运行</span>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
            <div className="card-b ov-legend-wrap">
              <div className="ov-legend">
                <span>
                  <i className="ov-lg-pass" />
                  pass
                </span>
                <span>
                  <i className="ov-lg-fail" />
                  fail
                </span>
                <span>
                  <i className="ov-lg-cv" />
                  cannot_verify
                </span>
                <span>
                  <i className="ov-lg-blocked" />
                  blocked
                </span>
                <span>
                  <i className="ov-lg-error" />
                  error
                </span>
              </div>
            </div>
          </section>

          <section className="card mt" aria-labelledby="ov-runs-title">
            <div className="card-h">
              <h2 className="card-title" id="ov-runs-title">
                最近运行
              </h2>
              <span className="more">来自任务报告 · 最近 {RECENT_TASK_LIMIT} 个任务</span>
            </div>
            <div className="card-b flush">
              {latestRuns.length === 0 ? (
                <div className="ov-empty" role="status">
                  {loading ? '正在加载运行…' : '最近任务暂无运行记录。'}
                </div>
              ) : (
                <table className="ov-tbl">
                  <thead>
                    <tr>
                      <th>运行</th>
                      <th>类型</th>
                      <th>触发</th>
                      <th>结果</th>
                      <th className="num">耗时</th>
                      <th className="num">成本</th>
                    </tr>
                  </thead>
                  <tbody>
                    {latestRuns.map(({ taskId, run }) => {
                      const outcome = normalizeOutcome(run.verdict?.outcome)
                      return (
                        <tr
                          key={run.run_id}
                          className="click"
                          role="link"
                          tabIndex={0}
                          onClick={() => {
                            window.location.hash = `#/report?task=${encodeURIComponent(taskId)}&run=${encodeURIComponent(run.run_id)}`
                          }}
                          onKeyDown={(event) => {
                            if (event.key !== 'Enter' && event.key !== ' ') return
                            event.preventDefault()
                            window.location.hash = `#/report?task=${encodeURIComponent(taskId)}&run=${encodeURIComponent(run.run_id)}`
                          }}
                        >
                          <td className="id">{run.run_id}</td>
                          <td>{taskLabel(taskId)}</td>
                          <td>
                            <span className="ov-muted" title="当前报告接口未提供触发来源字段">
                              —
                            </span>
                          </td>
                          <td>
                            {outcome ? (
                              <span className={`badge ${OUTCOME_BADGE[outcome]}`}>
                                {OUTCOME_LABEL[outcome]}
                              </span>
                            ) : (
                              <span className="badge b-draft">
                                {RUN_STATUS_LABEL[run.status] ?? run.status}
                              </span>
                            )}
                          </td>
                          <td className="num">
                            {formatDuration(run.created_at, run.ended_at)}
                          </td>
                          <td className="num">{formatCost(run.cost_usd)}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              )}
            </div>
          </section>
        </div>

        <div className="stack">
          <section className="card" aria-labelledby="ov-sources-title">
            <div className="card-h">
              <h2 className="card-title" id="ov-sources-title">
                数据源概览
              </h2>
              <a className="more" href="#/sources">
                配置 →
              </a>
            </div>
            <div className="card-b ov-card-b">
              {!data.load.sources || !data.load.credentials ? (
                loading ? (
                  <div className="ov-empty">正在加载数据源…</div>
                ) : (
                  <div className="ov-empty">数据源或密钥引用加载失败，暂无法显示计数。</div>
                )
              ) : data.sources.length === 0 && data.credentials.length === 0 ? (
                <div className="ov-empty">当前项目尚未配置数据源。</div>
              ) : (
                <>
                  {sourceKinds.map(([kind, count]) => (
                    <div className="ov-lrow" key={kind}>
                      <span className="name">{SOURCE_KIND_LABEL[kind] ?? kind}</span>
                      <span className="meta">{count} 个来源文档</span>
                    </div>
                  ))}
                  <div className="ov-lrow">
                    <span className="name">密钥引用</span>
                    <span className="meta">{data.credentials.length} 个 · 只写不读</span>
                  </div>
                  <div className="ov-lrow">
                    <span className="name">解析锚点</span>
                    <span className="meta">{anchorTotal} 个</span>
                  </div>
                </>
              )}
              <p className="ov-note">
                PRD、口述、上传、手动与 URL 来源均为已存储文档；当前没有独立的来源连通性探测，
                以上仅为配置与内容计数，不代表来源“健康”。
              </p>
            </div>
          </section>

          <section className="card mt" aria-labelledby="ov-human-title">
            <div className="card-h">
              <div>
                <h2 className="card-title" id="ov-human-title">
                  待人工任务
                </h2>
                <p className="card-sub">本项目 · pending · 只读直达报告</p>
              </div>
              <span className="more">
                {pendingHumanTotal !== null ? `共 ${pendingHumanTotal} 条` : '—'}
              </span>
            </div>
            <div className="card-b ov-card-b" style={{ paddingTop: 6 }}>
              {!projectId ? (
                <div className="ov-empty">请先选择项目。</div>
              ) : humanTasks.status === 'error' ? (
                <div className="ov-warn-box" role="alert">
                  待人工任务加载失败：{humanTasks.error ?? '未知错误'}
                  <button
                    type="button"
                    className="linkbtn"
                    onClick={() => setReloadTick((value) => value + 1)}
                  >
                    重试
                  </button>
                </div>
              ) : humanTasks.status === 'loading' || humanTasks.status === 'idle' ? (
                <div className="ov-empty" role="status">正在加载待人工任务…</div>
              ) : humanTasks.tasks.length === 0 ? (
                <div className="ov-empty">当前项目没有 pending 待人工任务。</div>
              ) : (
                humanTasks.tasks.slice(0, HUMAN_TASK_LIMIT).map((task) => (
                  <a
                    key={task.id}
                    className="ov-mini"
                    href={`#/report?task=${encodeURIComponent(task.task_id)}&human=${encodeURIComponent(task.id)}`}
                  >
                    <span className="badge b-cv">待处理</span>
                    <span className="ov-mini-body">
                      <span className="ov-mini-t">{task.title || task.id}</span>
                      <span className="ov-mini-s">
                        {task.id} · 任务 {task.task_id} ·{' '}
                        {HUMAN_KIND_LABEL[task.kind] ?? task.kind} · {formatDateTime(task.created_at)}
                      </span>
                    </span>
                  </a>
                ))
              )}
              {humanTasks.status === 'ok' &&
                pendingHumanTotal !== null &&
                pendingHumanTotal > humanTasks.tasks.length && (
                  <p className="ov-note">
                    仅显示前 {humanTasks.tasks.length} 条；共 {pendingHumanTotal} 条 pending 待人工任务。
                  </p>
                )}
            </div>
          </section>

          <section className="card mt" aria-labelledby="ov-ready-title">
            <div className="card-h">
              <h2 className="card-title" id="ov-ready-title">
                项目就绪检查
              </h2>
              <span className="more">{primaryEnv ? primaryEnv.name : '未配置环境'}</span>
            </div>
            <div className="card-b ov-card-b">
              {readinessChecks.map((check) => {
                const icon = READINESS_ICON[check.state]
                return (
                  <a className="ov-check" href={check.href} key={check.key}>
                    <span className={`ov-ico ov-ico-${icon.tone}`} aria-hidden="true">
                      {icon.glyph}
                    </span>
                    <span className="ov-check-body">
                      <span className="ov-check-title">
                        {check.label}
                        <span className="ov-scope">{check.scope}</span>
                      </span>
                      <span className="ov-check-detail">{check.detail}</span>
                    </span>
                    <span className={`badge ${READINESS_BADGE[check.state]}`}>
                      {READINESS_LABEL[check.state]}
                    </span>
                  </a>
                )
              })}
              <h3 className="ov-subhead">环境连通性（逐环境最近一次检查）</h3>
              {environments.length === 0 ? (
                <div className="ov-empty">
                  {!data.load.environments && loading
                    ? '正在加载环境…'
                    : !projectId
                      ? '请先选择项目。'
                      : !data.load.applications
                        ? '应用列表加载失败，暂无法显示环境。'
                        : !data.load.environments
                          ? '环境列表加载失败，暂无法显示环境。'
                          : '当前项目尚未配置应用环境。'}
                </div>
              ) : (
                environments.slice(0, 5).map((environment) => {
                  const health = describeEnvironmentHealth(environment)
                  return (
                    <div className="ov-lrow" key={environment.id}>
                      <span className={`ov-ico ov-ico-${health.tone}`} aria-hidden="true">
                        {health.tone === 'ok' ? '✓' : health.tone === 'warn' ? '!' : '·'}
                      </span>
                      <span className="name">
                        {environment.name}
                        <span className="ov-env-url">{environment.base_url}</span>
                      </span>
                      <span className="meta">
                        {health.label}
                        {environment.health_checked_at
                          ? ` · ${formatDateTime(environment.health_checked_at)}`
                          : ' · 尚未执行健康检查'}
                      </span>
                    </div>
                  )
                })
              )}
              {environments.length > 0 && !data.load.environments && (
                <p className="ov-note">部分应用的环境列表加载失败，以上仅显示已加载的环境。</p>
              )}
              {environments.length > 5 && (
                <p className="ov-note">仅显示前 5 个环境，共 {environments.length} 个。</p>
              )}
            </div>
          </section>

          <section className="card" aria-labelledby="ov-pending-title">
            <div className="card-h">
              <h2 className="card-title" id="ov-pending-title">
                待确认判定
              </h2>
              <span className="more">{pendingIssues.length} 条非 pass</span>
            </div>
            <div className="card-b ov-card-b" style={{ paddingTop: 6 }}>
              {pendingIssues.length === 0 ? (
                <div className="ov-empty">
                  {latestReport ? '最近报告没有待确认判定。' : '暂无报告数据。'}
                </div>
              ) : (
                pendingIssues.map((issue) => {
                  const outcome = normalizeOutcome(issue.outcome)
                  const title =
                    data.cases.find((item) => item.id === issue.case_id)?.title ??
                    issue.case_id
                  const detail = issue.summary || issue.reason_codes.join(' · ') || '判定非 pass'
                  return (
                    <a
                      key={`${issue.run_id}-${issue.case_id}-${issue.verdict_id ?? 'x'}`}
                      className="ov-mini"
                      href={`#/report?task=${encodeURIComponent(latestReport?.task.id ?? '')}&run=${encodeURIComponent(issue.run_id)}&case=${encodeURIComponent(issue.case_id)}`}
                    >
                      <span className={`badge ${outcome ? OUTCOME_BADGE[outcome] : 'b-draft'}`}>
                        {outcome === 'cannot_verify' ? 'cv' : (outcome ?? '?')}
                      </span>
                      <span className="ov-mini-body">
                        <span className="ov-mini-t">
                          {issue.case_id} {title}
                        </span>
                        <span className="ov-mini-s">{detail}</span>
                      </span>
                    </a>
                  )
                })
              )}
            </div>
          </section>

          <section className="card" aria-labelledby="ov-tasks-title">
            <div className="card-h">
              <h2 className="card-title" id="ov-tasks-title">
                最近任务
              </h2>
              <span className="more">{data.tasks.length} 个</span>
            </div>
            <div className="card-b ov-card-b" style={{ paddingTop: 6 }}>
              {data.tasks.length === 0 ? (
                <div className="ov-empty">{loading ? '正在加载任务…' : '当前项目暂无任务。'}</div>
              ) : (
                data.tasks.slice(0, RECENT_TASK_LIMIT).map((task) => (
                  <a
                    key={task.id}
                    className="ov-mini"
                    href={`#/report?task=${encodeURIComponent(task.id)}`}
                  >
                    <span className="badge b-brand">{task.type}</span>
                    <span className="ov-mini-body">
                      <span className="ov-mini-t">{task.id}</span>
                      <span className="ov-mini-s">
                        {task.goal || task.entry || '—'} · {task.env || '未指定环境'}
                      </span>
                    </span>
                    <span className="ov-mini-meta">{task.status}</span>
                  </a>
                ))
              )}
            </div>
          </section>
        </div>
      </div>
    </div>
  )

  function taskLabel(taskId: string): string {
    const task = data.tasks.find((entry) => entry.id === taskId)
    if (!task) return '未知任务'
    return task.type || '运行'
  }
}
