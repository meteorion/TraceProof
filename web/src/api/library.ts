/**
 * 用例库 / 测试集 API（MS4 Wave 4.1 / G4-6a，T4-3）。
 *
 * 契约：`docs/contracts/ms4-api-contract.md` §2（集合求值）、§3.1（用例库）、§3.3（测试集）。
 * 默认只请求真实 API：读写失败时错误原样抛给页面展示与重试，不再自动降级 mock。
 *
 * - `mode = 'real'`（默认）：只使用真实 API；
 * - `mode = 'mock'`：仅显式 `?mock=1`（只读演示）时才使用本文件内的 mock 数据集。
 *
 * 写操作（保存集合 / 新建集合 / 新建用例 / 追加用例版本）只会走真实 API；
 * 集合写接口保留了 `mode='mock' && mock=true` 的内部演示分支，页面永不使用。
 *
 * mock 状态是模块内存态：仅供 `?mock=1` 只读演示；页面已无数据源切换器与"重置 mock"按钮。
 *
 * 说明：契约没有"按集合列出基线清单"或"集合 vs 基线差异"的端点（只有
 * `GET /api/runs/{run_id}/baseline-diff`），所以真实模式的集合树不带基线信息；
 * 页面按「未建立基线 / 当前接口不支持集合基线」如实展示。
 */

import { ApiError, api, errorMessage } from './client'
import type { QueryValue } from './client'

export { ApiError, errorMessage }

// ---------------------------------------------------------------- 枚举与标签

export const CASE_STATUSES = ['draft', 'reviewed', 'active', 'deprecated'] as const
export const CASE_PRIORITIES = ['P0', 'P1', 'P2', 'P3'] as const
export const TEST_SET_KINDS = ['static', 'dynamic'] as const
export const TEST_SET_STATUSES = ['draft', 'enabled', 'archived'] as const
export const RULE_OPS = ['filter', 'ref', 'union', 'diff'] as const
export const SET_FIELDS = ['priority', 'status', 'tag', 'journey', 'scenario_type'] as const
export const SET_OPERATORS = ['in', 'not_in', 'eq', 'neq', 'contains'] as const

export type CaseStatus = (typeof CASE_STATUSES)[number]
export type CasePriority = (typeof CASE_PRIORITIES)[number]
export type TestSetKind = (typeof TEST_SET_KINDS)[number]
export type TestSetStatus = (typeof TEST_SET_STATUSES)[number]
export type RuleOp = (typeof RULE_OPS)[number]
export type SetField = (typeof SET_FIELDS)[number]
export type SetOperator = (typeof SET_OPERATORS)[number]

export const CASE_STATUS_LABEL: Record<CaseStatus, string> = {
  draft: '草稿',
  reviewed: '已评审',
  active: '启用',
  deprecated: '已废弃',
}

export const TEST_SET_KIND_LABEL: Record<TestSetKind, string> = {
  static: '静态',
  dynamic: '动态',
}

export const TEST_SET_STATUS_LABEL: Record<TestSetStatus, string> = {
  draft: '草稿',
  enabled: '启用',
  archived: '已归档',
}

export const RULE_OP_LABEL: Record<RuleOp, string> = {
  filter: '过滤',
  ref: '引用',
  union: '并集',
  diff: '差集',
}

export const SET_FIELD_LABEL: Record<SetField, string> = {
  priority: '优先级',
  status: '状态',
  tag: '标签',
  journey: '用户旅程',
  scenario_type: '场景类型',
}

export const SET_OPERATOR_LABEL: Record<SetOperator, string> = {
  in: '属于',
  not_in: '不属于',
  eq: '等于',
  neq: '不等于',
  contains: '包含',
}

/** 契约 §2：规则树最大深度（叶子算 1 层）。 */
export const MAX_RULE_DEPTH = 8

const SET_ID_RE = /^[a-z][a-z0-9_-]{1,39}$/
const CASE_ID_RE = /^TC-[A-Z0-9][A-Z0-9-]{2,}$/

export type UtcDatetime = string
export type JsonRecord = Record<string, unknown>

// ---------------------------------------------------------------- 契约类型

export interface TestSetRef {
  case_id: string
}

export interface SetRule {
  op: RuleOp
  field: SetField | null
  operator: SetOperator | null
  values: string[]
  set_id: string | null
  operands: SetRule[]
  include: SetRule | null
  exclude: SetRule | null
}

export interface TestSet {
  id: string
  name: string
  description: string | null
  project_id: string
  kind: TestSetKind
  status: TestSetStatus
  refs: TestSetRef[]
  rule: SetRule | null
  created_at: UtcDatetime
  updated_at: UtcDatetime
  updated_by: string
}

export interface SetListResponse {
  items: TestSet[]
  total: number
}

export interface SetResolveMember {
  case_id: string
  current_version: number
  priority: CasePriority | string
  status: CaseStatus | string
  executable: boolean
  source_sets: string[]
}

export interface SetResolveResponse {
  set_id: string
  kind: TestSetKind
  resolved_at: UtcDatetime
  members: SetResolveMember[]
  warnings: string[]
}

export interface CaseEntity {
  id: string
  project_id: string
  title: string
  priority: CasePriority | string
  scenario_type: string
  status: CaseStatus | string
  tags: string[]
  owner: string
  journey?: string | null
  current_version: number
  created_at?: UtcDatetime
  updated_at?: UtcDatetime
  source_task_id?: string | null
  /**
   * UI 展示扩展字段：当前 MS4 契约未提供这些统计，mock 会填充；
   * 真实 API 缺失时页面显示「—」。不参与集合规则求值。
   */
  assertions_count?: number | null
  locator_count?: number | null
  flaky_rate?: number | null
  last_verdict?: string | null
}

export interface Citation {
  source_type: string
  source_id: string
  section?: string | null
  line_start?: number | null
  line_end?: number | null
  quote: string
}

export interface CaseOrigin {
  source_type: string
  source_id?: string | null
  citation?: Citation | null
  note?: string | null
}

export interface CaseStep {
  key: string
  action: string
  target?: string | null
  input?: JsonRecord
}

export interface CaseAssertion {
  key: string
  kind: string
  target: string
  step_key?: string | null
  comparator: string
  expected: unknown
  basis?: string | null
  citation?: Citation | null
  confirmed_by?: string | null
}

export interface CaseSpec {
  case_id?: string
  version?: number
  status?: CaseStatus | string
  title: string
  priority?: CasePriority | string
  scenario_type?: string
  authority?: string | null
  origin?: CaseOrigin | null
  tags?: string[]
  journey?: string | null
  preconditions?: string[]
  data?: JsonRecord | null
  steps?: CaseStep[]
  assertions?: CaseAssertion[]
  notes?: string | null
  created_at?: UtcDatetime
  created_by?: string
}

export interface CaseVersion {
  id?: string
  case_id: string
  version: number
  status: CaseStatus | string
  review_status?: string | null
  stale?: boolean
  stale_reason?: string | null
  spec: CaseSpec
  /**
   * 真实详情接口的 `versions` 只是版本摘要（无 spec），仅 `current_version` 带完整 Spec。
   * 为 false 时页面不得把该版本当作可逐字段对比的完整版本。
   */
  spec_available?: boolean
  spec_hash?: string | null
  created_by?: string | null
  created_at?: UtcDatetime | null
  updated_at?: UtcDatetime | null
}

export interface CaseListResponse {
  items: CaseEntity[]
  total: number
}

export interface CaseDetailResponse {
  case: CaseEntity
  versions: CaseVersion[]
  current_version: number
}

/** `POST /api/cases`：创建用例实体 + v1 版本。 */
export interface CaseCreateInput {
  project_id: string
  spec: CaseSpec
  actor?: string
  owner?: string | null
  source_task_id?: string | null
}

/** `POST /api/cases/{case_id}/versions`：追加不可变版本。 */
export interface CaseVersionInput {
  spec: CaseSpec
  actor?: string
  owner?: string | null
  expected_version?: number
}

export interface DownstreamResetOut {
  reset_stages?: string[]
  artifacts_marked_stale?: number
  task_status?: string | null
}

export interface CaseVersionSaveResult {
  detail: CaseDetailResponse
  version: CaseVersion
  downstream: DownstreamResetOut | null
}

export interface CaseSetRef {
  id: string
  name: string
  kind: TestSetKind
  status: TestSetStatus
}

export interface CaseSetsResponse {
  case_id: string
  sets: CaseSetRef[]
}

export interface SpecChange {
  path: string
  change: 'added' | 'removed' | 'changed'
  before: unknown
  after: unknown
}

// ---------------------------------------------------------------- 基线 / 清单类型

export interface ManifestEntry {
  case_id: string
  case_version: number
  priority?: string
}

export interface RunManifest {
  id: string
  mode?: string
  set_id?: string | null
  env?: string
  commit?: string | null
  entries: ManifestEntry[]
  hash?: string
  created_at?: UtcDatetime
  created_by?: string
}

export interface Baseline {
  id: string
  project_id?: string | null
  name: string
  manifest_id: string
  note?: string | null
  created_at?: UtcDatetime
  created_by?: string
}

export interface ManifestRef {
  case_id: string
  case_version: number
  priority?: string
}

export interface ChangedRef {
  case_id: string
  baseline_version: number
  current_version: number
  priority?: string
}

export interface BaselineDiff {
  added: ManifestRef[]
  removed: ManifestRef[]
  changed: ChangedRef[]
  unchanged: ManifestRef[]
}

/** 集合 + 解析结果 + 基线；真实模式下 baseline 为 null（契约缺口，见文件头）。 */
export interface SetBaselineInfo {
  baseline: Baseline
  manifest: RunManifest
  diff: BaselineDiff
}

export interface SetTreeNode {
  set: TestSet
  resolve: SetResolveResponse | null
  resolveError: string | null
  baseline: SetBaselineInfo | null
}

export interface SetTreeData {
  nodes: SetTreeNode[]
  total: number
}

export interface CaseDetailData {
  detail: CaseDetailResponse
  references: CaseSetsResponse
}

// ---------------------------------------------------------------- 查询 / 更新 / 模式

export interface SetListQuery {
  project_id?: string
  kind?: TestSetKind | ''
  status?: TestSetStatus | ''
}

export interface CaseListQuery {
  project_id?: string
  status?: CaseStatus | ''
  priority?: CasePriority | ''
  tag?: string
  owner?: string
  journey?: string
  q?: string
  limit?: number
  offset?: number
}

export interface SetPatch {
  name?: string
  description?: string | null
  status?: TestSetStatus
  refs?: TestSetRef[]
  rule?: SetRule | null
}

