/**
 * 执行中心 API（MS4 / T4-5 G4-6b）：运行、测试集规划、基线差异与 mock 数据。
 *
 * 契约：`docs/ms4-api-contract.md` §3.3（测试集）/ §3.4（基线 diff）/ §3.5（运行）。
 * 真实调用统一经 `./client` 的 `api`（`api.request` 的薄封装）；后端尚未接线
 * （501 `ms4_not_implemented`、路由 404/405、网络不可达）时按接口族自动降级为
 * 内存 mock，并在 `getExecDataSource()` 暴露当前运行数据源：
 * - api：页面只读复用 `./sse.ts` 的 `useEventStream`，并辅以低频轮询；
 * - mock：`advanceMockRuns()` 由页面定时器推进，并产出 CORE_EVENTS 风格事件。
 *
 * 契约缺口（mock 先行）：
 * - 契约未定义运行列表查询，这里尝试 `GET /api/runs`（`{items,total}`），
 *   404/405/501/不可达时降级为 mock 列表；
 * - 契约未定义“集合 → 上一个基线清单号 / 预估成本”查询：mock 直接提供；
 *   真实模式只用 `GET /api/sets/{set_id}/resolve` 的解析条目数，基线与成本为占位/估算；
 * - 契约 `GET /api/runs/{run_id}` 未含集合展示字段，mock 补充 `set_id/set_name/set_kind`
 *   与耗时/时间字段（均为可选，真实后端缺省时页面显示 `—`）。
 */

import { ApiError, api, errorMessage } from './client'

export { ApiError, errorMessage }

// ---------------------------------------------------------------- 契约类型（§3.3–§3.5）

export type UtcDatetime = string

export type SetKind = 'static' | 'dynamic'
export type SetStatus = 'draft' | 'enabled' | 'archived'
export type EnvironmentKind = 'demo' | 'test' | 'staging' | 'prod'

/** 执行中心页面的运行类型（契约 §3.4/§3.5 未定义，仅前端筛选与展示用）。 */
export type RunType = 'diagnose' | 'regression' | 'explore' | 'eval'
/** 触发来源（契约未定义，缺省视为手动触发）。 */
export type RunTrigger = 'manual' | 'schedule' | 'cli' | 'pr'

export type RunStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
export type CaseExecutionStatus =
  | 'queued'
  | 'running'
  | 'passed'
  | 'failed'
  | 'error'
  | 'blocked'
  | 'cannot_verify'
export type AttemptStatus = 'running' | 'passed' | 'failed' | 'error' | 'blocked'
export type AttemptTrigger = 'initial' | 'retry' | 'flaky_rerun'

export interface TestSetOut {
  id: string
  project_id: string
  name: string
  description: string | null
  kind: SetKind
  status: SetStatus
  refs: { case_id: string }[]
  /** 动态集合规则；静态集合为 null。 */
  rule: Record<string, unknown> | null
  archived_at?: UtcDatetime | null
  created_at?: UtcDatetime | null
  updated_at?: UtcDatetime | null
}

export interface TestSetList {
  items: TestSetOut[]
  total: number
}

export interface ResolvedSetMember {
  case_id: string
  current_version: number
  priority?: string | null
  status?: string | null
  executable?: boolean
  source_sets?: string[]
  /** mock 展示扩展：真实后端可能缺省。 */
  title?: string | null
}

export interface SetResolveOut {
  set_id: string
  kind: SetKind
  resolved_at: UtcDatetime
  members: ResolvedSetMember[]
  warnings: string[]
}

/** 运行环境目录（MS4 阶段为白名单：`allow_real_env=false` 只允许 demo SUT）。 */
export interface EnvironmentOption {
  id: string
  name: string
  kind: EnvironmentKind
  base_url: string | null
  allowed: boolean
  /** 不允许时的原因说明（展示在环境选择项下方）。 */
  reason: string | null
}

/** 集合选择后的规划信息（解析条目数 / 上一个基线 / 预估成本）。 */
export interface RunPlanning {
  set_id: string
  resolved_count: number
  baseline_id: string | null
  baseline_manifest_id: string | null
  estimated_cost_usd: number | null
  resolved_at: UtcDatetime
  warnings: string[]
  /** api = 契约 resolve 结果（基线/成本为估算）；mock = 本地种子。 */
  source: 'api' | 'mock'
}

/** `POST /api/runs`：`set_id` / `manifest_id` / `case_ids` 三选一，`env` 必填。 */
export interface RunCreateBySet {
  env: string
  set_id: string
}
export interface RunCreateByManifest {
  env: string
  manifest_id: string
}
export interface RunCreateByCaseIds {
  env: string
  case_ids: string[]
}
export type RunCreateRequest = RunCreateBySet | RunCreateByManifest | RunCreateByCaseIds

/** `POST /api/runs` 202 响应。 */
export interface RunCreateResponse {
  run_id: string
  manifest_id: string
  task_id?: string | null
  status: RunStatus
  created_at: UtcDatetime
}

export interface RunSummary {
  total: number
  passed: number
  failed: number
  error: number
  blocked: number
  cannot_verify: number
}

export interface AttemptOut {
  id: string
  case_execution_id: string
  attempt_no: number
  trigger: AttemptTrigger
  status: AttemptStatus
  transient_error: boolean
  error_code: string | null
  evidence_pack_id: string | null
  duration_ms: number | null
  started_at: UtcDatetime | null
  ended_at: UtcDatetime | null
  /** 展示扩展（mock 提供；真实后端缺省时页面回退到 error_code）。 */
  error_message?: string | null
  /** 展示扩展：超时标识（mock 提供；真实后端可由 error_code 含 timeout 推断）。 */
  timed_out?: boolean
}

export interface CaseExecutionOut {
  id: string
  run_id?: string
  manifest_id?: string | null
  task_id?: string | null
  case_id: string
  case_version: number
  case_version_id?: string | null
  status: CaseExecutionStatus
  verdict_id: string | null
  flaky: boolean
  attempts: AttemptOut[]
  /** 展示扩展（mock 提供）。 */
  cost_usd?: number | null
  duration_ms?: number | null
  title?: string | null
  priority?: string | null
}

export interface RunOut {
  run_id: string
  task_id: string | null
  manifest_id: string
  env: string
  status: RunStatus
  summary?: RunSummary
  cost_usd?: number | null
  case_executions?: CaseExecutionOut[]
  /** 列表/详情展示扩展：契约未含集合字段，真实后端缺省时显示 `—`。 */
  set_id?: string | null
  set_name?: string | null
  set_kind?: SetKind | null
  created_at?: UtcDatetime | null
  started_at?: UtcDatetime | null
  ended_at?: UtcDatetime | null
  duration_ms?: number | null
  /** runner / 调度层错误（如镜像拉取失败）。 */
  error?: string | null
  /** 以下为前端展示辅助字段（后端可不返回，缺省由 derive* 辅助函数推导）。 */
  run_type?: RunType
  trigger?: RunTrigger
  /** 探索型运行的步骤进度（如 14 / 20 步）。 */
  steps?: { current: number; total: number } | null
}

export interface RunList {
  items: RunOut[]
  total: number
}

/** 运行 vs 基线差异（`GET /api/runs/{run_id}/baseline-diff`）。 */
export interface DiffEntry {
  case_id: string
  case_version: number
}

export interface ChangedDiffEntry {
  case_id: string
  baseline_version: number
  current_version: number
}

export interface BaselineDiffBody {
  added: DiffEntry[]
  removed: DiffEntry[]
  changed: ChangedDiffEntry[]
  unchanged: DiffEntry[]
}

export interface BaselineDiff {
  run_id: string
  manifest_id: string
  baseline_id: string | null
  baseline_manifest_id: string | null
  diff: BaselineDiffBody
}

/** 手动推进的 mock 事件（形状对齐 SSE `SseEvent`，来源标注为 mock）。 */
export interface MockExecEvent {
  seq: number
  run_id: string
  event: string
  message: string
  at: UtcDatetime
}

// ---------------------------------------------------------------- 常量 / 展示辅助

const MOCK_LATENCY_MS = 130
const RUN_PARALLEL = 2
const UNIT_CASE_COST_USD = 0.03
const MOCK_DATE = '261226'

const pad3 = (value: number): string => String(value).padStart(3, '0')
const round4 = (value: number): number => Math.round(value * 10000) / 10000
const nowIso = (): string => new Date().toISOString()

