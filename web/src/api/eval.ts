/**
 * 评测 API 客户端（MS5 G5-4 / T5-4，只读最小版）。
 * 对齐 docs/ms5-api-contract.md v1.0 与 backend/traceproof/core/contracts/eval.py：
 *   - GET /api/evals                 → EvalRunList（items: EvalRunSummary[]，limit 默认 20）
 *   - GET /api/evals/model-info      → EvalModelInfo（不含任何密钥字段）
 *   - GET /api/evals/{eval_id}       → EvalRunDetail（metric_items + config 快照）
 * 后端 T5-5 已提供真实只读接口；本文件仅在显式 `?mock=1` 或网络/超时/服务端 5xx
 * （不含 501）时降级到本地 mock fixture，并明确标注“演示数据”。404/405/501 等
 * 业务或协议错误直接抛给页面错误态，不静默伪装为演示数据。
 * POST /api/evals（EvalRunCreate）由 API/CLI 发起，本只读页面不提供运行入口。
 */
import { ApiError, api, errorMessage } from './client'

// ---------------------------------------------------------------- DTO 类型（契约 v1.0）

export type EvalBenchmark = 'seed-demo'

/** 评测运行状态（契约 §3：pending / running / completed / failed / blocked）。 */
export type EvalRunStatus = 'pending' | 'running' | 'completed' | 'failed' | 'blocked'

/** 指标单位（契约 MetricUnit）。 */
export type MetricUnit = 'ratio' | 'usd' | 'seconds' | 'count' | 'bool'

/** 契约定义的 6 个指标名。 */
export type EvalMetricName =
  | 'detection_rate'
  | 'false_positive_rate'
  | 'evidence_completeness'
  | 'cost_usd'
  | 'human_duration_s'
  | 'repeat_consistency'

export type UtcDatetime = string

/** POST /api/evals 请求体（只读页面不发起；API/CLI 可直接创建评测运行）。 */
export interface EvalRunCreate {
  benchmark?: EvalBenchmark
  repeat?: number
}

/** 单个指标项；details 为可空对象（契约允许任意 JSON 细节）。 */
export interface EvalMetric {
  name: string
  value: number
  unit: MetricUnit
  details: Record<string, unknown>
}

/** GET /api/evals/model-info：模型与运行环境信息，契约不含密钥字段。 */
export interface EvalModelInfo {
  provider: string
  model: string
  model_version?: string | null
  image: string
  image_digest?: string | null
  runner_version?: string | null
  allow_real_env: boolean
  egress_allowlist: string[]
}

/** EvalRunSummary；metrics 为 name → number 的汇总字典。 */
export interface EvalRunSummary {
  id: string
  benchmark: EvalBenchmark
  status: EvalRunStatus
  created_at: UtcDatetime
  started_at?: UtcDatetime | null
  ended_at?: UtcDatetime | null
  model_provider?: string | null
  model?: string | null
  model_version?: string | null
  image_digest?: string | null
  runner_version?: string | null
  metrics: Record<string, number>
  error: Record<string, unknown> | null
  /**
   * mock 展示扩展：契约 EvalRunSummary 不含 repeat（repeat 位于 EvalRunDetail.config / EvalRunCreate）。
   * mock 列表用它完整展示列；真实 API 模式下 summary 不含该字段时页面先显示“—”，
   * 选中后从 detail.config.repeat 回填（详情接口已持久化 repeat）。
   */
  repeat?: number
}

/** GET /api/evals/{eval_id}：summary + metric_items + 配置快照。 */
export interface EvalRunDetail extends EvalRunSummary {
  metric_items: EvalMetric[]
  config: Record<string, unknown>
}

export interface EvalRunList {
  items: EvalRunSummary[]
}

// ---------------------------------------------------------------- 指标定义 / 格式化

export interface MetricGoal {
  kind: 'min' | 'max' | 'exact'
  value: number
  /** 页面阈值提示，例如 `≥ 70%`。 */
  text: string
}

export interface MetricDefinition {
  name: EvalMetricName
  label: string
  unit: MetricUnit
  goal: MetricGoal | null
  description: string
}

/**
 * 6 项指标与阈值（docs/ms5-api-contract.md §3 / V9 口径）：
 * 检出率 ≥ 70%、误报率 ≤ 10%、证据完整率 = 100%、重复运行结论一致（100%）。
 * 成本与人工耗时不设阈值，仅作记录。
 */