/** `POST /api/sets` 请求体（契约 §3.3，id 必填）。 */
export interface SetCreate {
  id: string
  name: string
  description?: string | null
  project_id?: string
  kind: TestSetKind
  status?: TestSetStatus
  refs?: TestSetRef[]
  rule?: SetRule | null
}

export type LibraryMockMode = 'auto' | 'mock' | 'real'
export type LibrarySource = 'api' | 'mock'

export interface LibraryResult<T> {
  data: T
  source: LibrarySource
  /** 兼容保留字段；真实模式不再自动降级，也不会填写该字段。 */
  fallbackReason?: string
}

export interface ApiCallOptions {
  signal?: AbortSignal
}

export interface LibraryLoadOptions extends ApiCallOptions {
  mode?: LibraryMockMode
}

export type RuleCheck =
  | { ok: true; rule: SetRule }
  | { ok: false; message: string }

// ---------------------------------------------------------------- 小工具

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function stringOr(...values: unknown[]): string {
  for (const value of values) {
    if (typeof value === 'string' && value) return value
  }
  return ''
}

function numberOr(...values: unknown[]): number {
  for (const value of values) {
    if (typeof value === 'number' && Number.isFinite(value)) return value
  }
  return 0
}

function coerceSetStatus(value: unknown): TestSetStatus {
  return value === 'draft' || value === 'archived' || value === 'enabled' ? value : 'enabled'
}

function apiRuleError(message: string, code = 'rule_invalid'): ApiError {
  return new ApiError(message, { status: 422, code, kind: 'http' })
}

function apiValidationError(message: string): ApiError {
  return new ApiError(message, { status: 422, code: 'validation_error', kind: 'http' })
}

function apiKindMismatch(message: string): ApiError {
  return new ApiError(message, { status: 422, code: 'set_kind_mismatch', kind: 'http' })
}

// ---------------------------------------------------------------- 规则校验 / 文本化

function isEmptyValue(value: unknown): boolean {
  return (
    value === undefined ||
    value === null ||
    value === '' ||
    (Array.isArray(value) && value.length === 0)
  )
}

function assertEmptyFields(input: Record<string, unknown>, keys: string[], context: string): void {
  for (const key of keys) {
    if (!isEmptyValue(input[key])) {
      throw apiRuleError(`${context} 规则不能包含字段 ${key}`)
    }
  }
}

function parseRule(input: unknown, depth: number): SetRule {
  if (depth > MAX_RULE_DEPTH) {
    throw apiRuleError(`规则嵌套超过 ${MAX_RULE_DEPTH} 层`)
  }
  if (!isRecord(input)) throw apiRuleError('规则必须是 JSON 对象')
  const op = input.op
  if (op !== 'filter' && op !== 'ref' && op !== 'union' && op !== 'diff') {
    throw apiRuleError('规则 op 必须是 filter / ref / union / diff 之一')
  }

  if (op === 'filter') {
    const field = input.field
    const operator = input.operator
    if (typeof field !== 'string' || !(SET_FIELDS as readonly string[]).includes(field)) {
      throw apiRuleError(`filter.field 必须是 ${SET_FIELDS.join(' / ')} 之一`)
    }
    if (typeof operator !== 'string' || !(SET_OPERATORS as readonly string[]).includes(operator)) {
      throw apiRuleError(`filter.operator 必须是 ${SET_OPERATORS.join(' / ')} 之一`)
    }
    if (!Array.isArray(input.values) || input.values.length === 0) {
      throw apiRuleError('filter.values 至少需要 1 个值')
    }
    const values: string[] = []
    for (const value of input.values) {
      if (typeof value !== 'string' || !value) {
        throw apiRuleError('filter.values 只能包含非空字符串')
      }
      values.push(value)
    }
    assertEmptyFields(input, ['set_id', 'operands', 'include', 'exclude'], 'filter')
    return {
      op,
      field: field as SetField,
      operator: operator as SetOperator,
      values,
      set_id: null,
      operands: [],
      include: null,
      exclude: null,
    }
  }

  if (op === 'ref') {
    const setId = input.set_id
    if (typeof setId !== 'string' || !setId) throw apiRuleError('ref.set_id 必填')
    if (!SET_ID_RE.test(setId)) throw apiRuleError(`ref.set_id 不符合集合 ID 格式：${setId}`)
    assertEmptyFields(input, ['field', 'operator', 'values', 'operands', 'include', 'exclude'], 'ref')
    return {
      op,
      field: null,
      operator: null,
      values: [],
      set_id: setId,
      operands: [],
      include: null,
      exclude: null,
    }
  }

  if (op === 'union') {
    if (!Array.isArray(input.operands) || input.operands.length < 2) {
      throw apiRuleError('union.operands 至少需要 2 个规则对象')
    }
    assertEmptyFields(input, ['field', 'operator', 'values', 'set_id', 'include', 'exclude'], 'union')
    const operands = input.operands.map((operand) => parseRule(operand, depth + 1))
    return {
      op,
      field: null,
      operator: null,
      values: [],
      set_id: null,
      operands,
      include: null,
      exclude: null,
    }
  }

  // diff
  assertEmptyFields(input, ['field', 'operator', 'values', 'set_id', 'operands'], 'diff')
  if (!isRecord(input.include) || !isRecord(input.exclude)) {
    throw apiRuleError('diff 必须同时提供 include 与 exclude 规则对象')
  }
  return {
    op,
    field: null,
    operator: null,
    values: [],
    set_id: null,
    operands: [],
    include: parseRule(input.include, depth + 1),
    exclude: parseRule(input.exclude, depth + 1),
  }
}

/** 校验并归一化规则对象（用于动态集合规则编辑器 / mock 保存）。 */
export function checkSetRule(input: unknown): RuleCheck {
  try {
    return { ok: true, rule: parseRule(input, 1) }
  } catch (error) {
    return { ok: false, message: errorMessage(error) }
  }
}

function ruleSummaryOf(rule: SetRule): string {
  switch (rule.op) {
    case 'filter': {
      const field = rule.field ? SET_FIELD_LABEL[rule.field] : '?'
      const operator = rule.operator ? SET_OPERATOR_LABEL[rule.operator] : '?'
      return `${field} ${operator} ${rule.values.map((value) => `"${value}"`).join(' / ')}`
    }
    case 'ref':
      return `引用(${rule.set_id ?? '?'})`
    case 'union':
      return `并集(${rule.operands.map(ruleSummaryOf).join(' ∪ ')})`
    case 'diff':
      return `差集(${rule.include ? ruleSummaryOf(rule.include) : '?'} − ${
        rule.exclude ? ruleSummaryOf(rule.exclude) : '?'
      })`
  }
}

/** 单行可读规则摘要（规则树 UI 用；完整递归展示由页面组件负责）。 */
export function ruleSummary(rule: SetRule | null | undefined): string {
  return rule ? ruleSummaryOf(rule) : '无规则'
}

// ---------------------------------------------------------------- mock 数据集

interface MockCaseRecord {
  entity: CaseEntity
  versions: CaseVersion[]
}

interface MockBaselineRecord {
  baseline: Baseline
  manifest: RunManifest
}

interface LibraryMockState {
  sets: TestSet[]
  cases: MockCaseRecord[]
  baselines: MockBaselineRecord[]
  baselineLinks: Record<string, string>
}

interface MockSpecInput {
  title: string
  priority: CasePriority
  scenario_type: string
  status?: CaseStatus
  tags?: string[]
  journey?: string | null
  preconditions?: string[]
  data?: JsonRecord | null
  steps?: CaseStep[]
  assertions?: CaseAssertion[]
  notes?: string | null
  origin?: CaseOrigin | null
}

function prdCitation(
  sourceId: string,
  section: string,
  quote: string,
  lineStart: number,
  lineEnd: number,
): Citation {
  return {
    source_type: 'prd',
    source_id: sourceId,
    section,
    line_start: lineStart,
    line_end: lineEnd,
    quote,
  }
}

function mockSpec(caseId: string, version: number, input: MockSpecInput): CaseSpec {
  return {
    case_id: caseId,
    version,
    status: input.status ?? 'active',
    title: input.title,
    priority: input.priority,
    scenario_type: input.scenario_type,
    authority: 'L1',
    origin: input.origin ?? null,
    tags: input.tags ?? [],
    journey: input.journey ?? null,
    preconditions: input.preconditions ?? [],
    data: input.data ?? {},
    steps: input.steps ?? [],
    assertions: input.assertions ?? [],
    notes: input.notes ?? null,
    created_at: '2026-12-26T08:30:00Z',
    created_by: 'local',
  }
}

function mockVersion(
  caseId: string,
  version: number,
  spec: CaseSpec,
  options: { review_status?: string; created_at?: string } = {},
): CaseVersion {
  return {
    id: `TCV-${caseId.slice(3)}-V${version}`,
    case_id: caseId,
    version,
    status: (spec.status ?? 'active') as CaseStatus,
    review_status: options.review_status ?? 'approved',
    stale: false,
    stale_reason: null,
    spec,
    spec_hash: null,
    created_by: 'local',
    created_at: options.created_at ?? '2026-12-26T08:30:00Z',
    updated_at: options.created_at ?? '2026-12-26T08:30:00Z',
  }
}

function mockStep(
  key: string,
  action: string,
  target?: string | null,
  input: JsonRecord = {},
): CaseStep {
  return { key, action, target: target ?? null, input }
}

function mockAssertion(
  key: string,
  target: string,
  expected: unknown,
  options: {
    kind?: string
    comparator?: string
    step_key?: string | null
    basis?: string | null
    citation?: Citation | null
    confirmed_by?: string | null
  } = {},
): CaseAssertion {
  return {
    key,
    kind: options.kind ?? 'ui_state',
    target,
    step_key: options.step_key ?? null,
    comparator: options.comparator ?? 'eq',
    expected,
    basis: options.basis ?? 'l1_source',
    citation: options.citation ?? null,
    confirmed_by: options.confirmed_by ?? null,
  }
}

function mockCaseRecord(
  base: {
    id: string
    title: string
    priority: CasePriority
    scenario_type: string
    status: CaseStatus
    tags: string[]
    owner: string
    journey: string
    source_task_id?: string | null
    created_at?: string
    updated_at?: string
  },
  versions: CaseVersion[],
): MockCaseRecord {
  const sorted = [...versions].sort((a, b) => a.version - b.version)
  const latest = sorted[sorted.length - 1]
  const entity: CaseEntity = {
    id: base.id,
    project_id: 'demo',
    title: base.title,
    priority: base.priority,
    scenario_type: base.scenario_type,
    status: base.status,
    tags: base.tags,
    owner: base.owner,
    journey: base.journey,
    current_version: latest?.version ?? 1,
    created_at: base.created_at ?? '2026-12-26T08:30:00Z',
    updated_at: base.updated_at ?? '2026-12-26T09:00:00Z',
    source_task_id: base.source_task_id ?? null,
  }
  return { entity, versions: sorted }
}