// ---------------------------------------------------------------- 数据源 / 降级策略

export type ExecDataSource = 'api' | 'mock'

type ExecFamily = 'runs' | 'sets'

let forcedMock: boolean | null = null

const degraded: Record<ExecFamily, boolean> = { runs: false, sets: false }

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
 * 当前“运行”数据源：一旦 `/api/runs` 族降级为 mock，会保持粘性直到 `retryExecApi()`，
 * 避免部分接口真实、部分接口 mock 混用导致列表/详情不一致。
 */
export function getExecDataSource(): ExecDataSource {
  return isForcedMock() || degraded.runs ? 'mock' : 'api'
}

/** 清除降级标记与 `?mock=1` 强制（页面“重试 API 接线”按钮使用）。 */
export function retryExecApi(): void {
  forcedMock = false
  degraded.runs = false
  degraded.sets = false
  lastFallbackMessage = null
}

/**
 * 仅当真实 API 曾失败并降级为 mock 时返回轻量提示；`?mock=1` 强制演示模式返回 null，
 * 避免正常演示布局出现调试说明。
 */
export function getExecFallbackMessage(): string | null {
  if (isForcedMock() || !degraded.runs) return null
  return lastFallbackMessage ?? '实时接口暂不可用，当前展示本地演示数据。'
}

function isUnwiredError(error: unknown, allowNotFound: boolean): boolean {
  if (!(error instanceof ApiError)) return false
  if (error.kind === 'aborted') return false
  if (error.code === 'ms4_not_implemented') return true
  if (error.status === 501 || error.status === 405) return true
  if (error.kind === 'network' || error.kind === 'timeout') return true
  if (error.kind === 'invalid_response') return true
  if (allowNotFound && error.status === 404) return true
  return false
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
  family: ExecFamily,
  real: () => Promise<T>,
  mock: () => T | Promise<T>,
  options: { allowNotFound?: boolean } = {},
): Promise<T> {
  if (isForcedMock() || degraded[family]) return mockDelay(() => mock())
  try {
    return await real()
  } catch (error) {
    if (!isUnwiredError(error, options.allowNotFound === true)) throw error
    degraded[family] = true
    lastFallbackMessage = `实时接口暂不可用（${errorMessage(error)}），当前展示本地演示数据。`
    return mockDelay(() => mock())
  }
}

// ---------------------------------------------------------------- mock 静态种子

interface MemberRef {
  case_id: string
  case_version: number
}

const CASE_VERSIONS: Record<string, number> = {
  'TC-0142': 2,
  'TC-0144': 3,
  'TC-0146': 1,
  'TC-0148': 2,
  'TC-0150': 1,
  'TC-0152': 1,
  'TC-0154': 1,
  'TC-0156': 2,
  'TC-0158': 1,
  'TC-0160': 1,
  'TC-0162': 2,
  'TC-0164': 1,
  'TC-0166': 1,
  'TC-0168': 2,
}

const CASE_TITLES: Record<string, string> = {
  'TC-0142': '使用 CUT30 券后按 9 折结算',
  'TC-0144': '订单金额边界 0.01 元',
  'TC-0146': '并发提交订单（幂等）',
  'TC-0148': '退款后优惠券回退',
  'TC-0150': '商家后台改价后重新结算',
  'TC-0152': '证据采集不完整场景',
  'TC-0154': '优惠券叠加互斥',
  'TC-0156': 'runner 资源限制场景',
  'TC-0158': '旧版发票抬头校验',
  'TC-0160': '结算页首屏加载',
  'TC-0162': '分期支付手续费',
  'TC-0164': '积分抵扣上限',
  'TC-0166': '退货单金额分摊',
  'TC-0168': '多币种结算',
}

const CASE_PRIORITY: Record<string, string> = {
  'TC-0142': 'P0',
  'TC-0144': 'P0',
  'TC-0146': 'P1',
  'TC-0148': 'P1',
  'TC-0150': 'P0',
  'TC-0152': 'P1',
  'TC-0154': 'P1',
  'TC-0156': 'P0',
  'TC-0158': 'P1',
  'TC-0160': 'P1',
  'TC-0162': 'P0',
  'TC-0164': 'P1',
  'TC-0166': 'P1',
  'TC-0168': 'P0',
}

function currentMember(caseId: string): MemberRef {
  return { case_id: caseId, case_version: CASE_VERSIONS[caseId] ?? 1 }
}

const MOCK_SET_MEMBERS: Record<string, MemberRef[]> = {
  'release-acceptance': ['TC-0142', 'TC-0144', 'TC-0146', 'TC-0148', 'TC-0150', 'TC-0152', 'TC-0154', 'TC-0156'].map(currentMember),
  'smoke-30': ['TC-0142', 'TC-0144', 'TC-0146'].map(currentMember),
  'settlement-special': ['TC-0160', 'TC-0162', 'TC-0164', 'TC-0166', 'TC-0168'].map(currentMember),
}

const MOCK_ARCHIVED_REFS: { case_id: string }[] = Array.from({ length: 12 }, (_, index) => ({
  case_id: `TC-01${String(20 + index)}`,
}))

const MOCK_SETS: TestSetOut[] = [
  {
    id: 'release-acceptance',
    project_id: 'demo',
    name: '发布验收（动态）',
    description: 'P0/P1 优先级动态集合：新增 P0/P1 用例自动纳入解析',
    kind: 'dynamic',
    status: 'enabled',
    refs: [],
    rule: { priorities: ['P0', 'P1'], statuses: ['active'] },
    created_at: '2026-12-20T08:00:00.000Z',
    updated_at: '2026-12-25T08:00:00.000Z',
  },
  {
    id: 'smoke-30',
    project_id: 'demo',
    name: '冒烟集（静态）',
    description: '核心链路 3 条固定用例，用于每次提交后的快速验证',
    kind: 'static',
    status: 'enabled',
    refs: [{ case_id: 'TC-0142' }, { case_id: 'TC-0144' }, { case_id: 'TC-0146' }],
    rule: null,
    created_at: '2026-12-20T08:05:00.000Z',
    updated_at: '2026-12-24T08:00:00.000Z',
  },
  {
    id: 'settlement-special',
    project_id: 'demo',
    name: '结算专项（动态）',
    description: '按结算标签解析；尚未发布基线，首次运行的差异全部为新增',
    kind: 'dynamic',
    status: 'enabled',
    refs: [],
    rule: { tags: ['settlement'] },
    created_at: '2026-12-21T08:00:00.000Z',
    updated_at: '2026-12-25T08:00:00.000Z',
  },
  {
    id: 'legacy-2025',
    project_id: 'demo',
    name: '2025 归档回归（静态）',
    description: '已归档：仅可查询历史，不参与新运行解析',
    kind: 'static',
    status: 'archived',
    refs: MOCK_ARCHIVED_REFS,
    rule: null,
    archived_at: '2025-12-18T10:00:00.000Z',
    created_at: '2025-12-01T08:00:00.000Z',
    updated_at: '2025-12-18T10:00:00.000Z',
  },
]

const MOCK_SET_PLANNING: Record<
  string,
  { resolved_count: number; estimated_cost_usd: number | null; warnings: string[] }
> = {
  'release-acceptance': { resolved_count: 8, estimated_cost_usd: 0.24, warnings: [] },
  'smoke-30': { resolved_count: 3, estimated_cost_usd: 0.09, warnings: [] },
  'settlement-special': {
    resolved_count: 5,
    estimated_cost_usd: 0.15,
    warnings: ['该集合尚无基线，首次运行的基线差异将全部计为新增'],
  },
  'legacy-2025': {
    resolved_count: 0,
    estimated_cost_usd: null,
    warnings: ['集合已归档（archived），不参与新运行解析；仅可查询历史'],
  },
}

interface MockBaselineDef {
  baseline_id: string
  manifest_id: string
  created_at: UtcDatetime
  members: MemberRef[]
}

