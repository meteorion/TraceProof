/**
 * 报告与证据页（MS2 / G2-4）
 *
 * - 任务 / 运行选择，聚合报告（summary、runs、issues、human_tasks）
 * - 五态判定横幅、非 pass 问题列表、断言结果表
 * - 证据包：截图、DOM、Network、Console、trace 下载
 * - 人工动作：确认 / 否决（仅审计，不改判定）与改判（追加新 Verdict，保留旧记录）
 * - 待人工确认任务（human_tasks）只读展示
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { ApiError, apiUrl, errorMessage } from '../api/client'
import {
  confirmVerdict,
  fetchEvidenceJson,
  fetchEvidenceText,
  getRunJUnitReport,
  getRunRef,
  getTaskJUnitReport,
  getTaskReport,
  listTasks,
  overrideVerdict,
  rejectVerdict,
} from '../api/report'
import type {
  AuditRecord,
  Evaluation,
  EvidenceItem,
  EvidencePack,
  HumanTaskSummary,
  Issue,
  RunReport,
  TaskListEntry,
  TaskReport,
  VerdictHistoryItem,
  VerdictOutcome,
} from '../api/report'
import { useToast } from '../components/Toast'
import { useProject } from '../context/ProjectContext'

const OUTCOMES: VerdictOutcome[] = ['pass', 'fail', 'blocked', 'cannot_verify', 'error']
const OVERRIDE_OUTCOMES: VerdictOutcome[] = ['pass', 'cannot_verify', 'blocked', 'fail', 'error']
const TEXT_KINDS = new Set(['dom_snapshot', 'network', 'console', 'log', 'db_snapshot'])
const KIND_LABEL: Record<string, string> = {
  screenshot: '页面截图',
  dom_snapshot: 'DOM 快照',
  network: 'Network 请求',
  console: 'Console 日志',
  trace: 'Trace 文件',
  db_snapshot: 'DB 快照',
  log: '日志',
  video: '录屏',
}

interface ReportQuery {
  task?: string
  run?: string
}

interface EvidenceContent {
  text?: string
  json?: unknown
  error?: string
}

type ActionKind = 'confirm' | 'reject' | 'override'

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/**
 * 解析报告页 hash query：兼容既有 `task` / `run`，并接受 `taskId` / `runId` 别名。
 * 写入时统一用 `task` / `run`（`writeReportQuery`），保持既有链接兼容。
 */
function readReportQuery(): ReportQuery {
  if (typeof window === 'undefined') return {}
  const raw = window.location.hash.replace(/^#\/?/, '')
  const index = raw.indexOf('?')
  if (index < 0) return {}
  const params = new URLSearchParams(raw.slice(index + 1))
  return {
    task: params.get('task') || params.get('taskId') || undefined,
    run: params.get('run') || params.get('runId') || undefined,
  }
}

function writeReportQuery(task: string, run?: string): void {
  if (typeof window === 'undefined') return
  const params = new URLSearchParams()
  if (task) params.set('task', task)
  if (run) params.set('run', run)
  const qs = params.toString()
  window.history.replaceState(null, '', `#/report${qs ? `?${qs}` : ''}`)
}

function outcomeClass(outcome: string): string {
  switch (outcome) {
    case 'pass':
      return 'b-pass'
    case 'fail':
      return 'b-fail'
    case 'cannot_verify':
      return 'b-cv'
    case 'blocked':
      return 'b-blocked'
    case 'error':
      return 'b-error'
    default:
      return 'b-draft'
  }
}

const OUTCOME_TEXT: Record<string, string> = {
  pass: '全部断言通过且必需证据齐全；无人工动作也需要保留审计记录。',
  fail: '断言不匹配，表示预期与实际行为不一致；请核对断言结果与证据。',
  blocked: '执行被阻塞（如前置操作失败或环境不可用），需查看阻断原因与证据。',
  cannot_verify: '证据不足或断言无法验证，需要人工确认或补充证据。',
  error: '执行链路异常（如定位器/等待超时、环境连接失败），非产品判定（非产品失败）；请修正执行后重跑。',
}

const OUTCOME_SYMBOL: Record<string, string> = {
  pass: '✓',
  fail: '✗',
  blocked: '■',
  cannot_verify: '?',
  error: '!',
}

function outcomeTitle(outcome: string): string {
  switch (outcome) {
    case 'pass':
      return '通过 (pass)'
    case 'fail':
      return '失败 (fail)'
    case 'blocked':
      return '阻塞 (blocked)'
    case 'cannot_verify':
      return '无法验证 (cannot_verify)'
    case 'error':
      return '执行异常 (error)'
    default:
      return outcome
  }
}

function countOf(summary: Record<string, number>, key: string): number {
  return summary[key] ?? 0
}

function formatRate(rate: number | null | undefined): string {
  if (typeof rate !== 'number' || !Number.isFinite(rate)) return '—'
  return `${(rate * 100).toFixed(1)}%`
}

function formatBytes(size: number): string {
  if (!Number.isFinite(size) || size < 0) return '—'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / (1024 * 1024)).toFixed(2)} MB`
}

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max)}…` : text
}

function shortSha(sha: string): string {
  return sha.length > 12 ? `${sha.slice(0, 12)}…` : sha
}

function fmtTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString()
}

function formatDurationBetween(start: string | null | undefined, end: string | null | undefined): string | null {
  if (!start || !end) return null
  const startMs = new Date(start).getTime()
  const endMs = new Date(end).getTime()
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs < startMs) return null
  const seconds = Math.round((endMs - startMs) / 1000)
  if (seconds < 60) return `${seconds}s`
  const minutes = Math.floor(seconds / 60)
  const rest = seconds % 60
  if (minutes < 60) return rest ? `${minutes}m${rest}s` : `${minutes}m`
  const hours = Math.floor(minutes / 60)
  return `${hours}h${minutes % 60}m`
}

function runModeLabel(mode: string | null | undefined): string | null {
  if (!mode) return null
  if (mode === 'full') return '全量回归'
  if (mode === 'smoke') return '冒烟回归'
  return mode
}

function recordBadgeClass(action: string): string {
  switch (action) {
    case 'verdict.confirm':
      return 'b-pass'
    case 'verdict.reject':
      return 'b-fail'
    case 'verdict.override':
      return 'b-brand'
    default:
      return 'b-draft'
  }
}

function recordLabel(action: string): string {
  switch (action) {
    case 'verdict.confirm':
      return 'confirm'
    case 'verdict.reject':
      return 'reject'
    case 'verdict.override':
      return 'override'
    default:
      return action
  }
}