function rule(
  partial: Partial<SetRule> & Pick<SetRule, 'op'>,
): SetRule {
  return {
    op: partial.op,
    field: partial.field ?? null,
    operator: partial.operator ?? null,
    values: partial.values ?? [],
    set_id: partial.set_id ?? null,
    operands: partial.operands ?? [],
    include: partial.include ?? null,
    exclude: partial.exclude ?? null,
  }
}

function createMockState(): LibraryMockState {
  // ---- 引用文案（尽量贴近 examples/ms4/fixtures）
  const couponCite = prdCitation(
    'PRD-142',
    '§3.2 AC-3 优惠券叠加',
    '满 200 减 30 优惠券与 9 折会员折扣可叠加：实付 = (商品小计 − 优惠券) × 折扣。',
    42,
    44,
  )
  const amountCite = prdCitation(
    'PRD-142',
    '§3.2 AC-3 优惠券叠加',
    '实付金额 = (218 − 30) × 0.9 = ¥169.20（满 200 减 30 券与 9 折会员折扣叠加）',
    43,
    43,
  )
  const priceCite = prdCitation(
    'PRD-142',
    '§3.3 满减阶梯',
    '3 件及以上 SKU-001 触发满减，订单小计按最新阶梯计算。',
    58,
    60,
  )
  const loginCite = prdCitation(
    'PRD-201',
    '§2.1 验证码登录',
    '手机号验证码校验通过后进入首页并展示用户昵称。',
    18,
    20,
  )
  const lockCite = prdCitation(
    'PRD-201',
    '§2.4 登录失败锁定',
    '同一手机号连续输错 5 次验证码后锁定 15 分钟。',
    46,
    48,
  )
  const searchCite = prdCitation(
    'PRD-207',
    '§4.2 空关键字',
    '搜索框为空时返回全部商品并使用默认排序。',
    33,
    35,
  )
  const payCite = prdCitation(
    'PRD-142',
    '§3.5 组合支付',
    '余额不足时展示组合支付金额，差额由其他支付方式补足。',
    71,
    74,
  )
  const avatarCite = prdCitation(
    'PRD-341',
    '§2.2 AC-2 头像上传',
    '会员上传头像后展示上传成功态，并更新个人资料中的头像地址。',
    27,
    29,
  )

  // ---- 用例与不可变版本（当前版本必须与实体 current_version 对应）
  const tc0142 = mockCaseRecord(
    {
      id: 'TC-0142',
      title: '结算主路径：优惠券叠加 + 余额支付',
      priority: 'P0',
      scenario_type: 'combination',
      status: 'active',
      tags: ['结算', '优惠券'],
      owner: 'qa@demo.local',
      journey: 'J1 结算主路径',
      source_task_id: 'TASK-261226-001',
    },
    [
      mockVersion(
        'TC-0142',
        1,
        mockSpec('TC-0142', 1, {
          title: '结算主路径：优惠券叠加',
          priority: 'P1',
          scenario_type: 'combination',
          tags: ['结算', '优惠券'],
          journey: 'J1 结算主路径',
          preconditions: ['已登录会员账号 buyer@demo.local'],
          data: { coupon: 'CUT30', sku: 'SKU-001', quantity: 1 },
          steps: [mockStep('s1', '进入购物车并确认商品小计', '/cart', { items: 1 })],
          assertions: [
            mockAssertion('a1', '结算页.实付金额', '¥179.20', {
              step_key: 's1',
              citation: amountCite,
            }),
          ],
          origin: {
            source_type: 'prd',
            source_id: 'PRD-142',
            citation: couponCite,
            note: 'PRD-142 结算主路径 AC-3（首版）',
          },
        }),
      ),
      mockVersion(
        'TC-0142',
        2,
        mockSpec('TC-0142', 2, {
          title: '结算主路径：优惠券叠加 + 余额支付',
          priority: 'P0',
          scenario_type: 'combination',
          tags: ['结算', '优惠券'],
          journey: 'J1 结算主路径',
          preconditions: [
            '已登录会员账号 buyer@demo.local',
            '账户有可用的满 200 减 30 优惠券',
          ],
          data: { coupon: 'CUT30', sku: 'SKU-001', quantity: 2 },
          steps: [mockStep('s1', '进入购物车并确认商品小计', '/cart', { items: 2 })],
          assertions: [
            mockAssertion('a1', '结算页.实付金额', '¥169.20', {
              step_key: 's1',
              citation: amountCite,
            }),
          ],
          origin: {
            source_type: 'prd',
            source_id: 'PRD-142',
            citation: couponCite,
            note: 'PRD-142 结算主路径 AC-3',
          },
        }),
      ),
    ],
  )

  const tc0144Spec = (
    version: number,
    expected: string,
    tags: string[],
    title: string,
    notes: string | null,
  ): CaseSpec =>
    mockSpec('TC-0144', version, {
      title,
      priority: 'P1',
      scenario_type: 'boundary',
      tags,
      journey: 'J1 结算主路径',
      preconditions: ['购物车含 3 件 SKU-001'],
      data: { sku: 'SKU-001', quantity: 3 },
      steps: [mockStep('s1', '选择 3 件 SKU-001 加入购物车', '/cart', { items: 3 })],
      assertions: [
        mockAssertion('a1', '购物车.小计', expected, {
          step_key: 's1',
          citation: priceCite,
        }),
      ],
      notes,
      origin: {
        source_type: 'prd',
        source_id: 'PRD-142',
        citation: priceCite,
        note: 'PRD-142 满减阶梯',
      },
    })

  const tc0144 = mockCaseRecord(
    {
      id: 'TC-0144',
      title: '结算：多件商品满减',
      priority: 'P1',
      scenario_type: 'boundary',
      status: 'active',
      tags: ['结算', 'smoke'],
      owner: 'qa@demo.local',
      journey: 'J1 结算主路径',
    },
    [
      mockVersion(
        'TC-0144',
        1,
        tc0144Spec(1, '¥300.00', ['结算'], '结算：多件商品满减（首版）', null),
        { created_at: '2026-12-20T10:00:00Z' },
      ),
      mockVersion(
        'TC-0144',
        2,
        tc0144Spec(2, '¥280.00', ['结算'], '结算：多件商品满减', '满减门槛调整为 300 减 20'),
        { created_at: '2026-12-22T10:00:00Z' },
      ),
      mockVersion(
        'TC-0144',
        3,
        tc0144Spec(3, '¥280.00', ['结算', 'smoke'], '结算：多件商品满减', '补充 smoke 标签，纳入冒烟'),
        { created_at: '2026-12-24T10:00:00Z' },
      ),
      mockVersion(
        'TC-0144',
        4,
        tc0144Spec(4, '¥260.00', ['结算', 'smoke'], '结算：多件商品满减', '3 件以上边界：第 3 件半价'),
        { created_at: '2026-12-26T08:00:00Z' },
      ),
    ],
  )

  const tc0145 = mockCaseRecord(
    {
      id: 'TC-0145',
      title: '登录：手机号验证码登录',
      priority: 'P2',
      scenario_type: 'normal',
      status: 'active',
      tags: ['登录', 'smoke'],
      owner: 'qa@demo.local',
      journey: 'J0 登录',
    },
    [
      mockVersion(
        'TC-0145',
        1,
        mockSpec('TC-0145', 1, {
          title: '登录：手机号验证码登录',
          priority: 'P2',
          scenario_type: 'normal',
          tags: ['登录', 'smoke'],
          journey: 'J0 登录',
          preconditions: ['已打开登录页'],
          data: { phone: '13800000000' },
          steps: [
            mockStep('s1', '输入手机号并获取验证码', '/login', { phone: '13800000000' }),
            mockStep('s2', '输入验证码并提交', '/login', { code: '123456' }),
          ],
          assertions: [
            mockAssertion('a1', '首页.用户昵称', '测试用户', {
              kind: 'ui_text',
              step_key: 's2',
              citation: loginCite,
            }),
          ],
          origin: {
            source_type: 'prd',
            source_id: 'PRD-201',
            citation: loginCite,
            note: 'PRD-201 登录',
          },
        }),
      ),
    ],
  )

  const tc0146 = mockCaseRecord(
    {
      id: 'TC-0146',
      title: '登录：连续输错 5 次锁定',
      priority: 'P2',
      scenario_type: 'exception',
      status: 'draft',
      tags: ['登录'],
      owner: 'dev@demo.local',
      journey: 'J0 登录',
    },
    [
      mockVersion(
        'TC-0146',
        1,
        mockSpec('TC-0146', 1, {
          title: '登录：连续输错 5 次锁定',
          priority: 'P2',
          scenario_type: 'exception',
          status: 'draft',
          tags: ['登录'],
          journey: 'J0 登录',
          preconditions: ['已打开登录页'],
          steps: [mockStep('s1', '连续输入错误验证码 5 次', '/login', { attempts: 5 })],
          assertions: [],
          notes: '草稿：断言待补充（契约允许 draft 空断言）',
          origin: {
            source_type: 'prd',
            source_id: 'PRD-201',
            citation: lockCite,
            note: 'PRD-201 登录失败锁定',
          },
        }),
        { review_status: 'pending' },
      ),
    ],
  )

  const tc0147 = mockCaseRecord(
    {
      id: 'TC-0147',
      title: '搜索：空关键字返回全部',
      priority: 'P3',
      scenario_type: 'validation',
      status: 'reviewed',
      tags: ['搜索'],
      owner: 'pm@demo.local',
      journey: 'J2 搜索',
    },
    [
      mockVersion(
        'TC-0147',
        1,
        mockSpec('TC-0147', 1, {
          title: '搜索：空关键字返回全部',
          priority: 'P3',
          scenario_type: 'validation',
          status: 'reviewed',
          tags: ['搜索'],
          journey: 'J2 搜索',
          preconditions: ['已进入搜索页'],
          steps: [mockStep('s1', '不输入关键字直接搜索', '/search', { keyword: '' })],
          assertions: [
            mockAssertion('a1', '搜索结果.结果条数', '全部商品', {
              kind: 'ui_text',
              basis: 'human_confirmed',
              confirmed_by: 'pm@demo.local',
              citation: searchCite,
            }),
          ],
          origin: {
            source_type: 'prd',
            source_id: 'PRD-207',
            citation: searchCite,
            note: 'PRD-207 搜索',
          },
        }),
      ),
    ],
  )

  const tc0148 = mockCaseRecord(
    {
      id: 'TC-0148',
      title: '结算：余额不足时的组合支付',
      priority: 'P2',
      scenario_type: 'exception',
      status: 'active',
      tags: ['结算'],
      owner: 'qa@demo.local',
      journey: 'J1 结算主路径',
    },
    [
      mockVersion(
        'TC-0148',
        1,
        mockSpec('TC-0148', 1, {
          title: '结算：余额不足时的组合支付（首版）',
          priority: 'P2',
          scenario_type: 'exception',
          tags: ['结算'],
          journey: 'J1 结算主路径',
          preconditions: ['账户余额不足支付订单'],
          data: { balance: '¥20.00', payable: '¥169.20' },
          steps: [mockStep('s1', '提交订单并触发余额不足提示', '/checkout', { payable: '¥169.20' })],
          assertions: [
            mockAssertion('a1', '收银台.需补支付金额', '¥149.20', {
              step_key: 's1',
              citation: payCite,
            }),
          ],
          origin: {
            source_type: 'prd',
            source_id: 'PRD-142',
            citation: payCite,
            note: 'PRD-142 组合支付',
          },
        }),
        { created_at: '2026-12-18T08:00:00Z' },
      ),
      mockVersion(
        'TC-0148',
        2,
        mockSpec('TC-0148', 2, {
          title: '结算：余额不足时的组合支付',
          priority: 'P2',
          scenario_type: 'exception',
          tags: ['结算'],
          journey: 'J1 结算主路径',
          preconditions: ['账户余额不足支付订单', '订单支持组合支付'],
          data: { balance: '¥20.00', payable: '¥169.20' },
          steps: [mockStep('s1', '提交订单并触发余额不足提示', '/checkout', { payable: '¥169.20' })],
          assertions: [
            mockAssertion('a1', '收银台.组合支付金额', '¥149.20', {
              step_key: 's1',
              citation: payCite,
            }),
          ],
          notes: '目标文案由"需补支付金额"调整为"组合支付金额"',
          origin: {
            source_type: 'prd',
            source_id: 'PRD-142',
            citation: payCite,
            note: 'PRD-142 组合支付',
          },
        }),
        { created_at: '2026-12-26T08:40:00Z' },
      ),
    ],
  )

  const tc0150 = mockCaseRecord(
    {
      id: 'TC-0150',
      title: '结算：旧版优惠券（已废弃）',
      priority: 'P2',
      scenario_type: 'normal',
      status: 'deprecated',
      tags: ['结算', 'smoke'],
      owner: 'qa@demo.local',
      journey: 'J1 结算主路径',
    },
    [
      mockVersion(
        'TC-0150',
        1,
        mockSpec('TC-0150', 1, {
          title: '结算：旧版优惠券（已废弃）',
          priority: 'P2',
          scenario_type: 'normal',
          status: 'deprecated',
          tags: ['结算', 'smoke'],
          journey: 'J1 结算主路径',
          preconditions: ['已登录会员账号'],
          steps: [mockStep('s1', '选择旧版优惠券', '/cart', { coupon: 'OLD10' })],
          assertions: [
            mockAssertion('a1', '结算页.优惠金额', '-¥10.00', {
              step_key: 's1',
              citation: couponCite,
            }),
          ],
          origin: {
            source_type: 'prd',
            source_id: 'PRD-142',
            citation: couponCite,
            note: '旧版优惠券：保留用于回归对照',
          },
        }),
        { created_at: '2026-12-10T08:00:00Z' },
      ),
    ],
  )

  const tc0341 = mockCaseRecord(
    {
      id: 'TC-0341',
      title: '个人中心 · 头像上传',
      priority: 'P1',
      scenario_type: 'normal',
      status: 'active',
      tags: ['登录'],
      owner: 'qa@demo.local',
      journey: '登录与会员',
    },
    [
      mockVersion(
        'TC-0341',
        1,
        mockSpec('TC-0341', 1, {
          title: '个人中心 · 头像上传',
          priority: 'P1',
          scenario_type: 'normal',
          status: 'active',
          tags: ['登录'],
          journey: '登录与会员',
          preconditions: ['已登录会员账号'],
          steps: [
            mockStep('s1', '在个人中心选择并上传头像', 'upload-entry', {
              file: 'avatar-demo.png',
            }),
          ],
          assertions: [
            mockAssertion('a1', 'upload-entry 可见', '可见且可点击', {
              step_key: 's1',
              citation: avatarCite,
            }),
            mockAssertion('a2', 'upload-success 上传成功态可见', '可见', {
              step_key: 's1',
              citation: avatarCite,
            }),
          ],
          origin: {
            source_type: 'prd',
            source_id: 'PRD-341',
            citation: avatarCite,
            note: 'PRD-341 / AC-2：上传成功态可见（执行样例：等待选择器超时）',
          },
        }),
        { created_at: '2026-12-26T08:42:00Z' },
      ),
    ],
  )

  const smokeRule = rule({
    op: 'filter',
    field: 'tag',
    operator: 'contains',
    values: ['smoke'],
  })

  const sets: TestSet[] = [
    {
      id: 'smoke',
      name: '冒烟集',
      description: '动态集：按标签 smoke 过滤；deprecated 用例保留但不可执行',
      project_id: 'demo',
      kind: 'dynamic',
      status: 'enabled',
      refs: [],
      rule: smokeRule,
      created_at: '2026-12-26T09:20:00Z',
      updated_at: '2026-12-26T09:20:00Z',
      updated_by: 'local',
    },
    {
      id: 'release-acceptance',
      name: '发布验收',
      description: '并 / 差 / 嵌套示例：smoke ∪ 结算专项 − 隔离区',
      project_id: 'demo',
      kind: 'dynamic',
      status: 'enabled',
      refs: [],
      rule: rule({
        op: 'diff',
        include: rule({
          op: 'union',
          operands: [
            rule({ op: 'filter', field: 'tag', operator: 'contains', values: ['smoke'] }),
            rule({ op: 'ref', set_id: 'settlement-special' }),
          ],
        }),
        exclude: rule({ op: 'filter', field: 'status', operator: 'eq', values: ['deprecated'] }),
      }),
      created_at: '2026-12-26T09:35:00Z',
      updated_at: '2026-12-26T09:40:00Z',
      updated_by: 'local',
    },
    {
      id: 'core',
      name: '核心回归',
      description: '静态集只存 case_id 引用（I2），不复制用例与版本',
      project_id: 'demo',
      kind: 'static',
      status: 'enabled',
      refs: [{ case_id: 'TC-0142' }, { case_id: 'TC-0144' }, { case_id: 'TC-0145' }],
      rule: null,
      created_at: '2026-12-26T09:00:00Z',
      updated_at: '2026-12-26T09:00:00Z',
      updated_by: 'local',
    },
    {
      id: 'settlement-special',
      name: '结算专项',
      description: '静态集只存 case_id 引用（I2），不复制用例与版本',
      project_id: 'demo',
      kind: 'static',
      status: 'enabled',
      refs: [{ case_id: 'TC-0142' }, { case_id: 'TC-0144' }, { case_id: 'TC-0148' }],
      rule: null,
      created_at: '2026-12-26T09:32:00Z',
      updated_at: '2026-12-26T09:38:00Z',
      updated_by: 'local',
    },
    {
      id: 'legacy-checkout',
      name: '旧结算回归（归档）',
      description: '已归档静态集：仍可通过 API 查看，但不参与运行选择',
      project_id: 'demo',
      kind: 'static',
      status: 'archived',
      refs: [{ case_id: 'TC-0142' }, { case_id: 'TC-0150' }],
      rule: null,
      created_at: '2026-12-01T09:00:00Z',
      updated_at: '2026-12-20T09:00:00Z',
      updated_by: 'local',
    },
  ]

  const baselines: MockBaselineRecord[] = [
    {
      baseline: {
        id: 'BASE-261226-001',
        project_id: 'demo',
        name: '发布验收基线 2026-12-26',
        manifest_id: 'MAN-261226-001',
        note: '基线只指向运行清单 MAN-261226-001，不冻结用例与集合（I4）',
        created_at: '2026-12-26T09:30:00Z',
        created_by: 'local',
      },
      manifest: {
        id: 'MAN-261226-001',
        mode: 'set',
        set_id: 'core',
        env: 'demo',
        commit: '4f2a9c1d7e8b3a6f5d0c9b8a7e6f5d4c3b2a1f09',
        entries: [
          { case_id: 'TC-0142', case_version: 2, priority: 'P0' },
          { case_id: 'TC-0144', case_version: 3, priority: 'P1' },
          { case_id: 'TC-0145', case_version: 1, priority: 'P2' },
        ],
        hash: '0542ea0b1f83408462119a24f9b01fe1dec634e18cf61e0a8bef92f32a69141a',
        created_at: '2026-12-26T09:10:00Z',
        created_by: 'local',
      },
    },
    {
      baseline: {
        id: 'BASE-261226-002',
        project_id: 'demo',
        name: '结算专项基线 2026-12-26',
        manifest_id: 'MAN-261226-002',
        note: '对结算专项最近的运行清单做差异演示（mock）',
        created_at: '2026-12-26T09:31:00Z',
        created_by: 'local',
      },
      manifest: {
        id: 'MAN-261226-002',
        mode: 'set',
        set_id: 'settlement-special',
        env: 'demo',
        commit: '4f2a9c1d7e8b3a6f5d0c9b8a7e6f5d4c3b2a1f09',
        entries: [
          { case_id: 'TC-0142', case_version: 1, priority: 'P0' },
          { case_id: 'TC-0144', case_version: 4, priority: 'P1' },
          { case_id: 'TC-0145', case_version: 1, priority: 'P2' },
        ],
        hash: '9c1b0b1a7f2d4a6e8c0b2d4f6a8c0e2b4d6f8a0c2e4b6d8f0a2c4e6b8d0f2a4c',
        created_at: '2026-12-26T09:12:00Z',
        created_by: 'local',
      },
    },
  ]

  return {
    sets,
    cases: [tc0142, tc0144, tc0145, tc0146, tc0147, tc0148, tc0150, tc0341],
    baselines,
    baselineLinks: {
      core: 'MAN-261226-001',
      'settlement-special': 'MAN-261226-002',
    },
  }
}