const MOCK_BASELINES: Record<string, MockBaselineDef> = {
  'release-acceptance': {
    baseline_id: 'BASE-261226-001',
    manifest_id: 'MAN-261226-001',
    created_at: '2026-12-26T08:55:00.000Z',
    members: [
      { case_id: 'TC-0142', case_version: 1 },
      { case_id: 'TC-0144', case_version: 3 },
      { case_id: 'TC-0146', case_version: 1 },
      { case_id: 'TC-0148', case_version: 2 },
      { case_id: 'TC-0152', case_version: 1 },
      { case_id: 'TC-0154', case_version: 1 },
      { case_id: 'TC-0156', case_version: 2 },
      { case_id: 'TC-0158', case_version: 1 },
    ],
  },
  'smoke-30': {
    baseline_id: 'BASE-261226-011',
    manifest_id: 'MAN-261226-011',
    created_at: '2026-12-26T08:56:00.000Z',
    members: [
      { case_id: 'TC-0142', case_version: 1 },
      { case_id: 'TC-0144', case_version: 3 },
      { case_id: 'TC-0146', case_version: 1 },
    ],
  },
  'legacy-2025': {
    baseline_id: 'BASE-251218-004',
    manifest_id: 'MAN-251218-004',
    created_at: '2025-12-18T09:30:00.000Z',
    members: MOCK_ARCHIVED_REFS.map((ref) => ({ case_id: ref.case_id, case_version: 1 })),
  },
}

const EXEC_ENVIRONMENTS: EnvironmentOption[] = [
  {
    id: 'demo',
    name: '演示环境（demo SUT）',
    kind: 'demo',
    base_url: 'http://127.0.0.1:8801',
    allowed: true,
    reason: null,
  },
  {
    id: 'staging',
    name: '预发环境（staging）',
    kind: 'staging',
    base_url: 'https://staging.shop.example.test',
    allowed: false,
    reason: 'MS4 Phase 0 只允许 demo SUT（allow_real_env=false），staging 不可用于运行',
  },
  {
    id: 'prod',
    name: '生产环境（prod）',
    kind: 'prod',
    base_url: 'https://shop.example.test',
    allowed: false,
    reason: 'MS4 Phase 0 只允许 demo SUT（allow_real_env=false），prod 不可用于运行',
  },
]

function getMockSet(setId: string): TestSetOut | undefined {
  return MOCK_SETS.find((set) => set.id === setId)
}

/** 环境白名单（MS4 阶段为静态目录；真实环境配置在 MS3 项目页维护）。 */
export function listRunEnvironments(): EnvironmentOption[] {
  return EXEC_ENVIRONMENTS
}

export function isEnvAllowed(env: string): boolean {
  return EXEC_ENVIRONMENTS.some((option) => option.id === env && option.allowed)
}

// ---------------------------------------------------------------- mock 行为剧本

interface AttemptPlan {
  status: Exclude<AttemptStatus, 'running'>
  trigger: AttemptTrigger
  duration_ms: number
  transient_error?: boolean
  timed_out?: boolean
  error_code?: string | null
  error_message?: string | null
  /** 默认 true；无法取证场景为 false（无证据包）。 */
  evidence?: boolean
}

const CASE_SCENARIOS: Record<string, AttemptPlan[]> = {
  'TC-0142': [{ status: 'passed', trigger: 'initial', duration_ms: 2200 }],
  'TC-0144': [
    {
      status: 'failed',
      trigger: 'initial',
      duration_ms: 3100,
      error_code: 'assertion_mismatch',
      error_message: '断言失败：期望 ¥169.20，实际 ¥188.00（a2）',
    },
  ],
  'TC-0146': [{ status: 'passed', trigger: 'initial', duration_ms: 1900 }],
  'TC-0148': [{ status: 'passed', trigger: 'initial', duration_ms: 2500 }],
  'TC-0150': [
    {
      status: 'failed',
      trigger: 'initial',
      duration_ms: 120000,
      transient_error: true,
      timed_out: true,
      error_code: 'case_timeout',
      error_message: '用例执行超时（case_timeout_s=120），进入重试',
    },
    { status: 'passed', trigger: 'retry', duration_ms: 2300 },
  ],
  'TC-0152': [
    {
      status: 'failed',
      trigger: 'initial',
      duration_ms: 1700,
      error_code: 'evidence_incomplete',
      error_message: '证据包缺少关键步骤截图，无法取证（cannot_verify）',
      evidence: false,
    },
  ],
  'TC-0154': [
    { status: 'passed', trigger: 'initial', duration_ms: 2000 },
    {
      status: 'failed',
      trigger: 'flaky_rerun',
      duration_ms: 2100,
      error_code: 'assertion_mismatch',
      error_message: 'flaky 复跑失败：断言 a2 不一致',
    },
  ],
  'TC-0156': [
    {
      status: 'error',
      trigger: 'initial',
      duration_ms: 900,
      error_code: 'runner_crash',
      error_message: 'runner 退出码 137（内存不足）',
    },
  ],
  'TC-0158': [{ status: 'passed', trigger: 'initial', duration_ms: 2300 }],
  'TC-0160': [{ status: 'passed', trigger: 'initial', duration_ms: 2100 }],
  'TC-0162': [{ status: 'passed', trigger: 'initial', duration_ms: 2600 }],
  'TC-0164': [{ status: 'passed', trigger: 'initial', duration_ms: 1900 }],
  'TC-0166': [{ status: 'passed', trigger: 'initial', duration_ms: 2400 }],
  'TC-0168': [{ status: 'passed', trigger: 'initial', duration_ms: 2200 }],
}

const DEFAULT_PLAN: AttemptPlan[] = [{ status: 'passed', trigger: 'initial', duration_ms: 2000 }]

function scenarioFor(caseId: string): AttemptPlan[] {
  return CASE_SCENARIOS[caseId] ?? DEFAULT_PLAN
}

const TERMINAL_CASE_STATUSES: CaseExecutionStatus[] = ['passed', 'failed', 'error', 'blocked', 'cannot_verify']

function isTerminalCaseStatus(status: CaseExecutionStatus): boolean {
  return TERMINAL_CASE_STATUSES.includes(status)
}

function finalCaseStatus(attempts: AttemptOut[]): CaseExecutionStatus {
  const last = attempts[attempts.length - 1]
  if (!last) return 'queued'
  if (last.status === 'running') return 'running'
  if (last.status === 'failed' && last.error_code === 'evidence_incomplete') return 'cannot_verify'
  return last.status
}

function isFlaky(attempts: AttemptOut[]): boolean {
  return attempts.some((attempt) => attempt.trigger === 'flaky_rerun')
}

function caseCostUsd(attempts: AttemptOut[]): number {
  let cost = UNIT_CASE_COST_USD
  for (const attempt of attempts) {
    if (attempt.trigger !== 'initial') cost += UNIT_CASE_COST_USD * 0.4
    if (attempt.timed_out) cost += UNIT_CASE_COST_USD * 0.4
  }
  return round4(cost)
}

function idFragment(value: string): string {
  return value.replace(/^[A-Z]+-?/, '')
}

function buildAttemptId(runId: string, caseId: string, attemptNo: number): string {
  return `ATT-${idFragment(runId)}-${idFragment(caseId)}-${attemptNo}`
}

function buildCaseExecId(runId: string, caseId: string): string {
  return `CEX-${idFragment(runId)}-${idFragment(caseId)}`
}

function buildEvidenceId(runId: string, caseId: string, attemptNo: number): string {
  return `EVP-${idFragment(runId)}-${idFragment(caseId)}-${attemptNo}`
}

function buildVerdictId(runId: string, caseId: string): string {
  return `VD-${idFragment(runId)}-${idFragment(caseId)}`
}

function caseVersionId(caseId: string, version: number): string {
  return `CV-${caseId}-v${version}`
}

function buildQueuedCase(runId: string, manifestId: string, member: MemberRef): CaseExecutionOut {
  return {
    id: buildCaseExecId(runId, member.case_id),
    run_id: runId,
    manifest_id: manifestId,
    case_id: member.case_id,
    case_version: member.case_version,
    case_version_id: caseVersionId(member.case_id, member.case_version),
    status: 'queued',
    verdict_id: null,
    flaky: false,
    attempts: [],
    cost_usd: 0,
    duration_ms: null,
    title: CASE_TITLES[member.case_id] ?? null,
    priority: CASE_PRIORITY[member.case_id] ?? null,
  }
}

