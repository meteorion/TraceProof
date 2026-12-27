/**
 * 用例库页（T4-3 / G4-6a · MS4 Wave 4.1）
 *
 * 视觉与结构对齐原型 docs/design/prototype/index.html 的 page-library：
 * 页头 + 4 KPI + .lib-grid（测试集树 / 用例表格）+ 原型式右侧抽屉 + 原型式模态框。
 * 数据层：web/src/api/library.ts（默认只走真实 API，失败展示错误与重试）；
 * 运行写入口复用 web/src/api/exec.ts 的 createRun / listRunEnvironments。
 * 用户能力：项目上下文过滤、搜索 / 状态 / 优先级 / 最近判定筛选、集合新建与编辑成员、
 * 新建用例与编辑 Spec、发起真实运行、版本 diff、引用反查。
 */
import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import { useDialogBehavior } from '../hooks/useDialogBehavior'
import { useToast } from '../components/Toast'
import { useProject } from '../context/ProjectContext'
import { createRun, listRunEnvironments } from '../api/exec'
import {
  ApiError,
  CASE_PRIORITIES,
  CASE_STATUS_LABEL,
  RULE_OP_LABEL,
  SET_FIELD_LABEL,
  SET_OPERATOR_LABEL,
  TEST_SET_KINDS,
  TEST_SET_KIND_LABEL,
  TEST_SET_STATUSES,
  TEST_SET_STATUS_LABEL,
  checkSetRule,
  createCase,
  createSet,
  diffCaseVersions,
  errorMessage,
  fetchCases,
  loadCaseDetail,
  loadCaseList,
  loadSetTree,
  ruleSummary,
  saveCaseVersion,
  saveSet,
} from '../api/library'
import type {
  BaselineDiff,
  CaseAssertion,
  CaseDetailData,
  CaseEntity,
  CasePriority,
  CaseSetRef,
  CaseSpec,
  CaseStatus,
  CaseStep,
  CaseVersion,
  Citation,
  RuleCheck,
  SetCreate,
  SetPatch,
  SetRule,
  SetTreeNode,
  SpecChange,
  TestSet,
  TestSetKind,
  TestSetStatus,
} from '../api/library'
import '../styles/library.css'

type CaseTab = 'spec' | 'locators' | 'diff' | 'trace'
type SetModal = 'newSet' | 'editSet' | 'members' | 'baseline' | null
type CaseModalState =
  | { mode: 'create' }
  | { mode: 'edit'; caseId: string; spec: CaseSpec; expectedVersion: number }
  | null
type StatusFilter = 'all' | 'active' | 'draft'
type VerdictFilter = 'all' | 'fail' | 'error' | 'cv' | 'pass' | 'flaky' | 'draft'
type VerdictFilterValue = Exclude<VerdictFilter, 'all'>

interface CaseFilters {
  status: StatusFilter
  priority: string
  verdict: VerdictFilter
  q: string
}

const ALL_SET = 'all'
const EMPTY_FILTERS: CaseFilters = { status: 'all', priority: 'all', verdict: 'all', q: '' }