let mockState: LibraryMockState = createMockState()

/** 重置 mock 数据集（内存态）到初始样例。 */
export function resetLibraryMock(): void {
  mockState = createMockState()
}

// ---------------------------------------------------------------- 规则求值（mock 纯函数复刻契约 §2）

function mockSetById(setId: string): TestSet | null {
  return mockState.sets.find((set) => set.id === setId) ?? null
}

function mockCaseById(caseId: string): MockCaseRecord | null {
  return mockState.cases.find((record) => record.entity.id === caseId) ?? null
}

/**
 * mock 演示用的最近判定 / flaky 率。契约当前没有逐用例运行统计，
 * 真实后端不返回这些字段，页面显示「—」；仅用于还原原型表格列。
 */
const MOCK_CASE_UI_META: Record<
  string,
  { last_verdict: string | null; flaky_rate: number | null }
> = {
  'TC-0142': { last_verdict: 'FAIL', flaky_rate: 0 },
  'TC-0144': { last_verdict: 'PASS', flaky_rate: 0.22 },
  'TC-0145': { last_verdict: 'PASS', flaky_rate: 0 },
  'TC-0146': { last_verdict: 'DRAFT', flaky_rate: null },
  'TC-0147': { last_verdict: 'PASS', flaky_rate: 0 },
  'TC-0148': { last_verdict: 'CANNOT_VERIFY', flaky_rate: 0 },
  'TC-0150': { last_verdict: null, flaky_rate: 0 },
  'TC-0341': { last_verdict: 'ERROR', flaky_rate: null },
}

