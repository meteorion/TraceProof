import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent as ReactKeyboardEvent, ReactNode, RefObject } from 'react'
import { useToast } from '../components/Toast'
import { useEventStream } from '../api/sse'
import type { SseEvent } from '../api/sse'
import { listTasks } from '../api/report'
import { useProject } from '../context/ProjectContext'
import {
  advanceMockRuns,
  ApiError,
  createRun,
  deriveFlakyCases,
  deriveRunProgress,
  deriveRunSelectionLabel,
  deriveRunSteps,
  deriveRunTrigger,
  deriveRunType,
  errorMessage,
  getBaselineDiff,
  getEnvReadiness,
  getExecDataSource,
  getMockExecEvents,
  getRun,
  getRunPlanning,
  getTodayUsage,
  isEnvAllowed,
  listQuickScopes,
  listRunEnvironments,
  listRuns,
  listSets,
  runSummaryOf,
  RUN_TRIGGER_LABEL,
} from '../api/exec'
import type {
  AttemptOut,
  AttemptStatus,
  AttemptTrigger,
  BaselineDiff,
  CaseExecutionOut,
  CaseExecutionStatus,
  EnvironmentOption,
  ExecDataSource,
  MockExecEvent,
  QuickScope,
  RunCreateResponse,
  RunOut,
  RunPlanning,
  RunStatus,
  RunSummary,
  RunType,
  TestSetOut,
} from '../api/exec'
import '../styles/exec.css'

// ------------------------------------------------------------------ 常量

const MOCK_TICK_MS = 1500
const POLL_MS = 4000
const FEED_LIMIT = 8
const QUICK_SCOPES = listQuickScopes()
const MOCK_READONLY_HINT = '演示数据（只读），去掉 ?mock=1 使用真实后端'

type RunFilter = RunType | 'all'

const RUN_FILTERS: { key: RunFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'diagnose', label: '诊断' },
  { key: 'regression', label: '回归' },
  { key: 'explore', label: '探索' },
  { key: 'eval', label: '评测' },
]

const RUN_TYPE_LABEL: Record<RunType, string> = {
  diagnose: '诊断',
  regression: '回归',
  explore: '探索',
  eval: '评测',
}

const RUN_STATUS_LABEL: Record<RunStatus, string> = {
  queued: '排队中',
  running: '执行中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

const CASE_STATUS_LABEL: Record<CaseExecutionStatus, string> = {
  queued: '排队中',
  running: '执行中',
  passed: '通过',
  failed: '失败',
  error: '执行异常',
  blocked: '阻塞',
  cannot_verify: '无法验证',
}

const CASE_STATUS_BADGE: Record<CaseExecutionStatus, string> = {
  queued: 'b-plain',
  running: 'b-info',
  passed: 'b-pass',
  failed: 'b-fail',
  error: 'b-error',
  blocked: 'b-blocked',
  cannot_verify: 'b-cv',
}

const ATTEMPT_STATUS_LABEL: Record<AttemptStatus, string> = {
  running: '进行中',
  passed: '通过',
  failed: '失败',
  error: '执行异常',
  blocked: '阻塞',
}

const ATTEMPT_STATUS_BADGE: Record<AttemptStatus, string> = {
  running: 'b-info',
  passed: 'b-pass',
  failed: 'b-fail',
  error: 'b-error',
  blocked: 'b-blocked',
}

const TRIGGER_LABEL: Record<AttemptTrigger, string> = {
  initial: '首次',
  retry: '重试',
  flaky_rerun: 'flaky 复跑',
}

// ------------------------------------------------------------------ 格式化与派生

function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return '—'
  const total = Math.max(0, Math.round(ms / 1000))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  if (hours > 0) return `${hours}h${String(minutes).padStart(2, '0')}m`
  if (minutes > 0) return `${minutes}m${String(seconds).padStart(2, '0')}s`
  return `${seconds}s`
}

function formatCost(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  return `$${value.toFixed(2)}`
}

function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  const hour = String(date.getHours()).padStart(2, '0')
  const minute = String(date.getMinutes()).padStart(2, '0')
  return `${month}-${day} ${hour}:${minute}`
}

function formatClock(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return '--:--:--'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '--:--:--'
  const hour = String(date.getHours()).padStart(2, '0')
  const minute = String(date.getMinutes()).padStart(2, '0')
  const second = String(date.getSeconds()).padStart(2, '0')
  return `${hour}:${minute}:${second}`
}

function formatTokens(value: number): string {
  if (!Number.isFinite(value)) return '—'
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`
  if (value >= 1000) return `${Math.round(value / 1000)}k`
  return String(Math.round(value))
}

function formatMinutes(value: number): string {
  if (!Number.isFinite(value)) return '—'
  if (value >= 60) {
    const hours = Math.floor(value / 60)
    const minutes = Math.round(value % 60)
    return minutes > 0 ? `${hours}h${String(minutes).padStart(2, '0')}m` : `${hours}h`
  }
  return `${Math.round(value)}m`
}

function clampPct(value: number): number {
  if (!Number.isFinite(value)) return 0
  return Math.max(0, Math.min(100, Math.round(value)))
}

function truncate(text: string, max: number): string {
  return text.length <= max ? text : `${text.slice(0, Math.max(0, max - 1))}…`
}

function describeRule(rule: Record<string, unknown> | null): string {
  if (!rule) return '无规则'
  const parts: string[] = []
  if (typeof rule.tag === 'string') parts.push(`tag=${rule.tag}`)
  if (typeof rule.priority === 'string') parts.push(`priority=${rule.priority}`)
  if (typeof rule.keyword === 'string') parts.push(`keyword="${rule.keyword}"`)
  if (Array.isArray(rule.case_ids)) parts.push(`case_ids ${rule.case_ids.length} 个`)
  if (parts.length > 0) return parts.join(' · ')
  const keys = Object.keys(rule)
  return keys.length > 0 ? keys.join(', ') : '无规则'
}

function runCostUsd(run: RunOut): number | null {
  if (typeof run.cost_usd === 'number' && !Number.isNaN(run.cost_usd)) return run.cost_usd
  let total = 0
  let known = false
  for (const cex of run.case_executions ?? []) {
    if (typeof cex.cost_usd === 'number' && !Number.isNaN(cex.cost_usd)) {
      total += cex.cost_usd
      known = true
    }
  }
  return known ? total : null
}

function runElapsedMs(run: RunOut, nowMs: number): number | null {
  if (run.status === 'queued') return null
  const hasDuration = typeof run.duration_ms === 'number' && !Number.isNaN(run.duration_ms)
  if (hasDuration && run.status !== 'running') return run.duration_ms as number
  const start = run.started_at ? new Date(run.started_at).getTime() : Number.NaN
  if (Number.isNaN(start)) return hasDuration ? (run.duration_ms as number) : null
  if (run.status === 'running') return Math.max(0, nowMs - start)
  const end = run.ended_at ? new Date(run.ended_at).getTime() : Number.NaN
  if (!Number.isNaN(end)) return Math.max(0, end - start)
  return hasDuration ? (run.duration_ms as number) : null
}

interface RunStats {
  attempts: number
  retries: number
  flaky: number
  timeouts: number
  evidence: number
}

function computeRunStats(run: RunOut): RunStats {
  const stats: RunStats = { attempts: 0, retries: 0, flaky: 0, timeouts: 0, evidence: 0 }
  for (const cex of run.case_executions ?? []) {
    if (cex.flaky) stats.flaky += 1
    for (const attempt of cex.attempts ?? []) {
      stats.attempts += 1
      if (attempt.trigger !== 'initial') stats.retries += 1
      if (attempt.timed_out === true || /timeout/i.test(attempt.error_code ?? '')) stats.timeouts += 1
      if (attempt.evidence_pack_id) stats.evidence += 1
    }
  }
  return stats
}

function failureReason(cex: CaseExecutionOut): string | null {
  if (cex.status === 'queued' || cex.status === 'running' || cex.status === 'passed') return null
  for (let index = cex.attempts.length - 1; index >= 0; index -= 1) {
    const attempt = cex.attempts[index]
    if (attempt.status === 'passed' || attempt.status === 'running') continue
    if (attempt.error_message) return attempt.error_message
    if (attempt.error_code) return attempt.error_code
    if (attempt.timed_out) return '执行超时'
    return ATTEMPT_STATUS_LABEL[attempt.status]
  }
  return cex.status === 'cannot_verify' ? '证据不足，无法验证' : CASE_STATUS_LABEL[cex.status]
}

function retryChain(cex: CaseExecutionOut): string {
  return cex.attempts
    .map(attempt => {
      const trigger = attempt.trigger === 'initial' ? '' : `（${TRIGGER_LABEL[attempt.trigger]}）`
      const timeout = attempt.timed_out || /timeout/i.test(attempt.error_code ?? '') ? ' 超时' : ''
      return `#${attempt.attempt_no} ${ATTEMPT_STATUS_LABEL[attempt.status]}${trigger}${timeout}`
    })
    .join(' → ')
}

function attemptDurationLabel(attempt: AttemptOut, nowMs: number): string {
  if (typeof attempt.duration_ms === 'number' && !Number.isNaN(attempt.duration_ms)) {
    return formatDuration(attempt.duration_ms)
  }
  if (attempt.status === 'running' && attempt.started_at) {
    const started = new Date(attempt.started_at).getTime()
    if (!Number.isNaN(started)) return formatDuration(Math.max(0, nowMs - started))
  }
  return '—'
}

function runSubtitle(run: RunOut): string {
  const scope = run.set_name ?? (run.set_id ?? '自定义选例')
  return `${scope} · 清单 ${run.manifest_id}`
}

function canReport(run: RunOut): boolean {
  return typeof run.task_id === 'string' && run.task_id.length > 0 && (run.status === 'completed' || run.status === 'failed')
}