function buildCompletedCase(
  runId: string,
  manifestId: string,
  member: MemberRef,
  index: number,
  startedMs: number,
): CaseExecutionOut {
  const plans = scenarioFor(member.case_id)
  const cexId = buildCaseExecId(runId, member.case_id)
  const baseStart = startedMs + index * 1200
  let offset = 0
  const attempts: AttemptOut[] = plans.map((plan, planIndex) => {
    const attemptNo = planIndex + 1
    const started = baseStart + offset
    offset += plan.duration_ms
    return {
      id: buildAttemptId(runId, member.case_id, attemptNo),
      case_execution_id: cexId,
      attempt_no: attemptNo,
      trigger: plan.trigger,
      status: plan.status,
      transient_error: plan.transient_error === true,
      error_code: plan.error_code ?? null,
      evidence_pack_id: plan.evidence === false ? null : buildEvidenceId(runId, member.case_id, attemptNo),
      duration_ms: plan.duration_ms,
      started_at: new Date(started).toISOString(),
      ended_at: new Date(started + plan.duration_ms).toISOString(),
      error_message: plan.error_message ?? null,
      timed_out: plan.timed_out === true,
    }
  })
  return {
    id: cexId,
    run_id: runId,
    manifest_id: manifestId,
    case_id: member.case_id,
    case_version: member.case_version,
    case_version_id: caseVersionId(member.case_id, member.case_version),
    status: finalCaseStatus(attempts),
    verdict_id: buildVerdictId(runId, member.case_id),
    flaky: isFlaky(attempts),
    attempts,
    cost_usd: caseCostUsd(attempts),
    duration_ms: offset,
    title: CASE_TITLES[member.case_id] ?? null,
    priority: CASE_PRIORITY[member.case_id] ?? null,
  }
}

// ---------------------------------------------------------------- mock 状态

interface MockManifestRecord {
  manifest_id: string
  set_id: string | null
  created_at: UtcDatetime
  members: MemberRef[]
}

interface MockExecState {
  runs: RunOut[]
  manifests: Map<string, MockManifestRecord>
  manifestSeq: number
  runSeq: number
  events: MockExecEvent[]
  eventSeq: number
}

let mockState: MockExecState | null = null

function pushEvent(state: MockExecState, runId: string, event: string, message: string): void {
  state.eventSeq += 1
  state.events.push({ seq: state.eventSeq, run_id: runId, event, message, at: nowIso() })
  if (state.events.length > 40) state.events.splice(0, state.events.length - 40)
}

function buildRun001(state: MockExecState): RunOut {
  const runId = 'RUN-261226-001'
  const manifestId = 'MAN-261226-002'
  const setId = 'release-acceptance'
  const set = getMockSet(setId)
  const members = MOCK_SET_MEMBERS[setId]
  state.manifests.set(manifestId, {
    manifest_id: manifestId,
    set_id: setId,
    created_at: '2026-12-26T09:11:35.000Z',
    members,
  })
  const startedMs = Date.parse('2026-12-26T09:12:00.000Z')
  const endedMs = startedMs + 141000
  const cases = members.map((member, index) => buildCompletedCase(runId, manifestId, member, index, startedMs))
  return {
    run_id: runId,
    task_id: 'TASK-261226-001',
    manifest_id: manifestId,
    env: 'demo',
    status: 'completed',
    summary: summarizeCases(cases),
    cost_usd: round4(cases.reduce((sum, cex) => sum + (cex.cost_usd ?? 0), 0)),
    case_executions: cases,
    set_id: setId,
    set_name: set?.name ?? null,
    set_kind: set?.kind ?? null,
    created_at: '2026-12-26T09:11:40.000Z',
    started_at: new Date(startedMs).toISOString(),
    ended_at: new Date(endedMs).toISOString(),
    duration_ms: endedMs - startedMs,
    error: null,
    run_type: 'regression',
    trigger: 'manual',
  }
}

function buildRun002(state: MockExecState): RunOut {
  const runId = 'RUN-261226-002'
  const manifestId = 'MAN-261226-012'
  const setId = 'smoke-30'
  const set = getMockSet(setId)
  const members = MOCK_SET_MEMBERS[setId]
  const createdAt = nowIso()
  state.manifests.set(manifestId, { manifest_id: manifestId, set_id: setId, created_at: createdAt, members })
  const cases = members.map((member) => buildQueuedCase(runId, manifestId, member))
  return {
    run_id: runId,
    task_id: 'TASK-261226-002',
    manifest_id: manifestId,
    env: 'demo',
    status: 'queued',
    summary: summarizeCases(cases),
    cost_usd: 0,
    case_executions: cases,
    set_id: setId,
    set_name: set?.name ?? null,
    set_kind: set?.kind ?? null,
    created_at: createdAt,
    started_at: null,
    ended_at: null,
    duration_ms: null,
    error: null,
    run_type: 'regression',
    trigger: 'schedule',
  }
}

function buildRun003(state: MockExecState): RunOut {
  const runId = 'RUN-261226-003'
  const manifestId = 'MAN-261226-013'
  const setId = 'settlement-special'
  const set = getMockSet(setId)
  const members = MOCK_SET_MEMBERS[setId]
  const createdAt = '2026-12-26T09:30:00.000Z'
  state.manifests.set(manifestId, { manifest_id: manifestId, set_id: setId, created_at: createdAt, members })
  const cases = members.map((member) => buildQueuedCase(runId, manifestId, member))
  return {
    run_id: runId,
    task_id: 'TASK-261226-003',
    manifest_id: manifestId,
    env: 'demo',
    status: 'failed',
    summary: summarizeCases(cases),
    cost_usd: 0,
    case_executions: cases,
    set_id: setId,
    set_name: set?.name ?? null,
    set_kind: set?.kind ?? null,
    created_at: createdAt,
    started_at: null,
    ended_at: '2026-12-26T09:30:12.000Z',
    duration_ms: 12000,
    error: 'runner 启动失败：镜像拉取超时（E-IMAGE_PULL），用例未执行',
    run_type: 'diagnose',
    trigger: 'manual',
  }
}

function buildRun004(state: MockExecState): RunOut {
  const runId = 'RUN-261226-004'
  const manifestId = 'MAN-261226-014'
  const setId = 'explore-coupon'
  const member = currentMember('TC-0142')
  state.manifests.set(manifestId, {
    manifest_id: manifestId,
    set_id: setId,
    created_at: '2026-12-26T09:20:00.000Z',
    members: [member],
  })
  const startedMs = Date.parse('2026-12-26T09:21:00.000Z')
  const cases = [buildCompletedCase(runId, manifestId, member, 0, startedMs)]
  return {
    run_id: runId,
    task_id: 'TASK-261226-004',
    manifest_id: manifestId,
    env: 'demo',
    status: 'completed',
    summary: summarizeCases(cases),
    cost_usd: round4(cases.reduce((sum, cex) => sum + (cex.cost_usd ?? 0), 0)),
    case_executions: cases,
    set_id: setId,
    set_name: '探索 /coupon',
    set_kind: null,
    created_at: '2026-12-26T09:20:30.000Z',
    started_at: new Date(startedMs).toISOString(),
    ended_at: new Date(startedMs + 220000).toISOString(),
    duration_ms: 220000,
    error: null,
    run_type: 'explore',
    trigger: 'manual',
    steps: { current: 20, total: 20 },
  }
}

function buildRun005(state: MockExecState): RunOut {
  const runId = 'RUN-261226-005'
  const manifestId = 'MAN-261226-015'
  const setId = 'eval-release-2027'
  const members = [currentMember('TC-0160'), currentMember('TC-0162')]
  state.manifests.set(manifestId, {
    manifest_id: manifestId,
    set_id: setId,
    created_at: '2026-12-26T09:40:00.000Z',
    members,
  })
  const startedMs = Date.parse('2026-12-26T09:41:00.000Z')
  const cases = members.map((member, index) => buildCompletedCase(runId, manifestId, member, index, startedMs))
  const durationMs = 116000
  return {
    run_id: runId,
    task_id: 'TASK-261226-005',
    manifest_id: manifestId,
    env: 'demo',
    status: 'completed',
    summary: summarizeCases(cases),
    cost_usd: round4(cases.reduce((sum, cex) => sum + (cex.cost_usd ?? 0), 0)),
    case_executions: cases,
    set_id: setId,
    set_name: '评测：发布 2027.01',
    set_kind: null,
    created_at: '2026-12-26T09:40:30.000Z',
    started_at: new Date(startedMs).toISOString(),
    ended_at: new Date(startedMs + durationMs).toISOString(),
    duration_ms: durationMs,
    error: null,
    run_type: 'eval',
    trigger: 'cli',
  }
}