export const METRIC_DEFINITIONS: readonly MetricDefinition[] = [
  {
    name: 'detection_rate',
    label: '检出率',
    unit: 'ratio',
    goal: { kind: 'min', value: 0.7, text: '≥ 70%' },
    description: '种子缺陷基准集中被成功检出的缺陷占比',
  },
  {
    name: 'false_positive_rate',
    label: '误报率',
    unit: 'ratio',
    goal: { kind: 'max', value: 0.1, text: '≤ 10%' },
    description: '干净用例中被误报为缺陷的占比',
  },
  {
    name: 'evidence_completeness',
    label: '证据完整率',
    unit: 'ratio',
    goal: { kind: 'exact', value: 1, text: '= 100%' },
    description: '检出缺陷附带可复查证据的占比',
  },
  {
    name: 'cost_usd',
    label: '评测成本',
    unit: 'usd',
    goal: null,
    description: '本次评测模型调用的累计成本（美元）',
  },
  {
    name: 'human_duration_s',
    label: '人工耗时',
    unit: 'seconds',
    goal: null,
    description: '本次评测投入的人工介入耗时',
  },
  {
    name: 'repeat_consistency',
    label: '重复一致性',
    unit: 'ratio',
    goal: { kind: 'exact', value: 1, text: '= 100%（结论一致）' },
    description: '同一评测重复运行时结论保持一致的比例',
  },
]

/** 按指标名查定义；未知指标返回 undefined（由页面退化为原始 name 展示）。 */
export function metricDefinition(name: string): MetricDefinition | undefined {
  return METRIC_DEFINITIONS.find(def => def.name === name)
}

/** 判断指标值是否达到契约阈值；无阈值或非有限值返回 null（不展示达标徽标）。 */
export function metricPassesGoal(def: MetricDefinition, value: number): boolean | null {
  if (!def.goal || !Number.isFinite(value)) return null
  const tolerance = 1e-9
  if (def.goal.kind === 'min') return value >= def.goal.value - tolerance
  if (def.goal.kind === 'max') return value <= def.goal.value + tolerance
  return Math.abs(value - def.goal.value) <= tolerance
}

function formatSeconds(value: number): string {
  const total = Math.max(0, Math.round(value))
  if (total < 60) return `${total} 秒`
  const minutes = Math.floor(total / 60)
  const seconds = total % 60
  return seconds === 0 ? `${minutes} 分` : `${minutes} 分 ${seconds} 秒`
}

/** 按指标单位格式化数值：ratio→百分比、usd→美元、seconds→分/秒。 */
export function formatMetricValue(unit: MetricUnit, value: number): string {
  if (!Number.isFinite(value)) return '—'
  switch (unit) {
    case 'ratio':
      return `${Math.round(value * 1000) / 10}%`
    case 'usd':
      return `$${value.toFixed(2)}`
    case 'seconds':
      return formatSeconds(value)
    case 'count':
      return String(value)
    case 'bool':
      return value === 0 ? '否' : '是'
    default:
      return String(value)
  }
}

/** 把 metric_items[].details 压成一行可读文本（空对象显示“—”）。 */
export function formatMetricDetails(details: Record<string, unknown> | null | undefined): string {
  if (!details) return '—'
  const entries = Object.entries(details)
  if (entries.length === 0) return '—'
  return entries
    .map(([key, value]) => {
      let text: string
      if (typeof value === 'string') text = value
      else if (typeof value === 'number' || typeof value === 'boolean' || value === null) text = String(value)
      else {
        try {
          text = JSON.stringify(value) ?? String(value)
        } catch {
          text = String(value)
        }
      }
      return `${key}: ${text}`
    })
    .join(' · ')
}

// ---------------------------------------------------------------- 数据源 / 降级策略
//
// 按 family 粘性降级、`?mock=1` 强制演示、清除降级的 retryEvalApi()；仅在网络/超时/
// 服务端 5xx（不含 501）时降级，真实接口失败时不 console 报错，由页面用“演示数据”提示。

export type EvalDataSource = 'api' | 'mock'

/** runs：/evals 列表与详情；model-info：/evals/model-info。 */
export type EvalFamily = 'runs' | 'model-info'

const MOCK_LATENCY_MS = 160
const DEFAULT_LIST_LIMIT = 20
const MAX_LIST_LIMIT = 100

let forcedMock: boolean | null = null

const degraded: Record<EvalFamily, boolean> = { runs: false, 'model-info': false }

let lastFallbackMessage: string | null = null

function isForcedMock(): boolean {
  if (forcedMock !== null) return forcedMock
  forcedMock = false
  try {
    if (typeof window !== 'undefined') {
      const param = new URLSearchParams(window.location.search).get('mock')
      forcedMock = param === '1' || param === 'true'
    }
  } catch {
    forcedMock = false
  }
  return forcedMock
}