function compactValue(value: unknown): string {
  if (value === undefined || value === null) return '—'
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

// ------------------------------------------------------------------ 证据展示

function NetworkTable({ data }: { data: unknown }) {
  const rows = Array.isArray(data) ? data.filter(isRecord) : []
  if (!rows.length) return <div className="ev-empty">Network 抓包为空（0 条）</div>
  return (
    <div className="tbl-wrap">
      <table className="tbl">
        <thead>
          <tr>
            <th>#</th>
            <th>方法</th>
            <th>URL</th>
            <th>状态</th>
            <th>响应体摘要</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => {
            const response = isRecord(row.response) ? row.response : null
            const rawStatus = row.status ?? response?.status ?? null
            const status = rawStatus === null || rawStatus === undefined ? '—' : String(rawStatus)
            const body = typeof response?.body === 'string' ? response.body : ''
            const failure = typeof row.failure === 'string' ? row.failure : ''
            const bad = failure !== '' || (typeof rawStatus === 'number' && rawStatus >= 400)
            const truncated = response?.truncated === true
            return (
              <tr key={index} className={bad ? 'row-bad' : undefined}>
                <td className="mono">{String(row.seq ?? index + 1)}</td>
                <td className="mono">{String(row.method ?? '?')}</td>
                <td className="mono url-cell" title={String(row.url ?? '')}>
                  {String(row.url ?? '')}
                </td>
                <td className="mono">{status}</td>
                <td className="body-cell">
                  {failure ? (
                    <span className="ev-error">{failure}</span>
                  ) : body ? (
                    <code className="mono body-preview">{truncate(body, 240)}</code>
                  ) : (
                    <span className="muted">—</span>
                  )}
                  {truncated && <span className="badge b-cv">截断</span>}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function ConsoleList({ data }: { data: unknown }) {
  const rows = Array.isArray(data) ? data.filter(isRecord) : []
  if (!rows.length) return <div className="ev-empty">Console 日志为空（0 条）</div>
  return (
    <div className="console-list">
      {rows.map((row, index) => {
        const type = String(row.type ?? 'log')
        const cls =
          type === 'error'
            ? 'console-line c-err'
            : type === 'warning' || type === 'warn'
              ? 'console-line c-warn'
              : 'console-line'
        return (
          <div key={index} className={cls}>
            <span className="console-seq">{String(row.seq ?? index + 1)}</span>
            <span className="console-type">{type}</span>
            <span className="console-text">{String(row.text ?? '')}</span>
          </div>
        )
      })}
    </div>
  )
}

function renderEvidenceContent(item: EvidenceItem, content: EvidenceContent) {
  if (content.error) return <div className="ev-error">证据加载失败：{content.error}</div>
  if (item.kind === 'network') return <NetworkTable data={content.json} />
  if (item.kind === 'console') return <ConsoleList data={content.json} />
  const text = content.text ?? ''
  if (!text) return <div className="ev-empty">（空）</div>
  if (item.kind === 'dom_snapshot') {
    return (
      <details className="ev-details">
        <summary>查看 DOM 快照（{text.length.toLocaleString()} 字符）</summary>
        <pre className="ev-pre">{truncate(text, 12000)}</pre>
      </details>
    )
  }
  return <pre className="ev-pre">{truncate(text, 8000)}</pre>
}

function EvidenceItemBlock({ item, content }: { item: EvidenceItem; content?: EvidenceContent }) {
  const title = item.label ?? KIND_LABEL[item.kind] ?? item.kind
  const meta = `${item.key} · ${formatBytes(item.size_bytes)}${item.truncated ? ' · 已截断' : ''}${item.redacted ? ' · 已脱敏' : ''}`
  const head = (
    <div className="eh">
      <span className="eh-title">
        {item.required && <span className="req-dot" title="必需证据" />}
        {title}
      </span>
      <span className="tag">{meta}</span>
    </div>
  )
  if (TEXT_KINDS.has(item.kind)) {
    return (
      <div className={item.kind === 'network' ? 'ev-block ev-wide' : 'ev-block'}>
        {head}
        {content ? renderEvidenceContent(item, content) : <div className="ev-empty">正在加载证据内容…</div>}
      </div>
    )
  }
  return (
    <div className="ev-block">
      {head}
      <div className="ev-actions">
        <a className="btn sm" href={apiUrl(item.url)} download>
          下载 {title}
        </a>
        <span className="muted mono">{shortSha(item.sha256)}</span>
      </div>
    </div>
  )
}

function EvidenceViewer({ pack }: { pack: EvidencePack }) {
  const items = pack.items
  const textItems = useMemo(() => items.filter((item) => TEXT_KINDS.has(item.kind)), [items])
  const contentKey = textItems.map((item) => `${item.sha256}:${item.kind}`).join('|')
  const [contents, setContents] = useState<Record<string, EvidenceContent>>({})
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    let cancelled = false
    setContents({})
    if (!textItems.length) {
      setLoading(false)
      return
    }
    setLoading(true)
    Promise.all(
      textItems.map(async (item) => {
        try {
          if (item.kind === 'network' || item.kind === 'console') {
            const json = await fetchEvidenceJson<unknown>(apiUrl(item.url))
            return [item.sha256, { json }] as const
          }
          const text = await fetchEvidenceText(apiUrl(item.url))
          return [item.sha256, { text }] as const
        } catch (error) {
          return [item.sha256, { error: errorMessage(error) }] as const
        }
      }),
    ).then((entries) => {
      if (cancelled) return
      const next: Record<string, EvidenceContent> = {}
      for (const [sha, content] of entries) next[sha] = content
      setContents(next)
      setLoading(false)
    })
    return () => {
      cancelled = true
    }
    // contentKey 已覆盖文本证据集合的变化；textItems 由 items 直接派生。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pack.id, contentKey])

  const screenshots = items.filter((item) => item.kind === 'screenshot')
  const others = items.filter((item) => item.kind !== 'screenshot')

  return (
    <div className="evid-root">
      {loading && <div className="evid-loading">正在加载证据内容…</div>}
      {pack.missing_required.length > 0 && (
        <div className="warn-box">
          缺失必需证据：{pack.missing_required.join('、')}（证据完整度{' '}
          {Math.round(pack.completeness * 100)}%）
        </div>
      )}
      {items.length === 0 && <div className="ev-empty">证据包为空。</div>}
      {screenshots.length > 0 && (
        <div className="evid-shots">
          {screenshots.map((item) => (
            <figure className="shot" key={item.key}>
              <a className="shot-link" href={apiUrl(item.url)} target="_blank" rel="noreferrer">
                <img src={apiUrl(item.url)} alt={item.label ?? '页面截图'} loading="lazy" />
              </a>
              <figcaption className="shot-cap">
                <b>{item.label ?? '页面截图'}</b>
                <span>
                  {item.key} · {formatBytes(item.size_bytes)}
                  {item.truncated ? ' · 已截断' : ''}
                  {item.redacted ? ' · 已脱敏' : ''}
                </span>
              </figcaption>
            </figure>
          ))}
        </div>
      )}
      {others.length > 0 && (
        <div className="evid-grid">
          {others.map((item) => (
            <EvidenceItemBlock key={item.key} item={item} content={contents[item.sha256]} />
          ))}
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------ 报告子块

function RequiredEvidenceCell({ evaluation }: { evaluation: Evaluation }) {
  const items = Array.isArray(evaluation.required_evidence) ? evaluation.required_evidence : []
  const hasRequiredCount =
    typeof evaluation.evidence_required === 'number' && Number.isFinite(evaluation.evidence_required)
  const hasSatisfiedCount =
    typeof evaluation.evidence_satisfied === 'number' && Number.isFinite(evaluation.evidence_satisfied)
  if (!items.length && !hasRequiredCount && !hasSatisfiedCount) {
    return <span className="muted">—</span>
  }
  const required = hasRequiredCount ? evaluation.evidence_required! : items.length
  const satisfied = hasSatisfiedCount
    ? evaluation.evidence_satisfied!
    : items.filter((item) => item.satisfied).length
  const complete = required === 0 || satisfied >= required
  return (
    <div className={`req-ev ${complete ? 'is-complete' : 'is-missing'}`}>
      {items.length > 0 && (
        <div className="req-ev-list">
          {items.map((item, index) => (
            <span
              key={`${item.kind}-${index}`}
              className={`req-ev-item ${item.satisfied ? 'ok' : 'missing'}`}
              title={`${item.kind} · ${item.label || item.kind} · ${item.satisfied ? '已满足' : '缺失'}`}
            >
              {item.label || item.kind} {item.satisfied ? '✓' : '✕'}
            </span>
          ))}
        </div>
      )}
      <span className="req-ev-count">
        {satisfied}/{required} 项
      </span>
    </div>
  )
}

function AssertionsTable({ evaluations }: { evaluations: Evaluation[] }) {
  if (!evaluations.length) {
    return (
      <div className="card report-card">
        <div className="card-h">
          <h2 className="card-title">断言结果</h2>
          <span className="more">0 条</span>
        </div>
        <div className="card-b">
          <div className="empty">本次运行没有断言求值结果。</div>
        </div>
      </div>
    )
  }
  return (
    <div className="card report-card">
      <div className="card-h">
        <div>
          <h2 className="card-title">断言结果</h2>
          <p className="card-sub">
            判定为 pass 必须所有断言 matched 且断言级必需证据齐全；缺证不能算 pass
          </p>
        </div>
        <span className="more">{evaluations.length} 条</span>
      </div>
      <div className="card-b">
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr>
                <th>#</th>
                <th>类型</th>
                <th>目标</th>
                <th>预期</th>
                <th>实际</th>
                <th>所需证据</th>
                <th>比较器</th>
                <th>结果</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              {evaluations.map((evaluation, index) => (
                <tr key={evaluation.key ?? index}>
                  <td className="mono">{index + 1}</td>
                  <td>
                    <span className="badge b-draft">{evaluation.kind ?? '—'}</span>
                  </td>
                  <td className="mono cell-wrap">{evaluation.target ?? evaluation.step_key ?? '—'}</td>
                  <td className="mono cell-wrap">{compactValue(evaluation.expected)}</td>
                  <td className="mono cell-wrap">{compactValue(evaluation.actual)}</td>
                  <td>
                    <RequiredEvidenceCell evaluation={evaluation} />
                  </td>
                  <td className="mono">{evaluation.comparator}</td>
                  <td>
                    <span
                      className={`badge ${
                        evaluation.status === 'matched'
                          ? 'b-pass'
                          : evaluation.status === 'mismatched'
                            ? 'b-fail'
                            : 'b-cv'
                      }`}
                    >
                      {evaluation.status}
                    </span>
                  </td>
                  <td className="cell-wrap">
                    {evaluation.reason_code && <code className="mono reason-code">{evaluation.reason_code}</code>}
                    {evaluation.reason && <span className="reason-text">{evaluation.reason}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

function ConfirmRecords({ records }: { records: AuditRecord[] }) {
  if (!records.length) return null
  return (
    <div className="confirm-records">
      {records.map((record, index) => {
        const after = record.after
        const comment = after && typeof after.comment === 'string' ? after.comment : ''
        const overrideOutcome =
          record.action === 'verdict.override' && after && typeof after.outcome === 'string'
            ? after.outcome
            : ''
        return (
          <div className="record-row" key={record.id ?? `${record.action}-${index}`}>
            <span className={`badge ${recordBadgeClass(record.action)}`}>{recordLabel(record.action)}</span>
            {overrideOutcome && <span className="badge b-draft">→ {overrideOutcome}</span>}
            <span className="record-meta">
              {record.actor} · {fmtTime(record.timestamp)}
            </span>
            {comment && <span className="record-comment">{comment}</span>}
          </div>
        )
      })}
    </div>
  )
}

function VerdictHistory({ history }: { history: VerdictHistoryItem[] }) {
  if (history.length <= 1) return null
  return (
    <div className="card report-card">
      <div className="card-h">
        <div>
          <h2 className="card-title">判定历史</h2>
          <p className="card-sub">Verdict 不可变；人工改判追加新记录，旧记录保留</p>
        </div>
        <span className="more">{history.length} 条</span>
      </div>
      <div className="card-b">
        <ol className="verdict-history">
          {history.map((item) => (
            <li key={item.verdict.id} className={item.is_current ? 'vh-row current' : 'vh-row'}>
              <span className={`badge ${outcomeClass(item.verdict.outcome)}`}>{item.verdict.outcome}</span>
              <code className="mono vh-id">{item.verdict.id}</code>
              <span className="vh-meta">
                {item.is_current ? '当前' : '历史'}
                {item.is_override ? ' · 人工改判' : ''} · {item.actor} · {fmtTime(item.created_at)}
              </span>
              {item.verdict.summary && <span className="vh-summary">{item.verdict.summary}</span>}
            </li>
          ))}
        </ol>
      </div>
    </div>
  )
}

function HumanTasksCard({ tasks }: { tasks: HumanTaskSummary[] }) {
  const pending = tasks.filter((task) => task.status === 'pending')
  const resolved = tasks.filter((task) => task.status !== 'pending')
  if (!tasks.length) return null
  return (
    <div className="card report-card">
      <div className="card-h">
        <div>
          <h2 className="card-title">待人工确认</h2>
          <p className="card-sub">人工确认节点聚合（由任务状态机产生，本页只读展示）</p>
        </div>
        <span className="more">
          {pending.length} 待处理 / {resolved.length} 已处理
        </span>
      </div>
      <div className="card-b">
        {[...pending, ...resolved].map((task) => (
          <div className="human-row" key={task.id}>
            <span className={`badge ${task.status === 'pending' ? 'b-cv' : 'b-draft'}`}>{task.status}</span>
            <div className="human-main">
              <div className="human-title">{task.title}</div>
              <div className="human-meta">
                {task.kind} · {fmtTime(task.created_at)}
                {task.resolved_by ? ` · ${task.resolved_by} · ${fmtTime(task.resolved_at)}` : ''}
                {task.decision ? ` · 决定：${task.decision}` : ''}
              </div>
              {task.comment && <div className="human-comment">{task.comment}</div>}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

function NonPassIssuesCard({ issues }: { issues: Issue[] }) {
  if (!issues.length) return null
  return (
    <div className="card report-card">
      <div className="card-h">
        <div>
          <h2 className="card-title">非 pass 运行汇总</h2>
          <p className="card-sub">列出所有当前判定不是 pass 的运行（含 blocked / cannot_verify / error / fail）</p>
        </div>
        <span className="more">{issues.length} 条</span>
      </div>
      <div className="card-b">
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr>
                <th>运行</th>
                <th>用例</th>
                <th>结果</th>
                <th>原因码 / 摘要</th>
              </tr>
            </thead>
            <tbody>
              {issues.map((issue) => (
                <tr key={issue.run_id}>
                  <td className="mono">{issue.run_id}</td>
                  <td className="mono">
                    {issue.case_id} <span className="muted">v{issue.case_version}</span>
                  </td>
                  <td>
                    <span className={`badge ${outcomeClass(issue.outcome)}`}>{issue.outcome}</span>
                  </td>
                  <td className="cell-wrap">
                    {issue.reason_codes.map((code) => (
                      <code className="mono reason-code" key={code}>
                        {code}
                      </code>
                    ))}
                    {issue.summary && <span className="reason-text">{issue.summary}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ 主组件

/** 加载 / 空态 / 错误态共用的页头 + 状态卡布局。 */
function ReportStateLayout({
  projectName,
  onRefresh,
  children,
}: {
  projectName: string
  onRefresh: () => void
  children: ReactNode
}) {
  return (
    <div className="report-page">
      <header className="page-head report-head">
        <div>
          <h1 className="page-title">报告与证据</h1>
          <p className="page-sub">
            查看运行报告、证据包与人工确认记录
            {projectName ? ` · 当前项目 ${projectName}` : ''}
          </p>
        </div>
        <div className="report-actions">
          <button className="btn sm" type="button" onClick={onRefresh}>
            刷新
          </button>
        </div>
      </header>
      <div className="card report-state">
        <div className="card-b">{children}</div>
      </div>
    </div>
  )
}

export function ReportPage() {
  const { toast } = useToast()
  const {
    currentProject,
    status: projectStatus,
    error: projectError,
    reload: reloadProjects,
  } = useProject()
  const projectId = currentProject?.id ?? null
  const projectName = currentProject?.name ?? ''
  const projectLoading = !currentProject && projectStatus === 'loading'
  const projectFailed = !currentProject && projectStatus === 'error'

  const [query, setQuery] = useState<ReportQuery>(() => readReportQuery())
  useEffect(() => {
    const sync = () => setQuery(readReportQuery())
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [])

  // 切换项目：清掉 URL 中上一项目的 task/run 选择；任务列表随后按新项目重新加载并自动选中。
  const lastProjectRef = useRef<string | null | undefined>(undefined)
  useEffect(() => {
    const previous = lastProjectRef.current
    lastProjectRef.current = projectId
    if (!previous || previous === projectId) return
    writeReportQuery('')
    setQuery({})
  }, [projectId])

  // 任务列表（按当前项目过滤；项目未就绪时不请求，绝不退化为全量任务）
  const [tasks, setTasks] = useState<TaskListEntry[]>([])
  const [tasksLoaded, setTasksLoaded] = useState(false)
  const [tasksError, setTasksError] = useState<string | null>(null)
  const [tasksTick, setTasksTick] = useState(0)
  useEffect(() => {
    if (!projectId) {
      setTasks([])
      setTasksLoaded(false)
      setTasksError(null)
      return
    }
    let cancelled = false
    setTasks([])
    setTasksLoaded(false)
    setTasksError(null)
    listTasks({ project_id: projectId, limit: 200 })
      .then((res) => {
        if (cancelled) return
        // 后端已按 project_id 过滤；这里再按 project_id 兜底，绝不展示其他项目的任务。
        setTasks((res.tasks ?? []).filter((entry) => entry.project_id === projectId))
      })
      .catch((error) => {
        if (cancelled) return
        setTasksError(errorMessage(error))
      })
      .finally(() => {
        if (cancelled) return
        setTasksLoaded(true)
      })
    return () => {
      cancelled = true
    }
  }, [projectId, tasksTick])

  const taskId = query.task
  const needsRunLookup = Boolean(query.run && !query.task)

  // 纯 runId 深链（#/report?runId=...）：先查运行所属任务，再校验它属于当前项目。
  const [runLookupTick, setRunLookupTick] = useState(0)
  const [runLookupLoading, setRunLookupLoading] = useState(false)
  const [runLookupError, setRunLookupError] = useState<string | null>(null)
  useEffect(() => {
    if (!needsRunLookup || !projectId) {
      setRunLookupLoading(false)
      setRunLookupError(null)
      return
    }
    if (!tasksLoaded || tasksError) return
    const runId = query.run
    if (!runId) return
    const controller = new AbortController()
    setRunLookupLoading(true)
    setRunLookupError(null)
    getRunRef(runId, controller.signal)
      .then((info) => {
        if (controller.signal.aborted) return
        const ownerTaskId = info.task_id ?? null
        if (!ownerTaskId) {
          setRunLookupError(`运行 ${runId} 没有关联的任务，无法在报告页定位。`)
          return
        }
        const ownerTask = tasks.find(
          (entry) => entry.id === ownerTaskId && entry.project_id === projectId,
        )
        if (!ownerTask) {
          setRunLookupError(
            `运行 ${runId} 不属于当前项目「${projectName || projectId}」（或其所属任务不在当前项目任务列表中）。`,
          )
          return
        }
        writeReportQuery(ownerTaskId, runId)
        setQuery({ task: ownerTaskId, run: runId })
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return
        if (err instanceof ApiError && err.kind === 'aborted') return
        setRunLookupError(`无法定位运行 ${runId}：${errorMessage(err)}`)
      })
      .finally(() => {
        if (controller.signal.aborted) return
        setRunLookupLoading(false)
      })
    return () => controller.abort()
  }, [needsRunLookup, projectId, projectName, tasksLoaded, tasksError, tasks, query.run, runLookupTick])

  // 无 task 参数时自动选中当前项目的第一个任务；纯 runId 深链先等定位结果。
  useEffect(() => {
    if (!projectId || !tasksLoaded || tasksError || taskId || query.run || !tasks.length) return
    const first = tasks[0].id
    writeReportQuery(first)
    setQuery({ task: first })
  }, [projectId, tasksLoaded, tasksError, taskId, query.run, tasks])

  const task = useMemo(
    () =>
      projectId
        ? tasks.find((entry) => entry.id === taskId && entry.project_id === projectId) ?? null
        : null,
    [tasks, taskId, projectId],
  )
  const taskInProject = Boolean(task)

  // 报告加载（任务必须属于当前项目；否则不请求，避免展示其他项目的数据）
  const [report, setReport] = useState<TaskReport | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [reloadTick, setReloadTick] = useState(0)
  const reload = useCallback(() => setReloadTick((value) => value + 1), [])

  useEffect(() => {
    if (!projectId || !taskId || !taskInProject) {
      setReport(null)
      setLoading(false)
      setError(null)
      return
    }
    const controller = new AbortController()
    setLoading(true)
    setError(null)
    getTaskReport(taskId, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return
        setReport(data)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        if (err instanceof ApiError && err.kind === 'aborted') return
        setError(errorMessage(err))
        setReport(null)
      })
      .finally(() => {
        if (controller.signal.aborted) return
        setLoading(false)
      })
    return () => controller.abort()
  }, [projectId, taskId, taskInProject, reloadTick])

  // 报告内容与当前任务 / 项目不一致时不展示（防止旧项目报告残留一帧）。
  const viewReport = useMemo(() => {
    if (!report || !task || !projectId) return null
    if (report.task?.id !== task.id) return null
    if (report.task?.project_id && report.task.project_id !== projectId) return null
    return report
  }, [report, task, projectId])

  // 运行选择
  const [pickedRunId, setPickedRunId] = useState<string | null>(null)
  useEffect(() => {
    setPickedRunId(null)
  }, [taskId])
  const runs = viewReport?.runs ?? []
  const selectedRun = useMemo<RunReport | null>(() => {
    if (!runs.length) return null
    if (query.run) {
      const byQuery = runs.find((run) => run.run_id === query.run)
      if (byQuery) return byQuery
      // URL 明确指定了运行但该任务下没有：返回空，由页面给出真实空态，不静默换成其他运行。
      if (viewReport && !loading) return null
    }
    if (pickedRunId) {
      const picked = runs.find((run) => run.run_id === pickedRunId)
      if (picked) return picked
    }
    if (viewReport?.focus_run_id) {
      const focused = runs.find((run) => run.run_id === viewReport.focus_run_id)
      if (focused) return focused
    }
    const issueRunId = viewReport?.issues[0]?.run_id
    if (issueRunId) {
      const byIssue = runs.find((run) => run.run_id === issueRunId)
      if (byIssue) return byIssue
    }
    return runs[0]
  }, [runs, pickedRunId, query.run, viewReport, loading])
  const runParamMissing = Boolean(
    query.run && viewReport && !loading && !runs.some((run) => run.run_id === query.run),
  )

  const selectTask = (nextTaskId: string) => {
    if (!nextTaskId) return
    setPickedRunId(null)
    setReport(null)
    setError(null)
    writeReportQuery(nextTaskId)
    setQuery({ task: nextTaskId })
  }

  const selectRun = (runId: string) => {
    if (!taskId) return
    setPickedRunId(runId)
    writeReportQuery(taskId, runId)
    setQuery((prev) => ({ ...prev, task: taskId, run: runId }))
  }

  const selectIssue = (issue: Issue) => {
    selectRun(issue.run_id)
  }

  const refreshAll = () => {
    reload()
    setTasksTick((value) => value + 1)
    setRunLookupTick((value) => value + 1)
    if (projectStatus === 'error') void reloadProjects()
  }

  // JUnit 导出（按当前选中的 run；无 run 时按任务导出）
  const [junit, setJunit] = useState<{
    xml: string
    filename: string
    runId: string | null
    taskId: string
  } | null>(null)
  const [junitLoading, setJunitLoading] = useState(false)

  useEffect(() => {
    setJunit(null)
  }, [taskId])

  const openJUnit = async () => {
    if (!taskId || junitLoading) return
    setJunitLoading(true)
    const runId = selectedRun?.run_id ?? null
    try {
      const xml = runId
        ? await getRunJUnitReport(runId)
        : await getTaskJUnitReport(taskId)
      setJunit({
        xml,
        filename: `traceproof-${runId ?? taskId}.xml`,
        runId,
        taskId,
      })
      toast('ok', `已获取 JUnit XML（${runId ?? taskId}）`)
    } catch (err) {
      toast('err', `JUnit 获取失败：${errorMessage(err)}`)
    } finally {
      setJunitLoading(false)
    }
  }

  const downloadJUnit = () => {
    if (!junit) return
    const blob = new Blob([junit.xml], { type: 'application/xml;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = junit.filename
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    toast('ok', `已下载 ${junit.filename}`)
  }

  const copyJUnit = async () => {
    if (!junit) return
    try {
      if (!navigator.clipboard?.writeText) throw new Error('当前环境不支持剪贴板写入')
      await navigator.clipboard.writeText(junit.xml)
      toast('ok', '已复制 JUnit XML')
    } catch (err) {
      toast('err', `复制失败：${errorMessage(err)}`)
    }
  }

  // 人工动作
  const [action, setAction] = useState<ActionKind | null>(null)
  const [comment, setComment] = useState('')
  const [overrideOutcome, setOverrideOutcome] = useState<VerdictOutcome>('cannot_verify')
  const [submitting, setSubmitting] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  const verdict = selectedRun?.verdict ?? null
  useEffect(() => {
    setAction(null)
    setComment('')
    setActionError(null)
    setOverrideOutcome(verdict && verdict.outcome === 'cannot_verify' ? 'pass' : 'cannot_verify')
  }, [selectedRun?.run_id, verdict?.id, verdict?.outcome])

  const openAction = (kind: ActionKind) => {
    setActionError(null)
    setAction(kind)
  }

  const submitAction = async (event: FormEvent) => {
    event.preventDefault()
    if (!verdict || !action || submitting) return
    const trimmed = comment.trim()
    if (action === 'override' && !trimmed) {
      setActionError('改判必须填写原因（写入新 Verdict 的 summary 与审计记录）')
      return
    }
    setSubmitting(true)
    setActionError(null)
    try {
      if (action === 'confirm') {
        await confirmVerdict(verdict.id, trimmed || undefined)
        toast('ok', '已记录人工确认（原判定保持不变，仅追加审计）')
      } else if (action === 'reject') {
        await rejectVerdict(verdict.id, trimmed || undefined)
        toast('ok', '已记录人工否决（原判定保持不变，仅追加审计）')
      } else {
        await overrideVerdict(verdict.id, overrideOutcome, trimmed)
        toast('ok', `已改判为 ${overrideOutcome}，追加新 Verdict，原记录保留`)
      }
      setAction(null)
      setComment('')
      setActionError(null)
      reload()
    } catch (err) {
      const message = errorMessage(err)
      setActionError(message)
      toast('err', message)
    } finally {
      setSubmitting(false)
    }
  }

  // 渲染：先处理项目上下文 / 任务列表 / 深链定位。任何状态都不退化为全量任务。
  if (projectLoading) {
    return (
      <ReportStateLayout projectName="" onRefresh={refreshAll}>
        <div className="empty">正在加载项目…</div>
      </ReportStateLayout>
    )
  }
  if (!projectId) {
    return (
      <ReportStateLayout projectName="" onRefresh={refreshAll}>
        {projectFailed ? (
          <>
            <div className="ev-error">项目列表加载失败：{projectError ?? '未知错误'}</div>
            <div className="state-actions">
              <button className="btn sm" type="button" onClick={() => void reloadProjects()}>
                重试加载项目
              </button>
            </div>
          </>
        ) : (
          <div className="empty">暂无项目。请先在侧栏创建或选择一个项目，再查看报告。</div>
        )}
      </ReportStateLayout>
    )
  }
  if (!tasksLoaded) {
    return (
      <ReportStateLayout projectName={projectName} onRefresh={refreshAll}>
        <div className="empty">正在加载当前项目的任务列表…</div>
      </ReportStateLayout>
    )
  }
  if (tasksError) {
    return (
      <ReportStateLayout projectName={projectName} onRefresh={refreshAll}>
        <div className="ev-error">任务列表加载失败：{tasksError}</div>
        <div className="state-actions">
          <button className="btn sm" type="button" onClick={refreshAll}>
            重试
          </button>
        </div>
      </ReportStateLayout>
    )
  }
  if (needsRunLookup) {
    return (
      <ReportStateLayout projectName={projectName} onRefresh={refreshAll}>
        {runLookupError ? (
          <>
            <div className="ev-error">{runLookupError}</div>
            <div className="state-actions">
              <button
                className="btn sm"
                type="button"
                onClick={() => setRunLookupTick((value) => value + 1)}
              >
                重试定位
              </button>
              <button
                className="btn sm"
                type="button"
                onClick={() => {
                  writeReportQuery('')
                  setQuery({})
                }}
              >
                查看当前项目任务
              </button>
            </div>
          </>
        ) : (
          <div className="empty">
            {runLookupLoading ? '正在根据运行 ID 定位所属任务…' : '准备定位运行…'}
          </div>
        )}
      </ReportStateLayout>
    )
  }
  if (!taskId) {
    return (
      <ReportStateLayout projectName={projectName} onRefresh={refreshAll}>
        {!tasks.length ? (
          <div className="empty">当前项目暂无任务。请先在生成工作台或 CLI 创建任务后刷新。</div>
        ) : (
          <div className="empty">正在选择任务…</div>
        )}
      </ReportStateLayout>
    )
  }
  if (!task) {
    return (
      <ReportStateLayout projectName={projectName} onRefresh={refreshAll}>
        <div className="empty">
          任务 {taskId} 不存在或不属于当前项目「{projectName}」；已按当前项目过滤任务，不会展示其他项目的数据。
        </div>
        <div className="state-actions">
          <button
            className="btn sm"
            type="button"
            onClick={() => {
              writeReportQuery('')
              setQuery({})
            }}
          >
            查看当前项目任务
          </button>
        </div>
      </ReportStateLayout>
    )
  }

  const summary = viewReport?.summary
  const byOutcome = summary?.by_outcome ?? {}
  const passCount = countOf(byOutcome, 'pass')
  const outcomeTotal = OUTCOMES.reduce(
    (total, outcome) => total + countOf(byOutcome, outcome),
    0,
  )
  const assertionEvidence = summary?.assertion_evidence ?? null
  const flakyCount =
    typeof summary?.flaky === 'number' && Number.isFinite(summary.flaky) ? summary.flaky : null
  const runHeadline = selectedRun
    ? [
        selectedRun.run_id,
        runModeLabel(selectedRun.manifest?.mode),
        selectedRun.env ?? null,
        selectedRun.created_at ? fmtTime(selectedRun.created_at) : null,
        formatDurationBetween(selectedRun.created_at, selectedRun.ended_at),
      ]
        .filter(Boolean)
        .join(' · ')
    : null

  return (
    <div className="report-page">
      <header className="page-head report-head">
        <div>
          <h1 className="page-title">报告与证据</h1>
          <p className="page-sub">
            {runHeadline ??
              (task
                ? `${task.id} · ${task.type} · ${task.status}${task.goal ? ` · ${truncate(task.goal, 80)}` : ''}`
                : taskId)}{' '}
            · 当前项目 {projectName}
          </p>
        </div>
        <div className="report-actions">
          <label className="report-field">
            任务
            <select
              className="report-select"
              aria-label="选择任务"
              value={taskId}
              onChange={(event) => selectTask(event.target.value)}
            >
              {tasks.map((entry) => (
                <option key={entry.id} value={entry.id}>
                  {entry.id} · {entry.type} · {entry.status}
                </option>
              ))}
            </select>
          </label>
          <label className="report-field">
            运行
            <select
              className="report-select"
              aria-label="选择运行"
              value={selectedRun?.run_id ?? (runParamMissing ? query.run ?? '' : '')}
              disabled={!runs.length}
              onChange={(event) => selectRun(event.target.value)}
            >
              {runParamMissing && (
                <option value={query.run}>{query.run}（不属于当前任务/项目）</option>
              )}
              {!runs.length && <option value="">（无运行）</option>}
              {runs.map((run) => (
                <option key={run.run_id} value={run.run_id}>
                  {run.run_id}
                  {run.verdict ? ` · ${run.verdict.outcome}` : ''}
                </option>
              ))}
            </select>
          </label>
          <button className="btn sm" type="button" onClick={refreshAll} disabled={loading}>
            {loading ? '刷新中…' : '刷新'}
          </button>
          <button
            className="btn sm"
            type="button"
            onClick={openJUnit}
            disabled={junitLoading}
            title="导出当前选定运行的 JUnit XML（走真实 API，不使用假 XML）"
          >
            {junitLoading ? 'JUnit 获取中…' : 'JUnit 输出'}
          </button>
        </div>
      </header>

      {projectStatus === 'error' && projectError && currentProject && (
        <div className="warn-box">
          项目列表刷新失败：{projectError}（当前沿用已加载的项目上下文）
        </div>
      )}

      {loading && !viewReport && (
        <div className="card report-state">
          <div className="card-b">
            <div className="empty">正在加载报告…</div>
          </div>
        </div>
      )}

      {error && !loading && (
        <div className="card report-state">
          <div className="card-b">
            <div className="ev-error">报告加载失败：{error}</div>
            <div className="state-actions">
              <button className="btn sm" type="button" onClick={reload}>
                重试
              </button>
            </div>
          </div>
        </div>
      )}

      {runParamMissing && !loading && (
        <div className="card report-state">
          <div className="card-b">
            <div className="warn-box">
              运行 {query.run} 不属于当前任务 / 当前项目，或该运行不存在；已按当前项目与任务过滤，不会展示其他项目的数据。
            </div>
            <div className="state-actions">
              <button
                className="btn sm"
                type="button"
                onClick={() => {
                  writeReportQuery(taskId)
                  setPickedRunId(null)
                  setQuery({ task: taskId })
                }}
              >
                查看该任务最近运行
              </button>
            </div>
          </div>
        </div>
      )}

      {viewReport && summary && (
        <>
          {/* v0.7 KPI：有效通过率 / 断言级证据 / flaky 标签 / 待人工确认 */}
          <div className="grid g4 report-kpis">
            <div className="kpi">
              <div className="kpi-label">有效通过率</div>
              <div className="kpi-value">
                {formatRate(summary.effective_pass_rate)}
                <small>
                  （{passCount} / {outcomeTotal}）
                </small>
              </div>
              <div className="kpi-note">
                pass ÷ 五态判定之和（pass / fail / error / cannot_verify / blocked）
              </div>
            </div>
            <div className="kpi">
              <div className="kpi-label">断言级证据</div>
              <div className="kpi-value">
                {formatRate(assertionEvidence?.rate)}
                {assertionEvidence && (
                  <small>
                    （{assertionEvidence.satisfied} / {assertionEvidence.required} 项）
                  </small>
                )}
              </div>
              <div className="kpi-note">
                {assertionEvidence
                  ? `断言所需证据 ${assertionEvidence.required} 项，已满足 ${assertionEvidence.satisfied} 项`
                  : '后端未返回断言级证据统计（旧数据缺失显示 —）'}
              </div>
            </div>
            <div className="kpi">
              <div className="kpi-label">flaky 标签</div>
              <div className="kpi-value">{flakyCount === null ? '—' : flakyCount}</div>
              <div className="kpi-note">重试通过仍打 flaky 标签；保留风险视图，不据此算作 pass</div>
            </div>
            <div className="kpi">
              <div className="kpi-label">待人工确认</div>
              <div className="kpi-value">{summary.human_tasks_pending}</div>
              <div className="kpi-note">
                确认 {countOf(summary.confirmations, 'verdict.confirm')} / 否决{' '}
                {countOf(summary.confirmations, 'verdict.reject')} / 改判{' '}
                {countOf(summary.confirmations, 'verdict.override')}
              </div>
            </div>
          </div>

          {/* 汇总卡 */}
          <div className="card report-summary">
            <div className="card-b">
              <div className="summary-badges">
                {OUTCOMES.map((outcome) => (
                  <span key={outcome} className={`badge ${outcomeClass(outcome)}`}>
                    {outcome} {countOf(summary.by_outcome, outcome)}
                  </span>
                ))}
                {summary.flaky > 0 && <span className="badge b-flaky">flaky 标签 {summary.flaky}</span>}
                <span className="summary-note">
                  证据完整度{' '}
                  {summary.min_evidence_completeness === null
                    ? '—'
                    : `${Math.round(summary.min_evidence_completeness * 100)}%`}{' '}
                  · 运行 {summary.total_runs} · 判定 {summary.total_verdicts} · 确认{' '}
                  {countOf(summary.confirmations, 'verdict.confirm')} / 否决{' '}
                  {countOf(summary.confirmations, 'verdict.reject')} / 改判{' '}
                  {countOf(summary.confirmations, 'verdict.override')} · 待人工{' '}
                  {summary.human_tasks_pending}
                </span>
              </div>
              <div
                className="meter"
                role="img"
                aria-label={`判定分布：${OUTCOMES.map((outcome) => `${outcome} ${countOf(summary.by_outcome, outcome)}`).join('，')}`}
              >
                {summary.total_verdicts > 0 ? (
                  OUTCOMES.filter((outcome) => countOf(summary.by_outcome, outcome) > 0).map((outcome) => {
                    const count = countOf(summary.by_outcome, outcome)
                    return (
                      <i
                        key={outcome}
                        className={`m-${outcome}`}
                        style={{ width: `${(count / summary.total_verdicts) * 100}%` }}
                        title={`${outcome} ${count}`}
                      />
                    )
                  })
                ) : (
                  <i className="m-empty" style={{ width: '100%' }} />
                )}
              </div>
            </div>
          </div>

          {!runs.length && (
            <div className="card report-state">
              <div className="card-b">
                <div className="empty">该任务暂无运行报告。请先执行任务后刷新。</div>
              </div>
            </div>
          )}

          {runs.length > 0 && (
            <div className="report-layout">
              {/* 左：失败与待确认 */}
              <aside className="report-issues card report-card">
                <div className="card-h">
                  <div>
                    <h2 className="card-title">失败与待确认</h2>
                    <p className="card-sub">非 pass 运行优先展示</p>
                  </div>
                  <span className="more">{viewReport.issues.length}</span>
                </div>
                <div className="card-b">
                  {viewReport.issues.length === 0 ? (
                    <div className="empty">全部运行均为 pass，或无运行记录。</div>
                  ) : (
                    <div className="issue-list">
                      {viewReport.issues.map((issue) => (
                        <button
                          key={issue.run_id}
                          type="button"
                          className={selectedRun?.run_id === issue.run_id ? 'mini on' : 'mini'}
                          onClick={() => selectIssue(issue)}
                        >
                          <span className={`badge ${outcomeClass(issue.outcome)}`}>{issue.outcome}</span>
                          <span className="mini-body">
                            <span className="mini-t">{issue.case_id}</span>
                            <span className="mini-s">
                              {issue.reason_codes.join(' · ') || issue.summary || '—'}
                            </span>
                            <span className="mini-s">
                              {issue.run_id} · {issue.assertions.length} 条未通过断言
                            </span>
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </aside>

              {/* 右：当前运行详情 */}
              <div className="report-stack">
                {selectedRun && (
                  <>
                    {selectedRun.verdict ? (
                      <div className={`vbanner vb-${selectedRun.verdict.outcome}`}>
                        <div className="vmark" aria-hidden="true">
                          {OUTCOME_SYMBOL[selectedRun.verdict.outcome] ?? '?'}
                        </div>
                        <div className="vbody">
                          <div className="vt">
                            {outcomeTitle(selectedRun.verdict.outcome)}
                            <span className="muted mono v-runid">
                              {selectedRun.run_id} · {selectedRun.verdict.case_id} v
                              {selectedRun.verdict.case_version}
                            </span>
                          </div>
                          <div className="vs">
                            {selectedRun.verdict.summary || OUTCOME_TEXT[selectedRun.verdict.outcome] || ''}
                          </div>
                          <div className="vmeta">
                            <span className="badge b-draft">
                              证据 {selectedRun.evidence_pack?.completeness !== undefined
                                ? `${Math.round(selectedRun.evidence_pack.completeness * 100)}%`
                                : '—'}
                            </span>
                            <span className="badge b-draft">引擎 {selectedRun.verdict.engine_version}</span>
                            <span className="muted mono">{fmtTime(selectedRun.verdict.computed_at)}</span>
                            {selectedRun.verdict.labels.map((label) => (
                              <span className="badge b-info" key={label}>
                                {label}
                              </span>
                            ))}
                            {selectedRun.verdict.reason_codes.map((code) => (
                              <code className="mono reason-code" key={code}>
                                {code}
                              </code>
                            ))}
                          </div>
                        </div>
                      </div>
                    ) : (
                      <div className="vbanner">
                        <div className="vmark" aria-hidden="true">
                          ·
                        </div>
                        <div className="vbody">
                          <div className="vt">该运行尚未产生判定</div>
                          <div className="vs">
                            运行状态 {selectedRun.status}；等待判定生成后可在此查看证据与人工动作。
                          </div>
                        </div>
                      </div>
                    )}

                    <AssertionsTable evaluations={selectedRun.evaluations} />

                    <div className="card report-card">
                      <div className="card-h">
                        <div>
                          <h2 className="card-title">证据包</h2>
                          <p className="card-sub">
                            {selectedRun.evidence_pack
                              ? `证据完整度 ${Math.round(selectedRun.evidence_pack.completeness * 100)}% · ${selectedRun.evidence_pack.items.length} 项 · 证据包 ${selectedRun.evidence_pack.id}`
                              : '该运行尚未关联证据包'}
                          </p>
                        </div>
                        {selectedRun.evidence_pack && (
                          <span className="more">证据 hash {shortSha(selectedRun.evidence_pack.manifest_hash)}</span>
                        )}
                      </div>
                      <div className="card-b">
                        {selectedRun.evidence_pack ? (
                          <EvidenceViewer pack={selectedRun.evidence_pack} />
                        ) : (
                          <div className="empty">没有可展示的证据包。</div>
                        )}
                      </div>
                    </div>

                    {selectedRun.verdict && (
                      <div className="card report-card">
                        <div className="card-h">
                          <div>
                            <h2 className="card-title">人工确认</h2>
                            <p className="card-sub">
                              确认 / 否决仅追加审计，不改判定；改判会追加新 Verdict（supersedes 原判定）
                            </p>
                          </div>
                          <span className="more">当前判定 {selectedRun.verdict.id}</span>
                        </div>
                        <div className="card-b">
                          <div className="confirmbar">
                            <div className="confirmbar-text">
                              当前结果 <b>{selectedRun.verdict.outcome}</b>。
                              {selectedRun.verdict.summary
                                ? `判定摘要：${selectedRun.verdict.summary}`
                                : OUTCOME_TEXT[selectedRun.verdict.outcome] ?? ''}
                            </div>
                            <button
                              type="button"
                              className="btn sm primary"
                              onClick={() => openAction('confirm')}
                              disabled={submitting}
                            >
                              确认判定
                            </button>
                            <button
                              type="button"
                              className="btn sm danger"
                              onClick={() => openAction('reject')}
                              disabled={submitting}
                            >
                              否决判定
                            </button>
                            <button
                              type="button"
                              className="btn sm"
                              onClick={() => openAction('override')}
                              disabled={submitting}
                            >
                              改判…
                            </button>
                          </div>

                          {action && (
                            <form className="confirm-panel" onSubmit={submitAction}>
                              {action === 'confirm' && (
                                <div className="panel-title">确认当前判定（仅追加审计记录）</div>
                              )}
                              {action === 'reject' && (
                                <div className="panel-title">
                                  否决当前判定（仅追加审计记录；如需改变结果请使用改判）
                                </div>
                              )}
                              {action === 'override' && (
                                <>
                                  <div className="panel-title">改判为新的判定结果（追加新 Verdict，保留旧记录）</div>
                                  <div className="field-label">新的判定结果</div>
                                  <div className="outcome-pills">
                                    {OVERRIDE_OUTCOMES.map((outcome) => (
                                      <button
                                        key={outcome}
                                        type="button"
                                        className="btn mini"
                                        aria-pressed={overrideOutcome === outcome}
                                        disabled={submitting}
                                        onClick={() => setOverrideOutcome(outcome)}
                                      >
                                        {outcome}
                                      </button>
                                    ))}
                                  </div>
                                </>
                              )}
                              <label className="field-label" htmlFor="report-action-comment">
                                {action === 'override' ? '改判原因（必填）' : '备注（可选）'}
                              </label>
                              <textarea
                                id="report-action-comment"
                                className="inp"
                                rows={3}
                                maxLength={2000}
                                value={comment}
                                placeholder={
                                  action === 'override'
                                    ? '说明为什么改判以及依据哪条证据，例如：人工核查截图与接口响应后确认…'
                                    : '可记录确认依据或备注，例如：已人工核对截图与接口响应…'
                                }
                                disabled={submitting}
                                onChange={(event) => setComment(event.target.value)}
                              />
                              {actionError && <div className="ev-error">{actionError}</div>}
                              <div className="panel-actions">
                                <button type="submit" className="btn sm primary" disabled={submitting}>
                                  {submitting
                                    ? '提交中…'
                                    : action === 'confirm'
                                      ? '提交确认'
                                      : action === 'reject'
                                        ? '提交否决'
                                        : '提交改判'}
                                </button>
                                <button
                                  type="button"
                                  className="btn sm"
                                  disabled={submitting}
                                  onClick={() => {
                                    setAction(null)
                                    setActionError(null)
                                  }}
                                >
                                  取消
                                </button>
                              </div>
                            </form>
                          )}

                          <ConfirmRecords records={selectedRun.confirmations} />
                        </div>
                      </div>
                    )}

                    <VerdictHistory history={selectedRun.verdict_history} />

                    {selectedRun.verdict && selectedRun.verdict.reason_codes.length > 0 && (
                      <div className="card report-card">
                        <div className="card-h">
                          <h2 className="card-title">判定依据</h2>
                          <span className="more">证据 hash {shortSha(selectedRun.verdict.evidence_hash)}</span>
                        </div>
                        <div className="card-b">
                          <div className="basis-grid">
                            <span className="field-label">reason_codes</span>
                            <span>
                              {selectedRun.verdict.reason_codes.map((code) => (
                                <code className="mono reason-code" key={code}>
                                  {code}
                                </code>
                              ))}
                            </span>
                            <span className="field-label">evidence_hash</span>
                            <code className="mono cell-wrap">{selectedRun.verdict.evidence_hash}</code>
                            <span className="field-label">evidence_completeness</span>
                            <span>
                              {Math.round(selectedRun.verdict.evidence_completeness * 100)}%
                              {selectedRun.verdict.labels.length > 0 &&
                                ` · labels: ${selectedRun.verdict.labels.join(', ')}`}
                            </span>
                          </div>
                        </div>
                      </div>
                    )}
                  </>
                )}
              </div>
            </div>
          )}

          <NonPassIssuesCard issues={viewReport.issues} />
          <HumanTasksCard tasks={viewReport.human_tasks} />

          <div className="report-foot">
            报告生成于 {fmtTime(viewReport.generated_at)} · 数据均来自任务存储只读聚合
            {viewReport.focus_run_id ? ` · 重点运行 ${viewReport.focus_run_id}` : ''}
          </div>
        </>
      )}

      {junit && (
        <div
          className="junit-mask"
          role="presentation"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) setJunit(null)
          }}
        >
          <div
            className="junit-modal"
            role="dialog"
            aria-modal="true"
            aria-label="JUnit 输出预览"
          >
            <div className="junit-head">
              <div>
                <h3>JUnit 输出</h3>
                <p className="junit-sub">
                  {junit.runId ? `运行 ${junit.runId}` : `任务 ${junit.taskId}`} · {junit.filename}{' '}
                  · {junit.xml.length.toLocaleString()} 字符（真实 API 返回的 XML）
                </p>
              </div>
              <button type="button" className="btn sm" onClick={() => setJunit(null)}>
                关闭
              </button>
            </div>
            <div className="callout junit-warn">
              <span className="k">警示</span>
              <span>
                多数 CI 会把 skipped 当通过，请同时读取 skipped message 与 traceproof.* 属性，不能据此把 skipped 算作 pass。
                error（执行异常）对应 XML 中的 &lt;error type="ExecutionError"&gt;；请结合
                traceproof.* 与 traceproof.flaky_tag 解读，不要当作产品失败或通过。
              </span>
            </div>
            <pre className="junit-pre">{junit.xml}</pre>
            <div className="junit-foot">
              <button type="button" className="btn sm primary" onClick={downloadJUnit}>
                下载 {junit.filename}
              </button>
              <button type="button" className="btn sm" onClick={copyJUnit}>
                复制 XML
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