function summaryBadges(run: RunOut): ReactNode {
  const summary: RunSummary = runSummaryOf(run)
  if (run.status === 'running') return <span className="badge b-info">运行中</span>
  if (run.status === 'queued') return <span className="badge b-plain">排队中</span>

  const badges: ReactNode[] = []
  if (run.status === 'failed') badges.push(<span key="run-failed" className="badge b-fail">执行失败</span>)
  if (run.status === 'cancelled') badges.push(<span key="run-cancelled" className="badge b-plain">已取消</span>)
  if (summary.failed > 0) badges.push(<span key="fail" className="badge b-fail">fail {summary.failed}</span>)
  if (summary.error > 0) badges.push(<span key="error" className="badge b-error">error {summary.error}</span>)
  if (summary.cannot_verify > 0) badges.push(<span key="cv" className="badge b-cv">cv {summary.cannot_verify}</span>)
  if (summary.blocked > 0) badges.push(<span key="blocked" className="badge b-blocked">blocked {summary.blocked}</span>)
  if (badges.length > 0) return <>{badges}</>
  if (run.status === 'completed') {
    return <span className="badge b-pass">{summary.total > 0 ? `${summary.passed} / ${summary.total} pass` : '完成'}</span>
  }
  return <span className="badge b-plain">{RUN_STATUS_LABEL[run.status]}</span>
}

const REFRESH_EVENT_PATTERN = /^(run\.|verdict\.|artifact\.|case_report\.|report\.|task\.(succeeded|failed|cancelled|completed))/

function isRefreshEvent(eventName: string): boolean {
  return REFRESH_EVENT_PATTERN.test(eventName)
}

function sseEventSummary(event: SseEvent): string {
  const payload = (event.data ?? {}) as Record<string, unknown>
  const parts: string[] = []
  for (const key of ['run_id', 'case_id', 'manifest_id', 'status', 'message', 'artifact_id']) {
    const value = payload[key]
    if (typeof value === 'string' && value.length > 0) parts.push(`${key}=${value}`)
  }
  if (typeof payload.case_version === 'number') parts.push(`case_version=v${payload.case_version}`)
  if (typeof payload.attempt_no === 'number') parts.push(`attempt=${payload.attempt_no}`)
  if (typeof payload.flaky === 'boolean') parts.push(`flaky=${payload.flaky}`)
  if (parts.length > 0) return parts.join(' · ')
  const text = JSON.stringify(payload)
  return text.length > 0 && text !== '{}' ? truncate(text, 120) : '—'
}

function lineToneOf(eventName: string, text: string): '' | 'w' | 'e' {
  if (/(failed|error|cannot_verify|blocked)/i.test(eventName) || /失败|错误|超时|fail/i.test(text)) return 'e'
  if (/(warn|flaky|degrad|retry|降级|重试)/i.test(eventName) || /warn|降级|flaky|重试/i.test(text)) return 'w'
  return ''
}

// ------------------------------------------------------------------ 对话框无障碍行为（焦点环 + Esc）

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  'summary',
  '[tabindex]:not([tabindex="-1"])',
].join(', ')

function getFocusableElements(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(element => {
    if (element.hasAttribute('hidden')) return false
    if (element.getAttribute('aria-hidden') === 'true') return false
    return element.getClientRects().length > 0
  })
}

function useDialogBehavior(active: boolean, onClose: () => void): { containerRef: RefObject<HTMLDivElement | null> } {
  const containerRef = useRef<HTMLDivElement>(null)
  const onCloseRef = useRef(onClose)
  useEffect(() => {
    onCloseRef.current = onClose
  }, [onClose])

  useEffect(() => {
    if (!active) return undefined
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const focusTimer = window.setTimeout(() => {
      const container = containerRef.current
      if (!container) return
      const preferred = container.querySelector<HTMLElement>('[data-autofocus]')
      const target = preferred ?? getFocusableElements(container)[0] ?? container
      target.focus({ preventScroll: true })
    }, 0)

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab') return
      const container = containerRef.current
      if (!container) return
      const focusable = getFocusableElements(container)
      if (focusable.length === 0) {
        event.preventDefault()
        container.focus({ preventScroll: true })
        return
      }
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      const activeElement = document.activeElement
      if (event.shiftKey && (activeElement === first || !container.contains(activeElement))) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }

    document.addEventListener('keydown', onKeyDown)
    return () => {
      window.clearTimeout(focusTimer)
      document.removeEventListener('keydown', onKeyDown)
      document.body.style.overflow = previousOverflow
      if (previousFocus && document.contains(previousFocus)) previousFocus.focus({ preventScroll: true })
    }
  }, [active])

  return { containerRef }
}

// ------------------------------------------------------------------ 差异视图

type DiffTabKey = 'added' | 'removed' | 'changed' | 'unchanged'

const DIFF_TABS: { key: DiffTabKey; label: string; tone: string }[] = [
  { key: 'added', label: '新增', tone: 'is-add' },
  { key: 'removed', label: '移除', tone: 'is-del' },
  { key: 'changed', label: '版本变化', tone: 'is-chg' },
  { key: 'unchanged', label: '未变', tone: 'is-same' },
]

interface DiffSectionProps {
  diff: BaselineDiff | null
  loading: boolean
  error: string | null
  onRetry: () => void
}

function DiffSection({ diff, loading, error, onRetry }: DiffSectionProps) {
  const [tab, setTab] = useState<DiffTabKey>('added')

  const counts = useMemo<Record<DiffTabKey, number>>(() => {
    const body = diff?.diff
    return {
      added: body?.added.length ?? 0,
      removed: body?.removed.length ?? 0,
      changed: body?.changed.length ?? 0,
      unchanged: body?.unchanged.length ?? 0,
    }
  }, [diff])

  const firstNonEmpty = useMemo<DiffTabKey | null>(() => {
    const hit = DIFF_TABS.find(item => counts[item.key] > 0)
    return hit ? hit.key : null
  }, [counts])

  useEffect(() => {
    if (!diff) return
    setTab(firstNonEmpty ?? 'added')
  }, [diff, firstNonEmpty])

  const entries = useMemo<{ key: string; label: string }[]>(() => {
    if (!diff) return []
    const body = diff.diff
    switch (tab) {
      case 'added':
        return body.added.map(item => ({ key: `add-${item.case_id}-${item.case_version}`, label: `+ ${item.case_id} v${item.case_version}` }))
      case 'removed':
        return body.removed.map(item => ({ key: `del-${item.case_id}-${item.case_version}`, label: `− ${item.case_id} v${item.case_version}` }))
      case 'changed':
        return body.changed.map(item => ({
          key: `chg-${item.case_id}-${item.current_version}`,
          label: `~ ${item.case_id} v${item.baseline_version} → v${item.current_version}`,
        }))
      case 'unchanged':
        return body.unchanged.map(item => ({ key: `same-${item.case_id}-${item.case_version}`, label: `= ${item.case_id} v${item.case_version}` }))
      default:
        return []
    }
  }, [diff, tab])

  const onTabKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const index = DIFF_TABS.findIndex(item => item.key === tab)
    let next = index
    if (event.key === 'ArrowRight') next = (index + 1) % DIFF_TABS.length
    else if (event.key === 'ArrowLeft') next = (index - 1 + DIFF_TABS.length) % DIFF_TABS.length
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = DIFF_TABS.length - 1
    else return
    event.preventDefault()
    const nextKey = DIFF_TABS[next].key
    setTab(nextKey)
    const button = event.currentTarget.querySelector<HTMLButtonElement>(`[data-diff-tab="${nextKey}"]`)
    button?.focus()
  }

  if (loading && !diff && !error) {
    return (
      <section className="exec-diff-section" aria-label="运行 vs 基线差异">
        <div className="exec-section-head">
          <h4 className="exec-section-title">运行 vs 基线差异</h4>
        </div>
        <p className="exec-state" role="status">
          <span className="exec-spinner" aria-hidden="true" />
          正在计算与基线的差异…
        </p>
      </section>
    )
  }

  if (error) {
    return (
      <section className="exec-diff-section" aria-label="运行 vs 基线差异">
        <div className="exec-section-head">
          <h4 className="exec-section-title">运行 vs 基线差异</h4>
        </div>
        <div className="exec-error-box" role="alert">
          <span>基线差异获取失败：{error}</span>
          <button type="button" className="btn sm" onClick={onRetry}>
            重试
          </button>
        </div>
        {diff ? <DiffTables diff={diff} counts={counts} tab={tab} entries={entries} onTabKeyDown={onTabKeyDown} onSelectTab={setTab} /> : null}
      </section>
    )
  }

  if (!diff) return null

  const total = counts.added + counts.removed + counts.changed + counts.unchanged
  return (
    <section className="exec-diff-section" aria-label="运行 vs 基线差异">
      <div className="exec-section-head">
        <h4 className="exec-section-title">运行 vs 基线差异</h4>
        {diff.baseline_manifest_id ? (
          <span className="exec-section-meta">
            基线清单 <span className="mono">{diff.baseline_manifest_id}</span>
            {diff.baseline_id ? (
              <>
                {' · '}
                <span className="mono">{diff.baseline_id}</span>
              </>
            ) : null}
          </span>
        ) : (
          <span className="exec-section-meta">无可用基线（首次运行）</span>
        )}
      </div>
      {total === 0 ? (
        <p className="note">当前清单与基线均为空，没有可比较的用例。</p>
      ) : (
        <DiffTables diff={diff} counts={counts} tab={tab} entries={entries} onTabKeyDown={onTabKeyDown} onSelectTab={setTab} />
      )}
    </section>
  )
}

interface DiffTablesProps {
  diff: BaselineDiff
  counts: Record<DiffTabKey, number>
  tab: DiffTabKey
  entries: { key: string; label: string }[]
  onTabKeyDown: (event: ReactKeyboardEvent<HTMLDivElement>) => void
  onSelectTab: (key: DiffTabKey) => void
}