/**
 * 当前 family 的数据源：一旦降级为 mock 会保持粘性直到 retryEvalApi()，
 * 避免列表与详情/模型信息出现真实与 mock 混用。
 */
export function getEvalDataSource(family: EvalFamily): EvalDataSource {
  return isForcedMock() || degraded[family] ? 'mock' : 'api'
}

/** 清除降级标记与 `?mock=1` 强制（页面“重试 API 接线”/“重试”按钮使用）。 */
export function retryEvalApi(): void {
  forcedMock = false
  degraded.runs = false
  degraded['model-info'] = false
  lastFallbackMessage = null
}

/**
 * 仅当真实 API 曾失败并降级为 mock 时返回轻量提示；`?mock=1` 强制演示模式返回 null
 * （页面改用语料固定的演示模式说明）。
 */
export function getEvalFallbackMessage(): string | null {
  if (isForcedMock() || (!degraded.runs && !degraded['model-info'])) return null
  return lastFallbackMessage ?? '实时接口暂不可用，当前展示本地演示数据。'
}

function isFallbackError(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false
  if (error.kind === 'aborted') return false
  if (error.kind === 'network' || error.kind === 'timeout') return true
  // 5xx 服务端/网关错误可降级；501 表示接口明确未实现，必须暴露而非静默 mock。
  return error.kind === 'http' && error.status >= 500 && error.status !== 501
}

function mockDelay<T>(fn: () => T | Promise<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    window.setTimeout(() => {
      try {
        Promise.resolve(fn()).then(resolve, reject)
      } catch (error) {
        reject(error)
      }
    }, MOCK_LATENCY_MS)
  })
}

async function callFamily<T>(
  family: EvalFamily,
  real: () => Promise<T>,
  mock: () => T | Promise<T>,
): Promise<T> {
  if (isForcedMock() || degraded[family]) return mockDelay(() => mock())
  try {
    return await real()
  } catch (error) {
    if (!isFallbackError(error)) throw error
    degraded[family] = true
    lastFallbackMessage = `实时接口暂不可用（${errorMessage(error)}），当前展示本地演示数据。`
    return mockDelay(() => mock())
  }
}

// ---------------------------------------------------------------- mock fixture
//
// 数值对齐 examples/benchmark/sample-result.json 与 docs/ms5-api-contract.md §3；
// 额外 3 条运行用于覆盖“运行中 / 未达标 / 失败”状态。页面必须明确标注演示数据。

const MOCK_IMAGE_DIGEST =
  'sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef'

const MOCK_RUNNER_VERSION = 'runner 0.5.0'
const MOCK_MODEL_PROVIDER = 'openai_compatible'
const MOCK_MODEL = 'deepseek-v4.1-flash'
const MOCK_MODEL_VERSION = 'deepseek-v4.1-flash-1214'
const MOCK_IMAGE = 'traceproof-runner:local'
const MOCK_EGRESS_ALLOWLIST = ['demo-sut']

function mockConfig(repeat: number): Record<string, unknown> {
  return {
    repeat,
    allow_real_env: false,
    egress_allowlist: 'demo-sut',
  }
}

/** 与 sample-result.json 一致的 6 项指标明细。 */
const SAMPLE_METRIC_ITEMS: EvalMetric[] = [
  { name: 'detection_rate', value: 0.75, unit: 'ratio', details: { detected: 6, total: 8 } },
  {
    name: 'false_positive_rate',
    value: 0.05,
    unit: 'ratio',
    details: { false_positives: 1, clean_cases: 20 },
  },
  {
    name: 'evidence_completeness',
    value: 1,
    unit: 'ratio',
    details: { with_evidence: 8, total: 8 },
  },
  { name: 'cost_usd', value: 0.42, unit: 'usd', details: { calls: 12 } },
  { name: 'human_duration_s', value: 300, unit: 'seconds', details: { humans: 1 } },
  { name: 'repeat_consistency', value: 1, unit: 'ratio', details: { repeat: 3 } },
]

