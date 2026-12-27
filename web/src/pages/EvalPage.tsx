/**
 * 评测与设置（MS5 G5-4 / T5-4，只读最小版）。
 * 三块只读内容：① 种子缺陷基准的最新指标结果（6 项指标 + 阈值提示）；
 * ② 最近评测列表与选中详情（metric_items 表 + config 快照）；
 * ③ 模型与版本信息（EvalModelInfo，不含密钥字段）。
 * 后端 T5-5 评测接口已接入；api/eval.ts 仅在显式 `?mock=1|true` 时使用本地演示数据，
 * 真实请求失败（网络 / 404 / 5xx）会在页面展示错误与重试，不自动降级。
 * 评测是平台级 `seed-demo` 基准：后端 EvalRunRow 无项目归属，本页只展示当前项目
 * 上下文作参考，不按项目过滤、不伪造项目级数据。运行通过 API/CLI 发起，本页只读。
 */
import { useEffect, useMemo, useState } from 'react'
import {
  METRIC_DEFINITIONS,
  MOCK_EVAL_BENCHMARK_INFO,
  formatMetricDetails,
  formatMetricValue,
  getEvalDataSource,
  getEvalModelInfo,
  getEvalRunDetail,
  listEvalRuns,
  metricDefinition,
  metricPassesGoal,
  retryEvalApi,
  type EvalDataSource,
  type EvalMetric,
  type EvalModelInfo,
  type EvalRunDetail,
  type EvalRunStatus,
  type EvalRunSummary,
  type MetricDefinition,
  type MetricUnit,
} from '../api/eval'
import { ApiError } from '../api/client'
import { readApiError, type ApiErrorInfo } from '../api/projects'
import { useProject } from '../context/ProjectContext'
import '../styles/eval.css'

// ---------------------------------------------------------------- 展示映射 / 工具

const STATUS_META: Record<EvalRunStatus, { label: string; badge: string }> = {
  pending: { label: '待运行', badge: 'b-plain' },
  running: { label: '运行中', badge: 'b-info' },
  completed: { label: '已完成', badge: 'b-pass' },
  failed: { label: '失败', badge: 'b-fail' },
  blocked: { label: '受阻', badge: 'b-blocked' },
}

const UNIT_LABEL: Record<MetricUnit, string> = {
  ratio: '比例',
  usd: '美元',
  seconds: '秒',
  count: '计数',
  bool: '布尔',
}

function isAbortError(error: unknown): boolean {
  return error instanceof ApiError && error.kind === 'aborted'
}

/** 行内错误文案：message + HTTP 状态 + 错误码（不重复展示已出现在 message 里的 code）。 */
function describeError(error: ApiErrorInfo): string {
  const title = error.message || error.code || '未知错误'
  const meta: string[] = []
  if (error.status > 0) meta.push(`HTTP ${error.status}`)
  if (error.code && error.code !== 'unknown_error' && !title.includes(error.code)) {
    meta.push(`code=${error.code}`)
  }
  return meta.length > 0 ? `${title}（${meta.join(' · ')}）` : title
}