function createSeedState(): MockExecState {
  const state: MockExecState = {
    runs: [],
    manifests: new Map(),
    manifestSeq: 15,
    runSeq: 5,
    events: [],
    eventSeq: 0,
  }
  for (const [setId, baseline] of Object.entries(MOCK_BASELINES)) {
    state.manifests.set(baseline.manifest_id, {
      manifest_id: baseline.manifest_id,
      set_id: setId,
      created_at: baseline.created_at,
      members: baseline.members,
    })
  }
  const run001 = buildRun001(state)
  const run002 = buildRun002(state)
  const run003 = buildRun003(state)
  const run004 = buildRun004(state)
  const run005 = buildRun005(state)
  state.runs.push(run001, run002, run003, run004, run005)
  return state
}

function ensureMock(): MockExecState {
  if (mockState) return mockState
  const state = createSeedState()
  mockState = state
  // 种子运行 002 预热一拍：进入「执行中」（两个 attempt 在跑），后续由页面定时器继续推进。
  advanceState(state)
  return state
}

function sortedRuns(state: MockExecState): RunOut[] {
  return [...state.runs].sort(
    (a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? '') || b.run_id.localeCompare(a.run_id),
  )
}

// ---------------------------------------------------------------- mock 推进（页面定时器驱动）

function startAttempt(cex: CaseExecutionOut, run: RunOut, planIndex: number): void {
  const plans = scenarioFor(cex.case_id)
  const plan: AttemptPlan = plans[planIndex] ?? DEFAULT_PLAN[0]
  const attemptNo = cex.attempts.length + 1
  cex.attempts.push({
    id: buildAttemptId(run.run_id, cex.case_id, attemptNo),
    case_execution_id: cex.id,
    attempt_no: attemptNo,
    trigger: plan.trigger,
    status: 'running',
    transient_error: false,
    error_code: null,
    evidence_pack_id: null,
    duration_ms: null,
    started_at: nowIso(),
    ended_at: null,
    error_message: null,
    timed_out: false,
  })
  cex.status = 'running'
  if (plan.trigger === 'flaky_rerun') cex.flaky = true
}

function completeAttempt(state: MockExecState, run: RunOut, cex: CaseExecutionOut): void {
  const attempt = cex.attempts[cex.attempts.length - 1]
  if (!attempt || attempt.status !== 'running') return
  const planIndex = cex.attempts.length - 1
  const plans = scenarioFor(cex.case_id)
  const plan: AttemptPlan = plans[planIndex] ?? DEFAULT_PLAN[0]
  const now = Date.now()
  attempt.status = plan.status
  attempt.trigger = plan.trigger
  attempt.transient_error = plan.transient_error === true
  attempt.error_code = plan.error_code ?? null
  attempt.error_message = plan.error_message ?? null
  attempt.timed_out = plan.timed_out === true
  attempt.duration_ms = plan.duration_ms
  attempt.started_at = attempt.started_at ?? new Date(now - plan.duration_ms).toISOString()
  attempt.ended_at = new Date(now).toISOString()
  attempt.evidence_pack_id =
    plan.evidence === false ? null : (attempt.evidence_pack_id ?? buildEvidenceId(run.run_id, cex.case_id, attempt.attempt_no))

  const nextPlan = plans[planIndex + 1]
  if (nextPlan) {
    // 重试 / flaky 复跑：同一用例在下一拍继续执行。
    const nextNo = attempt.attempt_no + 1
    cex.attempts.push({
      id: buildAttemptId(run.run_id, cex.case_id, nextNo),
      case_execution_id: cex.id,
      attempt_no: nextNo,
      trigger: nextPlan.trigger,
      status: 'running',
      transient_error: false,
      error_code: null,
      evidence_pack_id: null,
      duration_ms: null,
      started_at: nowIso(),
      ended_at: null,
      error_message: null,
      timed_out: false,
    })
    cex.status = 'running'
    cex.flaky = plans.some((item) => item.trigger === 'flaky_rerun')
    return
  }

  cex.status = finalCaseStatus(cex.attempts)
  cex.flaky = isFlaky(cex.attempts)
  cex.cost_usd = caseCostUsd(cex.attempts)
  cex.duration_ms = cex.attempts.reduce((sum, item) => sum + (item.duration_ms ?? 0), 0)
  cex.verdict_id = buildVerdictId(run.run_id, cex.case_id)
  pushEvent(
    state,
    run.run_id,
    'verdict.computed',
    `${cex.case_id} v${cex.case_version} → ${cex.status}${cex.flaky ? '（flaky）' : ''}`,
  )
}

function advanceState(state: MockExecState): boolean {
  let changed = false
  for (const run of state.runs) {
    if (run.status !== 'queued' && run.status !== 'running') continue
    const cases = run.case_executions ?? []
    if (!cases.length) continue

    if (run.status === 'queued') {
      run.status = 'running'
      if (!run.started_at) run.started_at = nowIso()
      pushEvent(state, run.run_id, 'run.started', `开始执行：清单 ${run.manifest_id}，共 ${cases.length} 条`)
      changed = true
    }

    // 先完成当前在跑的 attempt（每拍最多并行 2 个）。
    const completions = cases
      .filter((cex) => cex.status === 'running' && cex.attempts.some((attempt) => attempt.status === 'running'))
      .slice(0, RUN_PARALLEL)
    for (const cex of completions) {
      completeAttempt(state, run, cex)
      changed = true
    }

    // 再为排队用例启动 attempt，填满并行槽位。
    const runningSlots = cases.filter((cex) => cex.status === 'running').length
    let free = Math.max(0, RUN_PARALLEL - runningSlots)
    for (const cex of cases) {
      if (free <= 0) break
      if (cex.status !== 'queued') continue
      startAttempt(cex, run, 0)
      free -= 1
      changed = true
    }

    run.summary = summarizeCases(cases)
    run.cost_usd = round4(cases.reduce((sum, cex) => sum + (cex.cost_usd ?? 0), 0))

    if (cases.every((cex) => isTerminalCaseStatus(cex.status))) {
      run.status = 'completed'
      run.ended_at = nowIso()
      run.duration_ms = run.started_at ? Math.max(0, Date.now() - Date.parse(run.started_at)) : null
      const summary = run.summary
      pushEvent(
        state,
        run.run_id,
        'run.completed',
        `执行完成：通过 ${summary.passed} / 失败 ${summary.failed} / 错误 ${summary.error} / 无法验证 ${summary.cannot_verify}；成本 ${run.cost_usd} USD`,
      )
      changed = true
    }
  }
  return changed
}

/** 页面定时器调用：推进所有 queued/running 的 mock 运行并返回最新列表。 */
export function advanceMockRuns(): { runs: RunOut[]; changed: boolean } {
  const state = ensureMock()
  const changed = advanceState(state)
  return { runs: sortedRuns(state), changed }
}

/** mock 事件流（最新在前），形状对齐 SSE 事件，用于页面实时进度条。 */
export function getMockExecEvents(limit = 6): MockExecEvent[] {
  const state = ensureMock()
  return state.events.slice(-Math.max(1, limit)).reverse()
}

// ---------------------------------------------------------------- mock 查询 / 创建

function mockListSets(): TestSetList {
  const items = MOCK_SETS.map((set) => ({
    ...set,
    refs: set.refs.map((ref) => ({ ...ref })),
    rule: set.rule ? { ...set.rule } : null,
  }))
  return { items, total: items.length }
}

function mockResolveSet(setId: string): SetResolveOut {
  const set = getMockSet(setId)
  if (!set) {
    throw new ApiError(`测试集不存在：${setId}`, { status: 404, code: 'not_found' })
  }
  if (set.status === 'archived') {
    return {
      set_id: setId,
      kind: set.kind,
      resolved_at: nowIso(),
      members: [],
      warnings: ['集合已归档（archived），不参与新运行解析，仅可查询历史'],
    }
  }
  const members: ResolvedSetMember[] = (MOCK_SET_MEMBERS[setId] ?? []).map((member) => ({
    case_id: member.case_id,
    current_version: member.case_version,
    priority: CASE_PRIORITY[member.case_id] ?? null,
    status: 'active',
    executable: true,
    source_sets: [setId],
    title: CASE_TITLES[member.case_id] ?? null,
  }))
  return { set_id: setId, kind: set.kind, resolved_at: nowIso(), members, warnings: [] }
}