function latestMockVersion(record: MockCaseRecord): CaseVersion | null {
  let latest: CaseVersion | null = null
  for (const version of record.versions) {
    if (!latest || version.version > latest.version) latest = version
  }
  return latest
}

/** 基于最新 spec 计算断言 / 定位器计数，并附加 mock 运行统计。 */
function decorateMockCase(record: MockCaseRecord): CaseEntity {
  const spec = latestMockVersion(record)?.spec
  const assertions = Array.isArray(spec?.assertions) ? spec.assertions : []
  const targets = new Set<string>()
  const steps = Array.isArray(spec?.steps) ? spec.steps : []
  for (const step of steps) {
    if (typeof step.target === 'string' && step.target) targets.add(step.target)
  }
  for (const assertion of assertions) {
    if (typeof assertion.target === 'string' && assertion.target) targets.add(assertion.target)
  }
  const meta = MOCK_CASE_UI_META[record.entity.id]
  return {
    ...record.entity,
    tags: [...record.entity.tags],
    assertions_count: assertions.length,
    locator_count: targets.size,
    flaky_rate: meta?.flaky_rate ?? null,
    last_verdict: meta?.last_verdict ?? null,
  }
}

function addSource(map: Map<string, Set<string>>, caseId: string, source: string): void {
  let sources = map.get(caseId)
  if (!sources) {
    sources = new Set<string>()
    map.set(caseId, sources)
  }
  sources.add(source)
}

function mergeSourceMaps(target: Map<string, Set<string>>, source: Map<string, Set<string>>): void {
  for (const [caseId, sources] of source) {
    let targetSources = target.get(caseId)
    if (!targetSources) {
      targetSources = new Set<string>()
      target.set(caseId, targetSources)
    }
    for (const sourceId of sources) targetSources.add(sourceId)
  }
}

function caseFieldValue(entity: CaseEntity, field: SetField): string | string[] {
  switch (field) {
    case 'priority':
      return entity.priority
    case 'status':
      return entity.status
    case 'tag':
      return entity.tags
    case 'journey':
      return entity.journey ?? ''
    case 'scenario_type':
      return entity.scenario_type
  }
}

function matchesFilter(entity: CaseEntity, ruleNode: SetRule): boolean {
  if (!ruleNode.field || !ruleNode.operator) return false
  const actual = caseFieldValue(entity, ruleNode.field)
  const values = ruleNode.values
  if (Array.isArray(actual)) {
    switch (ruleNode.operator) {
      case 'in':
        return actual.some((value) => values.includes(value))
      case 'not_in':
        return !actual.some((value) => values.includes(value))
      case 'eq':
        return values.length === 1 && actual.includes(values[0])
      case 'neq':
        return values.length === 1 && !actual.includes(values[0])
      case 'contains':
        return actual.some((value) => values.some((expected) => value.includes(expected)))
    }
  }
  switch (ruleNode.operator) {
    case 'in':
      return values.includes(actual)
    case 'not_in':
      return !values.includes(actual)
    case 'eq':
      return values.length === 1 && actual === values[0]
    case 'neq':
      return values.length === 1 && actual !== values[0]
    case 'contains':
      return values.some((expected) => actual.includes(expected))
  }
}

function evaluateRule(
  ruleNode: SetRule,
  currentSetId: string,
  stack: string[],
  warnings: Set<string>,
): Map<string, Set<string>> {
  switch (ruleNode.op) {
    case 'filter': {
      const result = new Map<string, Set<string>>()
      for (const record of mockState.cases) {
        if (matchesFilter(record.entity, ruleNode)) {
          addSource(result, record.entity.id, currentSetId)
        }
      }
      return result
    }
    case 'ref': {
      if (!ruleNode.set_id) throw apiRuleError('ref 规则缺少 set_id')
      const child = mockSetById(ruleNode.set_id)
      if (!child) {
        warnings.add(`引用的集合不存在：${ruleNode.set_id}`)
        return new Map()
      }
      return resolveSetMembers(ruleNode.set_id, stack, warnings)
    }
    case 'union': {
      const result = new Map<string, Set<string>>()
      for (const operand of ruleNode.operands) {
        mergeSourceMaps(result, evaluateRule(operand, currentSetId, stack, warnings))
      }
      return result
    }
    case 'diff': {
      const include = ruleNode.include
        ? evaluateRule(ruleNode.include, currentSetId, stack, warnings)
        : new Map<string, Set<string>>()
      const exclude = ruleNode.exclude
        ? evaluateRule(ruleNode.exclude, currentSetId, stack, warnings)
        : new Map<string, Set<string>>()
      for (const caseId of exclude.keys()) include.delete(caseId)
      return include
    }
  }
}

function resolveSetMembers(
  setId: string,
  stack: string[],
  warnings: Set<string>,
): Map<string, Set<string>> {
  if (stack.includes(setId)) {
    throw apiRuleError(`规则引用循环：${[...stack, setId].join(' → ')}`)
  }
  if (stack.length >= MAX_RULE_DEPTH) {
    throw apiRuleError(`集合引用嵌套超过 ${MAX_RULE_DEPTH} 层：${[...stack, setId].join(' → ')}`)
  }
  const set = mockSetById(setId)
  if (!set) {
    throw new ApiError(`集合不存在：${setId}`, { status: 404, code: 'not_found', kind: 'http' })
  }
  const nextStack = [...stack, setId]
  if (set.kind === 'dynamic') {
    if (!set.rule) throw apiRuleError(`动态集合 ${set.id} 缺少 rule`)
    return evaluateRule(set.rule, set.id, nextStack, warnings)
  }
  const result = new Map<string, Set<string>>()
  for (const ref of set.refs) {
    const record = mockCaseById(ref.case_id)
    if (!record) {
      warnings.add(`静态集合 ${set.id} 引用的用例不存在：${ref.case_id}`)
      continue
    }
    // 契约：静态集返回仍存在且非归档的用例；deprecated 保留但 executable=false。
    addSource(result, record.entity.id, set.id)
  }
  return result
}

/** 对 mock 集合求值（同步纯函数，供页面之外的自测 / 预览使用）。 */
export function resolveMockSet(setId: string): SetResolveResponse {
  const set = mockSetById(setId)
  if (!set) {
    throw new ApiError(`集合不存在：${setId}`, { status: 404, code: 'not_found', kind: 'http' })
  }
  const warnings = new Set<string>()
  const map = resolveSetMembers(set.id, [], warnings)
  const members: SetResolveMember[] = []
  for (const [caseId, sources] of map) {
    const record = mockCaseById(caseId)
    if (!record) continue
    members.push({
      case_id: caseId,
      current_version: record.entity.current_version,
      priority: record.entity.priority,
      status: record.entity.status,
      executable: record.entity.status !== 'deprecated',
      source_sets: [...sources].sort(),
    })
  }
  members.sort((a, b) => a.case_id.localeCompare(b.case_id))
  return {
    set_id: set.id,
    kind: set.kind,
    resolved_at: new Date().toISOString(),
    members,
    warnings: [...warnings].sort(),
  }
}

/** 计算集合当前成员与运行清单（基线）的差异，对应 §3.4 的 diff 结构。 */
export function diffAgainstBaseline(
  members: SetResolveMember[],
  manifest: RunManifest,
): BaselineDiff {
  const baselineMap = new Map(manifest.entries.map((entry) => [entry.case_id, entry]))
  const memberMap = new Map(members.map((member) => [member.case_id, member]))
  const ids = [...new Set([...baselineMap.keys(), ...memberMap.keys()])].sort()
  const added: ManifestRef[] = []
  const removed: ManifestRef[] = []
  const changed: ChangedRef[] = []
  const unchanged: ManifestRef[] = []
  for (const caseId of ids) {
    const base = baselineMap.get(caseId)
    const member = memberMap.get(caseId)
    if (member && !base) {
      added.push({ case_id: caseId, case_version: member.current_version, priority: member.priority })
    } else if (base && !member) {
      removed.push({ case_id: caseId, case_version: base.case_version, priority: base.priority })
    } else if (base && member) {
      if (base.case_version !== member.current_version) {
        changed.push({
          case_id: caseId,
          baseline_version: base.case_version,
          current_version: member.current_version,
          priority: member.priority,
        })
      } else {
        unchanged.push({
          case_id: caseId,
          case_version: member.current_version,
          priority: member.priority,
        })
      }
    }
  }
  return { added, removed, changed, unchanged }
}

function mockBaselineForSet(setId: string, members: SetResolveMember[]): SetBaselineInfo | null {
  const manifestId = mockState.baselineLinks[setId]
  if (!manifestId) return null
  const record = mockState.baselines.find((item) => item.manifest.id === manifestId)
  if (!record) return null
  return {
    baseline: record.baseline,
    manifest: record.manifest,
    diff: diffAgainstBaseline(members, record.manifest),
  }
}

function buildMockSetNode(set: TestSet): SetTreeNode {
  let resolve: SetResolveResponse | null = null
  let resolveError: string | null = null
  try {
    resolve = resolveMockSet(set.id)
  } catch (error) {
    resolveError = errorMessage(error)
  }
  return {
    set,
    resolve,
    resolveError,
    baseline: mockBaselineForSet(set.id, resolve?.members ?? []),
  }
}