function DiffTables({ diff, counts, tab, entries, onTabKeyDown, onSelectTab }: DiffTablesProps) {
  return (
    <>
      <div className="exec-diff-tabs" role="tablist" aria-label="差异分组" onKeyDown={onTabKeyDown}>
        {DIFF_TABS.map(item => (
          <button
            key={item.key}
            type="button"
            role="tab"
            id={`exec-diff-tab-${item.key}`}
            aria-selected={tab === item.key}
            aria-controls={`exec-diff-panel-${item.key}`}
            tabIndex={tab === item.key ? 0 : -1}
            data-diff-tab={item.key}
            className={`exec-diff-tab ${item.tone}${tab === item.key ? ' on' : ''}`}
            onClick={() => onSelectTab(item.key)}
          >
            {item.label}
            <span className="exec-diff-count">{counts[item.key]}</span>
          </button>
        ))}
      </div>
      <div
        className="exec-diff-panel"
        role="tabpanel"
        id={`exec-diff-panel-${tab}`}
        aria-labelledby={`exec-diff-tab-${tab}`}
        tabIndex={0}
      >
        {entries.length === 0 ? (
          <p className="note exec-diff-empty">该分组无条目。</p>
        ) : (
          <ul className="exec-diff-list">
            {entries.map(entry => (
              <li key={entry.key} className="mono">
                {entry.label}
              </li>
            ))}
          </ul>
        )}
      </div>
      <p className="note exec-diff-footnote">
        基线清单 <span className="mono">{diff.baseline_manifest_id ?? '—'}</span> · 当前清单 <span className="mono">{diff.manifest_id}</span>
        {diff.baseline_id ? (
          <>
            {' '}
            · 基线 id <span className="mono">{diff.baseline_id}</span>
          </>
        ) : null}
      </p>
    </>
  )
}

// ------------------------------------------------------------------ attempt 徽标

function AttemptChip({ attempt }: { attempt: AttemptOut }) {
  const tone =
    attempt.status === 'passed'
      ? 'is-pass'
      : attempt.status === 'failed' || attempt.status === 'error'
        ? 'is-fail'
        : attempt.status === 'blocked'
          ? 'is-blocked'
          : 'is-run'
  const trigger = attempt.trigger === 'initial' ? '' : ` · ${TRIGGER_LABEL[attempt.trigger]}`
  const timeout = attempt.timed_out || /timeout/i.test(attempt.error_code ?? '') ? ' · 超时' : ''
  return (
    <span
      className={`exec-att ${tone}`}
      title={`attempt #${attempt.attempt_no}${trigger} · ${ATTEMPT_STATUS_LABEL[attempt.status]}${attempt.error_code ? ` · ${attempt.error_code}` : ''}${timeout}`}
    >
      #{attempt.attempt_no} {ATTEMPT_STATUS_LABEL[attempt.status]}
      {trigger}
      {timeout}
    </span>
  )
}

// ------------------------------------------------------------------ case_executions 表格

interface CaseExecutionsTableProps {
  run: RunOut
  nowMs: number
  onOpenReport: (run: RunOut) => void
  onCopyEvidence: (caseId: string, ids: string[]) => void
}