/** 本地时区时间：short = MM-DD HH:mm（列表），full = YYYY-MM-DD HH:mm（详情）。 */
function formatDateTime(value: string | null | undefined, mode: 'short' | 'full' = 'full'): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number): string => String(n).padStart(2, '0')
  const datePart =
    mode === 'short'
      ? `${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
      : `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
  return `${datePart} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function modelLine(run: EvalRunSummary): string {
  if (!run.model) return '模型未记录'
  return run.model_version ? `${run.model} @ ${run.model_version}` : run.model
}

/** 列表“指标摘要”列：检出/误报/证据三项比例，缺省返回 null。 */
function metricsSummary(metrics: Record<string, number> | null | undefined): string | null {
  if (!metrics) return null
  const parts: string[] = []
  const push = (name: string, label: string): void => {
    const value = metrics[name]
    if (typeof value !== 'number' || !Number.isFinite(value)) return
    const def = metricDefinition(name)
    parts.push(`${label} ${formatMetricValue(def?.unit ?? 'ratio', value)}`)
  }
  push('detection_rate', '检出')
  push('false_positive_rate', '误报')
  push('evidence_completeness', '证据')
  return parts.length > 0 ? parts.join(' · ') : null
}

function repeatFromConfig(config: Record<string, unknown> | null | undefined): number | null {
  const value = config?.repeat
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

/**
 * repeat 展示：契约 summary 不含 repeat，优先使用已加载详情里的 config.repeat，
 * 其次 mock 展示扩展 `run.repeat`，都没有时显示“—”。
 */
function repeatLabel(run: EvalRunSummary, detail: EvalRunDetail | null): string {
  if (detail && detail.id === run.id) {
    const fromDetail = repeatFromConfig(detail.config)
    if (fromDetail !== null) return String(fromDetail)
  }
  if (typeof run.repeat === 'number' && Number.isFinite(run.repeat)) return String(run.repeat)
  return '—'
}

/** 列表排序：created_at 倒序；时间不可解析时保持原顺序。 */
function sortRuns(items: EvalRunSummary[]): EvalRunSummary[] {
  return [...items].sort((a, b) => {
    const diff = Date.parse(b.created_at) - Date.parse(a.created_at)
    return Number.isFinite(diff) ? diff : 0
  })
}

function prettyJson(value: unknown): string {
  try {
    const text = JSON.stringify(value, null, 2)
    return text ?? '—'
  } catch {
    return String(value)
  }
}

function unitOfMetric(item: EvalMetric): MetricUnit {
  if (item.unit && item.unit in UNIT_LABEL) return item.unit
  return metricDefinition(item.name)?.unit ?? 'count'
}

/**
 * 详情指标行：优先 metric_items；为空时从 metrics 汇总回退（unit 按指标约定推断，
 * 页面会附加“由 metrics 回退”的说明）。两者都为空则返回空数组。
 */
function detailMetricItems(detail: EvalRunDetail): { items: EvalMetric[]; derived: boolean } {
  const rawItems = Array.isArray(detail.metric_items) ? detail.metric_items : []
  if (rawItems.length > 0) return { items: rawItems, derived: false }
  const metrics = detail.metrics && typeof detail.metrics === 'object' ? detail.metrics : {}
  const items: EvalMetric[] = Object.entries(metrics).map(([name, value]) => ({
    name,
    value,
    unit: metricDefinition(name)?.unit ?? 'ratio',
    details: {},
  }))
  return { items, derived: items.length > 0 }
}

// ---------------------------------------------------------------- 小组件

function SourceBadge({ source }: { source: EvalDataSource | null }) {
  if (!source) return null
  return source === 'mock' ? (
    <span className="badge b-cv" title="显式 ?mock=1|true 演示模式：展示本地 mock 演示数据">
      演示数据
    </span>
  ) : (
    <span className="badge b-pass" title="数据来自实时 API">
      实时数据
    </span>
  )
}

function StatusBadge({ status }: { status: EvalRunStatus }) {
  const meta = STATUS_META[status] ?? { label: status, badge: 'b-plain' }
  return <span className={`badge ${meta.badge}`}>{meta.label}</span>
}

function LoadingBlock({ label }: { label: string }) {
  return (
    <div className="eval-state is-loading" role="status" aria-live="polite">
      <span className="eval-spinner" aria-hidden="true" />
      <span>{label}</span>
    </div>
  )
}

function EmptyBlock({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="eval-state is-empty">
      <div className="eval-state-title">{title}</div>
      {hint ? <p className="eval-state-text">{hint}</p> : null}
    </div>
  )
}

function ErrorBlock({ title, error, onRetry }: { title: string; error: ApiErrorInfo; onRetry: () => void }) {
  return (
    <div className="eval-state is-error" role="alert">
      <div className="eval-state-title">{title}</div>
      <p className="eval-state-text">{describeError(error)}</p>
      <button type="button" className="btn sm" onClick={onRetry}>
        重试
      </button>
    </div>
  )
}

function MetricTile({ def, value }: { def: MetricDefinition; value: number | undefined }) {
  const numeric = typeof value === 'number' && Number.isFinite(value) ? value : null
  const pass = numeric === null ? null : metricPassesGoal(def, numeric)
  return (
    <div className="kpi eval-metric" title={def.description}>
      <div className="kpi-label">
        <span>{def.label}</span>
        <span className="eval-metric-code mono">{def.name}</span>
      </div>
      <div className="kpi-value">{numeric === null ? '—' : formatMetricValue(def.unit, numeric)}</div>
      <div className="eval-metric-foot">
        {numeric === null ? (
          <span className="badge b-plain">未上报</span>
        ) : pass === true ? (
          <span className="badge b-pass">达标</span>
        ) : pass === false ? (
          <span className="badge b-fail">未达标</span>
        ) : (
          <span className="badge b-plain">记录项</span>
        )}
        <span className="eval-metric-goal">{def.goal ? `阈值 ${def.goal.text}` : '不设阈值'}</span>
      </div>
    </div>
  )
}

function MetricItemsTable({ items, derived }: { items: EvalMetric[]; derived: boolean }) {
  return (
    <>
      {derived ? (
        <p className="note eval-table-note">
          metric_items 为空，以下由 metrics 汇总字段回退展示；单位按契约指标约定推断。
        </p>
      ) : null}
      <div className="eval-tbl-wrap">
        <table className="eval-tbl eval-metric-tbl">
          <thead>
            <tr>
              <th scope="col">指标</th>
              <th scope="col">值</th>
              <th scope="col">单位</th>
              <th scope="col">details</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, index) => {
              const def = metricDefinition(item.name)
              const unit = unitOfMetric(item)
              const numeric = Number.isFinite(item.value)
              const pass = def && numeric ? metricPassesGoal(def, item.value) : null
              return (
                <tr key={`${item.name}-${index}`}>
                  <td>
                    <div>{def?.label ?? item.name}</div>
                    <div className="mono eval-cell-sub">{item.name}</div>
                  </td>
                  <td className="eval-num">
                    <span className="mono">{numeric ? formatMetricValue(unit, item.value) : '—'}</span>
                    {pass === true ? <span className="badge b-pass eval-inline-badge">达标</span> : null}
                    {pass === false ? <span className="badge b-fail eval-inline-badge">未达标</span> : null}
                  </td>
                  <td>
                    <span className="mono" title={UNIT_LABEL[unit]}>
                      {unit}
                    </span>
                  </td>
                  <td>
                    <code className="eval-detail-json">{formatMetricDetails(item.details)}</code>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </>
  )
}

function ModelInfoBlock({ info }: { info: EvalModelInfo }) {
  const allowlist = Array.isArray(info.egress_allowlist) ? info.egress_allowlist : []
  return (
    <div className="eval-model-rows">
      <div className="meta-row">
        <span>provider</span>
        <span className="mono">{info.provider || '—'}</span>
      </div>
      <div className="meta-row">
        <span>model</span>
        <span className="mono">{info.model || '—'}</span>
      </div>
      <div className="meta-row">
        <span>model_version</span>
        <span className="mono">{info.model_version ?? '—'}</span>
      </div>
      <div className="meta-row">
        <span>image</span>
        <span className="mono eval-break">{info.image || '—'}</span>
      </div>
      <div className="meta-row">
        <span>image_digest</span>
        <span className="mono eval-break" title={info.image_digest ?? undefined}>
          {info.image_digest ?? '—'}
        </span>
      </div>
      <div className="meta-row">
        <span>runner_version</span>
        <span className="mono">{info.runner_version ?? '—'}</span>
      </div>
      <div className="meta-row">
        <span>allow_real_env</span>
        <span>
          <span className={`badge ${info.allow_real_env ? 'b-cv' : 'b-pass'}`}>
            {info.allow_real_env ? '允许真实环境' : '仅演示环境'}
          </span>{' '}
          <span className="mono">{String(info.allow_real_env)}</span>
        </span>
      </div>
      <div className="meta-row">
        <span>egress_allowlist</span>
        <span>
          {allowlist.length > 0 ? (
            <span className="eval-model-tags">
              {allowlist.map((item, index) => (
                <span key={`${item}-${index}`} className="tagx">
                  {item}
                </span>
              ))}
            </span>
          ) : (
            '—'
          )}
        </span>
      </div>
      <p className="note eval-model-note">
        以上字段来自 <span className="mono">EvalModelInfo</span>；契约明确不含密钥字段（API Key / Token 等），本页不会请求或展示凭据。
      </p>
    </div>
  )
}

// ---------------------------------------------------------------- 页面

export function EvalPage() {
  const {
    currentProject,
    status: projectStatus,
    error: projectError,
  } = useProject()
  const [runs, setRuns] = useState<EvalRunSummary[] | null>(null)
  const [runsLoading, setRunsLoading] = useState(true)
  const [runsError, setRunsError] = useState<ApiErrorInfo | null>(null)

  const [modelInfo, setModelInfo] = useState<EvalModelInfo | null>(null)
  const [modelLoading, setModelLoading] = useState(true)
  const [modelError, setModelError] = useState<ApiErrorInfo | null>(null)

  const [sources, setSources] = useState<{
    runs: EvalDataSource | null
    modelInfo: EvalDataSource | null
  } | null>(null)
  const [reloadTick, setReloadTick] = useState(0)

  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<EvalRunDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<ApiErrorInfo | null>(null)
  const [detailTick, setDetailTick] = useState(0)

  /** 清除显式演示模式覆盖并重新请求列表/模型信息（只读操作，无写入）。 */
  const retryAll = (): void => {
    retryEvalApi()
    setSources(null)
    setReloadTick(tick => tick + 1)
  }

  const retryDetail = (): void => {
    setDetailTick(tick => tick + 1)
  }

  // 列表 + 模型信息并行加载；补齐数据源标记。
  useEffect(() => {
    let cancelled = false
    const controller = new AbortController()

    setRunsLoading(true)
    setRunsError(null)
    setModelLoading(true)
    setModelError(null)

    void (async () => {
      const [runsResult, modelResult] = await Promise.allSettled([
        listEvalRuns(20, controller.signal),
        getEvalModelInfo(controller.signal),
      ])
      if (cancelled) return

      if (runsResult.status === 'fulfilled') {
        const sorted = sortRuns(runsResult.value.items)
        setRuns(sorted)
        setRunsError(null)
        setSelectedId(prev =>
          prev && sorted.some(item => item.id === prev) ? prev : sorted[0]?.id ?? null,
        )
      } else if (!isAbortError(runsResult.reason)) {
        setRuns([])
        setSelectedId(null)
        setRunsError(readApiError(runsResult.reason))
      }

      if (modelResult.status === 'fulfilled') {
        setModelInfo(modelResult.value)
        setModelError(null)
      } else if (!isAbortError(modelResult.reason)) {
        setModelInfo(null)
        setModelError(readApiError(modelResult.reason))
      }

      setRunsLoading(false)
      setModelLoading(false)
      // 只有真实请求成功（或已降级为 mock）才标注数据源；失败且无数据时不给“实时数据”徽标。
      const runsDataSource = getEvalDataSource('runs')
      const modelDataSource = getEvalDataSource('model-info')
      setSources({
        runs: runsResult.status === 'fulfilled' || runsDataSource === 'mock' ? runsDataSource : null,
        modelInfo:
          modelResult.status === 'fulfilled' || modelDataSource === 'mock' ? modelDataSource : null,
      })
    })()

    return () => {
      cancelled = true
      controller.abort()
    }
  }, [reloadTick])

  // 选中评测后加载详情（GET /api/evals/{eval_id}）；runs 刷新会触发重新拉取。
  useEffect(() => {
    if (!selectedId) {
      setDetail(null)
      setDetailError(null)
      setDetailLoading(false)
      return
    }
    let cancelled = false
    const controller = new AbortController()
    setDetail(null)
    setDetailError(null)
    setDetailLoading(true)
    getEvalRunDetail(selectedId, controller.signal)
      .then(result => {
        if (!cancelled) setDetail(result)
      })
      .catch(error => {
        if (!cancelled && !isAbortError(error)) {
          setDetail(null)
          setDetailError(readApiError(error))
        }
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false)
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [selectedId, detailTick, runs])

  const latestCompleted = useMemo(() => runs?.find(run => run.status === 'completed') ?? null, [runs])
  const detailItems = useMemo(() => (detail ? detailMetricItems(detail) : null), [detail])
  const detailRepeat = detail ? repeatFromConfig(detail.config) : null

  const runsList = runs ?? []
  const runsSource = sources?.runs ?? null
  const modelSource = sources?.modelInfo ?? null
  const isMock = runsSource === 'mock' || modelSource === 'mock'
  const allLive = runsSource === 'api' && modelSource === 'api'
  const projectLabel = currentProject
    ? `${currentProject.name}（${currentProject.id}）`
    : projectStatus === 'loading'
      ? '正在加载项目…'
      : projectStatus === 'error'
        ? `项目列表加载失败（${projectError ?? '未知错误'}）`
        : '暂无项目'

  return (
    <div className="eval-page">
      <div className="page-head">
        <div>
          <h1 className="page-title">评测与设置</h1>
          <p className="page-sub">
            种子缺陷基准的最新结果、最近评测与模型版本信息；运行由 API/CLI 发起，本页只读展示。
            {' '}当前项目：{projectLabel}
          </p>
        </div>
        <div className="head-actions">
          <span className="badge b-brand">只读</span>
          <span className="badge b-plain">最小版</span>
          {sources ? (
            isMock ? (
              <span className="badge b-cv">DEMO 演示数据</span>
            ) : allLive ? (
              <span className="badge b-pass">实时数据</span>
            ) : null
          ) : null}
        </div>
      </div>

      <div className="eval-demo" role="status">
        <span className="badge b-info">平台级</span>
        <div className="eval-demo-body">
          <div className="eval-demo-title">平台级基准（不随项目隔离）</div>
          <p className="eval-demo-text">
            评测为平台级 <span className="mono">seed-demo</span> 基准：后端评测运行不带项目归属，
            本页数据不按当前项目过滤。当前项目上下文：{projectLabel}（仅作展示，不影响评测数据）。
          </p>
        </div>
      </div>

      {sources && isMock ? (
        <div className="eval-demo" role="status">
          <span className="badge b-cv">DEMO</span>
          <div className="eval-demo-body">
            <div className="eval-demo-title">演示数据 · 本地 mock fixture</div>
            <p className="eval-demo-text">
              当前为显式演示模式（?mock=1|true），页面展示本地 mock fixture；去掉 mock 参数或点击“改用实时 API”即可切回真实接口。
              演示数据仅用于界面展示，不代表真实评测结论。
            </p>
          </div>
          <button type="button" className="btn sm" onClick={retryAll}>
            改用实时 API
          </button>
        </div>
      ) : null}

      {/* ① 基准结果：最新完成评测的 6 项指标或空态 */}
      <section className="card" aria-labelledby="eval-benchmark-title">
        <div className="card-h">
          <h2 className="card-title" id="eval-benchmark-title">
            基准结果
          </h2>
          <span className="card-sub">最新已完成评测 · 6 项指标</span>
          <div className="more eval-card-more">
            {latestCompleted ? <StatusBadge status={latestCompleted.status} /> : null}
            <SourceBadge source={runsSource} />
            {latestCompleted ? (
              <button type="button" className="btn mini" onClick={() => setSelectedId(latestCompleted.id)}>
                查看详情
              </button>
            ) : null}
          </div>
        </div>
        <div className="card-b">
          <div className="eval-bench-meta">
            <span className="eval-bench-name">{MOCK_EVAL_BENCHMARK_INFO.label}</span>
            <span className="badge b-plain mono">{MOCK_EVAL_BENCHMARK_INFO.id}</span>
            <span>{MOCK_EVAL_BENCHMARK_INFO.defect_count} 个种子缺陷</span>
            <span>
              {MOCK_EVAL_BENCHMARK_INFO.repeat_min}–{MOCK_EVAL_BENCHMARK_INFO.repeat_max} 次 repeat
            </span>
            <span className="eval-threshold-line">
              阈值：检出率 ≥ 70% · 误报率 ≤ 10% · 证据完整率 = 100%
            </span>
          </div>

          {runsLoading ? (
            <LoadingBlock label="正在加载基准结果…" />
          ) : runsError ? (
            <ErrorBlock title="基准结果加载失败" error={runsError} onRetry={retryAll} />
          ) : latestCompleted ? (
            <>
              <div className="eval-run-strip">
                <span className="mono">{latestCompleted.id}</span>
                <span title={latestCompleted.created_at}>{formatDateTime(latestCompleted.created_at)}</span>
                <span>{modelLine(latestCompleted)}</span>
                <span>repeat {repeatLabel(latestCompleted, detail)}</span>
              </div>
              <div className="eval-metrics">
                {METRIC_DEFINITIONS.map(def => (
                  <MetricTile key={def.name} def={def} value={latestCompleted.metrics?.[def.name]} />
                ))}
              </div>
              {runsSource === 'mock' ? (
                <p className="note eval-bench-note">以上指标为演示数据，不代表真实评测结论。</p>
              ) : null}
            </>
          ) : (
            <EmptyBlock
              title="暂无已完成的评测运行"
              hint="评测完成（status=completed）后，这里展示 6 项指标与阈值对照。可通过 POST /api/evals 或 traceproof eval --start 发起评测；本页面只读展示。"
            />
          )}
        </div>
      </section>

      {/* ② 最近评测 + ③ 模型与版本 */}
      <div className="grid g-2-1 mt">
        <section className="card" aria-labelledby="eval-runs-title">
          <div className="card-h">
            <h2 className="card-title" id="eval-runs-title">
              最近评测
            </h2>
            <span className="card-sub">最近 20 条 · 按创建时间倒序</span>
            <div className="more eval-card-more">
              <span className="eval-count">{runsList.length} 条</span>
              <SourceBadge source={runsSource} />
            </div>
          </div>
          {runsLoading ? (
            <div className="card-b">
              <LoadingBlock label="正在加载最近评测…" />
            </div>
          ) : runsError ? (
            <div className="card-b">
              <ErrorBlock title="最近评测加载失败" error={runsError} onRetry={retryAll} />
            </div>
          ) : runsList.length === 0 ? (
            <div className="card-b">
              <EmptyBlock
                title="还没有评测记录"
                hint="可通过 POST /api/evals 或 traceproof eval --start 发起评测；运行记录会出现在这里，本页面只读展示。"
              />
            </div>
          ) : (
            <div className="card-b flush">
              <div className="eval-tbl-wrap">
                <table className="eval-tbl eval-runs-tbl">
                  <thead>
                    <tr>
                      <th scope="col">评测</th>
                      <th scope="col">时间</th>
                      <th scope="col">状态</th>
                      <th scope="col">模型</th>
                      <th scope="col">repeat</th>
                      <th scope="col">指标摘要</th>
                    </tr>
                  </thead>
                  <tbody>
                    {runsList.map(run => {
                      const selected = run.id === selectedId
                      const summary = metricsSummary(run.metrics)
                      return (
                        <tr
                          key={run.id}
                          className={`click${selected ? ' sel' : ''}`}
                          tabIndex={0}
                          aria-label={`查看评测 ${run.id} 的指标明细与配置快照`}
                          aria-current={selected ? 'true' : undefined}
                          onClick={() => setSelectedId(run.id)}
                          onKeyDown={event => {
                            if (event.target !== event.currentTarget) return
                            if (event.key === 'Enter' || event.key === ' ') {
                              event.preventDefault()
                              setSelectedId(run.id)
                            }
                          }}
                        >
                          <td>
                            <div className="mono eval-id">{run.id}</div>
                            <div className="mono eval-cell-sub">{run.benchmark}</div>
                          </td>
                          <td title={run.created_at}>
                            <span className="eval-time">{formatDateTime(run.created_at, 'short')}</span>
                          </td>
                          <td>
                            <StatusBadge status={run.status} />
                          </td>
                          <td>
                            <div className="mono">{run.model ?? '—'}</div>
                            <div className="eval-cell-sub">{run.model_version ?? run.model_provider ?? '—'}</div>
                          </td>
                          <td className="eval-num">{repeatLabel(run, detail)}</td>
                          <td>
                            {summary ? (
                              <span className="eval-summary">{summary}</span>
                            ) : (
                              <span className="eval-cell-sub">暂无指标</span>
                            )}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>

        <section className="card eval-model-card" aria-labelledby="eval-model-title">
          <div className="card-h">
            <h2 className="card-title" id="eval-model-title">
              模型与版本
            </h2>
            <span className="card-sub">EvalModelInfo · 无密钥字段</span>
            <div className="more eval-card-more">
              <SourceBadge source={modelSource} />
            </div>
          </div>
          <div className="card-b">
            {modelLoading ? (
              <LoadingBlock label="正在加载模型与版本…" />
            ) : modelError ? (
              <ErrorBlock title="模型与版本加载失败" error={modelError} onRetry={retryAll} />
            ) : modelInfo ? (
              <ModelInfoBlock info={modelInfo} />
            ) : (
              <EmptyBlock title="暂无模型信息" hint="EvalModelInfo 接口尚未返回数据。" />
            )}
          </div>
        </section>
      </div>

      {/* ② 选中评测详情：metric_items 表 + config 快照 */}
      <section className="card mt" aria-labelledby="eval-detail-title">
        <div className="card-h">
          <h2 className="card-title" id="eval-detail-title">
            评测详情
          </h2>
          <span className="card-sub">
            {detail ? `${detail.id} · metric_items 与 config 快照` : '选择一条最近评测查看 metric_items 与配置快照'}
          </span>
          <div className="more eval-card-more">
            {detail ? <StatusBadge status={detail.status} /> : null}
            <SourceBadge source={runsSource} />
          </div>
        </div>
        <div className="card-b">
          {runsLoading ? (
            <LoadingBlock label="正在加载评测详情…" />
          ) : runsError ? (
            <EmptyBlock title="评测列表不可用" hint="修复最近评测的加载后，可从列表选择运行查看详情。" />
          ) : !selectedId ? (
            <EmptyBlock title="暂无可查看的评测" hint="最近评测列表为空。" />
          ) : detailLoading ? (
            <LoadingBlock label={`正在加载 ${selectedId} 的详情…`} />
          ) : detailError ? (
            <ErrorBlock title={`评测 ${selectedId} 详情加载失败`} error={detailError} onRetry={retryDetail} />
          ) : detail ? (
            <>
              <dl className="eval-kv">
                <div>
                  <dt>评测 ID</dt>
                  <dd className="mono">{detail.id}</dd>
                </div>
                <div>
                  <dt>基准</dt>
                  <dd className="mono">{detail.benchmark}</dd>
                </div>
                <div>
                  <dt>状态</dt>
                  <dd>
                    <StatusBadge status={detail.status} />
                  </dd>
                </div>
                <div>
                  <dt>repeat</dt>
                  <dd>{detailRepeat ?? '—'}</dd>
                </div>
                <div>
                  <dt>provider</dt>
                  <dd className="mono">{detail.model_provider ?? '—'}</dd>
                </div>
                <div>
                  <dt>模型</dt>
                  <dd className="mono">{detail.model ?? '—'}</dd>
                </div>
                <div>
                  <dt>模型版本</dt>
                  <dd className="mono">{detail.model_version ?? '—'}</dd>
                </div>
                <div>
                  <dt>runner 版本</dt>
                  <dd className="mono">{detail.runner_version ?? '—'}</dd>
                </div>
                <div>
                  <dt>创建时间</dt>
                  <dd>{formatDateTime(detail.created_at)}</dd>
                </div>
                <div>
                  <dt>开始时间</dt>
                  <dd>{formatDateTime(detail.started_at)}</dd>
                </div>
                <div>
                  <dt>结束时间</dt>
                  <dd>{formatDateTime(detail.ended_at)}</dd>
                </div>
                <div>
                  <dt>镜像摘要</dt>
                  <dd className="mono eval-break" title={detail.image_digest ?? undefined}>
                    {detail.image_digest ?? '—'}
                  </dd>
                </div>
              </dl>

              <div className="eval-detail-section">
                <h3 className="eval-detail-title">
                  指标明细 <span className="mono">metric_items</span>
                </h3>
                {detailItems && detailItems.items.length > 0 ? (
                  <MetricItemsTable items={detailItems.items} derived={detailItems.derived} />
                ) : (
                  <p className="note">
                    该评测暂无 metric_items
                    {detail.status === 'completed'
                      ? '，也没有可回退的 metrics 汇总。'
                      : '（运行尚未完成或未产出指标）。'}
                  </p>
                )}
              </div>

              <div className="eval-detail-section">
                <h3 className="eval-detail-title">
                  配置快照 <span className="mono">config</span>
                </h3>
                <pre className="eval-code">{prettyJson(detail.config ?? {})}</pre>
              </div>

              {detail.error ? (
                <div className="eval-detail-section">
                  <h3 className="eval-detail-title">
                    错误记录 <span className="mono">error</span>
                  </h3>
                  <pre className="eval-code eval-code-error">{prettyJson(detail.error)}</pre>
                </div>
              ) : null}
            </>
          ) : (
            <EmptyBlock title="暂无详情" hint="评测详情接口未返回数据。" />
          )}
        </div>
      </section>
    </div>
  )
}