// ---------------------------------------------------------------- 用例查询 / 引用反查（mock）

export function listMockSets(query: SetListQuery = {}): SetListResponse {
  let items = [...mockState.sets]
  if (query.project_id) items = items.filter((set) => set.project_id === query.project_id)
  if (query.kind) items = items.filter((set) => set.kind === query.kind)
  if (query.status) items = items.filter((set) => set.status === query.status)
  return { items, total: items.length }
}

export function listMockCases(query: CaseListQuery = {}): CaseListResponse {
  let items = mockState.cases.map(decorateMockCase)
  if (query.project_id) items = items.filter((item) => item.project_id === query.project_id)
  if (query.status) items = items.filter((item) => item.status === query.status)
  if (query.priority) items = items.filter((item) => item.priority === query.priority)
  if (query.tag) items = items.filter((item) => item.tags.includes(query.tag as string))
  if (query.owner) items = items.filter((item) => item.owner === query.owner)
  if (query.journey) items = items.filter((item) => (item.journey ?? '') === query.journey)
  const keyword = (query.q ?? '').trim().toLowerCase()
  if (keyword) {
    items = items.filter((item) =>
      [item.id, item.title, item.journey ?? '', item.owner, item.scenario_type, ...item.tags].some(
        (text) => text.toLowerCase().includes(keyword),
      ),
    )
  }
  items.sort((a, b) => a.id.localeCompare(b.id))
  const total = items.length
  const offset = Math.max(0, query.offset ?? 0)
  const limit = query.limit && query.limit > 0 ? query.limit : undefined
  const page = limit ? items.slice(offset, offset + limit) : items.slice(offset)
  return { items: page, total }
}

function mockCaseSetRefs(caseId: string): CaseSetRef[] {
  const refs: CaseSetRef[] = []
  for (const set of mockState.sets) {
    let included = false
    try {
      included = resolveMockSet(set.id).members.some((member) => member.case_id === caseId)
    } catch {
      included = false
    }
    if (included) {
      refs.push({ id: set.id, name: set.name, kind: set.kind, status: set.status })
    }
  }
  const statusRank = (status: TestSetStatus): number =>
    status === 'enabled' ? 0 : status === 'draft' ? 1 : 2
  refs.sort(
    (a, b) =>
      statusRank(a.status) - statusRank(b.status) ||
      a.kind.localeCompare(b.kind) ||
      a.id.localeCompare(b.id),
  )
  return refs
}

export function getMockCaseDetail(caseId: string): CaseDetailData {
  const record = mockCaseById(caseId)
  if (!record) {
    throw new ApiError(`用例不存在：${caseId}`, { status: 404, code: 'not_found', kind: 'http' })
  }
  const versions = [...record.versions].sort((a, b) => b.version - a.version)
  return {
    detail: {
      case: decorateMockCase(record),
      versions,
      current_version: record.entity.current_version,
    },
    references: { case_id: caseId, sets: mockCaseSetRefs(caseId) },
  }
}

// ---------------------------------------------------------------- 版本 diff（复刻 backend spec_draft.diff_specs）

function pointerToken(key: string): string {
  return key.replace(/~/g, '~0').replace(/\//g, '~1')
}

function diffValues(
  before: unknown,
  after: unknown,
  path: string,
  changes: SpecChange[],
): void {
  if (isRecord(before) && isRecord(after)) {
    const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])].sort()
    for (const key of keys) {
      const child = `${path}/${pointerToken(key)}`
      if (!(key in before)) {
        changes.push({ path: child, change: 'added', before: null, after: after[key] })
      } else if (!(key in after)) {
        changes.push({ path: child, change: 'removed', before: before[key], after: null })
      } else {
        diffValues(before[key], after[key], child, changes)
      }
    }
    return
  }
  if (Array.isArray(before) && Array.isArray(after)) {
    const common = Math.min(before.length, after.length)
    for (let index = 0; index < common; index += 1) {
      diffValues(before[index], after[index], `${path}/${index}`, changes)
    }
    for (let index = common; index < before.length; index += 1) {
      changes.push({ path: `${path}/${index}`, change: 'removed', before: before[index], after: null })
    }
    for (let index = common; index < after.length; index += 1) {
      changes.push({ path: `${path}/${index}`, change: 'added', before: null, after: after[index] })
    }
    return
  }
  if (typeof before !== typeof after || before !== after) {
    changes.push({ path: path || '/', change: 'changed', before, after })
  }
}

/** 两个 spec 的字段级 diff（RFC 6901 JSON Pointer），与后端 `diff_specs` 一致。 */
export function diffSpecs(before: unknown, after: unknown): SpecChange[] {
  const changes: SpecChange[] = []
  diffValues(before, after, '', changes)
  return changes
}

export function diffCaseVersions(from: CaseVersion, to: CaseVersion): SpecChange[] {
  return diffSpecs(from.spec, to.spec)
}

// ---------------------------------------------------------------- mock 更新

function applyMockSetPatch(setId: string, patch: SetPatch): TestSet {
  const index = mockState.sets.findIndex((set) => set.id === setId)
  if (index < 0) {
    throw new ApiError(`集合不存在：${setId}`, { status: 404, code: 'not_found', kind: 'http' })
  }
  const previous = mockState.sets[index]
  const next = buildPatchedSet(previous, patch)
  mockState.sets[index] = next
  try {
    // 保存后立刻求值：引用循环 / 缺失 rule 的规则不应被写入。
    resolveMockSet(setId)
  } catch (error) {
    mockState.sets[index] = previous
    throw error
  }
  return next
}

function buildPatchedSet(previous: TestSet, patch: SetPatch): TestSet {
  const next: TestSet = { ...previous, refs: [...previous.refs], rule: previous.rule }
  if (patch.name !== undefined) {
    const name = patch.name.trim()
    if (!name) throw apiValidationError('集合名称不能为空')
    if (name.length > 80) throw apiValidationError('集合名称不能超过 80 个字符')
    next.name = name
  }
  if (patch.description !== undefined) {
    if (patch.description !== null && patch.description.length > 500) {
      throw apiValidationError('集合描述不能超过 500 个字符')
    }
    next.description = patch.description
  }
  if (patch.status !== undefined) {
    if (!TEST_SET_STATUSES.includes(patch.status)) {
      throw apiValidationError(`未知集合状态：${String(patch.status)}`)
    }
    next.status = patch.status
  }

  if (previous.kind === 'static') {
    if (patch.rule !== undefined && patch.rule !== null) {
      throw apiKindMismatch('静态集合只能编辑 refs，不能设置 rule')
    }
    if (patch.refs !== undefined) {
      if (!Array.isArray(patch.refs) || patch.refs.length === 0) {
        throw apiValidationError('静态集合至少保留 1 个 case_id')
      }
      const seen = new Set<string>()
      const refs: TestSetRef[] = []
      for (const ref of patch.refs) {
        const caseId = isRecord(ref) ? stringOr(ref.case_id) : ''
        if (!caseId || !CASE_ID_RE.test(caseId)) {
          throw apiValidationError(`case_id 格式不合法：${String(caseId)}`)
        }
        if (seen.has(caseId)) throw apiValidationError(`case_id 重复：${caseId}`)
        if (!mockCaseById(caseId)) throw apiValidationError(`引用的用例不存在：${caseId}`)
        seen.add(caseId)
        refs.push({ case_id: caseId })
      }
      next.refs = refs
    }
    next.rule = null
  } else {
    if (patch.refs !== undefined && patch.refs.length > 0) {
      throw apiKindMismatch('动态集合不能设置 refs，只能编辑 rule')
    }
    if (patch.rule !== undefined) {
      if (patch.rule === null) throw apiValidationError('动态集合必须提供 rule')
      next.rule = parseRule(patch.rule, 1)
    }
    next.refs = []
    if (!next.rule) throw apiValidationError('动态集合必须提供 rule')
  }

  next.updated_at = new Date().toISOString()
  next.updated_by = 'local'
  return next
}

function createMockSet(input: SetCreate): TestSet {
  const id = (input.id ?? '').trim()
  if (!id) throw apiValidationError('集合 ID 不能为空')
  if (!SET_ID_RE.test(id)) {
    throw apiValidationError('集合 ID 需以小写字母开头，只能包含小写字母、数字、_、-，长度 2–40')
  }
  if (mockState.sets.some((set) => set.id === id)) {
    throw new ApiError(`集合 ID 已存在：${id}`, { status: 409, code: 'conflict', kind: 'http' })
  }
  const name = (input.name ?? '').trim()
  if (!name) throw apiValidationError('集合名称不能为空')
  if (name.length > 80) throw apiValidationError('集合名称不能超过 80 个字符')
  if (typeof input.description === 'string' && input.description.length > 500) {
    throw apiValidationError('集合描述不能超过 500 个字符')
  }
  if (input.kind !== 'static' && input.kind !== 'dynamic') {
    throw apiValidationError(`未知集合类型：${String(input.kind)}`)
  }
  const status = input.status ?? 'draft'
  if (!TEST_SET_STATUSES.includes(status)) {
    throw apiValidationError(`未知集合状态：${String(status)}`)
  }
  const now = new Date().toISOString()
  const next: TestSet = {
    id,
    name,
    description: input.description ?? null,
    project_id: (input.project_id ?? '').trim() || 'demo',
    kind: input.kind,
    status,
    refs: [],
    rule: null,
    created_at: now,
    updated_at: now,
    updated_by: 'local',
  }
  if (input.kind === 'static') {
    if (input.rule) throw apiKindMismatch('静态集合只能编辑 refs，不能设置 rule')
    if (!Array.isArray(input.refs) || input.refs.length === 0) {
      throw apiValidationError('静态集合至少需要 1 个 case_id')
    }
    const seen = new Set<string>()
    for (const ref of input.refs) {
      const caseId = isRecord(ref) ? stringOr(ref.case_id) : ''
      if (!caseId || !CASE_ID_RE.test(caseId)) {
        throw apiValidationError(`case_id 格式不合法：${String(caseId)}`)
      }
      if (seen.has(caseId)) throw apiValidationError(`case_id 重复：${caseId}`)
      if (!mockCaseById(caseId)) throw apiValidationError(`引用的用例不存在：${caseId}`)
      seen.add(caseId)
      next.refs.push({ case_id: caseId })
    }
  } else {
    if (Array.isArray(input.refs) && input.refs.length > 0) {
      throw apiKindMismatch('动态集合不能设置 refs，只能编辑 rule')
    }
    if (input.rule === null || input.rule === undefined) {
      throw apiValidationError('动态集合必须提供 rule')
    }
    next.rule = parseRule(input.rule, 1)
  }
  mockState.sets.push(next)
  try {
    resolveMockSet(id)
  } catch (error) {
    const index = mockState.sets.findIndex((set) => set.id === id)
    if (index >= 0) mockState.sets.splice(index, 1)
    throw error
  }
  return { ...next, refs: [...next.refs] }
}