function CaseExecutionsTable({ run, nowMs, onOpenReport, onCopyEvidence }: CaseExecutionsTableProps) {
  const cases = run.case_executions ?? []
  if (cases.length === 0) {
    return <p className="exec-state">该运行暂无 case_executions 明细（列表/详情接口可能未返回明细，或运行尚未解析用例）。</p>
  }

  return (
    <div className="exec-tbl-wrap">
      <table className="tbl exec-case-tbl" aria-label={`${run.run_id} 用例执行明细`}>
        <thead>
          <tr>
            <th scope="col">用例</th>
            <th scope="col">判定 / flaky</th>
            <th scope="col">attempt 次数</th>
            <th scope="col">失败原因 / 超时重试</th>
            <th scope="col">证据 / 报告</th>
            <th scope="col" className="num">
              成本
            </th>
          </tr>
        </thead>
        <tbody>
          {cases.map(cex => {
            const attempts = cex.attempts ?? []
            const retryCount = attempts.filter(attempt => attempt.trigger !== 'initial').length
            const timedOut = attempts.some(attempt => attempt.timed_out === true || /timeout/i.test(attempt.error_code ?? ''))
            const retryAfterTimeout = timedOut && retryCount > 0
            const evidenceIds = attempts
              .map(attempt => attempt.evidence_pack_id)
              .filter((id): id is string => typeof id === 'string' && id.length > 0)
            const reason = failureReason(cex)
            const reportEnabled = canReport(run)
            return (
              <tr key={cex.id}>
                <td>
                  <div className="exec-case-main">
                    <span className="exec-case-id mono">{cex.case_id}</span>
                    <span className="exec-ver">v{cex.case_version}</span>
                    {cex.priority ? <span className="tagx">{cex.priority}</span> : null}
                  </div>
                  {cex.title ? <div className="sub">{cex.title}</div> : null}
                  {cex.case_version_id ? <div className="sub mono">{cex.case_version_id}</div> : null}
                </td>
                <td>
                  <div className="row wrap gap6">
                    <span className={`badge ${CASE_STATUS_BADGE[cex.status]}`}>{CASE_STATUS_LABEL[cex.status]}</span>
                    {cex.flaky ? <span className="badge b-flaky">flaky</span> : null}
                  </div>
                  {cex.verdict_id ? <div className="sub mono">{cex.verdict_id}</div> : null}
                </td>
                <td>
                  {attempts.length === 0 ? (
                    <span className="muted">尚未执行</span>
                  ) : (
                    <>
                      <div className="row wrap gap6">
                        {attempts.map(attempt => (
                          <AttemptChip key={attempt.id} attempt={attempt} />
                        ))}
                      </div>
                      <div className="sub">
                        {attempts.length} 次 attempt
                        {retryCount > 0 ? ` · 重试 ${retryCount}` : ''}
                        {retryAfterTimeout ? ' · 超时后重试' : timedOut ? ' · 超时' : ''}
                      </div>
                      <details className="exec-attempts">
                        <summary>attempt 明细</summary>
                        <ol className="exec-attempt-list">
                          {attempts.map(attempt => (
                            <li key={attempt.id}>
                              <div className="exec-attempt-head">
                                <span className="mono">
                                  #{attempt.attempt_no} {TRIGGER_LABEL[attempt.trigger]}
                                </span>
                                <span className={`badge ${ATTEMPT_STATUS_BADGE[attempt.status]}`}>{ATTEMPT_STATUS_LABEL[attempt.status]}</span>
                                {attempt.timed_out || /timeout/i.test(attempt.error_code ?? '') ? (
                                  <span className="badge b-cv">超时</span>
                                ) : null}
                                {attempt.transient_error ? <span className="badge b-flaky">瞬时错误</span> : null}
                              </div>
                              <div className="sub">
                                耗时 {attemptDurationLabel(attempt, nowMs)}
                                {attempt.error_code ? ` · ${attempt.error_code}` : ''}
                                {attempt.error_code && attempt.evidence_pack_id ? ' · ' : ''}
                                {attempt.evidence_pack_id ? (
                                  <span className="mono" title={attempt.evidence_pack_id}>
                                    {truncate(attempt.evidence_pack_id, 32)}
                                  </span>
                                ) : null}
                              </div>
                              {attempt.error_message ? <div className="sub">{attempt.error_message}</div> : null}
                            </li>
                          ))}
                        </ol>
                      </details>
                    </>
                  )}
                </td>
                <td>
                  {reason ? (
                    <div
                      className={`exec-reason${cex.status === 'cannot_verify' ? ' is-cv' : cex.status === 'blocked' ? ' is-blocked' : ''}`}
                    >
                      {reason}
                    </div>
                  ) : cex.status === 'running' ? (
                    <span className="muted">执行中…</span>
                  ) : cex.status === 'queued' ? (
                    <span className="muted">等待调度</span>
                  ) : (
                    <span className="muted">—</span>
                  )}
                  {attempts.length > 1 ? <div className="sub exec-retry-chain">{retryChain(cex)}</div> : null}
                  {retryAfterTimeout ? <div className="sub exec-retry-flag">失败后超时重试</div> : null}
                </td>
                <td>
                  {evidenceIds.length > 0 ? (
                    <>
                      <div className="exec-ev-list">
                        {evidenceIds.slice(0, 2).map(id => (
                          <span key={id} className="mono exec-ev-id" title={id}>
                            {truncate(id, 26)}
                          </span>
                        ))}
                        {evidenceIds.length > 2 ? <span className="muted">等 {evidenceIds.length} 个</span> : null}
                      </div>
                      <button type="button" className="btn mini" onClick={() => onCopyEvidence(cex.case_id, evidenceIds)}>
                        复制证据包 ID
                      </button>
                    </>
                  ) : (
                    <span className="muted">无证据包</span>
                  )}
                  <div className="exec-ev-actions">
                    <button
                      type="button"
                      className="btn mini"
                      disabled={!reportEnabled}
                      title={reportEnabled ? `查看 ${run.run_id} 报告` : '运行未完成或未关联 task，报告暂不可用'}
                      onClick={() => onOpenReport(run)}
                    >
                      查看报告
                    </button>
                  </div>
                </td>
                <td className="num">{formatCost(cex.cost_usd)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

// ------------------------------------------------------------------ 运行摘要 / 详情模态框

interface RunDetailDialogProps {
  run: RunOut
  loading: boolean
  error: string | null
  onRetry: () => void
  onClose: () => void
  diff: BaselineDiff | null
  diffLoading: boolean
  diffError: string | null
  onRetryDiff: () => void
  nowMs: number
  onOpenReport: (run: RunOut) => void
  onCopyEvidence: (caseId: string, ids: string[]) => void
  onViewLive: (run: RunOut) => void
  isLive: boolean
}

function RunDetailDialog({
  run,
  loading,
  error,
  onRetry,
  onClose,
  diff,
  diffLoading,
  diffError,
  onRetryDiff,
  nowMs,
  onOpenReport,
  onCopyEvidence,
  onViewLive,
  isLive,
}: RunDetailDialogProps) {
  const { containerRef } = useDialogBehavior(true, onClose)
  const stats = computeRunStats(run)
  const summary = runSummaryOf(run)
  const type = deriveRunType(run)
  const trigger = deriveRunTrigger(run)
  const steps = deriveRunSteps(run)
  const progress = deriveRunProgress(run)
  const cost = runCostUsd(run)
  const elapsed = runElapsedMs(run, nowMs)
  const active = run.status === 'running' || run.status === 'queued'
  const reportEnabled = canReport(run)

  return (
    <div
      className="exec-modal-mask"
      role="presentation"
      onMouseDown={event => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <div
        className="exec-modal exec-modal-detail"
        role="dialog"
        aria-modal="true"
        aria-labelledby="exec-detail-title"
        tabIndex={-1}
        ref={containerRef}
      >
        <div className="exec-modal-h">
          <h3 id="exec-detail-title">
            运行摘要 · <span className="mono">{run.run_id}</span> · <span className="mono">{run.manifest_id}</span>
          </h3>
          <button type="button" className="exec-x" onClick={onClose} aria-label="关闭运行摘要" data-autofocus>
            ×
          </button>
        </div>
        <div className="exec-modal-b exec-detail-b">
          {error ? (
            <div className="exec-inline-error" role="alert">
              <span>加载运行详情失败：{error}</span>
              <button type="button" className="btn mini" onClick={onRetry}>
                重试
              </button>
            </div>
          ) : null}
          <div className="row wrap gap6 exec-detail-badges">{summaryBadges(run)}</div>
          <dl className="kv">
            <dt>运行号</dt>
            <dd className="mono">{run.run_id}</dd>
            <dt>清单号</dt>
            <dd className="mono">{run.manifest_id}</dd>
            <dt>用例集合</dt>
            <dd>
              {run.set_name ?? (run.set_id ?? '自定义选例')}
              {run.set_id && run.set_name ? <span className="exec-muted-inline">（{run.set_id}）</span> : null}
            </dd>
            <dt>环境</dt>
            <dd>
              {run.env} <span className="exec-muted-inline">{isEnvAllowed(run.env) ? '（MS4 白名单内）' : '（不在 MS4 可运行白名单）'}</span>
            </dd>
            <dt>类型 / 触发</dt>
            <dd>
              {RUN_TYPE_LABEL[type]} · {RUN_TRIGGER_LABEL[trigger]}
            </dd>
            <dt>任务</dt>
            <dd>{run.task_id ? <span className="mono">{run.task_id}</span> : <span className="exec-muted-inline">未回填 task_id</span>}</dd>
            <dt>开始时间</dt>
            <dd>{formatDateTime(run.started_at ?? run.created_at)}</dd>
            <dt>耗时</dt>
            <dd>{formatDuration(elapsed)}</dd>
            <dt>进度</dt>
            <dd>
              {progress}% ·{' '}
              <span className="mono">
                {steps.done} / {steps.total} {steps.unit}
              </span>
            </dd>
            <dt>成本汇总</dt>
            <dd>
              {formatCost(cost)}{' '}
              <span className="exec-muted-inline">
                · {stats.attempts} 次 attempt / {stats.retries} 次重试 · flaky {stats.flaky} 条 · 超时 {stats.timeouts} 次 · 证据包 {stats.evidence} 个
              </span>
            </dd>
            <dt>用例统计</dt>
            <dd>
              {summary.total} 条 · pass {summary.passed} · fail {summary.failed} · error {summary.error} · blocked {summary.blocked} · cannot_verify{' '}
              {summary.cannot_verify}
            </dd>
            <dt>运行报告</dt>
            <dd>
              {run.task_id ? (
                <button type="button" className="btn mini" disabled={!reportEnabled} title={reportEnabled ? undefined : '运行尚未结束，报告生成后可查看'} onClick={() => onOpenReport(run)}>
                  查看报告
                </button>
              ) : (
                <span className="exec-muted-inline">未回填 task_id，报告暂不可用</span>
              )}
            </dd>
            <dt>实时日志</dt>
            <dd>
              {active ? (
                <button type="button" className="btn mini" onClick={() => onViewLive(run)}>
                  {isLive ? '已在日志区跟踪' : '在日志区跟踪此运行'}
                </button>
              ) : (
                <span className="exec-muted-inline">运行已结束，日志保留在控制台最后输出</span>
              )}
            </dd>
          </dl>
          {summary.failed > 0 ? (
            <div className="callout mt" role="note">
              <span className="k">失败断言</span>
              <span className="grow">
                存在失败断言（fail {summary.failed}）：请到用例库 / 报告与证据中确认判定与归因，勿直接判定为产品缺陷。
              </span>
            </div>
          ) : null}
          {summary.error > 0 ? (
            <div className="callout mt" role="note">
              <span className="k">执行异常</span>
              <span className="grow">
                存在执行异常（error {summary.error}）：执行链路 / 选择器超时，非产品判定；先修复定位或等待条件后重跑。
              </span>
            </div>
          ) : null}
          {run.error ? (
            <div className="callout mt">
              <b>!</b>
              <span className="grow">运行错误：{run.error}</span>
            </div>
          ) : null}
          {loading ? (
            <div className="exec-detail-loading" role="status">
              <span className="exec-spinner" aria-hidden="true" />
              正在刷新运行详情…
            </div>
          ) : null}

          <div className="exec-sub-head">
            <span className="exec-sub-title">用例执行明细</span>
            <span className="exec-sub-meta">
              case_executions {run.case_executions?.length ?? 0} 条 · attempt {stats.attempts} 次 · flaky {stats.flaky} 条
            </span>
          </div>
          <CaseExecutionsTable run={run} nowMs={nowMs} onOpenReport={onOpenReport} onCopyEvidence={onCopyEvidence} />

          <DiffSection diff={diff} loading={diffLoading} error={diffError} onRetry={onRetryDiff} />
        </div>
        <div className="exec-modal-f">
          <button type="button" className="btn sm" onClick={onClose}>
            关闭
          </button>
          {run.task_id ? (
            <button type="button" className="btn sm primary" disabled={!reportEnabled} title={reportEnabled ? undefined : '运行尚未结束，报告生成后可查看'} onClick={() => onOpenReport(run)}>
              查看报告
            </button>
          ) : null}
        </div>
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ 创建运行模态框

interface CreateRunDialogProps {
  projectId: string
  readOnly: boolean
  presetSetId: string | null
  exploreNote: boolean
  onClose: () => void
  onCreated: (created: RunCreateResponse) => void
}

function CreateRunDialog({ projectId, readOnly, presetSetId, exploreNote, onClose, onCreated }: CreateRunDialogProps) {
  const [environments] = useState<EnvironmentOption[]>(() => listRunEnvironments())
  const [selectedEnv, setSelectedEnv] = useState<string>(() => environments.find(env => env.allowed)?.id ?? '')
  const [sets, setSets] = useState<TestSetOut[]>([])
  const [setsLoading, setSetsLoading] = useState(true)
  const [setsError, setSetsError] = useState<string | null>(null)
  const [setsTick, setSetsTick] = useState(0)
  const [selectedSetId, setSelectedSetId] = useState<string | null>(presetSetId)
  const [planning, setPlanning] = useState<RunPlanning | null>(null)
  const [planningLoading, setPlanningLoading] = useState(false)
  const [planningError, setPlanningError] = useState<string | null>(null)
  const [planningTick, setPlanningTick] = useState(0)
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)

  const { containerRef } = useDialogBehavior(true, () => {
    if (!submitting) onClose()
  })

  // 加载测试集（动态 / 静态 / 已归档）
  useEffect(() => {
    const controller = new AbortController()
    let cancelled = false
    setSetsLoading(true)
    setSetsError(null)
    listSets(projectId, controller.signal)
      .then(result => {
        if (cancelled || controller.signal.aborted) return
        const items = Array.isArray(result.items) ? result.items : []
        setSets(items)
        setSelectedSetId(previous => {
          if (previous && items.some(set => set.id === previous && set.status !== 'archived')) return previous
          if (presetSetId) {
            const hit = items.find(set => set.id === presetSetId && set.status !== 'archived')
            if (hit) return hit.id
          }
          return null
        })
      })
      .catch((error: unknown) => {
        if (cancelled || controller.signal.aborted) return
        if (error instanceof ApiError && error.kind === 'aborted') return
        setSetsError(errorMessage(error))
      })
      .finally(() => {
        if (!cancelled && !controller.signal.aborted) setSetsLoading(false)
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [projectId, setsTick, presetSetId])

  // 集合规划：解析条目数 / 上一个基线 / 预估成本
  useEffect(() => {
    if (!selectedSetId) {
      setPlanning(null)
      setPlanningError(null)
      setPlanningLoading(false)
      return undefined
    }
    const controller = new AbortController()
    setPlanning(null)
    setPlanningError(null)
    setPlanningLoading(true)
    getRunPlanning(selectedSetId, controller.signal)
      .then(result => {
        if (controller.signal.aborted) return
        setPlanning(result)
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        if (error instanceof ApiError && error.kind === 'aborted') return
        setPlanningError(errorMessage(error))
      })
      .finally(() => {
        if (!controller.signal.aborted) setPlanningLoading(false)
      })
    return () => controller.abort()
  }, [selectedSetId, planningTick])

  const grouped = useMemo(() => {
    const dynamic: TestSetOut[] = []
    const staticSets: TestSetOut[] = []
    const archived: TestSetOut[] = []
    for (const set of sets) {
      if (set.status === 'archived') archived.push(set)
      else if (set.kind === 'dynamic') dynamic.push(set)
      else staticSets.push(set)
    }
    return { dynamic, staticSets, archived }
  }, [sets])

  const autofocusSetId = useMemo(
    () => selectedSetId ?? grouped.dynamic[0]?.id ?? grouped.staticSets[0]?.id ?? null,
    [selectedSetId, grouped],
  )

  const selectedSet = sets.find(set => set.id === selectedSetId) ?? null

  let submitHint: string | null = null
  if (readOnly) submitHint = MOCK_READONLY_HINT
  else if (submitting) submitHint = '正在创建运行…'
  else if (setsLoading) submitHint = '正在加载测试集…'
  else if (setsError) submitHint = '测试集加载失败，无法创建运行'
  else if (planningLoading) submitHint = '正在解析集合规划信息…'
  else if (planningError) submitHint = '规划信息不可用，无法创建运行'
  else if (!selectedSetId || !selectedSet) submitHint = '请选择一个未归档的测试集'
  else if (!selectedEnv || !isEnvAllowed(selectedEnv)) submitHint = '请选择一个允许的 mock 运行环境'
  else if (!planning || planning.resolved_count <= 0) submitHint = '该集合当前解析结果为空，无法创建运行'
  const canSubmit = submitHint === null

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (readOnly || !canSubmit || submitting) return
    setSubmitting(true)
    setSubmitError(null)
    try {
      const created = await createRun({ env: selectedEnv, set_id: selectedSetId as string })
      onCreated(created)
    } catch (error: unknown) {
      setSubmitError(errorMessage(error))
    } finally {
      setSubmitting(false)
    }
  }

  const renderSetGroup = (label: string, items: TestSetOut[], archived: boolean) => {
    if (items.length === 0) return null
    return (
      <div className="exec-set-group" role="group" aria-label={label}>
        <div className="exec-set-group-label">
          {label}
          <span className="exec-set-group-count">{items.length}</span>
        </div>
        {items.map(set => {
          const checked = selectedSetId === set.id
          const disabled = archived
          return (
            <label
              key={set.id}
              htmlFor={`exec-set-${set.id}`}
              className={`opt-card${checked ? ' on' : ''}${disabled ? ' off' : ''}`}
            >
              <input
                type="radio"
                id={`exec-set-${set.id}`}
                name="exec-set"
                value={set.id}
                checked={checked}
                disabled={disabled}
                onChange={() => setSelectedSetId(set.id)}
                data-autofocus={set.id === autofocusSetId ? true : undefined}
              />
              <span className="radio" aria-hidden="true" />
              <span className="ob">
                <b>
                  {set.name}
                  <span className="exec-opt-id mono">{set.id}</span>
                  {archived ? <span className="badge b-plain">已归档</span> : null}
                </b>
                <span>
                  {set.kind === 'dynamic' ? `动态规则求值 · 引用 ${set.refs.length} 条` : `手工圈选 · 引用 ${set.refs.length} 条`}
                  {set.description ? ` · ${set.description}` : ''}
                  {set.kind === 'dynamic' && set.rule ? ` · 规则：${describeRule(set.rule)}` : ''}
                </span>
                {archived ? (
                  <span className="exec-opt-off">已归档（{formatDateTime(set.archived_at)}）集合仅可查询历史，不参与新运行解析，不能用于创建运行。</span>
                ) : null}
              </span>
              <em>{set.kind === 'dynamic' ? '动态' : '静态'}</em>
            </label>
          )
        })}
      </div>
    )
  }

  return (
    <div
      className="exec-modal-mask"
      role="presentation"
      onMouseDown={event => {
        if (event.target === event.currentTarget && !submitting) onClose()
      }}
    >
      <div className="exec-modal exec-modal-run" role="dialog" aria-modal="true" aria-labelledby="exec-create-title" tabIndex={-1} ref={containerRef}>
        <form onSubmit={event => void handleSubmit(event)} noValidate>
          <div className="exec-modal-h">
            <h3 id="exec-create-title">运行回归</h3>
            <button
              type="button"
              className="exec-x"
              onClick={() => {
                if (!submitting) onClose()
              }}
              disabled={submitting}
              aria-label="关闭运行弹窗"
            >
              ×
            </button>
          </div>
          <div className="exec-modal-b">
            {readOnly ? (
              <div className="callout" role="status">
                <b>!</b>
                <span className="grow">{MOCK_READONLY_HINT}</span>
              </div>
            ) : null}
            <div className="field-label">选择测试集（按集合当前解析结果执行；运行时生成运行清单，钉住每条用例版本）</div>
            {setsLoading ? (
              <p className="exec-state" role="status">
                <span className="exec-spinner" aria-hidden="true" />
                正在加载测试集…
              </p>
            ) : setsError ? (
              <div className="exec-error-box" role="alert">
                <span>测试集加载失败：{setsError}</span>
                <button type="button" className="btn sm" onClick={() => setSetsTick(tick => tick + 1)}>
                  重试
                </button>
              </div>
            ) : sets.length === 0 ? (
              <p className="note">当前项目还没有测试集。请先在用例库中创建集合后再发起运行。</p>
            ) : (
              <div className="exec-set-tree">
                {renderSetGroup('动态集合', grouped.dynamic, false)}
                {renderSetGroup('静态集合', grouped.staticSets, false)}
                {renderSetGroup('已归档集合', grouped.archived, true)}
              </div>
            )}
            <p className="note">
              Playwright 执行：有状态旅程（购物车 / 券 / 订单）默认串行或按 run 隔离数据，并行仅用于无状态用例；自动采集 Network / 截图 / Console / trace 证据；判定由断言引擎 + 证据完成，缺证标 cannot_verify，执行异常标 error；flaky 重试通过只打标签，不隐藏、不误计 pass。
            </p>
            <p className="note">
              运行清单示例：
              <span className="mono">RUN-261225-014 · settlement 解析 → 22 条 · 钉住 TC-0142@v3 等 22 个版本</span>
              ；之后再改用例不影响这条历史。
            </p>
            {exploreNote ? (
              <div className="callout mt">
                <b>!</b>
                <span className="grow">
                  探索型运行（browser-use）暂无创建端点；当前可从「选择用例运行」发起回归运行，并在运行列表中查看探索运行 RUN-261226-004。
                </span>
              </div>
            ) : null}

            <div className="field-label">运行环境</div>
            <div className="exec-env-list" role="radiogroup" aria-label="运行环境">
              {environments.map(env => {
                const checked = selectedEnv === env.id
                const disabled = !env.allowed
                return (
                  <label
                    key={env.id}
                    htmlFor={`exec-env-${env.id}`}
                    className={`opt-card${checked ? ' on' : ''}${disabled ? ' off' : ''}`}
                  >
                    <input
                      type="radio"
                      id={`exec-env-${env.id}`}
                      name="exec-env"
                      value={env.id}
                      checked={checked}
                      disabled={disabled}
                      onChange={() => setSelectedEnv(env.id)}
                    />
                    <span className="radio" aria-hidden="true" />
                    <span className="ob">
                      <b>
                        {env.name}
                        <span className="exec-opt-id mono">{env.id}</span>
                        {disabled ? <span className="badge b-fail">禁用</span> : null}
                      </b>
                      <span>
                        {env.base_url ? (
                          <>
                            base_url <span className="mono">{env.base_url}</span>
                          </>
                        ) : (
                          '未配置 base_url'
                        )}
                        {env.reason ? ` · ${env.reason}` : ''}
                      </span>
                    </span>
                    <em>{env.kind}</em>
                  </label>
                )
              })}
            </div>
            <div className="field-label">运行规划</div>
            {!selectedSet ? <p className="note">选择集合后展示解析条目数、上一个基线清单号与预估成本。</p> : null}
            {selectedSet && planningLoading ? (
              <p className="exec-state exec-state-tight" role="status">
                <span className="exec-spinner" aria-hidden="true" />
                正在解析集合规划信息…
              </p>
            ) : null}
            {planningError ? (
              <div className="exec-inline-error" role="alert">
                <span>规划信息获取失败：{planningError}</span>
                <button type="button" className="btn mini" onClick={() => setPlanningTick(tick => tick + 1)}>
                  重试
                </button>
              </div>
            ) : null}
            {planning ? (
              <>
                <div className="exec-plan">
                  <div className="exec-plan-item">
                    <div className="exec-plan-k">解析条目数</div>
                    <div className="exec-plan-v">{planning.resolved_count} 条</div>
                  </div>
                  <div className="exec-plan-item">
                    <div className="exec-plan-k">上一个基线清单号</div>
                    <div className="exec-plan-v mono">{planning.baseline_manifest_id ?? '无（首次运行）'}</div>
                  </div>
                  <div className="exec-plan-item">
                    <div className="exec-plan-k">预估成本</div>
                    <div className="exec-plan-v">{formatCost(planning.estimated_cost_usd)}</div>
                  </div>
                </div>
                {planning.warnings.length > 0 ? (
                  <ul className="exec-warnings">
                    {planning.warnings.map(warning => (
                      <li key={warning}>{warning}</li>
                    ))}
                  </ul>
                ) : null}
              </>
            ) : null}
            {submitError ? (
              <div className="exec-inline-error" role="alert">
                <span>创建运行失败：{submitError}</span>
              </div>
            ) : null}
          </div>
          <div className="exec-modal-f">
            {submitHint ? <span className="exec-submit-hint">{submitHint}</span> : null}
            <button
              type="button"
              className="btn sm"
              onClick={() => {
                if (!submitting) onClose()
              }}
              disabled={submitting}
            >
              取消
            </button>
            <button type="submit" className="btn sm primary" disabled={!canSubmit}>
              {submitting ? '正在创建运行…' : '▶ 开始运行'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ 执行中心页面

export function ExecPage() {
  const { toast } = useToast()
  const {
    currentProject,
    status: projectStatus,
    error: projectError,
    reload: reloadProjects,
  } = useProject()
  const projectId = currentProject?.id ?? null
  const projectReady = projectStatus === 'ready' && projectId !== null

  // 运行列表（默认真实 API；仅显式 ?mock=1 为只读演示）
  const [runs, setRuns] = useState<RunOut[]>([])
  const runsRef = useRef<RunOut[]>([])
  const runsAbortRef = useRef<AbortController | null>(null)
  const runsSeqRef = useRef(0)
  const [runsLoading, setRunsLoading] = useState(false)
  const [runsError, setRunsError] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [filter, setFilter] = useState<RunFilter>('all')
  const [source, setSource] = useState<ExecDataSource>(() => getExecDataSource())
  const [apiTaskCounts, setApiTaskCounts] = useState<{
    pending_execution: number
    queued: number
    running: number
    waiting_human: number
  } | null>(null)
  const [mockEvents, setMockEvents] = useState<MockExecEvent[]>([])
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [liveRunId, setLiveRunId] = useState<string | null>(null)
  const liveBlockRef = useRef<HTMLDivElement>(null)

  // 运行详情 / 基线差异
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null)
  const [selectedRun, setSelectedRun] = useState<RunOut | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [detailTick, setDetailTick] = useState(0)
  const [diff, setDiff] = useState<BaselineDiff | null>(null)
  const [diffLoading, setDiffLoading] = useState(false)
  const [diffError, setDiffError] = useState<string | null>(null)
  const [diffTick, setDiffTick] = useState(0)

  // 创建运行弹窗
  const [runDialog, setRunDialog] = useState<{ presetSetId: string | null; exploreNote: boolean } | null>(null)

  const syncSelectedFromList = useCallback((items: RunOut[]) => {
    setSelectedRun(previous => {
      if (!previous) return previous
      const fresh = items.find(item => item.run_id === previous.run_id)
      if (!fresh || !Array.isArray(fresh.case_executions)) return previous
      return fresh
    })
  }, [])

  const loadRuns = useCallback(
    async (mode: 'initial' | 'refresh' | 'silent') => {
      if (!projectId) return
      runsAbortRef.current?.abort()
      const controller = new AbortController()
      runsAbortRef.current = controller
      const seq = ++runsSeqRef.current
      if (mode === 'initial') setRunsLoading(true)
      if (mode === 'refresh') setRefreshing(true)
      try {
        const list = await listRuns(projectId, controller.signal)
        if (seq !== runsSeqRef.current || controller.signal.aborted) return
        const items = Array.isArray(list.items) ? list.items : []
        runsRef.current = items
        setRuns(items)
        syncSelectedFromList(items)
        setRunsError(null)
        const dataSource = getExecDataSource()
        setSource(dataSource)
        if (dataSource === 'mock') {
          setMockEvents(getMockExecEvents(FEED_LIMIT * 4))
          setApiTaskCounts(null)
        } else {
          try {
            const tasks = await listTasks({ project_id: projectId, limit: 100 })
            if (seq !== runsSeqRef.current || controller.signal.aborted) return
            const counts = { pending_execution: 0, queued: 0, running: 0, waiting_human: 0 }
            for (const task of tasks.tasks ?? []) {
              if (task.status in counts) counts[task.status as keyof typeof counts] += 1
            }
            setApiTaskCounts(counts)
          } catch {
            if (seq === runsSeqRef.current && !controller.signal.aborted) setApiTaskCounts(null)
          }
        }
      } catch (error: unknown) {
        if (seq !== runsSeqRef.current || controller.signal.aborted) return
        if (error instanceof ApiError && error.kind === 'aborted') return
        setSource(getExecDataSource())
        setRunsError(errorMessage(error))
      } finally {
        if (seq === runsSeqRef.current && !controller.signal.aborted) {
          if (mode === 'initial') setRunsLoading(false)
          if (mode === 'refresh') setRefreshing(false)
        }
      }
    },
    [projectId, syncSelectedFromList],
  )

  const handleSseEvent = useCallback(
    (event: SseEvent) => {
      if (!isRefreshEvent(event.event)) return
      void loadRuns('silent')
      setDetailTick(tick => tick + 1)
      setDiffTick(tick => tick + 1)
    },
    [loadRuns],
  )

  const liveRun = useMemo<RunOut | null>(() => {
    const active = runs.find(run => run.status === 'running') ?? runs.find(run => run.status === 'queued')
    if (liveRunId) {
      const chosen = runs.find(run => run.run_id === liveRunId)
      if (chosen) return chosen
    }
    return active ?? selectedRun ?? runs[0] ?? null
  }, [runs, liveRunId, selectedRun])

  const streamEnabled =
    source === 'api' && liveRun !== null && (liveRun.status === 'running' || liveRun.status === 'queued')

  // 只读复用 api/sse.ts；mock 模式 enabled=false，进度由下面的定时器模拟
  const stream = useEventStream({
    taskId: liveRun?.task_id ?? undefined,
    runId: liveRun?.run_id,
    enabled: streamEnabled,
    maxEvents: 40,
    onEvent: handleSseEvent,
  })

  const liveEvents = stream.events
  const hasActiveRun = useMemo(() => runs.some(run => run.status === 'running' || run.status === 'queued'), [runs])
  const taskSummaryText = useMemo(() => {
    if (source === 'api' && apiTaskCounts) {
      return `待执行 ${apiTaskCounts.pending_execution} · 运行中 ${apiTaskCounts.running + apiTaskCounts.queued} · 待确认 ${apiTaskCounts.waiting_human}`
    }
    const active = runs.filter(run => run.status === 'running' || run.status === 'queued').length
    return `待执行 0 · 运行中 ${active} · 待确认 0`
  }, [source, apiTaskCounts, runs])

  // 时钟：每秒刷新运行耗时
  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])

  // 项目上下文切换 / 就绪：清空项目相关状态并重新加载（清理旧请求防竞态）
  useEffect(() => {
    runsAbortRef.current?.abort()
    runsAbortRef.current = null
    runsSeqRef.current += 1
    runsRef.current = []
    setRuns([])
    setRunsError(null)
    setRunsLoading(projectReady)
    setRefreshing(false)
    setFilter('all')
    setSource(getExecDataSource())
    setApiTaskCounts(null)
    setMockEvents([])
    setLiveRunId(null)
    setSelectedRunId(null)
    setSelectedRun(null)
    setDetailLoading(false)
    setDetailError(null)
    setDiff(null)
    setDiffLoading(false)
    setDiffError(null)
    setRunDialog(null)
    if (projectReady) void loadRuns('initial')
    return () => {
      runsAbortRef.current?.abort()
      runsAbortRef.current = null
      runsSeqRef.current += 1
    }
  }, [projectId, projectReady, loadRuns])

  // 显式演示模式（只读）：每 1.5s 推进一次展示数据，绝不触发创建请求
  useEffect(() => {
    if (source !== 'mock' || !hasActiveRun) return undefined
    const timer = window.setInterval(() => {
      const { runs: next, changed } = advanceMockRuns()
      if (changed) {
        runsRef.current = next
        setRuns(next)
        syncSelectedFromList(next)
      }
      setMockEvents(getMockExecEvents(FEED_LIMIT * 4))
      setNowMs(Date.now())
    }, MOCK_TICK_MS)
    return () => window.clearInterval(timer)
  }, [source, hasActiveRun, syncSelectedFromList])

  // API 模式且 SSE 未连接时，用轮询兜底刷新运行列表
  useEffect(() => {
    if (source !== 'api' || !hasActiveRun) return undefined
    if (stream.status === 'open') return undefined
    const timer = window.setInterval(() => {
      void loadRuns('silent')
    }, POLL_MS)
    return () => window.clearInterval(timer)
  }, [source, hasActiveRun, stream.status, loadRuns])

  // 运行详情
  useEffect(() => {
    if (selectedRunId === null) {
      setSelectedRun(null)
      setDetailError(null)
      setDetailLoading(false)
      return undefined
    }
    const controller = new AbortController()
    setDetailLoading(true)
    setDetailError(null)
    getRun(selectedRunId, controller.signal)
      .then(run => {
        if (controller.signal.aborted) return
        setSelectedRun(run)
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        if (error instanceof ApiError && error.kind === 'aborted') return
        setDetailError(errorMessage(error))
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailLoading(false)
      })
    return () => controller.abort()
  }, [selectedRunId, detailTick])

  // 运行 vs 基线差异
  useEffect(() => {
    if (selectedRunId === null) {
      setDiff(null)
      setDiffError(null)
      setDiffLoading(false)
      return undefined
    }
    const controller = new AbortController()
    setDiffLoading(true)
    setDiffError(null)
    getBaselineDiff(selectedRunId, controller.signal)
      .then(result => {
        if (controller.signal.aborted) return
        setDiff(result)
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        if (error instanceof ApiError && error.kind === 'aborted') return
        setDiff(null)
        setDiffError(errorMessage(error))
      })
      .finally(() => {
        if (!controller.signal.aborted) setDiffLoading(false)
      })
    return () => controller.abort()
  }, [selectedRunId, diffTick])

  // 数据驱动派生
  const usage = useMemo(() => getTodayUsage(runs, new Date(nowMs)), [runs, nowMs])
  const flakyItems = useMemo(() => deriveFlakyCases(runs), [runs])
  const mainEnv = useMemo(() => listRunEnvironments().find(env => env.allowed)?.id ?? 'demo', [])
  const readiness = useMemo(() => getEnvReadiness(mainEnv), [mainEnv])
  const runningRuns = useMemo(() => runs.filter(run => run.status === 'running'), [runs])
  const queuedRuns = useMemo(() => runs.filter(run => run.status === 'queued'), [runs])

  const visibleRuns = useMemo(
    () => (filter === 'all' ? runs : runs.filter(run => deriveRunType(run) === filter)),
    [runs, filter],
  )

  interface ConsoleLine {
    key: string
    time: string
    tone: '' | 'w' | 'e'
    text: string
  }

  const consoleLines = useMemo<ConsoleLine[]>(() => {
    if (!liveRun) return []
    if (source === 'api') {
      return liveEvents.slice(-FEED_LIMIT).map((event, index) => {
        const text = sseEventSummary(event)
        return {
          key: event.id ?? `${event.receivedAt}-${index}`,
          time: formatClock(event.receivedAt),
          tone: lineToneOf(event.event, text),
          text: `${event.event} · ${text}`,
        }
      })
    }
    return mockEvents
      .filter(event => event.run_id === liveRun.run_id)
      .slice(0, FEED_LIMIT)
      .reverse()
      .map(event => ({
        key: `${event.run_id}-${event.seq}`,
        time: formatClock(event.at),
        tone: lineToneOf(event.event, event.message),
        text: event.message,
      }))
  }, [liveRun, source, liveEvents, mockEvents])

  // 交互回调
  const openDetail = (run: RunOut) => {
    setSelectedRunId(run.run_id)
    setSelectedRun(run)
    setDetailLoading(true)
    setDetailError(null)
    setDiff(null)
    setDiffLoading(true)
    setDiffError(null)
    if (run.status === 'running' || run.status === 'queued') setLiveRunId(run.run_id)
  }

  const closeDetail = () => {
    setSelectedRunId(null)
    setSelectedRun(null)
    setDetailError(null)
    setDetailLoading(false)
    setDiff(null)
    setDiffError(null)
    setDiffLoading(false)
  }

  const openRunDialog = (preset: { presetSetId: string | null; exploreNote: boolean }) => {
    if (getExecDataSource() === 'mock') {
      toast('info', MOCK_READONLY_HINT)
      return
    }
    setRunDialog(preset)
  }

  const handleQuickScope = (scope: QuickScope) => {
    if (scope.set_id) openRunDialog({ presetSetId: scope.set_id, exploreNote: false })
    else openRunDialog({ presetSetId: null, exploreNote: true })
  }

  const handleCreated = (created: RunCreateResponse) => {
    setRunDialog(null)
    setFilter('all')
    toast('ok', `已创建运行 ${created.run_id}（清单 ${created.manifest_id}）`)
    void loadRuns('refresh').then(() => {
      const fresh = runsRef.current.find(run => run.run_id === created.run_id)
      if (fresh) {
        setSelectedRunId(fresh.run_id)
        setSelectedRun(fresh)
        setDetailLoading(true)
        setDetailError(null)
        setDiff(null)
        setDiffError(null)
        setDiffLoading(true)
        if (fresh.status === 'running' || fresh.status === 'queued') setLiveRunId(fresh.run_id)
      }
    })
  }

  const openReport = (run: RunOut) => {
    if (!run.task_id) {
      toast('warn', `运行 ${run.run_id} 尚未关联 task，暂时无法打开报告`)
      return
    }
    window.location.hash = `#/report?task=${encodeURIComponent(run.task_id)}&run=${encodeURIComponent(run.run_id)}`
  }

  const copyEvidence = (caseId: string, ids: string[]) => {
    if (ids.length === 0) return
    const text = ids.join(', ')
    const clipboard = navigator.clipboard
    if (clipboard && typeof clipboard.writeText === 'function') {
      clipboard.writeText(text).then(
        () => toast('ok', `已复制 ${caseId} 的证据包 ID（${ids.length} 个）`),
        () => toast('warn', `复制失败，请手动复制：${text}`),
      )
      return
    }
    toast('warn', `当前环境不支持剪贴板，请手动复制：${text}`)
  }

  const viewLive = (run: RunOut) => {
    setLiveRunId(run.run_id)
    toast('info', `实时日志已切换到 ${run.run_id}`)
    window.setTimeout(() => {
      liveBlockRef.current?.scrollIntoView({ block: 'nearest' })
    }, 0)
  }

  const activeFilterLabel = RUN_FILTERS.find(item => item.key === filter)?.label ?? ''
  const fullScope = QUICK_SCOPES.find(scope => scope.key === 'full') ?? null

  const runningNote = runningRuns.length > 0 ? `${runningRuns[0].run_id} · ${deriveRunProgress(runningRuns[0])}%` : '当前没有运行中的任务'
  const queuedNote = queuedRuns.length > 0 ? `${queuedRuns[0].run_id} · 等待空闲 worker` : '当前没有排队任务'
  const costPerCase = usage.cost_per_case_usd
  const costPerCaseNote =
    costPerCase === null
      ? '暂无已完成的用例成本'
      : costPerCase <= usage.cost_per_case_target_usd
        ? `低于目标 ≤${formatCost(usage.cost_per_case_target_usd)} · 人工耗时 ${usage.manual_minutes_per_case} min`
        : `高于目标 ≤${formatCost(usage.cost_per_case_target_usd)} · 人工耗时 ${usage.manual_minutes_per_case} min`
  const isMock = source === 'mock'

  if (projectStatus === 'loading') {
    return (
      <div className="exec-page">
        <div className="page-head">
          <div>
            <h1 className="page-title">执行中心</h1>
            <p className="page-sub">项目上下文加载中…</p>
          </div>
        </div>
        <div className="card">
          <div className="card-b">
            <p className="exec-state" role="status">
              <span className="exec-spinner" aria-hidden="true" />
              正在加载项目上下文…
            </p>
          </div>
        </div>
      </div>
    )
  }

  if (projectStatus === 'error' || !currentProject || projectId === null) {
    const projectMessage =
      projectStatus === 'error'
        ? `项目列表加载失败：${projectError ?? '未知错误'}`
        : '当前没有可用项目，执行中心不会请求全局运行数据。'
    return (
      <div className="exec-page">
        <div className="page-head">
          <div>
            <h1 className="page-title">执行中心</h1>
            <p className="page-sub">请选择项目后查看执行数据</p>
          </div>
        </div>
        <div className="card">
          <div className="card-b">
            <div className="exec-error-box" role="alert">
              <span>{projectMessage}</span>
              <button type="button" className="btn sm" onClick={() => void reloadProjects()}>
                重试
              </button>
            </div>
            {projectStatus !== 'error' ? (
              <p className="note mt">请先在项目列表中选择或创建项目，再查看执行中心数据。</p>
            ) : null}
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="exec-page">
      <div className="page-head">
        <div>
          <h1 className="page-title">执行中心</h1>
          <p className="page-sub">
            本地调度 · 一 Agent 一 Browser · 预算内 · 今日 {usage.runs_today} 次运行
          </p>
        </div>
        <div className="head-actions">
          <span className={`badge ${isMock ? 'b-plain' : 'b-pass'}`} role="status">
            {isMock ? '演示数据（只读）' : '真实 API'}
          </span>
          <button
            type="button"
            className="btn sm"
            disabled={isMock}
            title={isMock ? MOCK_READONLY_HINT : undefined}
            onClick={() => openRunDialog({ presetSetId: null, exploreNote: false })}
          >
            选择用例运行
          </button>
          <button
            type="button"
            className="btn sm primary"
            disabled={isMock}
            title={isMock ? MOCK_READONLY_HINT : undefined}
            onClick={() => openRunDialog({ presetSetId: fullScope?.set_id ?? null, exploreNote: false })}
          >
            ▶ 运行全量回归
          </button>
        </div>
      </div>

      {isMock ? (
        <div className="callout mt" role="status">
          <b>!</b>
          <span className="grow">{MOCK_READONLY_HINT}</span>
        </div>
      ) : null}

      <div className="grid g4">
        <div className="kpi">
          <div className="kpi-label">运行中</div>
          <div className="kpi-value">{runningRuns.length}</div>
          <div className="kpi-note">{runningNote}</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">排队</div>
          <div className="kpi-value">{queuedRuns.length}</div>
          <div className="kpi-note">{queuedNote}</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">今日运行成本</div>
          <div className="kpi-value">{formatCost(usage.today_cost_usd)}</div>
          <div className="kpi-note">
            预算 {formatCost(usage.daily_budget_usd)} / 日 · 已用 {Math.round(usage.budget_pct)}%
          </div>
        </div>
        <div className="kpi">
          <div className="kpi-label">单用例运行成本</div>
          <div className="kpi-value">{formatCost(costPerCase)}</div>
          <div className="kpi-note">{costPerCaseNote}</div>
        </div>
      </div>

      <div className="grid g-3-1 mt">
        <div className="stack gap14">
          {/* 运行列表 */}
          <div className="card">
            <div className="card-h">
            <h3 className="card-title">运行列表</h3>
            <span className="more">{taskSummaryText}</span>
            </div>
            <div className="card-b exec-filter-row">
              <div className="chip-row" role="group" aria-label="按运行类型筛选">
                {RUN_FILTERS.map(item => (
                  <button
                    key={item.key}
                    type="button"
                    className={`chip-sel${filter === item.key ? ' on' : ''}`}
                    aria-pressed={filter === item.key}
                    onClick={() => setFilter(item.key)}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>

            {runsLoading && runs.length === 0 ? (
              <div className="card-b">
                <p className="exec-state" role="status">
                  <span className="exec-spinner" aria-hidden="true" />
                  正在加载运行列表…
                </p>
              </div>
            ) : runsError && runs.length === 0 ? (
              <div className="card-b">
                <div className="exec-error-box" role="alert">
                  <span>运行列表加载失败：{runsError}</span>
                  <button type="button" className="btn sm" onClick={() => void loadRuns('refresh')}>
                    重试
                  </button>
                </div>
              </div>
            ) : (
              <div className="card-b flush" aria-busy={refreshing || runsLoading}>
                {runsError ? (
                  <div className="exec-error-box exec-error-inline" role="alert">
                    <span>运行列表刷新失败：{runsError}</span>
                    <button type="button" className="btn sm" onClick={() => void loadRuns('refresh')}>
                      重试
                    </button>
                  </div>
                ) : null}
                {visibleRuns.length === 0 ? (
                  <div className="exec-state">
                    <div>{filter === 'all' ? '还没有运行记录。' : `暂无「${activeFilterLabel}」类型的运行。`}</div>
                    <div className="exec-empty-actions">
                      <button
                        type="button"
                        className="btn sm primary"
                        disabled={isMock}
                        title={isMock ? MOCK_READONLY_HINT : undefined}
                        onClick={() => openRunDialog({ presetSetId: null, exploreNote: false })}
                      >
                        选择测试集开始运行
                      </button>
                      {filter !== 'all' ? (
                        <button type="button" className="btn sm" onClick={() => setFilter('all')}>
                          查看全部
                        </button>
                      ) : null}
                    </div>
                  </div>
                ) : (
                  <div className="exec-tbl-wrap exec-run-wrap">
                    <table className="tbl exec-run-tbl" aria-label="运行列表">
                      <thead>
                        <tr>
                          <th scope="col">运行</th>
                          <th scope="col">类型 / 选例</th>
                          <th scope="col">触发</th>
                          <th scope="col" className="num">
                            进度
                          </th>
                          <th scope="col">状态</th>
                          <th scope="col" className="num">
                            耗时
                          </th>
                          <th scope="col" className="num">
                            成本
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {visibleRuns.map(run => {
                          const type = deriveRunType(run)
                          const trigger = deriveRunTrigger(run)
                          const steps = deriveRunSteps(run)
                          const progress = clampPct(deriveRunProgress(run))
                          const active = run.status === 'running' || run.status === 'queued'
                          const selected = selectedRunId === run.run_id
                          return (
                            <tr
                              key={run.run_id}
                              className={`click${selected ? ' sel' : ''}`}
                              tabIndex={0}
                              aria-label={active ? `查看运行 ${run.run_id} 实时日志` : `查看运行 ${run.run_id} 摘要`}
                              title={active ? '查看实时日志' : '查看运行摘要'}
                              onClick={() => openDetail(run)}
                              onKeyDown={event => {
                                if (event.target !== event.currentTarget) return
                                if (event.key === 'Enter' || event.key === ' ') {
                                  event.preventDefault()
                                  openDetail(run)
                                }
                              }}
                            >
                              <td>
                                <div className="id">{run.run_id}</div>
                                <div className="sub">{runSubtitle(run)}</div>
                              </td>
                              <td>
                                <div>{RUN_TYPE_LABEL[type]}</div>
                                <div className="sub">{deriveRunSelectionLabel(run)}</div>
                              </td>
                              <td>
                                {RUN_TRIGGER_LABEL[trigger]}
                              </td>
                              <td className="num exec-col-progress">
                                {run.status === 'running' ? (
                                  <>
                                    <div
                                      className="prog warn"
                                      role="progressbar"
                                      aria-label={`${run.run_id} 执行进度`}
                                      aria-valuemin={0}
                                      aria-valuemax={100}
                                      aria-valuenow={progress}
                                    >
                                      <i style={{ width: `${progress}%` }} />
                                    </div>
                                    <div className="sub exec-prog-sub">
                                      {steps.done} / {steps.total} {steps.unit}
                                    </div>
                                  </>
                                ) : (
                                  <>
                                    {steps.done} / {steps.total}
                                  </>
                                )}
                              </td>
                              <td>
                                <span className="row wrap gap6">{summaryBadges(run)}</span>
                              </td>
                              <td className="num">{formatDuration(runElapsedMs(run, nowMs))}</td>
                              <td className="num">{formatCost(runCostUsd(run))}</td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}

            <div className="card-b exec-live-block" ref={liveBlockRef}>
              <div className="field-k exec-live-k">
                {liveRun ? `${liveRun.run_id} 实时日志（browser-use Agent）` : '实时日志'}
              </div>
              <div className="console" role="log" aria-live="off" aria-label="运行实时日志">
                {consoleLines.length === 0 ? (
                  <div className="exec-console-empty">等待运行事件…</div>
                ) : (
                  consoleLines.map(line => (
                    <div key={line.key} className={line.tone}>
                      <span className="t">{line.time}</span>
                      {line.text}
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>

          {/* 测试类型与入口 */}
          <div className="card">
            <div className="card-h">
              <h3 className="card-title">测试类型与入口</h3>
              <span className="more">按需选择范围，不必每次全量</span>
            </div>
            <div className="card-b">
              <div className="grid g4">
                {QUICK_SCOPES.map(scope => (
                  <button
                    key={scope.key}
                    type="button"
                    className="kpi exec-quick"
                    disabled={isMock}
                    title={isMock ? MOCK_READONLY_HINT : undefined}
                    aria-label={`打开${scope.label}运行设置（${scope.count} ${scope.unit}）`}
                    onClick={() => handleQuickScope(scope)}
                  >
                    <div className="kpi-label">{scope.label}</div>
                    <div className="big-num">
                      {scope.count}
                      <small>{scope.unit}</small>
                    </div>
                    <div className="kpi-note">{scope.note}</div>
                  </button>
                ))}
              </div>
            </div>
          </div>
        </div>

        {/* 右侧栏：环境就绪 / flaky 标签区 / 今日用量 */}
        <div className="stack gap14">
          <div className="card">
            <div className="card-h">
              <h3 className="card-title">环境就绪（{readiness.env}）</h3>
              <span className={`badge ${readiness.passed === readiness.total ? 'b-pass' : 'b-cv'} exec-push-right`}>
                {readiness.passed} / {readiness.total}
              </span>
            </div>
            <div className="card-b exec-card-tight">
              {readiness.checks.map(check => (
                <div key={check.label} className="lrow">
                  <span className={check.ok ? 'ico-ok' : 'ico-fail'} aria-hidden="true">
                    {check.ok ? '✓' : '✕'}
                  </span>
                  <span className="name">{check.label}</span>
                  <span className="meta">{check.ok ? '就绪' : '未就绪'}</span>
                </div>
              ))}
            </div>
            {readiness.warning ? (
              <div className="card-b exec-card-foot">
                <div className="callout">
                  <b>!</b>
                  <span className="grow">{readiness.warning}</span>
                </div>
              </div>
            ) : null}
          </div>

          <div className="card">
            <div className="card-h">
              <h3 className="card-title">flaky 标签区</h3>
              <span className="more">重试通过只打标签 · 不隐藏</span>
            </div>
            <div className="card-b exec-card-tight">
              {flakyItems.length === 0 ? (
                <p className="note">当前没有 flaky 标签用例。</p>
              ) : (
                flakyItems.slice(0, 3).map(item => (
                  <div key={item.case_id} className="lrow exec-lrow-top">
                    <span className="badge b-flaky exec-badge-pin">flaky</span>
                    <div className="grow">
                      <div className="name">
                        {item.case_id}
                        {item.title ? ` ${item.title}` : ''}
                      </div>
                      <div className="sub">
                        flaky 率 {item.flaky_rate_pct}% · 最近 {item.total_attempts} 次：{item.passed} 过 {item.failed} 挂 · 标签持续 {item.isolated_days} 天
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>
            <div className="card-b exec-card-foot">
              <p className="note exec-note-0">
                重试通过只打 flaky 标签，不隐藏、不误计 pass；非确定性失败仍进入 triage 与保留风险视图，不从质量统计中移除。「隔离」仅是执行层策略（不重复消耗 Agent），连续 3 次稳定后可解除标签。
              </p>
            </div>
          </div>

          <div className="card">
            <div className="card-h">
              <h3 className="card-title">今日用量</h3>
            </div>
            <div className="card-b">
              <div className="bar-row">
                <span className="bl">token</span>
                <div
                  className="prog grow"
                  role="progressbar"
                  aria-label="token 用量"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={clampPct(usage.tokens_pct)}
                >
                  <i style={{ width: `${clampPct(usage.tokens_pct)}%` }} />
                </div>
                <span className="bt">{formatTokens(usage.tokens_used)}</span>
              </div>
              <div className="bar-row">
                <span className="bl">浏览器时长</span>
                <div
                  className="prog grow"
                  role="progressbar"
                  aria-label="浏览器时长"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={clampPct(usage.browser_pct)}
                >
                  <i style={{ width: `${clampPct(usage.browser_pct)}%` }} />
                </div>
                <span className="bt">{formatMinutes(usage.browser_minutes)}</span>
              </div>
              <div className="bar-row">
                <span className="bl">模型调用</span>
                <div
                  className="prog grow"
                  role="progressbar"
                  aria-label="模型调用次数"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={clampPct(usage.model_calls_pct)}
                >
                  <i style={{ width: `${clampPct(usage.model_calls_pct)}%` }} />
                </div>
                <span className="bt">{usage.model_calls} 次</span>
              </div>
              <div className="bar-row">
                <span className="bl">重试次数</span>
                <div
                  className="prog warn grow"
                  role="progressbar"
                  aria-label="重试次数"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={clampPct(usage.retries_pct)}
                >
                  <i style={{ width: `${clampPct(usage.retries_pct)}%` }} />
                </div>
                <span className="bt">{usage.retries} 次</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      {runDialog ? (
        <CreateRunDialog
          projectId={projectId}
          readOnly={isMock}
          presetSetId={runDialog.presetSetId}
          exploreNote={runDialog.exploreNote}
          onClose={() => setRunDialog(null)}
          onCreated={handleCreated}
        />
      ) : null}

      {selectedRunId !== null && selectedRun !== null ? (
        <RunDetailDialog
          run={selectedRun}
          loading={detailLoading}
          error={detailError}
          onRetry={() => setDetailTick(tick => tick + 1)}
          onClose={closeDetail}
          diff={diff}
          diffLoading={diffLoading}
          diffError={diffError}
          onRetryDiff={() => setDiffTick(tick => tick + 1)}
          nowMs={nowMs}
          onOpenReport={openReport}
          onCopyEvidence={copyEvidence}
          onViewLive={viewLive}
          isLive={liveRun !== null && liveRun.run_id === selectedRun.run_id && liveRunId === selectedRun.run_id}
        />
      ) : null}
    </div>
  )
}