/** 较早一次的完成运行：故意未达阈值，用来展示达标/未达标徽标的差异。 */
const OLDER_METRIC_ITEMS: EvalMetric[] = [
  { name: 'detection_rate', value: 0.625, unit: 'ratio', details: { detected: 5, total: 8 } },
  {
    name: 'false_positive_rate',
    value: 0.15,
    unit: 'ratio',
    details: { false_positives: 3, clean_cases: 20 },
  },
  {
    name: 'evidence_completeness',
    value: 0.875,
    unit: 'ratio',
    details: { with_evidence: 7, total: 8 },
  },
  { name: 'cost_usd', value: 0.31, unit: 'usd', details: { calls: 9 } },
  { name: 'human_duration_s', value: 210, unit: 'seconds', details: { humans: 1 } },
  {
    name: 'repeat_consistency',
    value: 0.5,
    unit: 'ratio',
    details: { repeat: 2, consistent_runs: 1 },
  },
]

function metricSummary(items: EvalMetric[]): Record<string, number> {
  const metrics: Record<string, number> = {}
  for (const item of items) metrics[item.name] = item.value
  return metrics
}

/** mock 评测详情（按 created_at 降序排列，页面直接以此顺序渲染列表）。 */
export const MOCK_EVAL_RUN_DETAILS: EvalRunDetail[] = [
  {
    id: 'EVAL-261227-002',
    benchmark: 'seed-demo',
    status: 'running',
    created_at: '2026-12-27T00:15:00Z',
    started_at: '2026-12-27T00:15:02Z',
    ended_at: null,
    model_provider: MOCK_MODEL_PROVIDER,
    model: MOCK_MODEL,
    model_version: MOCK_MODEL_VERSION,
    image_digest: MOCK_IMAGE_DIGEST,
    runner_version: MOCK_RUNNER_VERSION,
    metrics: {},
    error: null,
    repeat: 1,
    metric_items: [],
    config: mockConfig(1),
  },
  {
    id: 'EVAL-261227-001',
    benchmark: 'seed-demo',
    status: 'completed',
    created_at: '2026-12-27T00:00:00Z',
    started_at: '2026-12-27T00:00:01Z',
    ended_at: '2026-12-27T00:08:00Z',
    model_provider: MOCK_MODEL_PROVIDER,
    model: MOCK_MODEL,
    model_version: MOCK_MODEL_VERSION,
    image_digest: MOCK_IMAGE_DIGEST,
    runner_version: MOCK_RUNNER_VERSION,
    metrics: metricSummary(SAMPLE_METRIC_ITEMS),
    error: null,
    repeat: 3,
    metric_items: SAMPLE_METRIC_ITEMS,
    config: mockConfig(3),
  },
  {
    id: 'EVAL-261226-002',
    benchmark: 'seed-demo',
    status: 'completed',
    created_at: '2026-12-26T09:30:00Z',
    started_at: '2026-12-26T09:30:01Z',
    ended_at: '2026-12-26T09:34:20Z',
    model_provider: MOCK_MODEL_PROVIDER,
    model: MOCK_MODEL,
    model_version: 'deepseek-v4.1-flash-1208',
    image_digest: MOCK_IMAGE_DIGEST,
    runner_version: MOCK_RUNNER_VERSION,
    metrics: metricSummary(OLDER_METRIC_ITEMS),
    error: null,
    repeat: 2,
    metric_items: OLDER_METRIC_ITEMS,
    config: mockConfig(2),
  },
  {
    id: 'EVAL-261226-001',
    benchmark: 'seed-demo',
    status: 'failed',
    created_at: '2026-12-26T02:10:00Z',
    started_at: '2026-12-26T02:10:03Z',
    ended_at: '2026-12-26T02:11:12Z',
    model_provider: null,
    model: null,
    model_version: null,
    image_digest: null,
    runner_version: null,
    metrics: {},
    error: {
      code: 'runner_start_failed',
      message: '演示错误：runner 未在 60 秒内就绪，本次运行未产生指标',
    },
    repeat: 1,
    metric_items: [],
    config: mockConfig(1),
  },
]

/** mock 评测列表（EvalRunSummary[]），导出供页面/测试直接使用。 */
export const MOCK_EVAL_RUNS: EvalRunSummary[] = MOCK_EVAL_RUN_DETAILS.map(detail => toSummary(cloneDetail(detail)))

/** mock 模型与版本信息（不含密钥字段）。 */
export const MOCK_EVAL_MODEL_INFO: EvalModelInfo = {
  provider: MOCK_MODEL_PROVIDER,
  model: MOCK_MODEL,
  model_version: MOCK_MODEL_VERSION,
  image: MOCK_IMAGE,
  image_digest: MOCK_IMAGE_DIGEST,
  runner_version: MOCK_RUNNER_VERSION,
  allow_real_env: false,
  egress_allowlist: MOCK_EGRESS_ALLOWLIST,
}