function mockPlanning(setId: string): RunPlanning {
  const set = getMockSet(setId)
  if (!set) {
    throw new ApiError(`测试集不存在：${setId}`, { status: 404, code: 'not_found' })
  }
  const baseline = MOCK_BASELINES[setId]
  const planning = MOCK_SET_PLANNING[setId]
  return {
    set_id: setId,
    resolved_count: planning?.resolved_count ?? MOCK_SET_MEMBERS[setId]?.length ?? 0,
    baseline_id: baseline?.baseline_id ?? null,
    baseline_manifest_id: baseline?.manifest_id ?? null,
    estimated_cost_usd: planning?.estimated_cost_usd ?? null,
    resolved_at: nowIso(),
    warnings: planning?.warnings ?? [],
    source: 'mock',
  }
}

function mockListRuns(): RunList {
  const state = ensureMock()
  return { items: sortedRuns(state).slice(), total: state.runs.length }
}

function mockGetRun(runId: string): RunOut {
  const state = ensureMock()
  const run = state.runs.find((item) => item.run_id === runId)
  if (!run) {
    throw new ApiError(`运行不存在：${runId}`, { status: 404, code: 'not_found' })
  }
  return run
}

function mockGetBaselineDiff(runId: string): BaselineDiff {
  const state = ensureMock()
  const run = state.runs.find((item) => item.run_id === runId)
  if (!run) {
    throw new ApiError(`运行不存在：${runId}`, { status: 404, code: 'not_found' })
  }
  const manifest = state.manifests.get(run.manifest_id)
  const currentMembers =
    manifest?.members ??
    (run.case_executions ?? []).map((cex) => ({ case_id: cex.case_id, case_version: cex.case_version }))
  const baseline = run.set_id ? MOCK_BASELINES[run.set_id] : undefined
  const baselineMap = new Map((baseline?.members ?? []).map((member) => [member.case_id, member.case_version]))
  const currentMap = new Map(currentMembers.map((member) => [member.case_id, member.case_version]))

  const added: DiffEntry[] = []
  const removed: DiffEntry[] = []
  const changed: ChangedDiffEntry[] = []
  const unchanged: DiffEntry[] = []
  const caseIds = [...new Set([...baselineMap.keys(), ...currentMap.keys()])].sort()
  for (const caseId of caseIds) {
    const before = baselineMap.get(caseId)
    const after = currentMap.get(caseId)
    if (before === undefined && after !== undefined) {
      added.push({ case_id: caseId, case_version: after })
    } else if (before !== undefined && after === undefined) {
      removed.push({ case_id: caseId, case_version: before })
    } else if (before !== undefined && after !== undefined) {
      if (before !== after) {
        changed.push({ case_id: caseId, baseline_version: before, current_version: after })
      } else {
        unchanged.push({ case_id: caseId, case_version: after })
      }
    }
  }
  return {
    run_id: run.run_id,
    manifest_id: run.manifest_id,
    baseline_id: baseline?.baseline_id ?? null,
    baseline_manifest_id: baseline?.manifest_id ?? null,
    diff: { added, removed, changed, unchanged },
  }
}

function mockCreateRun(body: RunCreateRequest): RunCreateResponse {
  const state = ensureMock()
  const kindCount = ('set_id' in body ? 1 : 0) + ('manifest_id' in body ? 1 : 0) + ('case_ids' in body ? 1 : 0)
  if (kindCount !== 1) {
    throw new ApiError('必须且只能提供 set_id / manifest_id / case_ids 之一', { status: 422, code: 'validation_error' })
  }
  if (!isEnvAllowed(body.env)) {
    throw new ApiError(`环境 ${body.env} 不在 MS4 允许范围（allow_real_env=false，仅允许 demo SUT）`, {
      status: 422,
      code: 'validation_error',
      details: { env: body.env, allow_real_env: false },
    })
  }

  let setId: string | null = null
  let members: MemberRef[]
  if ('set_id' in body) {
    const set = getMockSet(body.set_id)
    if (!set) {
      throw new ApiError(`测试集不存在：${body.set_id}`, { status: 404, code: 'not_found' })
    }
    if (set.status === 'archived') {
      throw new ApiError(`测试集 ${set.id} 已归档（archived），不可用于新运行`, {
        status: 409,
        code: 'invalid_state',
        details: { set_id: set.id, status: set.status },
      })
    }
    members = MOCK_SET_MEMBERS[set.id] ?? []
    setId = set.id
    if (!members.length) {
      throw new ApiError(`测试集 ${set.id} 解析结果为空（0 条），无法创建运行`, {
        status: 422,
        code: 'validation_error',
      })
    }
  } else if ('manifest_id' in body) {
    const manifest = state.manifests.get(body.manifest_id)
    if (!manifest) {
      throw new ApiError(`清单不存在：${body.manifest_id}`, { status: 404, code: 'not_found' })
    }
    members = manifest.members
    setId = manifest.set_id
    if (!members.length) {
      throw new ApiError(`清单 ${manifest.manifest_id} 为空，无法创建运行`, { status: 422, code: 'validation_error' })
    }
  } else {
    const unique = [...new Set(body.case_ids)]
    if (!unique.length) {
      throw new ApiError('case_ids 不能为空', { status: 422, code: 'validation_error' })
    }
    const unknown = unique.find(caseId => !(caseId in CASE_VERSIONS))
    if (unknown) {
      throw new ApiError(`未知用例：${unknown}`, { status: 422, code: 'validation_error', details: { case_id: unknown } })
    }
    members = unique.map(currentMember)
  }

  state.manifestSeq += 1
  const manifestId = `MAN-${MOCK_DATE}-${pad3(state.manifestSeq)}`
  const createdAt = nowIso()
  state.manifests.set(manifestId, { manifest_id: manifestId, set_id: setId, created_at: createdAt, members })
  state.runSeq += 1
  const runId = `RUN-${MOCK_DATE}-${pad3(state.runSeq)}`
  const set = setId ? getMockSet(setId) : undefined
  const cases = members.map((member) => buildQueuedCase(runId, manifestId, member))
  const run: RunOut = {
    run_id: runId,
    task_id: `TASK-${MOCK_DATE}-${pad3(state.runSeq)}`,
    manifest_id: manifestId,
    env: body.env,
    status: 'queued',
    summary: summarizeCases(cases),
    cost_usd: 0,
    case_executions: cases,
    set_id: setId,
    set_name: set?.name ?? null,
    set_kind: set?.kind ?? null,
    created_at: createdAt,
    started_at: null,
    ended_at: null,
    duration_ms: null,
    error: null,
    run_type: typeFromHints(setId, set?.name ?? null),
    trigger: 'manual',
  }
  state.runs.push(run)
  pushEvent(
    state,
    runId,
    'run.manifest.created',
    `清单 ${manifestId} 已生成：${members.length} 条用例${setId ? `（集合 ${setId}）` : '（自定义 case_ids）'}`,
  )
  return { run_id: runId, manifest_id: manifestId, task_id: run.task_id, status: 'queued', created_at: createdAt }
}

// ---------------------------------------------------------------- 导出的查询辅助

export function summarizeCases(cases: CaseExecutionOut[]): RunSummary {
  const summary: RunSummary = { total: cases.length, passed: 0, failed: 0, error: 0, blocked: 0, cannot_verify: 0 }
  for (const cex of cases) {
    if (cex.status === 'passed') summary.passed += 1
    else if (cex.status === 'failed') summary.failed += 1
    else if (cex.status === 'error') summary.error += 1
    else if (cex.status === 'blocked') summary.blocked += 1
    else if (cex.status === 'cannot_verify') summary.cannot_verify += 1
  }
  return summary
}

export function runSummaryOf(run: RunOut): RunSummary {
  return run.summary ?? summarizeCases(run.case_executions ?? [])
}

/** 进度：终态用例计 1，执行中计 0.5，排队计 0；completed 固定 100%。 */
export function deriveRunProgress(run: RunOut): number {
  const cases = run.case_executions ?? []
  if (run.steps && run.steps.total > 0) {
    return Math.max(0, Math.min(100, Math.round((run.steps.current / run.steps.total) * 100)))
  }
  if (!cases.length) return run.status === 'completed' ? 100 : 0
  if (run.status === 'completed') return 100
  let done = 0
  for (const cex of cases) {
    if (cex.status === 'running') done += 0.5
    else if (cex.status !== 'queued') done += 1
  }
  return Math.round((done / cases.length) * 100)
}

// ---------------------------------------------------------------- 展示辅助（契约缺失字段的推导）

