import { useEffect, useMemo, useState } from 'react'

import { errorMessage } from '../api/client'
import { fetchCases } from '../api/library'
import type { CaseEntity } from '../api/library'
import { getTaskReport, listTasks } from '../api/report'
import type { RunReport, TaskListEntry, TaskReport } from '../api/report'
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

interface ProjectOverviewData {
  cases: CaseEntity[]
  tasks: TaskListEntry[]
  reports: { task: TaskListEntry; report: TaskReport }[]
  applications: ApplicationOut[]
  environments: EnvironmentOut[]
  sources: SourceSummary[]
  credentials: CredentialRefOut[]
}

const EMPTY_DATA: ProjectOverviewData = {
  cases: [],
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

async function loadAllCases(projectId: string): Promise<CaseEntity[]> {
  const all: CaseEntity[] = []
  for (let page = 0; page < MAX_CASE_PAGES; page += 1) {
    const response = await fetchCases({ project_id: projectId, limit: PAGE_LIMIT, offset: page * PAGE_LIMIT })
    all.push(...response.items)
    if (response.items.length < PAGE_LIMIT || all.length >= response.total) break
  }
  return all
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

  const projectId = currentProject?.id ?? null

  // 切换项目时先清空上一项目的数据，避免旧项目数字残留到新项目。
  useEffect(() => {
    setData(EMPTY_DATA)
  }, [projectId])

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

      const cases = casesRes.status === 'fulfilled' ? casesRes.value : []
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

      const recentTasks = tasks.slice(0, RECENT_TASK_LIMIT)
      const reportResults = await Promise.allSettled(
        recentTasks.map((task) => getTaskReport(task.id)),
      )
      const reports: { task: TaskListEntry; report: TaskReport }[] = []
      reportResults.forEach((result, index) => {
        if (result.status === 'fulfilled') reports.push({ task: recentTasks[index], report: result.value })
        // 任务可能尚未生成报告，404 属正常空态，不打扰用户。
      })

      if (cancelled) return
      setData({
        cases,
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
      const journey = item.journey?.trim() || '未分组'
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
        <div className="ov-warn-box">尚未创建项目。可在左侧项目切换器中新建项目后查看总览。</div>
      )}
      {projectStatus === 'error' && projectError && (
        <div className="ov-warn-box">项目列表加载失败：{projectError}</div>
      )}
      {health.status === 'offline' && (
        <div className="ov-warn-box">
          控制进程不可达：{health.error ?? '请检查服务状态'}
          <button type="button" className="linkbtn" onClick={onRefresh}>
            重新检查
          </button>
        </div>
      )}
      {error && (
        <div className="ov-warn-box">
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
            {caseCounts.active} <small>active</small>
          </div>
          <div className="kpi-note">
            共 {caseCounts.total} 条 · draft {caseCounts.draft} / reviewed {caseCounts.reviewed} / deprecated{' '}
            {caseCounts.deprecated}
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
              '后端未返回断言级证据统计'
            )}
          </div>
        </div>

        <div className="kpi">
          <div className="kpi-label">待人工确认</div>
          <div className="kpi-value">
            {latestReportSummary ? latestReportSummary.human_tasks_pending : '—'}
            {latestReportSummary && <small>待处理</small>}
          </div>
          <div className="kpi-note">
            {latestReportSummary
              ? `确认 ${countOf(latestReportSummary.confirmations, 'verdict.confirm')} / 否决 ${countOf(latestReportSummary.confirmations, 'verdict.reject')} / 改判 ${countOf(latestReportSummary.confirmations, 'verdict.override')}`
              : '暂无报告确认记录'}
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
                <div className="ov-empty">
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
                        <td className="ttl">{journey.name}</td>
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
                <div className="ov-empty">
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
                          <td>手动</td>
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
                数据源健康
              </h2>
              <a className="more" href="#/sources">
                配置 →
              </a>
            </div>
            <div className="card-b ov-card-b">
              {data.sources.length === 0 && data.credentials.length === 0 ? (
                <div className="ov-empty">{loading ? '正在加载数据源…' : '当前项目尚未配置数据源。'}</div>
              ) : (
                <>
                  {sourceKinds.map(([kind, count]) => (
                    <div className="ov-lrow" key={kind}>
                      <span className="ov-ico ov-ico-ok">✓</span>
                      <span className="name">{SOURCE_KIND_LABEL[kind] ?? kind}</span>
                      <span className="meta">{count} 个来源</span>
                    </div>
                  ))}
                  <div className="ov-lrow">
                    <span className="ov-ico ov-ico-ok">✓</span>
                    <span className="name">密钥引用</span>
                    <span className="meta">{data.credentials.length} 个 · 只写不读</span>
                  </div>
                  <div className="ov-lrow">
                    <span className="ov-ico ov-ico-ok">✓</span>
                    <span className="name">解析锚点</span>
                    <span className="meta">
                      {data.sources.reduce((sum, source) => sum + (source.anchor_count ?? 0), 0)} 个
                    </span>
                  </div>
                </>
              )}
            </div>
          </section>

          <section className="card" aria-labelledby="ov-env-title">
            <div className="card-h">
              <h2 className="card-title" id="ov-env-title">
                环境就绪检查
              </h2>
              <span className="more">{primaryEnv ? primaryEnv.name : '未配置环境'}</span>
            </div>
            <div className="card-b ov-card-b">
              {environments.length === 0 ? (
                <div className="ov-empty">
                  {loading ? '正在加载环境…' : '当前项目尚未配置应用环境。'}
                </div>
              ) : (
                environments.slice(0, 5).map((environment) => {
                  const tone =
                    environment.health_status === 'ok'
                      ? 'ok'
                      : environment.health_status === 'unknown'
                        ? 'idle'
                        : 'warn'
                  return (
                    <div className="ov-lrow" key={environment.id}>
                      <span className={`ov-ico ov-ico-${tone}`}>
                        {tone === 'ok' ? '✓' : tone === 'warn' ? '!' : '·'}
                      </span>
                      <span className="name">
                        {environment.name}
                        <span className="ov-env-url">{environment.base_url}</span>
                      </span>
                      <span className="meta">
                        {HEALTH_LABEL[environment.health_status] ?? environment.health_status}
                        {environment.health_checked_at
                          ? ` · ${formatDateTime(environment.health_checked_at)}`
                          : ''}
                      </span>
                    </div>
                  )
                })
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