/** 种子缺陷基准集的展示元信息（对齐 examples/benchmark/catalog.json 的 8 个缺陷）。 */
export const MOCK_EVAL_BENCHMARK_INFO = {
  id: 'seed-demo' as EvalBenchmark,
  label: '种子缺陷基准集',
  defect_count: 8,
  repeat_min: 1,
  repeat_max: 5,
  source: 'examples/demo-sut/demo_sut/defects.py',
  description: '覆盖优惠券、会员折扣、支付失败、重复提交、金额格式与无效提示等 8 个种子缺陷（P0–P2）。',
}

/** 从 EvalRunDetail 投影出 EvalRunSummary（去掉 metric_items 与 config）。 */
function toSummary(detail: EvalRunDetail): EvalRunSummary {
  return {
    id: detail.id,
    benchmark: detail.benchmark,
    status: detail.status,
    created_at: detail.created_at,
    started_at: detail.started_at,
    ended_at: detail.ended_at,
    model_provider: detail.model_provider,
    model: detail.model,
    model_version: detail.model_version,
    image_digest: detail.image_digest,
    runner_version: detail.runner_version,
    metrics: { ...detail.metrics },
    error: detail.error ? { ...detail.error } : null,
    repeat: detail.repeat,
  }
}

function cloneDetail(detail: EvalRunDetail): EvalRunDetail {
  return {
    ...detail,
    metrics: { ...detail.metrics },
    metric_items: detail.metric_items.map(item => ({ ...item, details: { ...item.details } })),
    config: { ...detail.config },
    error: detail.error ? { ...detail.error } : null,
  }
}

function mockEvalRunList(limit: number): EvalRunList {
  return { items: MOCK_EVAL_RUN_DETAILS.slice(0, limit).map(detail => toSummary(cloneDetail(detail))) }
}

function mockEvalRunDetail(evalId: string): EvalRunDetail {
  const found = MOCK_EVAL_RUN_DETAILS.find(detail => detail.id === evalId)
  if (!found) {
    throw new ApiError(`演示数据中没有评测 ${evalId}`, {
      status: 404,
      code: 'eval_not_found',
      kind: 'http',
    })
  }
  return cloneDetail(found)
}

function mockEvalModelInfo(): EvalModelInfo {
  return { ...MOCK_EVAL_MODEL_INFO, egress_allowlist: [...MOCK_EVAL_MODEL_INFO.egress_allowlist] }
}

// ---------------------------------------------------------------- 只读请求函数

function normalizeLimit(limit: number): number {
  if (!Number.isFinite(limit)) return DEFAULT_LIST_LIMIT
  return Math.min(MAX_LIST_LIMIT, Math.max(1, Math.trunc(limit)))
}

/**
 * GET /api/evals?limit=20：最近评测列表（EvalRunList）。
 * 出错时按 family 降级到 mock 列表，不抛出未捕获异常；中止（abort）异常原样抛出。
 */
export function listEvalRuns(limit = DEFAULT_LIST_LIMIT, signal?: AbortSignal): Promise<EvalRunList> {
  const safeLimit = normalizeLimit(limit)
  return callFamily(
    'runs',
    () => api.get<EvalRunList>('/evals', { query: { limit: safeLimit }, signal }),
    () => mockEvalRunList(safeLimit),
  )
}

/**
 * GET /api/evals/model-info：模型与版本信息（EvalModelInfo，不含密钥字段）。
 * 网络/超时/服务端 5xx（不含 501）时降级到 mock，并记录演示提示；404/501 直接报错。
 */
export function getEvalModelInfo(signal?: AbortSignal): Promise<EvalModelInfo> {
  return callFamily(
    'model-info',
    () => api.get<EvalModelInfo>('/evals/model-info', { signal }),
    () => mockEvalModelInfo(),
  )
}

/**
 * GET /api/evals/{eval_id}：评测详情（EvalRunDetail：metric_items + config）。
 *
 * 详情与列表同属 runs family：只有在 runs 已经处于 mock（列表网络/5xx 降级或 `?mock=1`）
 * 时详情才走 mock，避免出现“真实列表 + mock 详情”的混用。真实列表成功而详情失败的
 * 情况由页面错误态 + 重试处理（同样不产生未捕获异常）。
 */
export function getEvalRunDetail(evalId: string, signal?: AbortSignal): Promise<EvalRunDetail> {
  if (isForcedMock() || degraded.runs) return mockDelay(() => mockEvalRunDetail(evalId))
  return api.get<EvalRunDetail>(`/evals/${encodeURIComponent(evalId)}`, { signal })
}