function typeFromHints(setId: string | null | undefined, setName: string | null | undefined): RunType {
  const hint = `${setId ?? ''} ${setName ?? ''}`.toLowerCase()
  if (hint.includes('explore') || hint.includes('探索')) return 'explore'
  if (hint.includes('eval') || hint.includes('评测')) return 'eval'
  if (hint.includes('diagnose') || hint.includes('诊断') || hint.includes('专项')) return 'diagnose'
  return 'regression'
}

/** 运行类型：优先取 mock 扩展字段，后端未返回时按集合名 / ID 推断。 */
export function deriveRunType(run: RunOut): RunType {
  return run.run_type ?? typeFromHints(run.set_id, run.set_name)
}

/** 触发来源：契约无该字段，后端未返回时视为手动触发。 */
export function deriveRunTrigger(run: RunOut): RunTrigger {
  return run.trigger ?? 'manual'
}

export const RUN_TRIGGER_LABEL: Record<RunTrigger, string> = {
  manual: '手动',
  schedule: '定时',
  cli: 'CLI',
  pr: 'PR',
}

/** 「类型 / 选例」列文案，对齐原型：`full · 8 条` / `smoke · 3 条` / `探索 · 1 任务`。 */
export function deriveRunSelectionLabel(run: RunOut): string {
  const type = deriveRunType(run)
  const count = run.summary?.total ?? run.case_executions?.length ?? 0
  if (type === 'explore') return `探索 · ${run.steps?.total ?? Math.max(1, count)} 任务`
  const hint = `${run.set_id ?? ''} ${run.set_name ?? ''}`.toLowerCase()
  if (hint.includes('smoke') || hint.includes('冒烟')) return `smoke · ${count} 条`
  if (
    hint.includes('full') ||
    hint.includes('release') ||
    hint.includes('acceptance') ||
    hint.includes('验收')
  ) {
    return `full · ${count} 条`
  }
  if (hint.includes('eval') || hint.includes('评测')) return `评测 · ${count} 条`
  return `选例 · ${count} 条`
}

export interface RunSteps {
  done: number
  total: number
  unit: '步' | '条'
}

/** 进度条下的步数文案：探索型取 steps，其余按终态用例数 / 总用例数。 */
export function deriveRunSteps(run: RunOut): RunSteps {
  if (run.steps && run.steps.total > 0) {
    return { done: Math.min(run.steps.current, run.steps.total), total: run.steps.total, unit: '步' }
  }
  const cases = run.case_executions ?? []
  const total = run.summary?.total ?? cases.length
  const done = cases.filter((cex) => cex.status !== 'queued' && cex.status !== 'running').length
  return { done, total, unit: '条' }
}

function pad2(value: number): string {
  return String(value).padStart(2, '0')
}