/** 读取 `#/library?journey=<name>` 中的 journey 深链参数；非用例库路由或参数为空时返回 null。 */
function readJourneyParam(): string | null {
  if (typeof window === 'undefined') return null
  const raw = window.location.hash.replace(/^#\/?/, '')
  const queryIndex = raw.indexOf('?')
  if (queryIndex < 0) return null
  const journey = new URLSearchParams(raw.slice(queryIndex + 1)).get('journey')
  return journey && journey.trim() ? journey : null
}

/** 回写/移除 journey 参数，保留 library 路由上的其他查询参数；仅当前路由为 library 时生效。 */
function writeJourneyParam(value: string | null): void {
  if (typeof window === 'undefined') return
  const raw = window.location.hash.replace(/^#\/?/, '')
  const queryIndex = raw.indexOf('?')
  const pathPart = queryIndex < 0 ? raw : raw.slice(0, queryIndex)
  if (pathPart !== 'library') return
  const params = new URLSearchParams(queryIndex < 0 ? '' : raw.slice(queryIndex + 1))
  if (value && value.trim()) params.set('journey', value)
  else params.delete('journey')
  const qs = params.toString()
  const next = `#/library${qs ? `?${qs}` : ''}`
  if (window.location.hash !== next) window.history.replaceState(null, '', next)
}
const CURRENT_SET_ID_RE = /^[a-z][a-z0-9_-]{1,39}$/
const CASE_ID_RE = /^TC-[A-Z0-9][A-Z0-9-]{2,}$/
const RULE_SAMPLE = '{"op":"filter","field":"tag","operator":"contains","values":["smoke"]}'
const SCENARIO_TYPE_OPTIONS: { value: string; label: string }[] = [
  { value: 'normal', label: 'normal · 正常路径' },
  { value: 'boundary', label: 'boundary · 边界' },
  { value: 'state', label: 'state · 状态' },
  { value: 'combination', label: 'combination · 组合' },
  { value: 'validation', label: 'validation · 校验' },
  { value: 'exception', label: 'exception · 异常' },
  { value: 'permission', label: 'permission · 权限' },
  { value: 'data_state', label: 'data_state · 数据状态' },
  { value: 'idempotency', label: 'idempotency · 幂等' },
  { value: 'session', label: 'session · 会话' },
  { value: 'display', label: 'display · 展示' },
  { value: 'a11y', label: 'a11y · 可访问性' },
]
const DEFAULT_STEPS_TEMPLATE = JSON.stringify(
  [
    {
      key: 's1',
      action: '打开目标页面并完成核心操作',
      target: '/',
      input: {},
    },
  ],
  null,
  2,
)
const DEFAULT_ASSERTIONS_TEMPLATE = JSON.stringify(
  [
    {
      key: 'a1',
      kind: 'ui_state',
      target: '页面.关键元素',
      step_key: 's1',
      comparator: 'eq',
      expected: '期望结果',
      basis: 'human_confirmed',
      confirmed_by: 'web',
    },
  ],
  null,
  2,
)
const CASE_TABS: { key: CaseTab; label: string }[] = [
  { key: 'spec', label: '步骤与断言' },
  { key: 'locators', label: '定位器' },
  { key: 'diff', label: '版本 diff' },
  { key: 'trace', label: '追踪' },
]
const ASSERTION_KIND_LABEL: Record<string, string> = {
  ui_text: 'UI 文本',
  ui_state: 'UI',
  network: 'Network',
  api_json: 'API JSON',
  db: 'DB',
  log: '日志',
  visual: '视觉',
}
const BASIS_LABEL: Record<string, string> = {
  l1_source: 'L1 来源',
  human_confirmed: '人工确认',
}
const PRIORITY_OPTIONS = CASE_PRIORITIES
const STATUS_CHIPS: { value: StatusFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'active', label: 'active' },
  { value: 'draft', label: 'draft' },
]
const VERDICT_OPTIONS: { value: VerdictFilter; label: string }[] = [
  { value: 'all', label: '判定：全部' },
  { value: 'fail', label: 'FAIL' },
  { value: 'error', label: 'error（执行异常）' },
  { value: 'cv', label: 'cannot_verify' },
  { value: 'pass', label: 'PASS' },
  { value: 'flaky', label: 'flaky 标签' },
  { value: 'draft', label: '草稿未执行' },
]

function caseStatusBadgeClass(status: string): string {
  switch (status) {
    case 'active':
      return 'b-active'
    case 'draft':
      return 'b-draft'
    case 'reviewed':
      return 'b-info'
    default:
      return 'b-plain'
  }
}

function caseStatusLabel(status: string): string {
  return CASE_STATUS_LABEL[status as CaseStatus] ?? status
}

interface VerdictDisplay {
  label: string
  cls: string
  hint?: string
}

function verdictOf(item: CaseEntity): VerdictDisplay {
  if ((item.flaky_rate ?? 0) > 0) return { label: 'flaky 标签中', cls: 'b-flaky' }
  const verdict = (item.last_verdict ?? '').trim().toUpperCase()
  switch (verdict) {
    case 'FAIL':
      return { label: 'FAIL', cls: 'b-fail' }
    case 'ERROR':
      return {
        label: 'ERROR（执行异常）',
        cls: 'b-error',
        hint: '执行异常（非产品失败）：请先修正执行（定位器 / 等待条件 / 环境）后重跑，不判为产品失败，也不计为 pass。',
      }
    case 'CANNOT_VERIFY':
      return { label: 'cannot_verify', cls: 'b-cv' }
    case 'PASS':
      return { label: 'PASS', cls: 'b-pass' }
    case 'DRAFT':
      return { label: '未执行', cls: 'b-plain' }
    case '':
      return item.status === 'draft' ? { label: '未执行', cls: 'b-plain' } : { label: '—', cls: 'b-plain' }
    default:
      return { label: item.last_verdict ?? '—', cls: 'b-plain' }
  }
}

function verdictFilterKey(item: CaseEntity): VerdictFilterValue {
  if ((item.flaky_rate ?? 0) > 0) return 'flaky'
  const verdict = (item.last_verdict ?? '').trim().toUpperCase()
  if (verdict === 'FAIL') return 'fail'
  if (verdict === 'ERROR') return 'error'
  if (verdict === 'CANNOT_VERIFY') return 'cv'
  if (verdict === 'PASS') return 'pass'
  return 'draft'
}

function formatFlaky(rate: number | null | undefined): string {
  if (rate === null || rate === undefined) return '—'
  return `${Math.round(rate * 100)}%`
}

function formatStamp(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

function formatPointer(path: string): string {
  if (!path) return '(root)'
  return path
    .replace(/^\/+/, '')
    .replace(/~1/g, '/')
    .replace(/~0/g, '~')
    .replace(/\//g, ' › ') || '(root)'
}

function displayValue(value: unknown): string {
  if (value === undefined) return '—'
  if (value === null) return 'null'
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  try {
    return JSON.stringify(value) ?? String(value)
  } catch {
    return String(value)
  }
}

function diffValue(value: unknown): string {
  if (value === undefined) return '（未定义）'
  if (value === null) return 'null'
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  try {
    return JSON.stringify(value, null, 2) ?? String(value)
  } catch {
    return String(value)
  }
}

function citationLineInfo(citation: Citation): string {
  const parts: string[] = []
  if (citation.section) parts.push(citation.section)
  if (citation.line_start !== undefined && citation.line_start !== null) {
    const end = citation.line_end
    parts.push(end !== undefined && end !== null && end !== citation.line_start ? `L${citation.line_start}–L${end}` : `L${citation.line_start}`)
  }
  return parts.join(' · ')
}

function strategyOf(locator: string): string {
  if (/^role=/.test(locator)) return 'role'
  if (/testid|data-testid/i.test(locator)) return 'testid'
  if (/xpath/i.test(locator)) return 'xpath'
  return 'css'
}

interface LocatorRow {
  element: string
  locator: string
  strategy: string
}

function locatorRows(spec: CaseSpec): LocatorRow[] {
  const rows: LocatorRow[] = []
  const seen = new Set<string>()
  const add = (element: string, locator: string | undefined | null) => {
    const cleaned = (locator ?? '').trim()
    if (!cleaned || seen.has(cleaned)) return
    seen.add(cleaned)
    rows.push({ element, locator: cleaned, strategy: strategyOf(cleaned) })
  }
  for (const step of spec.steps ?? []) add(step.key, step.target)
  for (const assertion of spec.assertions ?? []) add(assertion.key, assertion.target)
  return rows
}

function assertionKindLabel(kind: string): string {
  return ASSERTION_KIND_LABEL[kind] ?? kind
}

function basisLabel(basis: string | undefined | null): string {
  if (!basis) return '—'
  return BASIS_LABEL[basis] ?? basis
}

function generateCaseId(): string {
  const now = new Date()
  const ymd = `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, '0')}${String(now.getDate()).padStart(2, '0')}`
  const rand = Math.random().toString(36).slice(2, 6).toUpperCase().padEnd(4, '0')
  return `TC-${ymd}-${rand}`
}

/* ------------------------------------------------------------------ */
/* 小组件                                                              */
/* ------------------------------------------------------------------ */

function ChkRow({
  checked,
  onChange,
  sub,
  children,
}: {
  checked: boolean
  onChange: () => void
  sub?: string
  children: ReactNode
}) {
  return (
    <label className={`chk-row${checked ? ' on' : ''}`}>
      <input type="checkbox" checked={checked} onChange={onChange} />
      <i aria-hidden="true">{checked ? '✓' : ''}</i>
      <span className="chk-main">{children}</span>
      {sub ? <span className="sub">{sub}</span> : null}
    </label>
  )
}

function ModalShell({
  title,
  narrow = false,
  onClose,
  footer,
  children,
}: {
  title: string
  narrow?: boolean
  onClose: () => void
  footer: ReactNode
  children: ReactNode
}) {
  const titleId = useId()
  const { containerRef } = useDialogBehavior<HTMLDivElement>(true, onClose)

  return (
    <div
      className="modal-mask on"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <div
        ref={containerRef}
        tabIndex={-1}
        className={`modal${narrow ? ' narrow' : ''}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <div className="modal-h">
          <h3 id={titleId}>{title}</h3>
          <button type="button" className="x" onClick={onClose} aria-label="关闭">
            ×
          </button>
        </div>
        <div className="modal-b">{children}</div>
        <div className="modal-f">{footer}</div>
      </div>
    </div>
  )
}

function RuleTreeView({ rule }: { rule: SetRule }) {
  const opLabel = RULE_OP_LABEL[rule.op] ?? rule.op
  if (rule.op === 'filter') {
    return (
      <div className="lib-rule">
        <div className="lib-rule-line">
          <span className="lib-rule-op">{opLabel}</span>
          <span className="lib-rule-field">{rule.field ? (SET_FIELD_LABEL[rule.field] ?? rule.field) : '?'}</span>
          <span className="lib-rule-operator">{rule.operator ? (SET_OPERATOR_LABEL[rule.operator] ?? rule.operator) : '?'}</span>
          <span className="lib-rule-values">
            {rule.values.length > 0 ? (
              rule.values.map((value) => (
                <span className="lib-rule-value" key={value}>
                  {value}
                </span>
              ))
            ) : (
              <span className="muted">（空）</span>
            )}
          </span>
        </div>
      </div>
    )
  }
  if (rule.op === 'ref') {
    return (
      <div className="lib-rule">
        <div className="lib-rule-line">
          <span className="lib-rule-op">{opLabel}</span>
          <span className="lib-rule-field">集合</span>
          <code className="lib-rule-setid">{rule.set_id ?? '—'}</code>
        </div>
      </div>
    )
  }
  return (
    <div className="lib-rule">
      <div className="lib-rule-line">
        <span className="lib-rule-op">{opLabel}</span>
        <span className="lib-rule-operator">{rule.op === 'union' ? `${rule.operands.length} 个并集项` : '包含 − 排除'}</span>
      </div>
      <div className="lib-rule-children">
        {rule.op === 'union' ? (
          rule.operands.map((operand, index) => (
            <div className="lib-rule-branch" key={`union-${index}`}>
              <span className="lib-rule-branch-label">
                {index === 0 ? '并集项' : '∪ 并集项'} {index + 1}
              </span>
              <RuleTreeView rule={operand} />
            </div>
          ))
        ) : (
          <>
            <div className="lib-rule-branch">
              <span className="lib-rule-branch-label">包含 include</span>
              {rule.include ? <RuleTreeView rule={rule.include} /> : <span className="muted">—</span>}
            </div>
            <div className="lib-rule-branch">
              <span className="lib-rule-branch-label">排除 exclude</span>
              {rule.exclude ? <RuleTreeView rule={rule.exclude} /> : <span className="muted">—</span>}
            </div>
          </>
        )}
      </div>
    </div>
  )
}

function DiffChips({ diff }: { diff: BaselineDiff }) {
  const groups: { key: keyof BaselineDiff; label: string; count: number }[] = [
    { key: 'added', label: '新增', count: diff.added.length },
    { key: 'removed', label: '移除', count: diff.removed.length },
    { key: 'changed', label: '变更', count: diff.changed.length },
    { key: 'unchanged', label: '未变', count: diff.unchanged.length },
  ]
  return (
    <div className="lib-diff-chips">
      {groups.map((group) => (
        <span className={`lib-chip ${group.key}`} key={group.key}>
          {group.label} <b>{group.count}</b>
        </span>
      ))}
    </div>
  )
}

function BaselineDiffDetails({ diff }: { diff: BaselineDiff }) {
  const sections: { key: string; title: string; items: { key: string; text: string }[] }[] = [
    {
      key: 'added',
      title: '新增',
      items: diff.added.map((entry) => ({ key: entry.case_id, text: `${entry.case_id} · v${entry.case_version}` })),
    },
    {
      key: 'removed',
      title: '移除',
      items: diff.removed.map((entry) => ({ key: entry.case_id, text: `${entry.case_id} · v${entry.case_version}` })),
    },
    {
      key: 'changed',
      title: '版本变更',
      items: diff.changed.map((entry) => ({
        key: entry.case_id,
        text: `${entry.case_id} · v${entry.baseline_version} → v${entry.current_version}`,
      })),
    },
  ]
  const hasChanges = sections.some((section) => section.items.length > 0)
  return (
    <div className="lib-baseline-diff">
      {!hasChanges ? (
        <p className="lib-note">当前集合与基线完全一致（{diff.unchanged.length} 条未变）。</p>
      ) : (
        sections
          .filter((section) => section.items.length > 0)
          .map((section) => (
            <div key={section.key} className={`lib-diff-group ${section.key}`}>
              <div className="lib-diff-group-title">
                {section.title} · {section.items.length}
              </div>
              <ul className="lib-diff-group-list">
                {section.items.map((item) => (
                  <li key={item.key}>{item.text}</li>
                ))}
              </ul>
            </div>
          ))
      )}
    </div>
  )
}

function SpecTab({ spec, item }: { spec: CaseSpec; item: CaseEntity | null }) {
  const verdict = item ? verdictOf(item) : { label: '—', cls: 'b-plain' }
  const steps = spec.steps ?? []
  const assertions = spec.assertions ?? []
  return (
    <>
      <div className="lib-tab-summary">
        {steps.length} 个步骤 · {assertions.length} 条断言 · 强度{' '}
        {spec.authority ? <span className="mono">{spec.authority}</span> : '—'}
      </div>
      <div className="lib-table-wrap">
        <table className="tbl lib-spec-table">
          <thead>
            <tr>
              <th>#</th>
              <th>类型</th>
              <th>目标</th>
              <th>预期</th>
              <th>强度</th>
              <th>最近结果</th>
            </tr>
          </thead>
          <tbody>
            {steps.map((step) => (
              <tr key={`step-${step.key}`}>
                <td className="mono">{step.key}</td>
                <td>
                  <span className="badge b-info">步骤</span>
                </td>
                <td className="lib-target">
                  {step.action}
                  {step.target ? <span className="lib-sub mono">{step.target}</span> : null}
                </td>
                <td className="lib-expected">
                  {step.input !== undefined && step.input !== null ? <code className="lib-inline-code">{displayValue(step.input)}</code> : <span className="muted">—</span>}
                </td>
                <td>—</td>
                <td>
                  <span className="muted">—</span>
                </td>
              </tr>
            ))}
            {assertions.map((assertion) => (
              <tr key={`assertion-${assertion.key}`}>
                <td className="mono">{assertion.key}</td>
                <td>
                  <span className="badge b-brand">{assertionKindLabel(assertion.kind)}</span>
                </td>
                <td className="lib-target">
                  <span className="mono">{assertion.target}</span>
                </td>
                <td className="lib-expected">
                  <span>{displayValue(assertion.expected)}</span>
                  <span className="lib-sub">比较：{assertion.comparator}</span>
                </td>
                <td>{basisLabel(assertion.basis)}</td>
                <td>
                  <span className={`badge ${verdict.cls}`}>{verdict.label}</span>
                  <span className="lib-sub">用例最近判定</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {steps.length === 0 && assertions.length === 0 ? (
        <div className="lib-empty lib-empty-inline">该版本暂无可展示的步骤或断言。</div>
      ) : null}
      <div className="callout">
        <span className="k">说明</span>
        <span>
          步骤与断言合并呈现（与原型「步骤与断言」页一致）；当前列表暂未接入逐断言最近结果，统一展示用例的「最近判定 · {verdict.label}」。强度为断言依据：L1 来源 / 人工确认。
        </span>
      </div>
    </>
  )
}

function LocatorsTab({ spec }: { spec: CaseSpec }) {
  const rows = locatorRows(spec)
  return (
    <>
      <div className="lib-tab-summary">
        从步骤目标与断言目标中推导出 {rows.length} 个定位器；真实运行命中数据与状态尚未接入。
      </div>
      <div className="lib-table-wrap">
        <table className="tbl lib-locator-table">
          <thead>
            <tr>
              <th>元素</th>
              <th>定位器</th>
              <th>策略</th>
              <th className="num">命中</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.locator}>
                <td className="mono">{row.element}</td>
                <td className="mono lib-locator-value">{row.locator}</td>
                <td>
                  <span className="tagx">{row.strategy}</span>
                </td>
                <td className="num">—</td>
                <td>
                  <span className="badge b-plain">未检测</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length === 0 ? <div className="lib-empty lib-empty-inline">该用例的步骤与断言未提供 target，暂无可推导的定位器。</div> : null}
      <div className="callout">
        <span className="k">说明</span>
        <span>定位器由步骤 / 断言的目标字段按 role=、testid、xpath 或 css 规则简单推导；当前接口未提供实测定位器数据，最近运行结果请以报告页为准。</span>
      </div>
    </>
  )
}

function DiffTab({
  versions,
  fromVersion,
  toVersion,
  changes,
  onFromChange,
  onToChange,
}: {
  versions: CaseVersion[]
  fromVersion: string
  toVersion: string
  changes: SpecChange[]
  onFromChange: (version: string) => void
  onToChange: (version: string) => void
}) {
  const from = versions.find((item) => String(item.version) === fromVersion) ?? null
  const to = versions.find((item) => String(item.version) === toVersion) ?? null
  const comparable = from !== null && to !== null && from.spec_available !== false && to.spec_available !== false
  return (
    <>
      <div className="lib-diff-controls">
        <label className="lib-diff-field">
          <span className="field-label">基线版本</span>
          <select className="lib-select" value={fromVersion} onChange={(event) => onFromChange(event.target.value)} aria-label="基线版本">
            {versions.map((item) => (
              <option key={item.version} value={String(item.version)}>
                v{item.version}
              </option>
            ))}
          </select>
        </label>
        <span className="lib-diff-arrow" aria-hidden="true">→</span>
        <label className="lib-diff-field">
          <span className="field-label">对比版本</span>
          <select className="lib-select" value={toVersion} onChange={(event) => onToChange(event.target.value)} aria-label="对比版本">
            {versions.map((item) => (
              <option key={item.version} value={String(item.version)}>
                v{item.version}
              </option>
            ))}
          </select>
        </label>
        <span className="lib-tab-summary lib-diff-summary">
          {from && to
            ? comparable
              ? `v${from.version} → v${to.version} · ${changes.length} 处结构化差异`
              : `v${from.version} → v${to.version} · 历史版本仅有摘要，无法对比 Spec`
            : '请选择要比较的两个版本'}
        </span>
      </div>
      {!comparable ? (
        <div className="lib-empty lib-empty-inline">
          {from && to
            ? '当前详情接口只返回当前版本的完整 Spec，历史版本仅提供版本摘要（版本号 / 状态 / 时间），无法对所选版本做逐字段 diff。'
            : '请选择要比较的两个版本。'}
        </div>
      ) : changes.length === 0 ? (
        <div className="lib-empty lib-empty-inline">
          {from && to && from.version === to.version ? '当前选择的是同一个版本，请选择两个不同版本进行对比。' : '两个版本之间没有结构化差异。'}
        </div>
      ) : (
        <>
          <div className="diff">
            {changes.map((change, index) => (
              <div className="d-block" key={`${change.path}-${change.change}-${index}`}>
                <div className="d-h">
                  <span className="lib-diff-path">{formatPointer(change.path)}</span>
                  <code className="lib-diff-raw">{change.path || '(root)'}</code>
                  <span className="lib-diff-change">{change.change}</span>
                </div>
                {change.change === 'removed' ? (
                  <div className="d-l del">
                    <span className="s">−</span>
                    <pre>{diffValue(change.before)}</pre>
                  </div>
                ) : null}
                {change.change === 'added' ? (
                  <div className="d-l add">
                    <span className="s">+</span>
                    <pre>{diffValue(change.after)}</pre>
                  </div>
                ) : null}
                {change.change === 'changed' ? (
                  <>
                    <div className="d-l del">
                      <span className="s">−</span>
                      <pre>{diffValue(change.before)}</pre>
                    </div>
                    <div className="d-l add">
                      <span className="s">+</span>
                      <pre>{diffValue(change.after)}</pre>
                    </div>
                  </>
                ) : null}
              </div>
            ))}
          </div>
          <div className="callout">
            <span className="k">防弱化提示</span>
            <span>版本 diff 仅展示用例 Spec 的结构化变化；断言 / 预期变化可能影响用例强度，评审时请确认「强度」不降级，并核对来源引用。</span>
          </div>
        </>
      )}
    </>
  )
}

function TraceOverview({ entity, version }: { entity: CaseEntity; version: CaseVersion }) {
  return (
    <div className="lib-defs">
      <div>
        <span className="field-k">编号</span>
        <b className="mono">{entity.id}</b>
      </div>
      <div>
        <span className="field-k">状态</span>
        <b>
          {caseStatusLabel(entity.status)} <span className="mono">({entity.status})</span>
        </b>
      </div>
      <div>
        <span className="field-k">标题</span>
        <b>{entity.title}</b>
      </div>
      <div>
        <span className="field-k">优先级 / 场景类型</span>
        <b>
          {entity.priority} · {entity.scenario_type}
        </b>
      </div>
      <div>
        <span className="field-k">旅程</span>
        <b>{entity.journey || '—'}</b>
      </div>
      <div>
        <span className="field-k">负责人</span>
        <b>{entity.owner || '—'}</b>
      </div>
      <div>
        <span className="field-k">当前版本</span>
        <b className="mono">
          v{entity.current_version}
          {version.version !== entity.current_version ? `（当前查看 v${version.version}）` : ''}
        </b>
      </div>
      <div>
        <span className="field-k">版本评审状态</span>
        <b>
          {version.review_status ?? '—'}
          {version.created_at ? ` · ${formatStamp(version.created_at)}` : ''}
        </b>
      </div>
      <div>
        <span className="field-k">标签</span>
        <b>
          {entity.tags.length > 0 ? (
            <span className="lib-reg-tags">
              {entity.tags.map((tag) => (
                <span className="tagx" key={tag}>
                  {tag}
                </span>
              ))}
            </span>
          ) : (
            '—'
          )}
        </b>
      </div>
      <div>
        <span className="field-k">来源任务</span>
        <b className="mono">{entity.source_task_id || '—'}</b>
      </div>
    </div>
  )
}

function TraceTab({
  spec,
  version,
  entity,
  references,
  onOpenSet,
}: {
  spec: CaseSpec
  version: CaseVersion
  entity: CaseEntity
  references: CaseSetRef[]
  onOpenSet: (ref: CaseSetRef) => void
}) {
  const origin = spec.origin ?? null
  const originCitation = origin?.citation ?? null
  const assertionCitations = (spec.assertions ?? []).flatMap((assertion) =>
    assertion.citation ? [{ assertion, citation: assertion.citation }] : [],
  )
  const preconditions = spec.preconditions ?? []
  const hasData = spec.data !== undefined && spec.data !== null && Object.keys(spec.data).length > 0
  return (
    <>
      <div className="grid g2 lib-trace-grid">
        <div className="trace-col">
          <div className="field-k">需求与验收标准</div>
          {origin ? (
            <div className="assert-line">
              <span className="aid">{origin.source_type || '来源'}</span>
              <div className="assert-text">
                <span>
                  {origin.source_id || '—'}
                  {origin.note ? ` · ${origin.note}` : ''}
                </span>
                {originCitation && citationLineInfo(originCitation) ? <span className="lib-sub">{citationLineInfo(originCitation)}</span> : null}
              </div>
            </div>
          ) : null}
          {originCitation?.quote ? <blockquote className="lib-quote">{originCitation.quote}</blockquote> : null}
          {assertionCitations.length > 0
            ? assertionCitations.map(({ assertion, citation }, index) => (
                <div className="assert-line" key={`${assertion.key}-${index}`}>
                  <span className="aid">{citation.source_id || assertion.key}</span>
                  <div className="assert-text">
                    <span>{citation.quote}</span>
                    <span className="lib-sub">
                      断言 {assertion.key} · {citationLineInfo(citation) || citation.source_type}
                    </span>
                  </div>
                </div>
              ))
            : null}
          {!origin && assertionCitations.length === 0 ? <p className="lib-note">暂无可追踪的需求 / 验收引用。</p> : null}
          <div className="field-k">前置条件</div>
          {preconditions.length > 0 ? (
            <ul className="lib-list">
              {preconditions.map((item, index) => (
                <li key={index}>{item}</li>
              ))}
            </ul>
          ) : (
            <p className="lib-note">暂无前置条件。</p>
          )}
          <div className="field-k">测试数据</div>
          {hasData ? <pre className="lib-pre">{JSON.stringify(spec.data, null, 2)}</pre> : <p className="lib-note">暂无测试数据。</p>}
        </div>
        <div className="trace-col">
          <div className="field-k">代码 / 缺陷 / 证据</div>
          <div className="assert-line">
            <span className="aid">code</span>
            <div className="assert-text">
              <span>代码映射尚未接入（待 T4-6 证据端）。</span>
              {entity.source_task_id ? <span className="lib-sub">来源任务 {entity.source_task_id}</span> : null}
            </div>
          </div>
          <div className="assert-line">
            <span className="aid">defect</span>
            <div className="assert-text">
              <span>尚未关联缺陷记录。</span>
            </div>
          </div>
          <div className="assert-line">
            <span className="aid">evidence</span>
            <div className="assert-text">
              <span>证据：当前未接入运行记录。</span>
            </div>
          </div>
          {spec.notes ? <p className="lib-note">{spec.notes}</p> : null}
          <TraceOverview entity={entity} version={version} />
        </div>
      </div>
      <div className="trace-refs">
        <div className="field-k">引用反查</div>
        <div className="lib-ref-title">被 {references.length} 个集合引用</div>
        {references.length > 0 ? (
          <div className="lib-ref-list">
            {references.map((ref) => (
              <button type="button" className="lib-ref-btn" key={ref.id} onClick={() => onOpenSet(ref)}>
                <span className="mono">{ref.id}</span>
                <span>{ref.name}</span>
                <span className={`badge ${ref.kind === 'dynamic' ? 'b-brand' : 'b-info'}`}>{TEST_SET_KIND_LABEL[ref.kind] ?? ref.kind}</span>
                {ref.status === 'archived' ? <span className="badge b-plain">已归档</span> : null}
              </button>
            ))}
          </div>
        ) : (
          <p className="lib-note">暂无集合引用该用例。</p>
        )}
      </div>
    </>
  )
}

function NewSetModal({
  cases,
  saving,
  error,
  onClearError,
  onCancel,
  onSubmit,
}: {
  cases: CaseEntity[]
  saving: boolean
  error: string | null
  onClearError: () => void
  onCancel: () => void
  onSubmit: (input: SetCreate) => void
}) {
  const [id, setId] = useState('')
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [kind, setKind] = useState<TestSetKind>('static')
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [ruleText, setRuleText] = useState(RULE_SAMPLE)
  const [localError, setLocalError] = useState<string | null>(null)

  const ruleCheck = useMemo<RuleCheck | null>(() => {
    if (kind !== 'dynamic') return null
    if (!ruleText.trim()) return { ok: false, message: '规则表达式不能为空。' }
    try {
      return checkSetRule(JSON.parse(ruleText) as unknown)
    } catch (parseError) {
      return { ok: false, message: `规则 JSON 解析失败：${errorMessage(parseError)}` }
    }
  }, [kind, ruleText])

  function clearErrors() {
    setLocalError(null)
    onClearError()
  }

  function selectKind(next: TestSetKind) {
    clearErrors()
    setKind(next)
  }

  function toggleCase(caseId: string) {
    clearErrors()
    setSelectedIds((previous) => (previous.includes(caseId) ? previous.filter((value) => value !== caseId) : [...previous, caseId]))
  }

  function submit() {
    setLocalError(null)
    const cleanId = id.trim()
    const cleanName = name.trim()
    const cleanDescription = description.trim()
    if (!CURRENT_SET_ID_RE.test(cleanId)) {
      setLocalError('集合 ID 需以小写字母开头，仅含小写字母 / 数字 / 下划线 / 连字符，长度 2–40。')
      return
    }
    if (!cleanName) {
      setLocalError('请填写测试集名称。')
      return
    }
    if (cleanName.length > 80) {
      setLocalError('测试集名称不能超过 80 个字符。')
      return
    }
    if (cleanDescription.length > 500) {
      setLocalError('说明不能超过 500 个字符。')
      return
    }
    if (kind === 'static') {
      const refs = cases
        .map((item) => item.id)
        .filter((caseId) => selectedIds.includes(caseId))
        .map((caseId) => ({ case_id: caseId }))
      if (refs.length === 0) {
        setLocalError('静态集至少需要选择 1 个成员用例。')
        return
      }
      onSubmit({
        id: cleanId,
        name: cleanName,
        description: cleanDescription || null,
        kind,
        status: 'enabled',
        refs,
        rule: null,
      })
      return
    }
    let parsed: unknown
    try {
      parsed = JSON.parse(ruleText) as unknown
    } catch (parseError) {
      setLocalError(`规则 JSON 解析失败：${errorMessage(parseError)}`)
      return
    }
    const checked = checkSetRule(parsed)
    if (!checked.ok) {
      setLocalError(checked.message)
      return
    }
    onSubmit({
      id: cleanId,
      name: cleanName,
      description: cleanDescription || null,
      kind,
      status: 'enabled',
      refs: [],
      rule: checked.rule,
    })
  }

  const shownError = localError ?? error

  return (
    <ModalShell
      title="新建测试集"
      onClose={onCancel}
      footer={
        <>
          <button type="button" className="btn sm ghost" onClick={onCancel} disabled={saving}>
            取消
          </button>
          <button type="button" className="btn sm primary" onClick={submit} disabled={saving}>
            {saving ? '创建中…' : '创建测试集'}
          </button>
        </>
      }
    >
      <div className="form-grid">
        <div>
          <div className="field-label">名称 *</div>
          <input
            className="inp"
            value={name}
            maxLength={80}
            placeholder="例如：发布 2027.01 验收集"
            aria-label="测试集名称"
            onChange={(event) => {
              clearErrors()
              setName(event.target.value)
            }}
          />
        </div>
        <div>
          <div className="field-label">集合 ID *（创建后不可修改）</div>
          <input
            className="inp lib-code"
            value={id}
            placeholder="例如：release-2027-01"
            aria-label="集合 ID"
            onChange={(event) => {
              clearErrors()
              setId(event.target.value)
            }}
          />
        </div>
      </div>
      <div className="field-label">集合类型</div>
      <div className="chip-row">
        {TEST_SET_KINDS.map((option) => (
          <button
            key={option}
            type="button"
            className={`chip-sel${kind === option ? ' on' : ''}`}
            onClick={() => selectKind(option)}
            aria-pressed={kind === option}
          >
            {option === 'static' ? '静态集 · 手工圈选' : '动态集 · 按规则求值'}
          </button>
        ))}
      </div>
      <div className="field-label">说明（用途 / 运行时机）</div>
      <input
        className="inp"
        value={description}
        maxLength={500}
        placeholder="例如：优惠券与结算金额相关用例，发布前必跑"
        aria-label="测试集说明"
        onChange={(event) => {
          clearErrors()
          setDescription(event.target.value)
        }}
      />
      {kind === 'static' ? (
        <>
          <div className="field-label">成员用例（选择要引用的用例；同一用例可被多个集合引用，不复制）</div>
          {cases.length > 0 ? (
            <div className="chk-list">
              {cases.map((item) => (
                <ChkRow key={item.id} checked={selectedIds.includes(item.id)} onChange={() => toggleCase(item.id)} sub={`${item.priority} · ${item.status}`}>
                  <span className="mono">{item.id}</span>
                  <span>{item.title}</span>
                </ChkRow>
              ))}
            </div>
          ) : (
            <div className="lib-empty lib-empty-inline">暂无可选用的用例；请先确认用例列表已加载。</div>
          )}
        </>
      ) : (
        <>
          <div className="field-label">规则表达式（JSON；运行时求值）</div>
          <textarea
            className="inp lib-code lib-rule-textarea"
            rows={7}
            spellCheck={false}
            value={ruleText}
            placeholder={RULE_SAMPLE}
            aria-label="规则表达式"
            onChange={(event) => {
              clearErrors()
              setRuleText(event.target.value)
            }}
          />
          {ruleCheck ? (
            ruleCheck.ok ? (
              <div className="lib-rule-feedback ok">规则校验通过。</div>
            ) : (
              <div className="lib-rule-feedback bad">{ruleCheck.message}</div>
            )
          ) : null}
          {ruleCheck?.ok ? (
            <div className="lib-rule-preview">
              <div className="field-label">规则结构预览（递归 filter / ref / union / diff）</div>
              <RuleTreeView rule={ruleCheck.rule} />
            </div>
          ) : null}
          <p className="lib-note">运行时求值：用例新增或状态变化后自动进 / 出集合，不需要手工维护成员。</p>
        </>
      )}
      <p className="lib-note">
        测试集是集合：只保存用例引用，不复制用例。用例修改后自动生效；每次运行生成「运行清单」（用例 + 版本）固定历史。
      </p>
      {shownError ? (
        <div className="lib-modal-error" role="alert">
          {shownError}
        </div>
      ) : null}
    </ModalShell>
  )
}

interface CaseDraft {
  caseId: string
  title: string
  priority: CasePriority
  scenarioType: string
  journey: string
  preconditions: string[]
  tags: string[]
  notes: string
  steps: CaseStep[]
  assertions: CaseAssertion[]
}

function CaseEditorModal({
  mode,
  initial,
  saving,
  error,
  onClearError,
  onCancel,
  onSubmit,
}: {
  mode: 'create' | 'edit'
  initial: CaseSpec | null
  saving: boolean
  error: string | null
  onClearError: () => void
  onCancel: () => void
  onSubmit: (draft: CaseDraft) => void
}) {
  const [caseId, setCaseId] = useState(() => initial?.case_id ?? generateCaseId())
  const [title, setTitle] = useState(() => initial?.title ?? '')
  const [priority, setPriority] = useState<CasePriority>(() => {
    const value = initial?.priority
    return (CASE_PRIORITIES as readonly string[]).includes(value ?? '') ? (value as CasePriority) : 'P1'
  })
  const [scenarioType, setScenarioType] = useState(() => initial?.scenario_type ?? 'normal')
  const [journey, setJourney] = useState(() => initial?.journey ?? '')
  const [preconditionsText, setPreconditionsText] = useState(() => (initial?.preconditions ?? []).join('\n'))
  const [tagsText, setTagsText] = useState(() => (initial?.tags ?? []).join(', '))
  const [notes, setNotes] = useState(() => initial?.notes ?? '')
  const [stepsText, setStepsText] = useState(() =>
    mode === 'edit' ? JSON.stringify(initial?.steps ?? [], null, 2) : DEFAULT_STEPS_TEMPLATE,
  )
  const [assertionsText, setAssertionsText] = useState(() =>
    mode === 'edit' ? JSON.stringify(initial?.assertions ?? [], null, 2) : DEFAULT_ASSERTIONS_TEMPLATE,
  )
  const [formError, setFormError] = useState<string | null>(null)

  const clearErrors = () => {
    setFormError(null)
    if (error) onClearError()
  }

  function parseJsonArray<T>(label: string, text: string): { ok: true; value: T[] } | { ok: false; message: string } {
    let parsed: unknown
    try {
      parsed = JSON.parse(text)
    } catch (parseError) {
      return { ok: false, message: `${label} JSON 解析失败：${errorMessage(parseError)}` }
    }
    if (!Array.isArray(parsed)) return { ok: false, message: `${label}必须是 JSON 数组。` }
    return { ok: true, value: parsed as T[] }
  }

  function handleSubmit() {
    const nextCaseId = caseId.trim()
    const nextTitle = title.trim()
    if (!nextTitle) {
      setFormError('请填写用例标题。')
      return
    }
    if (!CASE_ID_RE.test(nextCaseId)) {
      setFormError('用例编号需匹配 TC-…（大写字母/数字，如 TC-0142 / TC-SETTLE-01）。')
      return
    }
    if (nextTitle.length > 200) {
      setFormError('用例标题不能超过 200 个字符。')
      return
    }
    const parsedSteps = parseJsonArray<CaseStep>('步骤', stepsText)
    if (!parsedSteps.ok) {
      setFormError(parsedSteps.message)
      return
    }
    if (parsedSteps.value.length === 0) {
      setFormError('步骤至少需要 1 条（后端 CaseSpec 要求 steps 非空）。')
      return
    }
    const stepKeys = new Set<string>()
    for (let index = 0; index < parsedSteps.value.length; index += 1) {
      const step = parsedSteps.value[index]
      if (typeof step !== 'object' || step === null || Array.isArray(step)) {
        setFormError(`步骤第 ${index + 1} 项必须是对象。`)
        return
      }
      const key = typeof step.key === 'string' ? step.key : ''
      const action = typeof step.action === 'string' ? step.action : ''
      if (!/^s\d+$/.test(key)) {
        setFormError(`步骤第 ${index + 1} 项的 key 需匹配 s1 / s2 …（当前：${key || '空'}）。`)
        return
      }
      if (stepKeys.has(key)) {
        setFormError(`步骤 key 重复：${key}。`)
        return
      }
      if (!action.trim()) {
        setFormError(`步骤 ${key} 缺少 action（动作意图）。`)
        return
      }
      stepKeys.add(key)
    }
    const parsedAssertions = parseJsonArray<CaseAssertion>('断言', assertionsText)
    if (!parsedAssertions.ok) {
      setFormError(parsedAssertions.message)
      return
    }
    const assertionKeys = new Set<string>()
    for (let index = 0; index < parsedAssertions.value.length; index += 1) {
      const assertion = parsedAssertions.value[index]
      if (typeof assertion !== 'object' || assertion === null || Array.isArray(assertion)) {
        setFormError(`断言第 ${index + 1} 项必须是对象。`)
        return
      }
      const key = typeof assertion.key === 'string' ? assertion.key : ''
      if (!/^a\d+$/.test(key)) {
        setFormError(`断言第 ${index + 1} 项的 key 需匹配 a1 / a2 …（当前：${key || '空'}）。`)
        return
      }
      if (assertionKeys.has(key)) {
        setFormError(`断言 key 重复：${key}。`)
        return
      }
      assertionKeys.add(key)
    }
    const preconditions = preconditionsText
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean)
    const tags = tagsText
      .split(/[,，]/)
      .map((tag) => tag.trim())
      .filter(Boolean)
    if (new Set(tags).size !== tags.length) {
      setFormError('标签不能重复（按逗号分隔）。')
      return
    }
    setFormError(null)
    onSubmit({
      caseId: nextCaseId,
      title: nextTitle,
      priority,
      scenarioType,
      journey: journey.trim(),
      preconditions,
      tags,
      notes: notes.trim(),
      steps: parsedSteps.value,
      assertions: parsedAssertions.value,
    })
  }

  const shownError = formError ?? error

  return (
    <ModalShell
      title={mode === 'create' ? '新建用例' : `编辑 Spec · ${initial?.case_id ?? caseId}`}
      onClose={onCancel}
      footer={
        <>
          <button type="button" className="btn sm ghost" onClick={onCancel} disabled={saving}>
            取消
          </button>
          <button type="button" className="btn sm primary" onClick={handleSubmit} disabled={saving}>
            {saving ? '提交中…' : mode === 'create' ? '创建用例' : '保存新版本'}
          </button>
        </>
      }
    >
      <div className="callout">
        <span className="k">说明</span>
        <span>
          {mode === 'create'
            ? '提交 POST /api/cases + 当前项目；保存为 draft v1。'
            : '提交 POST /api/cases/{case_id}/versions，携带当前版本号做乐观并发校验；旧版本保留，新版本为 draft。'}
        </span>
      </div>
      <div className="form-grid">
        <div>
          <div className="field-label">用例编号 case_id *</div>
          <input
            className="inp"
            value={caseId}
            maxLength={64}
            readOnly={mode === 'edit'}
            aria-label="用例编号"
            onChange={(event) => {
              clearErrors()
              setCaseId(event.target.value)
            }}
          />
        </div>
        <div>
          <div className="field-label">优先级</div>
          <select
            className="inp"
            value={priority}
            aria-label="优先级"
            onChange={(event) => {
              clearErrors()
              setPriority(event.target.value as CasePriority)
            }}
          >
            {PRIORITY_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
        </div>
        <div>
          <div className="field-label">场景类型</div>
          <select
            className="inp"
            value={scenarioType}
            aria-label="场景类型"
            onChange={(event) => {
              clearErrors()
              setScenarioType(event.target.value)
            }}
          >
            {SCENARIO_TYPE_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
        <div>
          <div className="field-label">旅程（可选）</div>
          <input
            className="inp"
            value={journey}
            maxLength={120}
            placeholder="例如 J1 结算主路径"
            aria-label="旅程"
            onChange={(event) => {
              clearErrors()
              setJourney(event.target.value)
            }}
          />
        </div>
      </div>
      <div className="field-label">标题 *</div>
      <input
        className="inp"
        value={title}
        maxLength={200}
        placeholder="例如 优惠券叠加后结算金额正确"
        aria-label="用例标题"
        onChange={(event) => {
          clearErrors()
          setTitle(event.target.value)
        }}
      />
      <div className="field-label">前置条件（每行一条，可选）</div>
      <textarea
        className="inp"
        rows={3}
        value={preconditionsText}
        placeholder="例如：用户已登录并已领取满减券"
        aria-label="前置条件"
        onChange={(event) => {
          clearErrors()
          setPreconditionsText(event.target.value)
        }}
      />
      <div className="form-grid">
        <div>
          <div className="field-label">标签（逗号分隔，可选）</div>
          <input
            className="inp"
            value={tagsText}
            placeholder="smoke, checkout"
            aria-label="标签"
            onChange={(event) => {
              clearErrors()
              setTagsText(event.target.value)
            }}
          />
        </div>
        <div>
          <div className="field-label">备注（可选）</div>
          <input
            className="inp"
            value={notes}
            maxLength={2000}
            aria-label="备注"
            onChange={(event) => {
              clearErrors()
              setNotes(event.target.value)
            }}
          />
        </div>
      </div>
      <div className="field-label">步骤 JSON（数组，key 形如 s1；至少 1 条）</div>
      <textarea
        className="inp lib-code lib-rule-textarea"
        rows={8}
        spellCheck={false}
        value={stepsText}
        aria-label="步骤 JSON"
        onChange={(event) => {
          clearErrors()
          setStepsText(event.target.value)
        }}
      />
      <div className="field-label">断言 JSON（数组，key 形如 a1；expected 非空时会校验 basis / confirmed_by）</div>
      <textarea
        className="inp lib-code lib-rule-textarea"
        rows={10}
        spellCheck={false}
        value={assertionsText}
        aria-label="断言 JSON"
        onChange={(event) => {
          clearErrors()
          setAssertionsText(event.target.value)
        }}
      />
      <p className="lib-note">
        断言结构：{'{'}key, kind, target, step_key?, comparator, expected, basis?, citation? / confirmed_by?{'}'}；
        空断言仅允许留在 draft，入库/评审守卫可能拒绝，错误会按后端返回原样展示。
      </p>
      {shownError ? (
        <div className="lib-modal-error" role="alert">
          {shownError}
        </div>
      ) : null}
    </ModalShell>
  )
}

/* ------------------------------------------------------------------ */
/* 页面                                                                */
/* ------------------------------------------------------------------ */

export function LibraryPage() {
  const { toast } = useToast()
  const { currentProject, status: projectStatus, error: projectError } = useProject()
  const projectId = currentProject?.id ?? null
  const projectReady = projectStatus === 'ready' && projectId !== null
  const projectStatusMessage =
    projectStatus === 'loading'
      ? '正在加载项目列表…'
      : projectStatus === 'error'
        ? `项目列表加载失败：${projectError ?? '未知错误'}`
        : projectId === null
          ? '尚未创建项目：请先在左侧项目切换器中创建或选择项目，再查看用例库。'
          : null

  /* ---- 测试集树 ---- */
  const [tree, setTree] = useState<SetTreeNode[]>([])
  const [treeLoading, setTreeLoading] = useState(true)
  const [treeError, setTreeError] = useState<string | null>(null)
  const [treeReload, setTreeReload] = useState(0)
  const [selectedSetId, setSelectedSetId] = useState<string>(ALL_SET)
  const pendingSelectSetId = useRef<string | null>(null)

  /* ---- 用例列表（一次加载；筛选在页面内完成） ---- */
  const [caseList, setCaseList] = useState<CaseEntity[]>([])
  const [caseTotal, setCaseTotal] = useState(0)
  const [caseLoading, setCaseLoading] = useState(true)
  const [caseError, setCaseError] = useState<string | null>(null)
  const [caseReload, setCaseReload] = useState(0)
  const [journeyParam, setJourneyParam] = useState<string | null>(() => readJourneyParam())
  const journeyParamRef = useRef<string | null>(journeyParam)
  const [filters, setFilters] = useState<CaseFilters>(() => {
    const journey = readJourneyParam()
    return journey ? { ...EMPTY_FILTERS, q: journey } : EMPTY_FILTERS
  })
  const [caseIndex, setCaseIndex] = useState<Record<string, CaseEntity>>({})
  const [selectedCaseId, setSelectedCaseId] = useState<string | null>(null)

  /* ---- 用例详情 + 版本 diff ---- */
  const [caseDetail, setCaseDetail] = useState<CaseDetailData | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [detailReload, setDetailReload] = useState(0)
  const [caseTab, setCaseTab] = useState<CaseTab>('spec')
  const [diffFrom, setDiffFrom] = useState('')
  const [diffTo, setDiffTo] = useState('')

  /* ---- 模态框与草稿 ---- */
  const [modal, setModal] = useState<SetModal>(null)
  const [caseModal, setCaseModal] = useState<CaseModalState>(null)
  const [draftName, setDraftName] = useState('')
  const [draftDescription, setDraftDescription] = useState('')
  const [draftStatus, setDraftStatus] = useState<TestSetStatus>('enabled')
  const [draftRefs, setDraftRefs] = useState<string[]>([])
  const [draftRuleText, setDraftRuleText] = useState('')
  const [modalError, setModalError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [runBusyKey, setRunBusyKey] = useState<string | null>(null)

  /* ---- 派生数据 ---- */
  const selectedNode = useMemo(() => tree.find((node) => node.set.id === selectedSetId) ?? null, [tree, selectedSetId])
  const selectedSet = selectedNode?.set ?? null
  const setMembership = useMemo(() => {
    const map = new Map<string, string[]>()
    for (const node of tree) {
      if (node.set.status === 'archived') continue
      const ids =
        node.resolve?.members.map((member) => member.case_id) ??
        (node.set.kind === 'static' ? node.set.refs.map((ref) => ref.case_id) : [])
      for (const id of ids) {
        const existing = map.get(id)
        if (existing) existing.push(node.set.id)
        else map.set(id, [node.set.id])
      }
    }
    return map
  }, [tree])
  const setDisplayNameById = useMemo(() => new Map(tree.map((node) => [node.set.id, node.set.name])), [tree])

  const selectedMemberIds = useMemo(() => {
    if (selectedSetId === ALL_SET) return null
    if (!selectedNode) return new Set<string>()
    const ids =
      selectedNode.resolve?.members.map((member) => member.case_id) ??
      (selectedNode.set.kind === 'static' ? selectedNode.set.refs.map((ref) => ref.case_id) : [])
    return new Set(ids)
  }, [selectedSetId, selectedNode])

  const selectedMemberCount = selectedSet
    ? (selectedNode?.resolve?.members.length ?? (selectedSet.kind === 'static' ? selectedSet.refs.length : null))
    : null

  const hasActiveFilters = filters.status !== 'all' || filters.priority !== 'all' || filters.verdict !== 'all' || filters.q.trim() !== ''
  const normalizedQuery = filters.q.trim().toLowerCase()
  const visibleCases = useMemo(() => {
    return caseList.filter((item) => {
      if (selectedMemberIds && !selectedMemberIds.has(item.id)) return false
      if (filters.status !== 'all' && item.status !== filters.status) return false
      if (filters.priority !== 'all' && item.priority !== filters.priority) return false
      if (filters.verdict !== 'all' && verdictFilterKey(item) !== filters.verdict) return false
      if (normalizedQuery) {
        const haystack = [
          item.id,
          item.title,
          item.journey ?? '',
          item.scenario_type,
          item.owner ?? '',
          item.status,
          item.tags.join(' '),
          verdictOf(item).label,
          (setMembership.get(item.id) ?? [])
            .flatMap((setId) => [setId, setDisplayNameById.get(setId) ?? ''])
            .join(' '),
        ]
          .join(' ')
          .toLowerCase()
        if (!haystack.includes(normalizedQuery)) return false
      }
      return true
    })
  }, [caseList, filters, normalizedQuery, selectedMemberIds, setMembership, setDisplayNameById])

  const kpiPending = projectReady && caseLoading && caseList.length === 0
  const kpiUnavailable = (caseError !== null && caseList.length === 0) || !projectReady
  const allCount = Math.max(caseTotal, caseList.length)
  const activeCount = useMemo(() => caseList.filter((item) => item.status === 'active').length, [caseList])
  const draftCount = useMemo(() => caseList.filter((item) => item.status === 'draft').length, [caseList])
  const flakyCount = useMemo(() => caseList.filter((item) => (item.flaky_rate ?? 0) > 0).length, [caseList])
  const flakyStatsAvailable = caseList.some((item) => typeof item.flaky_rate === 'number')
  const kpiDisplay = (value: number): string | number => (kpiPending ? '…' : kpiUnavailable ? '—' : value)
  const statusChipCount = (value: StatusFilter): number => (value === 'all' ? allCount : value === 'active' ? activeCount : draftCount)

  const activeDetail = useMemo(() => {
    if (!caseDetail || !selectedCaseId) return null
    return caseDetail.detail.case.id === selectedCaseId ? caseDetail : null
  }, [caseDetail, selectedCaseId])
  const activeCase: CaseEntity | null = activeDetail?.detail.case ?? (selectedCaseId ? (caseIndex[selectedCaseId] ?? null) : null)
  const versionsAsc = useMemo(
    () => [...(activeDetail?.detail.versions ?? [])].sort((a, b) => a.version - b.version),
    [activeDetail],
  )
  const currentVersion = useMemo(() => {
    if (!activeDetail) return null
    return (
      activeDetail.detail.versions.find((version) => version.version === activeDetail.detail.current_version) ??
      versionsAsc[versionsAsc.length - 1] ??
      null
    )
  }, [activeDetail, versionsAsc])
  const diffBase = diffFrom ? versionsAsc.find((version) => String(version.version) === diffFrom) ?? null : null
  const diffTarget = diffTo ? versionsAsc.find((version) => String(version.version) === diffTo) ?? null : null
  const diffChanges = useMemo(
    () =>
      diffBase && diffTarget && diffBase.spec_available !== false && diffTarget.spec_available !== false
        ? diffCaseVersions(diffBase, diffTarget)
        : [],
    [diffBase, diffTarget],
  )
  const drawerOpen = selectedCaseId !== null
  // 抽屉在模态框之上打开时让位于模态框，避免 Esc / Tab 被两层同时拦截。
  const drawerDialogActive = drawerOpen && modal === null && caseModal === null
  const { containerRef: drawerDialogRef } = useDialogBehavior<HTMLElement>(drawerDialogActive, handleCloseDrawer)

  const drawerSubtitle = (() => {
    if (!activeCase) return ''
    const parts: string[] = []
    if (activeCase.journey) parts.push(activeCase.journey)
    parts.push(`用例 v${activeCase.current_version}`)
    if (activeDetail) {
      const ids = activeDetail.references.sets.map((ref) => ref.id)
      parts.push(`被 ${ids.length} 个集合引用${ids.length > 0 ? `（${ids.join('、')}）` : ''}`)
    } else if (detailLoading) {
      parts.push('引用反查加载中…')
    }
    parts.push(`最近判定 ${verdictOf(activeCase).label}`)
    parts.push(`flaky ${formatFlaky(activeCase.flaky_rate)}`)
    return parts.join(' · ')
  })()

  const draftRuleCheck = useMemo<RuleCheck | null>(() => {
    if (!selectedSet || selectedSet.kind !== 'dynamic') return null
    if (!draftRuleText.trim()) return { ok: false, message: '规则表达式不能为空。' }
    try {
      return checkSetRule(JSON.parse(draftRuleText) as unknown)
    } catch (parseError) {
      return { ok: false, message: `规则 JSON 解析失败：${errorMessage(parseError)}` }
    }
  }, [selectedSet, draftRuleText])
  const ruleChanged = useMemo(() => {
    if (!selectedSet || selectedSet.kind !== 'dynamic') return false
    if (!draftRuleCheck?.ok) return true
    return JSON.stringify(draftRuleCheck.rule) !== JSON.stringify(selectedSet.rule)
  }, [selectedSet, draftRuleCheck])
  const nameChanged = selectedSet !== null && draftName.trim() !== selectedSet.name
  const descriptionChanged = selectedSet !== null && (draftDescription.trim() || null) !== (selectedSet.description?.trim() || null)
  const statusChanged = selectedSet !== null && draftStatus !== selectedSet.status
  const settingsDirty = selectedSet !== null && (nameChanged || descriptionChanged || statusChanged || ruleChanged)
  const membersDirty =
    selectedSet !== null &&
    selectedSet.kind === 'static' &&
    (draftRefs.length !== selectedSet.refs.length || draftRefs.some((caseId, index) => selectedSet.refs[index]?.case_id !== caseId))

  /* ---- 回调 ---- */
  const applyDraftFromSet = useCallback((set: TestSet | null) => {
    if (!set) {
      setDraftName('')
      setDraftDescription('')
      setDraftStatus('enabled')
      setDraftRefs([])
      setDraftRuleText('')
      return
    }
    setDraftName(set.name)
    setDraftDescription(set.description ?? '')
    setDraftStatus(set.status)
    setDraftRefs(set.refs.map((ref) => ref.case_id))
    setDraftRuleText(set.rule ? JSON.stringify(set.rule, null, 2) : '')
  }, [])

  /* ---- 数据加载：测试集树 ---- */
  useEffect(() => {
    setTree([])
    setTreeError(null)
    setTreeLoading(false)
    setCaseList([])
    setCaseTotal(0)
    setCaseError(null)
    setCaseLoading(false)
    setCaseIndex({})
    // 项目切换后按当前 URL 重新应用 journey 深链，保证搜索框与地保持一致。
    const journey = readJourneyParam()
    journeyParamRef.current = journey
    setJourneyParam(journey)
    setFilters(journey ? { ...EMPTY_FILTERS, q: journey } : EMPTY_FILTERS)
    setSelectedSetId(ALL_SET)
    pendingSelectSetId.current = null
    setSelectedCaseId(null)
    setCaseDetail(null)
    setDetailError(null)
    setDetailLoading(false)
    setDiffFrom('')
    setDiffTo('')
    setModal(null)
    setCaseModal(null)
    setModalError(null)
    setRunBusyKey(null)
  }, [projectId, projectReady])

  useEffect(() => {
    if (!projectReady || !projectId) return
    const controller = new AbortController()
    setTreeLoading(true)
    setTreeError(null)
    loadSetTree({ project_id: projectId }, { mode: 'real', signal: controller.signal })
      .then((result) => {
        if (controller.signal.aborted) return
        const nodes = result.data.nodes ?? []
        setTree(nodes)
        const pending = pendingSelectSetId.current
        setSelectedSetId((previous) => {
          if (pending && nodes.some((node) => node.set.id === pending)) {
            pendingSelectSetId.current = null
            return pending
          }
          if (previous === ALL_SET) return ALL_SET
          return nodes.some((node) => node.set.id === previous) ? previous : ALL_SET
        })
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        setTree([])
        setSelectedSetId(ALL_SET)
        setTreeError(errorMessage(error))
      })
      .finally(() => {
        if (!controller.signal.aborted) setTreeLoading(false)
      })
    return () => controller.abort()
  }, [projectId, projectReady, treeReload])

  /* ---- 数据加载：用例列表 ---- */
  useEffect(() => {
    if (!projectReady || !projectId) return
    const controller = new AbortController()
    setCaseLoading(true)
    setCaseError(null)
    loadCaseList({ project_id: projectId, limit: 200 }, { mode: 'real', signal: controller.signal })
      .then((result) => {
        if (controller.signal.aborted) return
        const items = result.data.items ?? []
        setCaseList(items)
        setCaseTotal(result.data.total > 0 ? result.data.total : items.length)
        setCaseIndex((previous) => {
          const next: Record<string, CaseEntity> = { ...previous }
          for (const item of items) next[item.id] = item
          return next
        })
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        setCaseList([])
        setCaseTotal(0)
        setCaseIndex({})
        setCaseError(errorMessage(error))
      })
      .finally(() => {
        if (!controller.signal.aborted) setCaseLoading(false)
      })
    return () => controller.abort()
  }, [projectId, projectReady, caseReload])

  /* ---- 数据加载：用例详情 ---- */
  useEffect(() => {
    if (!projectReady || !selectedCaseId) {
      setCaseDetail(null)
      setDetailError(null)
      setDetailLoading(false)
      return
    }
    const controller = new AbortController()
    setDetailLoading(true)
    setDetailError(null)
    setCaseDetail(null)
    loadCaseDetail(selectedCaseId, { mode: 'real', signal: controller.signal })
      .then((result) => {
        if (controller.signal.aborted) return
        setCaseDetail(result.data)
        setCaseIndex((previous) => ({ ...previous, [result.data.detail.case.id]: result.data.detail.case }))
        setCaseList((previous) =>
          previous.map((item) =>
            item.id === result.data.detail.case.id ? { ...item, ...result.data.detail.case } : item,
          ),
        )
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        setCaseDetail(null)
        setDetailError(errorMessage(error))
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailLoading(false)
      })
    return () => controller.abort()
  }, [projectId, projectReady, selectedCaseId, detailReload])

  /* ---- 版本 diff 默认选择：当前版本 vs 前一个版本 ---- */
  useEffect(() => {
    if (!activeDetail) {
      setDiffFrom('')
      setDiffTo('')
      return
    }
    const current = activeDetail.detail.versions.find((version) => version.version === activeDetail.detail.current_version)
    const ordered = [...activeDetail.detail.versions].sort((a, b) => a.version - b.version)
    if (current) {
      const earlier = ordered.filter((version) => version.version < current.version)
      setDiffFrom(String(earlier.length > 0 ? earlier[earlier.length - 1].version : current.version))
      setDiffTo(String(current.version))
    } else if (ordered.length > 0) {
      const newest = ordered[ordered.length - 1]
      const earlier = ordered.filter((version) => version.version < newest.version)
      setDiffFrom(String(earlier.length > 0 ? earlier[earlier.length - 1].version : newest.version))
      setDiffTo(String(newest.version))
    } else {
      setDiffFrom('')
      setDiffTo('')
    }
  }, [activeDetail])

  /* ---- 选中集合变化时同步草稿 ---- */
  useEffect(() => {
    applyDraftFromSet(selectedSet)
  }, [selectedSet, applyDraftFromSet])

  /* ---- journey 深链：URL 变化时同步筛选；用户输入或清除搜索时回写 URL ---- */
  useEffect(() => {
    journeyParamRef.current = journeyParam
  }, [journeyParam])

  useEffect(() => {
    function syncJourneyFromUrl() {
      const next = readJourneyParam()
      const previous = journeyParamRef.current
      journeyParamRef.current = next
      setJourneyParam(next)
      if (next) {
        setFilters((prev) => (prev.q === next ? prev : { ...prev, q: next }))
      } else if (previous) {
        setFilters((prev) => (prev.q === previous ? { ...prev, q: '' } : prev))
      }
    }
    window.addEventListener('hashchange', syncJourneyFromUrl)
    return () => window.removeEventListener('hashchange', syncJourneyFromUrl)
  }, [])

  /* ---- 操作 ---- */
  function handleSelectSet(setId: string) {
    setSelectedSetId(setId)
  }

  function handleSelectCase(caseId: string) {
    setCaseTab('spec')
    setSelectedCaseId(caseId)
  }

  function handleCloseDrawer() {
    setSelectedCaseId(null)
  }

  function handleOpenReferencedSet(ref: CaseSetRef) {
    if (!tree.some((node) => node.set.id === ref.id)) {
      toast('warn', `当前测试集列表中没有「${ref.name}」（${ref.id}），请刷新后重试`)
      return
    }
    setSelectedCaseId(null)
    setSelectedSetId(ref.id)
    setCaseTab('spec')
    toast('info', `已定位到测试集「${ref.name}」`)
  }

  function updateFilter<K extends keyof CaseFilters>(key: K, value: CaseFilters[K]) {
    setFilters((previous) => ({ ...previous, [key]: value }))
    // 用户改写搜索词后，journey 深链不再代表当前筛选，回写 URL 保持一致。
    if (key === 'q' && journeyParamRef.current !== null && value !== journeyParamRef.current) {
      journeyParamRef.current = null
      setJourneyParam(null)
      writeJourneyParam(null)
    }
  }

  function resetFilters() {
    setFilters(EMPTY_FILTERS)
    if (journeyParamRef.current !== null) {
      journeyParamRef.current = null
      setJourneyParam(null)
      writeJourneyParam(null)
    }
  }

  function clearJourneyFilter() {
    const journey = journeyParamRef.current
    journeyParamRef.current = null
    setJourneyParam(null)
    writeJourneyParam(null)
    if (journey !== null) {
      setFilters((previous) => (previous.q === journey ? { ...previous, q: '' } : previous))
    }
  }

  function toggleDraftRef(caseId: string) {
    setModalError(null)
    setDraftRefs((previous) => (previous.includes(caseId) ? previous.filter((value) => value !== caseId) : [...previous, caseId]))
  }

  function selectAllDraftRefs() {
    setModalError(null)
    setDraftRefs((previous) => {
      const next = [...previous]
      for (const item of caseList) {
        if (!next.includes(item.id)) next.push(item.id)
      }
      return next
    })
  }

  function clearDraftRefs() {
    setModalError(null)
    setDraftRefs([])
  }

  function openNewSet() {
    setModalError(null)
    setModal('newSet')
  }

  function openEditSet() {
    if (!selectedSet) return
    applyDraftFromSet(selectedSet)
    setModalError(null)
    setModal('editSet')
  }

  function openMembers() {
    if (!selectedSet) return
    if (selectedSet.kind !== 'static') {
      toast('info', '动态集合的成员由规则求值，不能手工编辑；请使用「编辑规则」。')
      return
    }
    applyDraftFromSet(selectedSet)
    setModalError(null)
    setModal('members')
  }

  function openBaseline() {
    if (!selectedSet) return
    setModalError(null)
    setModal('baseline')
  }

  function requestCloseModal() {
    const dirty = modal === 'editSet' ? settingsDirty : modal === 'members' ? membersDirty : false
    if (dirty && typeof window !== 'undefined' && !window.confirm('当前有未保存的修改，关闭将丢弃。是否继续？')) return
    setModal(null)
    setModalError(null)
  }

  function handleRefresh() {
    setTreeReload((value) => value + 1)
    setCaseReload((value) => value + 1)
    if (selectedCaseId) setDetailReload((value) => value + 1)
    toast('info', '正在刷新用例库数据…')
  }

  async function handleSaveSet(scope: 'settings' | 'members') {
    if (!selectedSet) return
    setModalError(null)
    const patch: SetPatch = {}
    if (scope === 'members') {
      if (selectedSet.kind !== 'static') {
        setModalError('动态集合的成员由规则求值，不能手工保存成员。')
        return
      }
      if (!membersDirty) {
        setModal(null)
        toast('info', '成员没有变化，未提交保存')
        return
      }
      if (draftRefs.length === 0) {
        setModalError('静态集合至少保留 1 个 case_id。')
        return
      }
      patch.refs = draftRefs.map((caseId) => ({ case_id: caseId }))
    } else {
      const name = draftName.trim()
      const description = draftDescription.trim()
      if (!name) {
        setModalError('请填写测试集名称。')
        return
      }
      if (name.length > 80) {
        setModalError('测试集名称不能超过 80 个字符。')
        return
      }
      if (description.length > 500) {
        setModalError('说明不能超过 500 个字符。')
        return
      }
      if (name !== selectedSet.name) patch.name = name
      const nextDescription = description || null
      if (nextDescription !== (selectedSet.description?.trim() || null)) patch.description = nextDescription
      if (draftStatus !== selectedSet.status) patch.status = draftStatus
      if (selectedSet.kind === 'dynamic') {
        if (!draftRuleCheck) {
          setModalError('规则表达式不能为空。')
          return
        }
        if (!draftRuleCheck.ok) {
          setModalError(draftRuleCheck.message)
          return
        }
        if (ruleChanged) patch.rule = draftRuleCheck.rule
      }
      if (Object.keys(patch).length === 0) {
        setModal(null)
        toast('info', '设置没有变化，未提交保存')
        return
      }
    }
    setSaving(true)
    try {
      const result = await saveSet(selectedSet.id, patch, { mode: 'real' })
      setModal(null)
      setModalError(null)
      toast('ok', `已保存测试集「${result.data.name}」；集合成员 / 规则变化不影响用例版本`)
      setTreeReload((value) => value + 1)
      if (selectedCaseId) setDetailReload((value) => value + 1)
    } catch (error) {
      setModalError(errorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  async function handleCreateSet(input: SetCreate) {
    setModalError(null)
    setSaving(true)
    try {
      const result = await createSet(input, { mode: 'real' })
      pendingSelectSetId.current = result.data.id
      setModal(null)
      setModalError(null)
      toast('ok', `已创建测试集「${result.data.name}」`)
      setTreeReload((value) => value + 1)
    } catch (error) {
      setModalError(errorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  /* ---- 用例写流程：新建 / 编辑 Spec ---- */
  function openCreateCase() {
    if (!projectReady) {
      toast('warn', projectStatusMessage ?? '请先选择项目')
      return
    }
    setModalError(null)
    setCaseModal({ mode: 'create' })
  }

  function openEditCase() {
    if (!projectReady) return
    if (!activeDetail || !currentVersion) {
      toast('warn', '用例详情尚未加载完成，请稍后重试。')
      return
    }
    setModalError(null)
    setCaseModal({
      mode: 'edit',
      caseId: activeDetail.detail.case.id,
      spec: currentVersion.spec,
      expectedVersion: currentVersion.version,
    })
  }

  function handleCloseCaseModal() {
    if (saving) return
    setCaseModal(null)
    setModalError(null)
  }

  function caseErrorMessage(error: unknown): string {
    const message = errorMessage(error)
    if (error instanceof ApiError && error.status === 409) {
      return `版本冲突（409）：${message}。请关闭弹窗刷新详情后重试。`
    }
    return message
  }

  async function handleSubmitCase(draft: CaseDraft) {
    if (!caseModal || !projectId || saving) return
    setModalError(null)
    setSaving(true)
    try {
      if (caseModal.mode === 'create') {
        const now = new Date().toISOString()
        const spec: CaseSpec = {
          case_id: draft.caseId,
          version: 1,
          status: 'draft',
          title: draft.title,
          priority: draft.priority,
          scenario_type: draft.scenarioType,
          authority: 'L1',
          origin: { source_type: 'manual', source_id: null, citation: null, note: 'web 用例库' },
          tags: draft.tags,
          journey: draft.journey || null,
          preconditions: draft.preconditions,
          data: {},
          steps: draft.steps,
          assertions: draft.assertions,
          notes: draft.notes || null,
          created_at: now,
          created_by: 'web',
        }
        const detail = await createCase({ project_id: projectId, spec, actor: 'web' })
        const createdId = detail.case.id
        setCaseModal(null)
        setModalError(null)
        setCaseDetail({ detail, references: { case_id: createdId, sets: [] } })
        setCaseIndex((previous) => ({ ...previous, [createdId]: detail.case }))
        setCaseTab('spec')
        setSelectedCaseId(createdId)
        setTreeReload((value) => value + 1)
        setCaseReload((value) => value + 1)
        toast('ok', `已创建用例 ${createdId}（v${detail.current_version}）`)
      } else {
        const base = caseModal.spec
        const spec: CaseSpec = {
          case_id: caseModal.caseId,
          version: caseModal.expectedVersion + 1,
          status: 'draft',
          title: draft.title,
          priority: draft.priority,
          scenario_type: draft.scenarioType,
          authority: base.authority ?? 'L1',
          origin: base.origin ?? { source_type: 'manual', source_id: null, citation: null, note: 'web 用例库' },
          tags: draft.tags,
          journey: draft.journey || null,
          preconditions: draft.preconditions,
          data: base.data ?? {},
          steps: draft.steps,
          assertions: draft.assertions,
          notes: draft.notes || null,
          created_at: base.created_at ?? new Date().toISOString(),
          created_by: base.created_by ?? 'web',
        }
        const result = await saveCaseVersion(
          caseModal.caseId,
          { spec, actor: 'web', expected_version: caseModal.expectedVersion },
          {},
        )
        setCaseModal(null)
        setModalError(null)
        setDetailReload((value) => value + 1)
        setCaseReload((value) => value + 1)
        setTreeReload((value) => value + 1)
        const stages = result.downstream?.reset_stages ?? []
        const suffix = stages.length > 0 ? `；下游已标记重置：${stages.join('、')}` : ''
        toast('ok', `已保存用例 ${caseModal.caseId} 新版本 v${result.version.version}${suffix}`)
      }
    } catch (error) {
      setModalError(caseErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  /* ---- 真实运行：用例 / 集合 / 全部用例 ---- */
  async function startRun(key: string, scope: { set_id: string } | { case_ids: string[] }) {
    if (runBusyKey) return
    if (!projectReady) {
      toast('warn', projectStatusMessage ?? '请先选择项目')
      return
    }
    const env = listRunEnvironments().find((option) => option.allowed)
    if (!env) {
      toast('err', '没有可用的运行环境（环境白名单中没有 allowed 的项），无法创建运行。')
      return
    }
    setRunBusyKey(key)
    try {
      const created = await createRun({ env: env.id, ...scope })
      toast('ok', `运行已创建：${created.run_id}${created.task_id ? `（任务 ${created.task_id}）` : ''}`)
      window.location.hash = '#/exec'
    } catch (error) {
      toast('err', `创建运行失败：${errorMessage(error)}`)
    } finally {
      setRunBusyKey(null)
    }
  }

  async function handleRunCase() {
    if (!selectedCaseId || runBusyKey) return
    await startRun(`case:${selectedCaseId}`, { case_ids: [selectedCaseId] })
  }

  async function handleRunSet() {
    if (!selectedSet || runBusyKey) return
    await startRun(`set:${selectedSet.id}`, { set_id: selectedSet.id })
  }

  async function handleRunAll() {
    if (runBusyKey) return
    if (!projectReady || !projectId) {
      toast('warn', projectStatusMessage ?? '请先选择项目')
      return
    }
    if (caseList.length === 0 && caseTotal === 0) {
      toast('warn', '当前项目暂无用例，无法按 full 运行；请先新建用例或选择测试集。')
      return
    }
    if (caseTotal <= caseList.length) {
      await startRun('all', { case_ids: caseList.map((item) => item.id) })
      return
    }
    // 列表最多加载 200 条；整库超过 200 条时分页补齐 case_ids，避免漏跑。
    setRunBusyKey('all-prefetch')
    try {
      const ids = caseList.map((item) => item.id)
      let offset = caseList.length
      for (let pageNo = 0; pageNo < 50 && offset < caseTotal; pageNo += 1) {
        const page = await fetchCases({ project_id: projectId, limit: 200, offset })
        if (page.items.length === 0) break
        for (const item of page.items) {
          if (!ids.includes(item.id)) ids.push(item.id)
        }
        offset += page.items.length
      }
      setRunBusyKey(null)
      if (ids.length === 0) {
        toast('warn', '当前项目暂无用例，无法按 full 运行。')
        return
      }
      await startRun('all', { case_ids: ids })
    } catch (error) {
      setRunBusyKey(null)
      toast('err', `获取完整用例列表失败：${errorMessage(error)}`)
    }
  }

  function handleViewReport() {
    if (!projectReady) {
      toast('warn', projectStatusMessage ?? '请先选择项目')
      return
    }
    toast('info', '已打开当前项目报告入口，可在报告页选择该用例最近的任务 / 运行。')
    window.location.hash = '#/report'
  }

  /* ---- 渲染准备 ---- */
  const dynamicNodes = tree.filter((node) => node.set.status !== 'archived' && node.set.kind === 'dynamic')
  const staticNodes = tree.filter((node) => node.set.status !== 'archived' && node.set.kind === 'static')
  const archivedNodes = tree.filter((node) => node.set.status === 'archived')
  const showAllBanner = selectedSetId === ALL_SET || selectedSet === null
  const emptyMessage = hasActiveFilters
    ? journeyParam && filters.q === journeyParam
      ? `当前旅程「${journeyParam}」下没有对应用例，可清除旅程筛选或重置筛选查看全部用例。`
      : '当前筛选下没有用例。'
    : selectedSetId !== ALL_SET && selectedMemberCount === 0
      ? '当前测试集没有成员用例。'
      : '暂无用例数据。'

  const renderSetItem = (node: SetTreeNode) => {
    const count = node.resolve?.members.length ?? (node.set.kind === 'static' ? node.set.refs.length : null)
    const archived = node.set.status === 'archived'
    const selected = selectedSetId === node.set.id
    return (
      <button
        key={node.set.id}
        type="button"
        className={`set-item${selected ? ' on' : ''}${archived ? ' arch' : ''}`}
        title={`${node.set.id} · ${node.set.name}${node.resolveError ? ` · 求值失败：${node.resolveError}` : ''}`}
        onClick={() => handleSelectSet(node.set.id)}
        aria-pressed={selected}
      >
        <span className="set-name">{node.set.name}</span>
        {node.baseline ? <span className="lockd">基线</span> : null}
        <em>{count ?? '—'}</em>
      </button>
    )
  }

  const tableRows = (() => {
    if (!projectReady) {
      return (
        <tr>
          <td colSpan={10}>
            <div className="lib-empty lib-loading">{projectStatusMessage ?? '请先选择项目'}</div>
          </td>
        </tr>
      )
    }
    if (caseError) {
      return (
        <tr>
          <td colSpan={10}>
            <div className="lib-error" role="alert">
              <div>{caseError}</div>
              <button type="button" className="btn sm ghost lib-empty-btn" onClick={() => setCaseReload((value) => value + 1)}>
                重试
              </button>
            </div>
          </td>
        </tr>
      )
    }
    if (caseLoading) {
      return (
        <tr>
          <td colSpan={10}>
            <div className="lib-empty lib-loading">加载用例数据…</div>
          </td>
        </tr>
      )
    }
    if (visibleCases.length === 0) {
      return (
        <tr>
          <td colSpan={10}>
            <div className="lib-empty">
              <div>{emptyMessage}</div>
              {hasActiveFilters ? (
                <button type="button" className="btn sm ghost lib-empty-btn" onClick={resetFilters}>
                  重置筛选
                </button>
              ) : null}
            </div>
          </td>
        </tr>
      )
    }
    return visibleCases.map((item) => {
      const verdict = verdictOf(item)
      const memberSets = setMembership.get(item.id) ?? []
      const memberSetNames = memberSets.map((setId) => setDisplayNameById.get(setId) ?? setId)
      const selected = selectedCaseId === item.id
      return (
        <tr
          key={item.id}
          className={selected ? 'sel' : undefined}
          onClick={() => handleSelectCase(item.id)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault()
              handleSelectCase(item.id)
            }
          }}
          tabIndex={0}
          aria-label={`查看用例 ${item.id} ${item.title}`}
        >
          <td className="id">{item.id}</td>
          <td className="ttl">
            {item.title}
            {item.status === 'draft' ? <span className="badge b-draft lib-title-badge">draft</span> : null}
            <div className="lib-sub">
              {item.journey ?? item.scenario_type ?? '—'}
              {' · '}
              {memberSetNames.length > 0
                ? `${memberSetNames.slice(0, 2).join(' / ')}${memberSetNames.length > 2 ? ` +${memberSetNames.length - 2}` : ''}`
                : '—'}
            </div>
          </td>
          <td>
            <span className={`badge ${caseStatusBadgeClass(item.status)}`}>{item.status}</span>
          </td>
          <td>{item.priority}</td>
          <td>
            {memberSets.length > 0 ? (
              <span className="lib-reg-tags">
                {memberSetNames.slice(0, 2).map((setName) => (
                  <span key={setName} className="tagx">
                    {setName}
                  </span>
                ))}
              </span>
            ) : (
              <span className="muted">—</span>
            )}
          </td>
          <td className="num">{item.assertions_count ?? '—'}</td>
          <td className="num">{item.locator_count ?? '—'}</td>
          <td className="num">{formatFlaky(item.flaky_rate)}</td>
          <td>
            <span className={`badge ${verdict.cls}`} title={verdict.hint}>
              {verdict.label}
            </span>
          </td>
          <td className="mono">v{item.current_version}</td>
        </tr>
      )
    })
  })()

  return (
    <div className="library-page">
      <header className="page-head">
        <div>
          <h1 className="page-title">用例库</h1>
          <p className="page-sub">
            用例是可复用的独立资产（唯一实体、自带版本）；测试集是集合，只存引用、不复制用例；历史可复现性由每次运行的「运行清单」保证
          </p>
        </div>
        <div className="head-actions">
          <button
            type="button"
            className="btn sm"
            disabled
            title="后端未提供批量导入用例接口，当前不可用"
          >
            导入
          </button>
          <button
            type="button"
            className="btn sm primary"
            onClick={openCreateCase}
            disabled={!projectReady}
            title={projectReady ? '新建用例（POST /api/cases）' : '请先选择项目'}
          >
            ＋ 新建用例
          </button>
        </div>
      </header>

      <div className="grid g4 lib-kpis">
        <div className="kpi">
          <div className="kpi-label">用例总数</div>
          <div className="kpi-value">{kpiDisplay(allCount)}</div>
          <div className="kpi-note">独立可复用资产 · {caseLoading ? '加载中' : '整库口径'}</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">可执行 active</div>
          <div className="kpi-value">{kpiDisplay(activeCount)}</div>
          <div className="kpi-note">状态 active · 可执行用例</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">待评审 draft</div>
          <div className="kpi-value">{kpiDisplay(draftCount)}</div>
          <div className="kpi-note">状态 draft · 待评审草稿</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">flaky 标签中</div>
          <div className="kpi-value">{kpiPending ? '…' : kpiUnavailable ? '—' : flakyStatsAvailable ? flakyCount : '—'}</div>
          <div className="kpi-note">
            flaky 率 &gt; 0 · {flakyStatsAvailable ? '保留风险视图（不改判、不隐藏）' : '当前接口未提供 flaky 统计'}
          </div>
        </div>
      </div>

      <div className="lib-util">
        <span className="lib-util-label">项目</span>
        <span className="badge b-info">{currentProject?.name ?? '未选择项目'}</span>
        <button type="button" className="btn sm ghost" onClick={handleRefresh}>
          刷新
        </button>
      </div>
      {!projectReady && projectStatusMessage ? (
        <div className="lib-inline-warn" role="status">
          {projectStatusMessage}
        </div>
      ) : null}

      <div className="lib-grid">
        <aside className="card set-tree" aria-label="测试集">
          <div className="set-head">
            <b>测试集</b>
            <button
              type="button"
              className="btn sm ghost"
              onClick={openNewSet}
              disabled={!projectReady}
              title={projectReady ? '新建测试集（POST /api/sets）' : '请先选择项目'}
            >
              ＋ 新建
            </button>
          </div>
          <div className="set-body">
            <button
              type="button"
              className={`set-item${selectedSetId === ALL_SET ? ' on' : ''}`}
              onClick={() => handleSelectSet(ALL_SET)}
              aria-pressed={selectedSetId === ALL_SET}
            >
              <span className="set-name">全部用例</span>
              <em>{allCount}</em>
            </button>
            {!projectReady ? (
              <div className="lib-empty lib-tree-loading">{projectStatusMessage ?? '请先选择项目'}</div>
            ) : treeLoading && tree.length === 0 ? (
              <div className="lib-empty lib-tree-loading">加载测试集…</div>
            ) : treeError ? (
              <div className="lib-empty lib-tree-error">
                <div>{treeError}</div>
                <button type="button" className="btn sm ghost lib-empty-btn" onClick={() => setTreeReload((value) => value + 1)}>
                  重试
                </button>
              </div>
            ) : (
              <>
                {dynamicNodes.length > 0 ? (
                  <>
                    <div className="set-group">动态集 · 按规则求值</div>
                    {dynamicNodes.map(renderSetItem)}
                  </>
                ) : null}
                {staticNodes.length > 0 ? (
                  <>
                    <div className="set-group">静态集 · 手工圈选</div>
                    {staticNodes.map(renderSetItem)}
                  </>
                ) : null}
                {archivedNodes.length > 0 ? (
                  <>
                    <div className="set-group">已归档</div>
                    {archivedNodes.map(renderSetItem)}
                  </>
                ) : null}
                {tree.length === 0 ? <div className="lib-empty">还没有测试集；点击「＋ 新建」创建第一个集合。</div> : null}
              </>
            )}
            {treeLoading && tree.length > 0 ? <div className="lib-tree-loading">正在刷新测试集…</div> : null}
          </div>
          <div className="set-foot">
            测试集是集合：只存用例引用，不复制用例。
            <br />
            用例更新后各集合自动生效；每次运行生成「运行清单」钉住当时的用例版本。
          </div>
        </aside>

        <div className="lib-main">
          <section className="card" aria-label="用例列表">
            <div className="set-banner">
              {showAllBanner ? (
                <>
                  <div className="sb-main">
                    <h3>
                      <span>全部用例</span>
                      <span className="badge b-plain">视图</span>
                    </h3>
                    <div className="sb-desc">
                      用例库内全部未删除用例（draft / reviewed / active / deprecated），不参与集合规则求值；
                      按 full 运行时会以当前项目用例列表创建运行。
                    </div>
                    <div className="set-meta">
                      <div>
                        解析方式
                        <b>浏览视图</b>
                      </div>
                      <div>
                        引用成员
                        <b>{allCount} 条</b>
                      </div>
                      <div>
                        最近通过率
                        <b>—</b>
                      </div>
                      <div>
                        覆盖
                        <b>—</b>
                      </div>
                    </div>
                  </div>
                  <div className="set-acts">
                    <button
                      type="button"
                      className="btn sm primary"
                      onClick={() => void handleRunAll()}
                      disabled={!projectReady || runBusyKey !== null || caseList.length === 0}
                      title={
                        caseList.length === 0
                          ? '当前项目暂无用例，无法按 full 运行'
                          : '以当前项目全部用例 id 提交 POST /api/runs'
                      }
                    >
                      {runBusyKey === 'all' || runBusyKey === 'all-prefetch' ? '提交中…' : '▶ 按 full 运行'}
                    </button>
                  </div>
                </>
              ) : selectedSet ? (
                <>
                  <div className="sb-main">
                    <h3>
                      <span>{selectedSet.name}</span>
                      <span className={`badge ${selectedSet.kind === 'dynamic' ? 'b-brand' : 'b-info'}`}>
                        {selectedSet.kind === 'dynamic' ? '动态集 · 规则求值' : '静态集 · 手工圈选'}
                      </span>
                      {selectedSet.status === 'enabled' ? <span className="badge b-active">enabled</span> : null}
                      {selectedSet.status === 'draft' ? <span className="badge b-draft">draft</span> : null}
                      {selectedSet.status === 'archived' ? <span className="badge b-plain">已归档</span> : null}
                      {selectedNode?.baseline ? <span className="badge b-info">基线已定</span> : null}
                      {selectedNode?.resolveError ? <span className="badge b-fail">求值失败</span> : null}
                    </h3>
                    <div className="sb-desc">{selectedSet.description?.trim() || '（未填写说明）'}</div>
                    {selectedSet.kind === 'dynamic' ? (
                      <div className="sb-rule">
                        <span className="field-k">规则</span>
                        <span>{ruleSummary(selectedSet.rule)}</span>
                      </div>
                    ) : null}
                    {selectedNode?.resolveError ? (
                      <div className="lib-inline-warn">规则求值失败：{selectedNode.resolveError}</div>
                    ) : null}
                    <div className="set-meta">
                      <div>
                        解析方式
                        <b>{selectedSet.kind === 'dynamic' ? '规则求值' : '手工圈选'}</b>
                      </div>
                      <div>
                        引用成员
                        <b>{selectedMemberCount ?? '—'} 条</b>
                      </div>
                      <div>
                        最近通过率
                        <b>—</b>
                      </div>
                      <div>
                        覆盖
                        <b>—</b>
                      </div>
                      <div>
                        基线清单
                        <b>
                          {selectedNode?.baseline
                            ? `${selectedNode.baseline.manifest.id} · ${selectedNode.baseline.manifest.entries.length} 条`
                            : '当前接口不支持集合基线'}
                        </b>
                      </div>
                      <div>
                        最近运行清单
                        <b>—</b>
                      </div>
                    </div>
                  </div>
                  <div className="set-acts">
                    {selectedSet.status === 'archived' ? (
                      <>
                        <button type="button" className="btn sm ghost" onClick={openEditSet}>
                          编辑设置
                        </button>
                        {selectedNode?.baseline ? (
                          <button type="button" className="btn sm ghost" onClick={openBaseline}>
                            查看基线差异
                          </button>
                        ) : null}
                        <button type="button" className="btn sm" disabled>
                          已归档
                        </button>
                      </>
                    ) : selectedSet.kind === 'dynamic' ? (
                      <>
                        <button type="button" className="btn sm" onClick={openEditSet}>
                          编辑规则
                        </button>
                        {selectedNode?.baseline ? (
                          <button type="button" className="btn sm ghost" onClick={openBaseline}>
                            查看基线差异
                          </button>
                        ) : null}
                        <button
                          type="button"
                          className="btn sm primary"
                          onClick={() => void handleRunSet()}
                          disabled={!projectReady || runBusyKey !== null}
                          title={projectReady ? '以 set_id 提交 POST /api/runs' : '请先选择项目'}
                        >
                          {runBusyKey === `set:${selectedSet.id}` ? '提交中…' : '▶ 按此集运行'}
                        </button>
                      </>
                    ) : (
                      <>
                        <button type="button" className="btn sm" onClick={openMembers}>
                          编辑成员
                        </button>
                        <button type="button" className="btn sm ghost" onClick={openEditSet}>
                          编辑设置
                        </button>
                        {selectedNode?.baseline ? (
                          <button type="button" className="btn sm ghost" onClick={openBaseline}>
                            查看基线差异
                          </button>
                        ) : null}
                        <button
                          type="button"
                          className="btn sm primary"
                          onClick={() => void handleRunSet()}
                          disabled={!projectReady || runBusyKey !== null}
                          title={projectReady ? '以 set_id 提交 POST /api/runs' : '请先选择项目'}
                        >
                          {runBusyKey === `set:${selectedSet.id}` ? '提交中…' : '▶ 按此集运行'}
                        </button>
                      </>
                    )}
                  </div>
                </>
              ) : (
                <div className="sb-main">
                  <h3>
                    <span>全部用例</span>
                    <span className="badge b-info">浏览视图</span>
                  </h3>
                  <div className="sb-desc">正在加载测试集信息…</div>
                </div>
              )}
            </div>
            <div className="card-b lib-list-body">
              <div className="toolbar">
                <label className="lib-search">
                  <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
                    <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
                    <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                  </svg>
                  <input
                    type="text"
                    value={filters.q}
                    onChange={(event) => updateFilter('q', event.target.value)}
                    placeholder="搜索编号 / 标题 / 场景 / 测试集"
                    aria-label="搜索用例"
                  />
                  {filters.q ? (
                    <button type="button" className="lib-clear" onClick={() => updateFilter('q', '')} aria-label="清空搜索">
                      ×
                    </button>
                  ) : null}
                </label>
                {journeyParam ? (
                  <div className="lib-journey-filter" role="group" aria-label="当前旅程筛选">
                    <span className="lib-journey-label">旅程</span>
                    <b title={journeyParam}>{journeyParam}</b>
                    <button
                      type="button"
                      className="lib-journey-clear"
                      onClick={clearJourneyFilter}
                      aria-label={`清除旅程筛选：${journeyParam}`}
                    >
                      ×
                    </button>
                  </div>
                ) : null}
                {STATUS_CHIPS.map((chip) => (
                  <button
                    key={chip.value}
                    type="button"
                    className={`fchip${filters.status === chip.value ? ' on' : ''}`}
                    onClick={() => updateFilter('status', chip.value)}
                    aria-pressed={filters.status === chip.value}
                  >
                    {chip.label} <b>{statusChipCount(chip.value)}</b>
                  </button>
                ))}
                <select
                  className="lib-select"
                  value={filters.priority}
                  onChange={(event) => updateFilter('priority', event.target.value)}
                  aria-label="优先级"
                >
                  <option value="all">优先级：全部</option>
                  {PRIORITY_OPTIONS.map((priority) => (
                    <option key={priority} value={priority}>
                      {priority}
                    </option>
                  ))}
                </select>
                <select
                  className="lib-select"
                  value={filters.verdict}
                  onChange={(event) => updateFilter('verdict', event.target.value as VerdictFilter)}
                  aria-label="最近判定"
                >
                  {VERDICT_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
                <button type="button" className="btn sm ghost" onClick={resetFilters}>
                  重置筛选
                </button>
                <span className="lib-count">
                  {caseLoading
                    ? '加载中…'
                    : `显示 ${visibleCases.length} 条 · 整库 ${allCount} 条${selectedMemberIds ? ` · 当前集合引用 ${selectedMemberCount ?? selectedMemberIds.size} 条` : ''}`}
                </span>
              </div>
              <div className="lib-table-wrap">
                <table className="tbl lib-case-table" id="caseTable">
                  <colgroup>
                    <col style={{ width: 60 }} />
                    <col />
                    <col style={{ width: 78 }} />
                    <col style={{ width: 47 }} />
                    <col style={{ width: 132 }} />
                    <col style={{ width: 35 }} />
                    <col style={{ width: 47 }} />
                    <col style={{ width: 54 }} />
                    <col style={{ width: 100 }} />
                    <col style={{ width: 35 }} />
                  </colgroup>
                  <thead>
                    <tr>
                      <th>编号</th>
                      <th>标题</th>
                      <th>状态</th>
                      <th>优先级</th>
                      <th>回归集</th>
                      <th className="num">断言</th>
                      <th className="num">定位器</th>
                      <th className="num">flaky 率</th>
                      <th>最近判定</th>
                      <th>版本</th>
                    </tr>
                  </thead>
                  <tbody>{tableRows}</tbody>
                </table>
              </div>
            </div>
          </section>
        </div>
      </div>

      {drawerOpen ? (
        <div
          className="drawer-mask on"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) handleCloseDrawer()
          }}
        >
          <aside ref={drawerDialogRef} tabIndex={-1} className="drawer" role="dialog" aria-modal="true" aria-label="用例详情">
            <div className="drawer-h">
              <div className="grow">
                <h3 className="card-title">
                  <span className="mono">{activeCase?.id ?? selectedCaseId}</span>
                  <span aria-hidden="true">·</span>
                  <span className="lib-drawer-title">{activeCase?.title ?? '加载中…'}</span>
                  {activeCase ? (
                    <>
                      <span className={`badge ${caseStatusBadgeClass(activeCase.status)} lib-detail-badges`}>
                        {activeCase.status}
                      </span>
                      <span className="badge b-plain lib-detail-badges">{activeCase.priority}</span>
                      <span
                        className={`badge ${verdictOf(activeCase).cls} lib-detail-badges`}
                        title={verdictOf(activeCase).hint}
                      >
                        {verdictOf(activeCase).label}
                      </span>
                    </>
                  ) : null}
                </h3>
                <p className="card-sub lib-drawer-sub">{drawerSubtitle || '正在加载用例详情…'}</p>
              </div>
              <button type="button" className="drawer-x" onClick={handleCloseDrawer} aria-label="关闭用例详情">
                ×
              </button>
            </div>
            <div className="drawer-acts">
              <span className="lib-note">用例详情 · 改用例后各测试集自动生效</span>
              <div className="lib-drawer-buttons">
                <button
                  type="button"
                  className="btn sm danger"
                  disabled
                  title="后端未提供删除用例接口，当前不可用"
                >
                  删除用例
                </button>
                <button
                  type="button"
                  className="btn sm"
                  onClick={openEditCase}
                  disabled={!projectReady || !currentVersion || detailLoading || saving}
                  title={
                    currentVersion ? '编辑当前 Spec 并追加新版本' : '用例详情尚未加载完成，暂不可编辑'
                  }
                >
                  编辑 Spec
                </button>
                <button
                  type="button"
                  className="btn sm"
                  onClick={handleViewReport}
                  disabled={!projectReady}
                  title="打开当前项目报告页（可在报告页选择该用例最近的任务 / 运行）"
                >
                  查看报告
                </button>
                <button
                  type="button"
                  className="btn sm primary"
                  onClick={() => void handleRunCase()}
                  disabled={!projectReady || runBusyKey !== null || !selectedCaseId}
                  title={projectReady ? '以 case_ids 提交 POST /api/runs' : '请先选择项目'}
                >
                  {runBusyKey === `case:${selectedCaseId ?? ''}` ? '提交中…' : '运行该用例'}
                </button>
              </div>
            </div>
            <div className="card-b drawer-body">
              {activeCase && verdictOf(activeCase).hint ? (
                <div className="callout lib-verdict-hint">
                  <span className="k">执行异常</span>
                  <span>{verdictOf(activeCase).hint}</span>
                </div>
              ) : null}
              <div className="tabs" role="tablist" aria-label="用例详情标签">
                {CASE_TABS.map((tab) => (
                  <button
                    key={tab.key}
                    type="button"
                    role="tab"
                    id={`case-tab-${tab.key}`}
                    aria-selected={caseTab === tab.key}
                    aria-controls="case-pane"
                    className={`tab${caseTab === tab.key ? ' on' : ''}`}
                    onClick={() => setCaseTab(tab.key)}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
              <div className="tabpane on" role="tabpanel" id="case-pane" aria-labelledby={`case-tab-${caseTab}`}>
                {detailLoading && !activeDetail ? (
                  <div className="lib-empty lib-loading">加载用例详情…</div>
                ) : detailError && !activeDetail ? (
                  <div className="lib-error" role="alert">
                    <div>{detailError}</div>
                    <button type="button" className="btn sm ghost lib-empty-btn" onClick={() => setDetailReload((value) => value + 1)}>
                      重试
                    </button>
                  </div>
                ) : activeDetail && currentVersion ? (
                  caseTab === 'spec' ? (
                    <SpecTab spec={currentVersion.spec} item={activeDetail.detail.case} />
                  ) : caseTab === 'locators' ? (
                    <LocatorsTab spec={currentVersion.spec} />
                  ) : caseTab === 'diff' ? (
                    <DiffTab
                      versions={versionsAsc}
                      fromVersion={diffFrom}
                      toVersion={diffTo}
                      changes={diffChanges}
                      onFromChange={setDiffFrom}
                      onToChange={setDiffTo}
                    />
                  ) : (
                    <TraceTab
                      spec={currentVersion.spec}
                      version={currentVersion}
                      entity={activeDetail.detail.case}
                      references={activeDetail.references.sets}
                      onOpenSet={handleOpenReferencedSet}
                    />
                  )
                ) : (
                  <div className="lib-empty">{activeDetail ? '该用例暂无版本数据。' : '未找到用例详情。'}</div>
                )}
              </div>
            </div>
          </aside>
        </div>
      ) : null}

      {caseModal ? (
        <CaseEditorModal
          key={
            caseModal.mode === 'edit'
              ? `edit-${caseModal.caseId}-${caseModal.expectedVersion}`
              : 'create'
          }
          mode={caseModal.mode}
          initial={caseModal.mode === 'edit' ? caseModal.spec : null}
          saving={saving}
          error={modalError}
          onClearError={() => setModalError(null)}
          onCancel={handleCloseCaseModal}
          onSubmit={(draft) => {
            void handleSubmitCase(draft)
          }}
        />
      ) : null}

      {modal === 'newSet' ? (
        <NewSetModal
          cases={caseList}
          saving={saving}
          error={modalError}
          onClearError={() => setModalError(null)}
          onCancel={requestCloseModal}
          onSubmit={(input) => {
            void handleCreateSet(input)
          }}
        />
      ) : null}

      {modal === 'editSet' && selectedSet ? (
        <ModalShell
          title="编辑测试集"
          onClose={requestCloseModal}
          footer={
            <>
              <button type="button" className="btn sm ghost" onClick={requestCloseModal} disabled={saving}>
                取消
              </button>
              <button type="button" className="btn sm primary" onClick={() => void handleSaveSet('settings')} disabled={saving}>
                {saving ? '保存中…' : '保存设置'}
              </button>
            </>
          }
        >
          <div className="callout">
            <span className="k">说明</span>
            <span>
              {selectedSet.kind === 'dynamic'
                ? '修改测试集名称、说明、状态与规则；不改成员引用，也不影响历史运行清单。'
                : '修改测试集名称、说明与状态；成员引用请在「编辑成员」中调整，不影响历史运行清单。'}
            </span>
          </div>
          <div className="field-label">名称 *</div>
          <input
            className="inp"
            value={draftName}
            maxLength={80}
            aria-label="测试集名称"
            onChange={(event) => {
              setModalError(null)
              setDraftName(event.target.value)
            }}
          />
          <div className="form-grid">
            <div>
              <div className="field-label">类型（只读）</div>
              <input className="inp" value={TEST_SET_KIND_LABEL[selectedSet.kind] ?? selectedSet.kind} readOnly aria-label="测试集类型" />
            </div>
            <div>
              <div className="field-label">状态</div>
              <select
                className="inp"
                value={draftStatus}
                aria-label="测试集状态"
                onChange={(event) => {
                  setModalError(null)
                  setDraftStatus(event.target.value as TestSetStatus)
                }}
              >
                {TEST_SET_STATUSES.map((status) => (
                  <option key={status} value={status}>
                    {TEST_SET_STATUS_LABEL[status] ?? status}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className="field-label">说明（用途 / 运行时机）</div>
          <input
            className="inp"
            value={draftDescription}
            maxLength={500}
            placeholder="例如：优惠券与结算金额相关用例，发布前必跑"
            aria-label="测试集说明"
            onChange={(event) => {
              setModalError(null)
              setDraftDescription(event.target.value)
            }}
          />
          {selectedSet.kind === 'dynamic' ? (
            <>
              <div className="field-label">规则表达式（JSON；运行时求值）</div>
              <textarea
                className="inp lib-code lib-rule-textarea"
                rows={7}
                spellCheck={false}
                value={draftRuleText}
                aria-label="规则表达式"
                onChange={(event) => {
                  setModalError(null)
                  setDraftRuleText(event.target.value)
                }}
              />
              {draftRuleCheck ? (
                draftRuleCheck.ok ? (
                  <div className="lib-rule-feedback ok">规则校验通过；保存后按当前用例自动求值。</div>
                ) : (
                  <div className="lib-rule-feedback bad">{draftRuleCheck.message}</div>
                )
              ) : null}
              {draftRuleCheck?.ok ? (
                <div className="lib-rule-preview">
                  <div className="field-label">规则结构预览（递归 filter / ref / union / diff）</div>
                  <RuleTreeView rule={draftRuleCheck.rule} />
                </div>
              ) : null}
              <p className="lib-note">运行时求值：用例新增或状态变化后自动进 / 出集合，不需要手工维护成员。</p>
            </>
          ) : null}
          {modalError ? (
            <div className="lib-modal-error" role="alert">
              {modalError}
            </div>
          ) : null}
        </ModalShell>
      ) : null}

      {modal === 'members' && selectedSet && selectedSet.kind === 'static' ? (
        <ModalShell
          title="编辑成员"
          onClose={requestCloseModal}
          footer={
            <>
              <span className="lib-note">
                已选 {draftRefs.length} / 可选用例 {caseList.length} 条
              </span>
              <button type="button" className="btn sm ghost" onClick={requestCloseModal} disabled={saving}>
                取消
              </button>
              <button type="button" className="btn sm primary" onClick={() => void handleSaveSet('members')} disabled={saving}>
                {saving ? '保存中…' : '保存成员'}
              </button>
            </>
          }
        >
          <div className="callout">
            <span className="k">说明</span>
            <span>勾选 = 加入测试集，取消勾选 = 从测试集移除；只改引用，不删除用例本身，不改历史运行清单。</span>
          </div>
          <div className="lib-member-actions">
            <button type="button" className="btn sm ghost" onClick={selectAllDraftRefs}>
              全选用例
            </button>
            <button type="button" className="btn sm ghost" onClick={clearDraftRefs}>
              清空选择
            </button>
          </div>
          <p className="lib-note">需要新用例时，请先在页面右上角「＋ 新建用例」，再回到此处勾选加入当前集合。</p>
          {caseList.length > 0 ? (
            <div className="chk-list">
              {caseList.map((item) => (
                <ChkRow
                  key={item.id}
                  checked={draftRefs.includes(item.id)}
                  onChange={() => toggleDraftRef(item.id)}
                  sub={`${item.priority} · ${item.status}`}
                >
                  <span className="mono">{item.id}</span>
                  <span>{item.title}</span>
                </ChkRow>
              ))}
            </div>
          ) : (
            <div className="lib-empty lib-empty-inline">暂无可选用的用例数据。</div>
          )}
          {modalError ? (
            <div className="lib-modal-error" role="alert">
              {modalError}
            </div>
          ) : null}
        </ModalShell>
      ) : null}

      {modal === 'baseline' && selectedSet ? (
        <ModalShell
          title="基线清单与差异"
          onClose={requestCloseModal}
          footer={
            <button type="button" className="btn sm ghost" onClick={requestCloseModal}>
              关闭
            </button>
          }
        >
          {selectedNode?.baseline ? (
            <>
              <div className="lib-baseline-head">
                <div>
                  <div className="lib-baseline-name">{selectedNode.baseline.baseline.name}</div>
                  <div className="lib-sub mono">
                    {selectedNode.baseline.baseline.id} · 清单 {selectedNode.baseline.manifest.id} ·{' '}
                    {formatStamp(selectedNode.baseline.manifest.created_at ?? selectedNode.baseline.baseline.created_at)}
                  </div>
                </div>
              </div>
              {selectedNode.baseline.baseline.note ? (
                <p className="lib-note">{selectedNode.baseline.baseline.note}</p>
              ) : null}
              <div className="field-label">基线清单（钉住的用例版本）</div>
              <div className="lib-table-wrap">
                <table className="tbl lib-baseline-table">
                  <thead>
                    <tr>
                      <th>编号</th>
                      <th>版本</th>
                      <th>优先级</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selectedNode.baseline.manifest.entries.map((entry) => (
                      <tr key={entry.case_id}>
                        <td className="mono">{entry.case_id}</td>
                        <td className="mono">v{entry.case_version}</td>
                        <td>{entry.priority ?? '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="field-label">当前集合 vs 基线清单</div>
              <DiffChips diff={selectedNode.baseline.diff} />
              <BaselineDiffDetails diff={selectedNode.baseline.diff} />
              <p className="lib-note">
                基线是集合成员与版本的快照；当前差异 = 集合当前求值 vs 基线清单。当前接口不支持集合基线查询，这里仅展示真实接口返回的基线数据。
              </p>
            </>
          ) : (
            <div className="lib-empty">
              未建立基线：当前接口不支持集合基线（只有按运行清单 / 运行查询基线差异的接口）。
            </div>
          )}
        </ModalShell>
      ) : null}
    </div>
  )
}