// ---------------------------------------------------------------- 真实 API（低层）

function toQuery(params: Record<string, string | number | undefined>): Record<string, QueryValue> {
  const query: Record<string, QueryValue> = {}
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') query[key] = value
  }
  return query
}

/**
 * 用例库接口的独立超时：比公共 client 默认 15000ms 更短，避免后端未启动时页面长时间停在“加载中”。
 */
const LIBRARY_REQUEST_TIMEOUT_MS = 8000

export function fetchSets(
  query: SetListQuery = {},
  options: ApiCallOptions = {},
): Promise<SetListResponse> {
  return api.request<SetListResponse>('/api/sets', {
    method: 'GET',
    timeoutMs: LIBRARY_REQUEST_TIMEOUT_MS,
    query: toQuery({
      project_id: query.project_id,
      kind: query.kind,
      status: query.status,
    }),
    signal: options.signal,
  })
}

export async function fetchCases(
  query: CaseListQuery = {},
  options: ApiCallOptions = {},
): Promise<CaseListResponse> {
  const payload = await api.request<unknown>('/api/cases', {
    method: 'GET',
    timeoutMs: LIBRARY_REQUEST_TIMEOUT_MS,
    query: toQuery({
      project_id: query.project_id,
      status: query.status,
      priority: query.priority,
      tag: query.tag,
      owner: query.owner,
      journey: query.journey,
      q: query.q,
      limit: query.limit,
      offset: query.offset,
    }),
    signal: options.signal,
  })
  return normalizeCaseList(payload)
}

export function fetchSetResolve(
  setId: string,
  options: ApiCallOptions = {},
): Promise<SetResolveResponse> {
  return api.request<SetResolveResponse>(`/api/sets/${encodeURIComponent(setId)}/resolve`, {
    method: 'GET',
    timeoutMs: LIBRARY_REQUEST_TIMEOUT_MS,
    signal: options.signal,
  })
}

export async function fetchCaseDetail(
  caseId: string,
  options: ApiCallOptions = {},
): Promise<CaseDetailResponse> {
  const payload = await api.request<unknown>(`/api/cases/${encodeURIComponent(caseId)}`, {
    method: 'GET',
    timeoutMs: LIBRARY_REQUEST_TIMEOUT_MS,
    signal: options.signal,
  })
  return normalizeCaseDetail(payload, caseId)
}

/** 新建用例：`POST /api/cases`，响应同 `GET /api/cases/{id}`；失败原样抛出。 */
export async function createCase(
  input: CaseCreateInput,
  options: ApiCallOptions = {},
): Promise<CaseDetailResponse> {
  const body: Record<string, unknown> = {
    project_id: input.project_id,
    spec: input.spec,
    actor: input.actor ?? 'web',
  }
  if (input.owner !== undefined) body.owner = input.owner
  if (input.source_task_id !== undefined) body.source_task_id = input.source_task_id
  const payload = await api.request<unknown>('/api/cases', {
    method: 'POST',
    body,
    timeoutMs: LIBRARY_REQUEST_TIMEOUT_MS,
    signal: options.signal,
  })
  return normalizeCaseDetail(payload, input.spec.case_id ?? '')
}

/**
 * 追加用例版本：`POST /api/cases/{case_id}/versions`（201）。
 * `expected_version` 用于乐观并发控制（不一致时后端返回 409，错误原样抛出）。
 */
export async function saveCaseVersion(
  caseId: string,
  input: CaseVersionInput,
  options: ApiCallOptions = {},
): Promise<CaseVersionSaveResult> {
  const body: Record<string, unknown> = {
    spec: input.spec,
    actor: input.actor ?? 'web',
  }
  if (input.owner !== undefined) body.owner = input.owner
  if (input.expected_version !== undefined) body.expected_version = input.expected_version
  const payload = await api.request<unknown>(
    `/api/cases/${encodeURIComponent(caseId)}/versions`,
    {
      method: 'POST',
      body,
      timeoutMs: LIBRARY_REQUEST_TIMEOUT_MS,
      signal: options.signal,
    },
  )
  const detail = normalizeCaseDetail(payload, caseId)
  const version = detail.versions[detail.versions.length - 1]
  const raw = isRecord(payload) ? payload : {}
  const downstream = isRecord(raw.downstream) ? (raw.downstream as DownstreamResetOut) : null
  return { detail, version, downstream }
}

export async function fetchCaseSets(
  caseId: string,
  options: ApiCallOptions = {},
): Promise<CaseSetsResponse> {
  const payload = await api.request<unknown>(`/api/cases/${encodeURIComponent(caseId)}/sets`, {
    method: 'GET',
    timeoutMs: LIBRARY_REQUEST_TIMEOUT_MS,
    signal: options.signal,
  })
  const raw = isRecord(payload) ? payload : {}
  const rawSets = Array.isArray(raw.sets) ? raw.sets : []
  const sets: CaseSetRef[] = []
  for (const item of rawSets) {
    if (!isRecord(item)) continue
    const id = stringOr(item.id)
    if (!id) continue
    sets.push({
      id,
      name: stringOr(item.name) || id,
      kind: item.kind === 'dynamic' ? 'dynamic' : 'static',
      status: coerceSetStatus(item.status),
    })
  }
  return { case_id: stringOr(raw.case_id) || caseId, sets }
}

export function patchSet(
  setId: string,
  patch: SetPatch,
  options: ApiCallOptions = {},
): Promise<TestSet> {
  return api.request<TestSet>(`/api/sets/${encodeURIComponent(setId)}`, {
    method: 'PATCH',
    body: patch,
    timeoutMs: LIBRARY_REQUEST_TIMEOUT_MS,
    signal: options.signal,
  })
}

export function postSet(
  input: SetCreate,
  options: ApiCallOptions = {},
): Promise<TestSet> {
  const body: Record<string, unknown> = {
    id: (input.id ?? '').trim(),
    name: (input.name ?? '').trim(),
    project_id: (input.project_id ?? '').trim() || 'demo',
    kind: input.kind,
    status: input.status ?? 'draft',
  }
  if (input.description !== undefined) body.description = input.description
  if (input.kind === 'static') body.refs = input.refs ?? []
  else body.rule = input.rule ?? null
  return api.request<TestSet>('/api/sets', {
    method: 'POST',
    body,
    timeoutMs: LIBRARY_REQUEST_TIMEOUT_MS,
    signal: options.signal,
  })
}

/** 把真实 `GET /api/cases` 的 `{items,total}` 归一成页面字段（缺失统计不伪造）。 */
function normalizeCaseList(payload: unknown): CaseListResponse {
  const raw = isRecord(payload) ? payload : {}
  const rawItems = Array.isArray(raw.items) ? raw.items : []
  const items: CaseEntity[] = []
  for (const entry of rawItems) {
    if (!isRecord(entry)) continue
    const id = stringOr(entry.id)
    if (!id) continue
    const tagsRaw = Array.isArray(entry.tags) ? entry.tags : []
    const tags = tagsRaw.filter((tag): tag is string => typeof tag === 'string')
    const item: CaseEntity = {
      id,
      project_id: stringOr(entry.project_id) || 'demo',
      title: stringOr(entry.title) || id,
      priority: (stringOr(entry.priority) || 'P2') as CasePriority,
      scenario_type: stringOr(entry.scenario_type) || 'normal',
      status: (stringOr(entry.status) || 'draft') as CaseStatus,
      tags,
      owner: stringOr(entry.owner),
      journey: typeof entry.journey === 'string' ? entry.journey : null,
      current_version: numberOr(entry.current_version) || 1,
      created_at: typeof entry.created_at === 'string' ? entry.created_at : undefined,
      updated_at: typeof entry.updated_at === 'string' ? entry.updated_at : undefined,
      source_task_id: typeof entry.source_task_id === 'string' ? entry.source_task_id : null,
    }
    if (typeof entry.assertions_count === 'number') item.assertions_count = entry.assertions_count
    if (typeof entry.locator_count === 'number') item.locator_count = entry.locator_count
    if (typeof entry.flaky_rate === 'number') item.flaky_rate = entry.flaky_rate
    if (typeof entry.last_verdict === 'string') item.last_verdict = entry.last_verdict
    items.push(item)
  }
  const total = typeof raw.total === 'number' && Number.isFinite(raw.total) ? raw.total : items.length
  return { items, total }
}