function localDayKey(value: string | null | undefined): string | null {
  if (!value) return null
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return null
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`
}

/** 今日用量 / 预算（原型右栏「今日用量」与页头副标题、KPI 共用）。 */
export interface ExecUsage {
  /** 统计所属日期（本地 YYYY-MM-DD；mock 种子不在当天时回退到最近一次运行日）。 */
  day: string
  is_today: boolean
  runs_today: number
  cases_today: number
  today_cost_usd: number
  daily_budget_usd: number
  budget_pct: number
  cost_per_case_usd: number | null
  cost_per_case_target_usd: number
  manual_minutes_per_case: number
  tokens_used: number
  tokens_budget: number
  tokens_pct: number
  browser_minutes: number
  browser_budget_minutes: number
  browser_pct: number
  model_calls: number
  model_calls_budget: number
  model_calls_pct: number
  retries: number
  retries_budget: number
  retries_pct: number
}

const DAILY_BUDGET_USD = 20
const TOKEN_BUDGET = 2_600_000
const BROWSER_BUDGET_MINUTES = 108
const MODEL_CALLS_BUDGET = 200
const RETRIES_BUDGET = 40

function pct(used: number, budget: number): number {
  if (budget <= 0) return 0
  return Math.max(0, Math.min(100, Math.round((used / budget) * 100)))
}

/**
 * 汇总运行数据得到「今日」统计。契约暂无用量接口，token / 浏览器时长 / 模型调用为
 * 按用例数与 attempt 数估算的 mock 兜底值；预算为演示常量。
 */
export function getTodayUsage(runs: RunOut[], now: Date = new Date()): ExecUsage {
  const todayKey = localDayKey(now.toISOString()) ?? ''
  const keys = runs
    .map((run) => localDayKey(run.created_at))
    .filter((key): key is string => key !== null)
    .sort()
  const latestKey = keys.length ? keys[keys.length - 1] : todayKey
  const day = keys.includes(todayKey) ? todayKey : latestKey
  const isToday = day === todayKey
  const dayRuns = runs.filter((run) => localDayKey(run.created_at) === day)

  let casesToday = 0
  let attempts = 0
  let retries = 0
  let cost = 0
  for (const run of dayRuns) {
    const cases = run.case_executions ?? []
    casesToday += cases.length
    const caseCost = cases.reduce((sum, cex) => sum + (cex.cost_usd ?? 0), 0)
    cost += typeof run.cost_usd === 'number' ? run.cost_usd : caseCost
    for (const cex of cases) {
      for (const attempt of cex.attempts ?? []) {
        attempts += 1
        if (attempt.trigger !== 'initial') retries += 1
      }
    }
  }
  const todayCost = round4(cost)
  const tokensUsed = casesToday * 36_000 + attempts * 18_000
  const browserMinutes = Math.round(casesToday * 3.4)
  const modelCalls = casesToday + attempts

  return {
    day,
    is_today: isToday,
    runs_today: dayRuns.length,
    cases_today: casesToday,
    today_cost_usd: todayCost,
    daily_budget_usd: DAILY_BUDGET_USD,
    budget_pct: pct(todayCost, DAILY_BUDGET_USD),
    cost_per_case_usd: casesToday > 0 && cost > 0 ? round4(cost / casesToday) : null,
    cost_per_case_target_usd: 0.2,
    manual_minutes_per_case: 7.5,
    tokens_used: tokensUsed,
    tokens_budget: TOKEN_BUDGET,
    tokens_pct: pct(tokensUsed, TOKEN_BUDGET),
    browser_minutes: browserMinutes,
    browser_budget_minutes: BROWSER_BUDGET_MINUTES,
    browser_pct: pct(browserMinutes, BROWSER_BUDGET_MINUTES),
    model_calls: modelCalls,
    model_calls_budget: MODEL_CALLS_BUDGET,
    model_calls_pct: pct(modelCalls, MODEL_CALLS_BUDGET),
    retries,
    retries_budget: RETRIES_BUDGET,
    retries_pct: pct(retries, RETRIES_BUDGET),
  }
}

/** 环境就绪卡片（契约无就绪检查端点，目前为 mock 兜底）。 */
export interface EnvCheck {
  label: string
  ok: boolean
}

export interface EnvReadiness {
  env: string
  env_name: string
  base_url: string | null
  passed: number
  total: number
  checks: EnvCheck[]
  warning: string | null
  source: 'mock'
}

export function getEnvReadiness(env: string): EnvReadiness {
  const option = EXEC_ENVIRONMENTS.find((item) => item.id === env) ?? EXEC_ENVIRONMENTS[0]
  if (!option.allowed) {
    const checks: EnvCheck[] = [
      { label: '环境未被 allow_real_env 放开', ok: false },
      { label: option.reason ?? '该环境当前不可用于运行', ok: false },
    ]
    return {
      env: option.id,
      env_name: option.name,
      base_url: option.base_url,
      passed: 0,
      total: checks.length,
      checks,
      warning: option.reason ?? null,
      source: 'mock',
    }
  }
  const checks: EnvCheck[] = [
    { label: '版本匹配 a1f3c9e', ok: true },
    { label: '环境冒烟 5 / 5', ok: true },
    { label: '账号 member_01 · member_02（TOTP）', ok: true },
    { label: '造数模板 tpl_sku_fixed_stock 已绑定', ok: true },
    { label: '清理脚本已校验', ok: true },
  ]
  return {
    env: option.id,
    env_name: option.name,
    base_url: option.base_url,
    passed: checks.filter((item) => item.ok).length,
    total: checks.length,
    checks,
    warning:
      '日志平台 Loki 当前延迟，涉及 log.query 的 3 条用例可能降级为 cannot_verify，不会误判 pass。',
    source: 'mock',
  }
}

/** flaky 标签区条目（从运行数据中标记了 flaky 的用例汇总；标签持续天数为 mock 兜底）。 */
export interface FlakyItem {
  case_id: string
  title: string | null
  flaky_rate_pct: number
  passed: number
  failed: number
  total_attempts: number
  isolated_days: number
}

/** 原型视觉样例：mock 模式或 API 数据未提供 flaky 明细时兜底展示。 */
export const MOCK_FLAKY_CASES: FlakyItem[] = [
  {
    case_id: 'TC-0107',
    title: '登录 · 验证码错误重试上限',
    flaky_rate_pct: 22,
    passed: 7,
    failed: 2,
    total_attempts: 9,
    isolated_days: 3,
  },
  {
    case_id: 'TC-0088',
    title: '搜索 · 联想词下拉点击',
    flaky_rate_pct: 15,
    passed: 11,
    failed: 2,
    total_attempts: 13,
    isolated_days: 6,
  },
]

export function deriveFlakyCases(runs: RunOut[]): FlakyItem[] {
  const map = new Map<string, { title: string | null; passed: number; failed: number; total: number }>()
  for (const run of runs) {
    for (const cex of run.case_executions ?? []) {
      if (!cex.flaky) continue
      const entry = map.get(cex.case_id) ?? { title: cex.title ?? null, passed: 0, failed: 0, total: 0 }
      for (const attempt of cex.attempts ?? []) {
        entry.total += 1
        if (attempt.status === 'passed') entry.passed += 1
        else if (attempt.status === 'failed' || attempt.status === 'error') entry.failed += 1
      }
      map.set(cex.case_id, entry)
    }
  }
  const fromRuns = [...map.entries()]
    .map(([caseId, entry]) => ({
      case_id: caseId,
      title: entry.title,
      flaky_rate_pct: entry.total > 0 ? Math.round((entry.failed / entry.total) * 100) : 0,
      passed: entry.passed,
      failed: entry.failed,
      total_attempts: entry.total,
      isolated_days: 3,
    }))
    .sort((a, b) => b.flaky_rate_pct - a.flaky_rate_pct || a.case_id.localeCompare(b.case_id))
  // 真实 API 已有 flaky 明细时只展示真实数据；mock / 降级 / API 缺失明细时用导出样例兜底。
  if (!isForcedMock() && !degraded.runs && fromRuns.length > 0) return fromRuns
  const have = new Set(fromRuns.map(item => item.case_id))
  return [...fromRuns, ...MOCK_FLAKY_CASES.filter(item => !have.has(item.case_id))].sort(
    (a, b) => b.flaky_rate_pct - a.flaky_rate_pct || a.case_id.localeCompare(b.case_id),
  )
}

// ---------------------------------------------------------------- 真实端点封装（带降级）

export function listSets(signal?: AbortSignal): Promise<TestSetList> {
  return callFamily(
    'sets',
    () => api.get<TestSetList>('/sets', { signal }),
    () => mockListSets(),
    { allowNotFound: true },
  )
}

export function resolveTestSet(setId: string, signal?: AbortSignal): Promise<SetResolveOut> {
  return callFamily(
    'sets',
    () => api.get<SetResolveOut>(`/sets/${encodeURIComponent(setId)}/resolve`, { signal }),
    () => mockResolveSet(setId),
    { allowNotFound: true },
  )
}

/**
 * 集合规划信息：真实模式经 `GET /api/sets/{set_id}/resolve` 取解析条目数；
 * 契约暂无“上一个基线 / 预估成本”查询，真实来源下分别显示占位与估算。
 */
export async function getRunPlanning(setId: string, signal?: AbortSignal): Promise<RunPlanning> {
  const resolved = await resolveTestSet(setId, signal)
  if (isForcedMock() || degraded.sets) return mockPlanning(setId)
  const members = Array.isArray(resolved.members) ? resolved.members : []
  const warnings = [...(resolved.warnings ?? [])]
  warnings.push('契约暂无“集合 → 上一个基线清单号 / 预估成本”查询：基线留空，预估成本按 0.03 USD/条估算')
  return {
    set_id: setId,
    resolved_count: members.length,
    baseline_id: null,
    baseline_manifest_id: null,
    estimated_cost_usd: round4(members.length * UNIT_CASE_COST_USD),
    resolved_at: resolved.resolved_at ?? nowIso(),
    warnings,
    source: 'api',
  }
}

/** 契约未定义运行列表：尝试 `GET /api/runs`，未接线时降级 mock。 */
export function listRuns(signal?: AbortSignal): Promise<RunList> {
  return callFamily(
    'runs',
    async () => {
      const result = await api.get<RunList>('/runs', { signal })
      if (!result || !Array.isArray(result.items)) {
        throw new ApiError('运行列表响应格式不符（缺少 items）', {
          status: 200,
          code: 'invalid_response',
          kind: 'invalid_response',
        })
      }
      return {
        items: result.items,
        total: typeof result.total === 'number' ? result.total : result.items.length,
      }
    },
    () => mockListRuns(),
    { allowNotFound: true },
  )
}

export function getRun(runId: string, signal?: AbortSignal): Promise<RunOut> {
  return callFamily(
    'runs',
    () => api.get<RunOut>(`/runs/${encodeURIComponent(runId)}`, { signal }),
    () => mockGetRun(runId),
  )
}

function buildIdempotencyKey(body: RunCreateRequest): string {
  const scope = 'set_id' in body ? body.set_id : 'manifest_id' in body ? body.manifest_id : `cases-${body.case_ids.length}`
  const random =
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
  return `exec-${scope}-${random}`
}

export function createRun(body: RunCreateRequest): Promise<RunCreateResponse> {
  return callFamily(
    'runs',
    () => api.post<RunCreateResponse>('/runs', body, { idempotencyKey: buildIdempotencyKey(body) }),
    () => mockCreateRun(body),
  )
}

/**
 * 基线差异：运行族处于 mock 时走 mock 计算；运行族来自真实 API 时不混用 mock 差异，
 * 若 diff 接口尚未接线则抛出明确的不可用错误。
 */
export function getBaselineDiff(runId: string, signal?: AbortSignal): Promise<BaselineDiff> {
  if (isForcedMock() || degraded.runs) return mockDelay(() => mockGetBaselineDiff(runId))
  return api.get<BaselineDiff>(`/runs/${encodeURIComponent(runId)}/baseline-diff`, { signal }).catch((error: unknown) => {
    if (error instanceof ApiError && isUnwiredError(error, true)) {
      throw new ApiError('基线差异接口尚未接线或不可达（运行数据来自真实 API，未混用 mock 差异）', {
        status: error.status,
        code: 'baseline_diff_unavailable',
        kind: 'http',
        details: error.details,
        traceId: error.traceId,
      })
    }
    throw error
  })
}

// ---------------------------------------------------------------- 快捷范围入口（原型「测试类型与入口」4 卡）

/** 原型页的 4 个快捷运行范围：冒烟 smoke / 回归 core / 全量 full / 探索（暂不对应集合）。 */
export type QuickScopeKey = 'smoke' | 'core' | 'full' | 'explore'

export interface QuickScope {
  key: QuickScopeKey
  label: string
  count: number
  unit: '条' | '任务'
  note: string
  /** 打开运行弹窗时预选的集合；探索暂无创建端点，为 null。 */
  set_id: string | null
}

/**
 * 契约暂无「范围 → 集合」聚合查询，也暂无探索任务创建端点；这里的计数复用 mock 集合规划，
 * 用于原型「测试类型与入口」4 张快捷卡（mock 先行，后续联调可换成真实聚合接口）。
 */
export function listQuickScopes(): QuickScope[] {
  return [
    {
      key: 'smoke',
      label: '冒烟 smoke',
      count: MOCK_SET_PLANNING['smoke-30']?.resolved_count ?? 0,
      unit: '条',
      note: '每次提交后 · 本地定时 / CLI',
      set_id: 'smoke-30',
    },
    {
      key: 'core',
      label: '回归 core',
      count: MOCK_SET_PLANNING['release-acceptance']?.resolved_count ?? 0,
      unit: '条',
      note: '每日夜间 · 含变更选例',
      set_id: 'release-acceptance',
    },
    {
      key: 'full',
      label: '全量 full',
      count: MOCK_SET_PLANNING['release-acceptance']?.resolved_count ?? 0,
      unit: '条',
      note: '发布前手动触发',
      set_id: 'release-acceptance',
    },
    {
      key: 'explore',
      label: '探索 / 冒烟',
      count: 1,
      unit: '任务',
      note: 'browser-use · 可转草稿',
      set_id: null,
    },
  ]
}