/** 兼容 `{case, versions[], current_version}` 与样例夹具 `{entity, version}` 两种形状。 */
function normalizeCaseDetail(payload: unknown, fallbackCaseId: string): CaseDetailResponse {
  const raw = isRecord(payload) ? payload : {}
  const caseRaw = isRecord(raw.case) ? raw.case : isRecord(raw.entity) ? raw.entity : raw
  const currentVersionRaw = isRecord(raw.current_version) ? raw.current_version : null
  const currentVersionSpec = currentVersionRaw && isRecord(currentVersionRaw.spec) ? currentVersionRaw.spec : null
  const versionsRaw = Array.isArray(raw.versions)
    ? raw.versions
    : raw.version !== undefined
      ? [raw.version]
      : []
  const versions: CaseVersion[] = []
  for (const entry of versionsRaw) {
    if (!isRecord(entry)) continue
    const hasEmbeddedSpec = isRecord(entry.spec)
    const specRaw = isRecord(entry.spec) ? entry.spec : entry
    const version = numberOr(entry.version, specRaw.version, versions.length + 1) || versions.length + 1
    const caseId = stringOr(entry.case_id, specRaw.case_id, caseRaw.id, fallbackCaseId)
    const spec = { ...specRaw, case_id: caseId, version } as CaseSpec
    if (!Array.isArray(spec.tags)) spec.tags = []
    if (!Array.isArray(spec.steps)) spec.steps = []
    if (!Array.isArray(spec.assertions)) spec.assertions = []
    if (typeof spec.title !== 'string') spec.title = stringOr(caseRaw.title) || caseId
    const versionOut: CaseVersion = {
      case_id: caseId,
      version,
      status: stringOr(entry.status, spec.status, caseRaw.status, 'draft'),
      spec,
      // 真实 API 的版本摘要没有 spec；只有夹具自带完整 spec（或没有 current_version 全量可合并）时才视为完整。
      spec_available: hasEmbeddedSpec || !currentVersionSpec,
    }
    if (typeof entry.id === 'string') versionOut.id = entry.id
    if (typeof entry.review_status === 'string') versionOut.review_status = entry.review_status
    if (typeof entry.stale === 'boolean') versionOut.stale = entry.stale
    if (typeof entry.stale_reason === 'string') versionOut.stale_reason = entry.stale_reason
    if (typeof entry.spec_hash === 'string') versionOut.spec_hash = entry.spec_hash
    if (typeof entry.created_by === 'string') versionOut.created_by = entry.created_by
    if (typeof entry.created_at === 'string') versionOut.created_at = entry.created_at
    if (typeof entry.updated_at === 'string') versionOut.updated_at = entry.updated_at
    versions.push(versionOut)
  }
  versions.sort((a, b) => a.version - b.version)
  const maxVersion = versions.reduce((max, version) => Math.max(max, version.version), 0)
  const rawCurrent = isRecord(raw.current_version) ? raw.current_version.version : raw.current_version
  const currentVersion = numberOr(rawCurrent, caseRaw.current_version, maxVersion) || 1
  if (currentVersionSpec) {
    // 把 current_version 的完整 Spec 合并回对应版本；真实接口的历史版本只有摘要，保持 spec_available=false。
    let target = versions.find((version) => version.version === currentVersion)
    if (!target) {
      target = {
        case_id: stringOr(currentVersionRaw?.case_id, caseRaw.id, fallbackCaseId) || fallbackCaseId,
        version: currentVersion,
        status: stringOr(currentVersionRaw?.status, caseRaw.status, 'draft'),
        spec: {} as CaseSpec,
        spec_available: true,
      }
      if (typeof currentVersionRaw?.id === 'string') target.id = currentVersionRaw.id
      versions.push(target)
      versions.sort((a, b) => a.version - b.version)
    } else {
      target.spec_available = true
      if (typeof currentVersionRaw?.id === 'string' && !target.id) target.id = currentVersionRaw.id
      if (typeof currentVersionRaw?.review_status === 'string' && target.review_status === undefined) {
        target.review_status = currentVersionRaw.review_status
      }
    }
    const mergedSpec = { ...currentVersionSpec, case_id: target.case_id, version: currentVersion } as CaseSpec
    if (!Array.isArray(mergedSpec.tags)) mergedSpec.tags = []
    if (!Array.isArray(mergedSpec.steps)) mergedSpec.steps = []
    if (!Array.isArray(mergedSpec.assertions)) mergedSpec.assertions = []
    if (typeof mergedSpec.title !== 'string') mergedSpec.title = stringOr(caseRaw.title) || target.case_id
    target.spec = mergedSpec
  }
  const tagsRaw = Array.isArray(caseRaw.tags) ? caseRaw.tags : []
  const tags = tagsRaw.filter((tag): tag is string => typeof tag === 'string')
  const entity: CaseEntity = {
    id: stringOr(caseRaw.id, fallbackCaseId) || fallbackCaseId,
    project_id: stringOr(caseRaw.project_id) || 'demo',
    title: stringOr(caseRaw.title) || versions[0]?.spec.title || '',
    priority: (stringOr(caseRaw.priority) || 'P2') as CasePriority,
    scenario_type: stringOr(caseRaw.scenario_type) || 'normal',
    status: (stringOr(caseRaw.status) || 'draft') as CaseStatus,
    tags,
    owner: stringOr(caseRaw.owner),
    journey: typeof caseRaw.journey === 'string' ? caseRaw.journey : null,
    current_version: currentVersion,
    created_at: typeof caseRaw.created_at === 'string' ? caseRaw.created_at : undefined,
    updated_at: typeof caseRaw.updated_at === 'string' ? caseRaw.updated_at : undefined,
    source_task_id: typeof caseRaw.source_task_id === 'string' ? caseRaw.source_task_id : null,
  }
  // 真实 API 的列表/实体不含断言数、定位器数、flaky 率与最近判定；
  // 断言数可由当前版本 spec 实算；其余缺失字段保持 undefined，页面显示「—」。
  const currentSpecVersion =
    versions.find((version) => version.version === currentVersion) ?? versions[versions.length - 1]
  if (currentSpecVersion) {
    const spec = currentSpecVersion.spec
    entity.assertions_count = Array.isArray(spec.assertions) ? spec.assertions.length : null
    const targets = new Set<string>()
    for (const step of spec.steps ?? []) {
      const target = (step.target ?? '').trim()
      if (target) targets.add(target)
    }
    for (const assertion of spec.assertions ?? []) {
      const target = (assertion.target ?? '').trim()
      if (target) targets.add(target)
    }
    entity.locator_count = targets.size
  }
  if (typeof caseRaw.flaky_rate === 'number') entity.flaky_rate = caseRaw.flaky_rate
  if (typeof caseRaw.last_verdict === 'string') entity.last_verdict = caseRaw.last_verdict
  return { case: entity, versions, current_version: currentVersion }
}

// ---------------------------------------------------------------- mock 模式 / 降级

const MOCK_STORAGE_KEY = 'tp.library.mock'
const MOCK_LATENCY_MS = 140

/**
 * 默认 `real`（真实 API）。仅显式 `?mock=1` 返回 `mock`（只读演示）；
 * 不再读取 localStorage 的历史模式，也不再有 `auto` 默认降级。
 */
export function getLibraryMockMode(): LibraryMockMode {
  if (typeof window === 'undefined') return 'real'
  const param = new URLSearchParams(window.location.search).get('mock')
  if (param === '1') return 'mock'
  return 'real'
}

/** 保留导出兼容；页面已无数据源切换器，不再读取该值。 */
export function setLibraryMockMode(mode: LibraryMockMode): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(MOCK_STORAGE_KEY, mode)
  } catch {
    // 忽略：只影响下次进入页面时的默认模式。
  }
}

function abortError(): ApiError {
  return new ApiError('请求已取消', { status: 0, code: 'aborted', kind: 'aborted' })
}

function waitForMock(signal?: AbortSignal): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    if (signal?.aborted) {
      reject(abortError())
      return
    }
    let timer: ReturnType<typeof setTimeout> | undefined
    const onAbort = () => {
      if (timer !== undefined) clearTimeout(timer)
      reject(abortError())
    }
    timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, MOCK_LATENCY_MS)
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

async function runMock<T>(fn: () => T | Promise<T>, signal?: AbortSignal): Promise<T> {
  await waitForMock(signal)
  if (signal?.aborted) throw abortError()
  return fn()
}

async function readWithFallback<T>(
  real: () => Promise<T>,
  mock: () => T | Promise<T>,
  options: LibraryLoadOptions,
): Promise<LibraryResult<T>> {
  const mode = options.mode ?? getLibraryMockMode()
  if (mode === 'mock') {
    return { data: await runMock(mock, options.signal), source: 'mock' }
  }
  // real（以及兼容传入的 auto）一律只走真实 API，错误原样抛给页面。
  return { data: await real(), source: 'api' }
}

// ---------------------------------------------------------------- 高层加载 / 保存（页面使用）

/**
 * 加载集合树：集合列表 + 每个集合的当前求值 +（mock）基线差异。
 * 单个集合 resolve 失败会记入 `resolveError` 并在页面如实显示，不拖垮整棵树。
 */
export async function loadSetTree(
  query: SetListQuery = {},
  options: LibraryLoadOptions = {},
): Promise<LibraryResult<SetTreeData>> {
  return readWithFallback<SetTreeData>(
    async () => {
      const list = await fetchSets(query, { signal: options.signal })
      const nodes: SetTreeNode[] = await Promise.all(
        list.items.map(async (set): Promise<SetTreeNode> => {
          try {
            const resolve = await fetchSetResolve(set.id, { signal: options.signal })
            return { set, resolve, resolveError: null, baseline: null }
          } catch (error) {
            if (options.signal?.aborted) throw error
            return {
              set,
              resolve: null,
              resolveError: errorMessage(error),
              baseline: null,
            }
          }
        }),
      )
      return { nodes, total: list.total || nodes.length }
    },
    () => {
      const list = listMockSets(query)
      return {
        nodes: list.items.map(buildMockSetNode),
        total: list.items.length,
      }
    },
    options,
  )
}

export async function loadCaseList(
  query: CaseListQuery = {},
  options: LibraryLoadOptions = {},
): Promise<LibraryResult<CaseListResponse>> {
  return readWithFallback<CaseListResponse>(
    () => fetchCases(query, { signal: options.signal }),
    () => listMockCases(query),
    options,
  )
}

export async function loadCaseDetail(
  caseId: string,
  options: LibraryLoadOptions = {},
): Promise<LibraryResult<CaseDetailData>> {
  return readWithFallback<CaseDetailData>(
    async () => {
      const [detail, references] = await Promise.all([
        fetchCaseDetail(caseId, { signal: options.signal }),
        fetchCaseSets(caseId, { signal: options.signal }),
      ])
      return { detail, references }
    },
    () => getMockCaseDetail(caseId),
    options,
  )
}

/**
 * 保存集合（成员 / 规则等局部更新）。
 * 只走真实 `PATCH /api/sets/{id}`；仅当显式 `mode='mock'` 且 `mock=true`
 * （内部演示）时才写本地 mock 状态，页面永不使用该分支。
 */
export async function saveSet(
  setId: string,
  patch: SetPatch,
  options: LibraryLoadOptions & { mock?: boolean } = {},
): Promise<LibraryResult<TestSet>> {
  const mode = options.mode ?? getLibraryMockMode()
  if (mode === 'mock' && options.mock === true) {
    return { data: await runMock(() => applyMockSetPatch(setId, patch), options.signal), source: 'mock' }
  }
  return { data: await patchSet(setId, patch, { signal: options.signal }), source: 'api' }
}

/**
 * 新建集合（POST /api/sets）。只走真实 API；仅显式
 * `mode='mock' && mock=true`（内部演示）时才写本地 mock 状态。
 */
export async function createSet(
  input: SetCreate,
  options: LibraryLoadOptions & { mock?: boolean } = {},
): Promise<LibraryResult<TestSet>> {
  const mode = options.mode ?? getLibraryMockMode()
  if (mode === 'mock' && options.mock === true) {
    return { data: await runMock(() => createMockSet(input), options.signal), source: 'mock' }
  }
  return { data: await postSet(input, { signal: options.signal }), source: 'api' }
}
