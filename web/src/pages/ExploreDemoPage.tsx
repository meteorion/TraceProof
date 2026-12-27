/**
 * UI 自动化演示（browser-use 真实模型驱动 demo SUT）。
 * 启动一次有界探索：默认弹出可见浏览器窗口实时操作；本页轮询步骤、最终结果与截图。
 */
import { useEffect, useMemo, useState } from 'react'

import { errorMessage } from '../api/client'
import {
  getExploreDemoModel,
  getExploreDemoRun,
  listExploreDemoRuns,
  startExploreDemoRun,
  type ExploreDemoModel,
  type ExploreDemoRun,
  type ExploreResultScreenshot,
  type ExploreRunStatus,
} from '../api/exploreDemo'
import '../styles/exploreDemo.css'

const STATUS_LABEL: Record<ExploreRunStatus, string> = {
  running: '探索中',
  succeeded: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

function statusBadge(status: ExploreRunStatus): string {
  if (status === 'succeeded') return 'b-pass'
  if (status === 'failed') return 'b-fail'
  if (status === 'cancelled') return 'b-blocked'
  return 'b-info'
}

function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(
    date.getMinutes(),
  )}:${pad(date.getSeconds())}`
}

function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return '0.0s'
  if (ms < 1000) return `${Math.round(ms)}ms`
  const seconds = ms / 1000
  if (seconds < 60) return `${seconds.toFixed(1)}s`
  const minutes = Math.floor(seconds / 60)
  return `${minutes}m ${(seconds % 60).toFixed(0)}s`
}

function formatBytes(size: number | undefined): string {
  if (!size) return '—'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(2)} MB`
}

function ScreenshotCard({ shot, index }: { shot: ExploreResultScreenshot; index: number }) {
  const url = shot.url
  if (!url) return null
  return (
    <a
      className="ed-shot"
      href={url}
      target="_blank"
      rel="noreferrer"
      title="点击查看原始截图"
    >
      <img src={url} alt={`探索截图 ${shot.step ?? index + 1}`} loading="lazy" />
      <div className="ed-shot-meta">
        <span className="badge b-plain mono">step {shot.step ?? index + 1}</span>
        <span className="mono">{formatBytes(shot.size_bytes)}</span>
      </div>
    </a>
  )
}

export function ExploreDemoPage() {
  const [model, setModel] = useState<ExploreDemoModel | null>(null)
  const [defaultTask, setDefaultTask] = useState('')
  const [allowedDomains, setAllowedDomains] = useState<string[]>([])
  const [modelError, setModelError] = useState<string | null>(null)

  const [task, setTask] = useState('')
  const [targetUrl, setTargetUrl] = useState('')
  const [maxSteps, setMaxSteps] = useState(16)
  const [timeBudget, setTimeBudget] = useState(300)
  const [headless, setHeadless] = useState(false)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  const [current, setCurrent] = useState<ExploreDemoRun | null>(null)
  const [history, setHistory] = useState<ExploreDemoRun[]>([])
  const [historyError, setHistoryError] = useState<string | null>(null)
  const [now, setNow] = useState(() => Date.now())

  // 初始加载：模型信息 + 最近运行（有历史时默认展示最近一条）。
  useEffect(() => {
    const controller = new AbortController()
    getExploreDemoModel(controller.signal)
      .then(response => {
        setModel(response.model)
        setDefaultTask(response.default_task)
        setAllowedDomains(response.allowed_domains ?? [])
        setModelError(null)
      })
      .catch(error => {
        if (!controller.signal.aborted) setModelError(errorMessage(error))
      })
    listExploreDemoRuns(20, controller.signal)
      .then(response => {
        setHistory(response.runs)
        setHistoryError(null)
        setCurrent(prev => prev ?? response.runs[0] ?? null)
      })
      .catch(error => {
        if (!controller.signal.aborted) setHistoryError(errorMessage(error))
      })
    return () => controller.abort()
  }, [])

  // 运行中轮询结果（每秒）；完成即停止。
  useEffect(() => {
    if (!current || current.status !== 'running') return
    const runId = current.run_id
    let cancelled = false
    let timer: number | undefined

    const poll = async (): Promise<void> => {
      try {
        const next = await getExploreDemoRun(runId)
        if (cancelled) return
        setCurrent(prev => (prev?.run_id === runId ? next : prev))
        setHistory(prev => {
          const exists = prev.some(item => item.run_id === runId)
          return exists
            ? prev.map(item => (item.run_id === runId ? next : item))
            : [next, ...prev].slice(0, 20)
        })
        if (next.status === 'running') {
          timer = window.setTimeout(() => void poll(), 1000)
        }
      } catch (error) {
        if (!cancelled) {
          setActionError(errorMessage(error))
          timer = window.setTimeout(() => void poll(), 2000)
        }
      }
    }

    timer = window.setTimeout(() => void poll(), 800)
    return () => {
      cancelled = true
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [current?.run_id, current?.status])

  // 运行中计时。
  useEffect(() => {
    if (!current || current.status !== 'running') return
    const timer = window.setInterval(() => setNow(Date.now()), 500)
    return () => window.clearInterval(timer)
  }, [current?.run_id, current?.status])

  const elapsedMs = useMemo(() => {
    if (!current) return 0
    if (current.status === 'running') {
      const start = new Date(current.created_at).getTime()
      return Number.isNaN(start) ? 0 : Math.max(0, now - start)
    }
    return current.result?.duration_ms ?? 0
  }, [current, now])

  const result = current?.result ?? null
  const running = current?.status === 'running'
  const modelReady = model?.configured === true
  const blocked = running || submitting || !modelReady

  const handleStart = async (): Promise<void> => {
    if (blocked) return
    setSubmitting(true)
    setActionError(null)
    try {
      const created = await startExploreDemoRun({
        task: task.trim() || null,
        target_url: targetUrl.trim() || null,
        max_steps: maxSteps,
        time_budget_s: timeBudget,
        headless,
      })
      setCurrent(created)
      setHistory(prev => [created, ...prev.filter(item => item.run_id !== created.run_id)].slice(0, 20))
      setNow(Date.now())
    } catch (error) {
      setActionError(errorMessage(error))
    } finally {
      setSubmitting(false)
    }
  }

  const selectRun = (run: ExploreDemoRun): void => {
    if (run.status === 'running' && current?.run_id !== run.run_id) {
      setActionError('已有探索演示正在运行，请等待当前运行结束后再查看其他记录。')
      return
    }
    setActionError(null)
    setCurrent(run)
  }

  return (
    <div className="explore-demo-page">
      <div className="page-head">
        <div>
          <h1 className="page-title">UI 自动化</h1>
          <p className="page-sub">
            browser-use 驱动真实浏览器操作 demo SUT（下单 / 优惠券 / 支付），逐步记录动作、最终结果与截图。
          </p>
        </div>
        <div className="head-actions">
          <span className="badge b-brand">真实模型</span>
          {model ? (
            <span className="badge b-plain mono" title={model.base_url}>
              {model.model}
            </span>
          ) : null}
        </div>
      </div>

      {modelError ? (
        <div className="ed-alert" role="alert">
          <span className="badge b-fail">模型信息不可用</span>
          <span>{modelError}</span>
        </div>
      ) : null}
      {model && !model.configured ? (
        <div className="ed-alert" role="alert">
          <span className="badge b-fail">模型未配置</span>
          <span>
            请为控制进程设置 <code>{model.base_url ? 'AI_DASHSCOPE_API_KEY' : '模型密钥'}</code>{' '}
            环境变量并重启服务后再启动探索。
          </span>
        </div>
      ) : null}
      {historyError ? (
        <div className="ed-alert" role="status">
          <span className="badge b-cv">历史加载失败</span>
          <span>{historyError}</span>
        </div>
      ) : null}

      <div className="ed-layout">
        <div className="ed-main">
          {/* 启动表单 */}
          <section className="card" aria-labelledby="ed-launch-title">
            <div className="card-h">
              <h2 className="card-title" id="ed-launch-title">
                启动一次 UI 自动化探索
              </h2>
              <span className="card-sub">
                有界执行：步数 / 时间预算 + demo SUT
                {allowedDomains.length > 0 ? ` + 白名单（${allowedDomains.join('、')}）` : ''}
              </span>
              <div className="more">
                {headless ? (
                  <span className="badge b-plain">无头模式（无可见窗口）</span>
                ) : (
                  <span className="badge b-pass">可见浏览器（演示）</span>
                )}
              </div>
            </div>
            <div className="card-b">
              <div className="ed-form">
                <label className="ed-field" htmlFor="ed-task">
                  <span className="ed-label">任务说明</span>
                  <textarea
                    id="ed-task"
                    className="ed-textarea"
                    rows={3}
                    value={task}
                    disabled={running || submitting}
                    placeholder={defaultTask || '留空使用内置 CUT30 下单任务'}
                    onChange={event => setTask(event.target.value)}
                  />
                </label>
                <div className="ed-form-row">
                  <label className="ed-field" htmlFor="ed-target">
                    <span className="ed-label">入口地址（可选）</span>
                    <input
                      id="ed-target"
                      className="ed-input mono"
                      type="text"
                      value={targetUrl}
                      disabled={running || submitting}
                      placeholder={
                        allowedDomains.length > 0
                          ? `留空 = runner.demo_base_url/login；也可填 ${allowedDomains.join(' / ')}`
                          : '留空 = runner.demo_base_url/login'
                      }
                      onChange={event => setTargetUrl(event.target.value)}
                    />
                  </label>
                  <label className="ed-check" htmlFor="ed-headless">
                    <input
                      id="ed-headless"
                      type="checkbox"
                      checked={headless}
                      disabled={running || submitting}
                      onChange={event => setHeadless(event.target.checked)}
                    />
                    <span>
                      无头模式
                      <small>取消勾选会在本机弹出真实浏览器窗口，实时观看操作</small>
                    </span>
                  </label>
                </div>

                <details
                  className="ed-advanced"
                  open={showAdvanced}
                  onToggle={event => setShowAdvanced((event.target as HTMLDetailsElement).open)}
                >
                  <summary>高级选项（步数与时间预算）</summary>
                  <div className="ed-form-row">
                    <label className="ed-field" htmlFor="ed-steps">
                      <span className="ed-label">最大步数</span>
                      <input
                        id="ed-steps"
                        className="ed-input"
                        type="number"
                        min={1}
                        max={50}
                        value={maxSteps}
                        disabled={running || submitting}
                        onChange={event => setMaxSteps(Math.max(1, Math.min(50, Number(event.target.value) || 16)))}
                      />
                    </label>
                    <label className="ed-field" htmlFor="ed-budget">
                      <span className="ed-label">时间预算（秒）</span>
                      <input
                        id="ed-budget"
                        className="ed-input"
                        type="number"
                        min={30}
                        max={900}
                        value={timeBudget}
                        disabled={running || submitting}
                        onChange={event =>
                          setTimeBudget(Math.max(30, Math.min(900, Number(event.target.value) || 300)))
                        }
                      />
                    </label>
                  </div>
                </details>

                {actionError ? (
                  <div className="ed-alert" role="alert">
                    <span className="badge b-fail">操作失败</span>
                    <span>{actionError}</span>
                  </div>
                ) : null}

                <div className="ed-actions">
                  <button
                    type="button"
                    className="btn primary"
                    disabled={blocked}
                    onClick={() => void handleStart()}
                  >
                    {submitting ? '正在启动…' : running ? '探索进行中…' : '启动 UI 自动化探索'}
                  </button>
                  {defaultTask ? (
                    <button
                      type="button"
                      className="btn"
                      disabled={running || submitting}
                      onClick={() => setTask(defaultTask)}
                    >
                      填入默认下单任务
                    </button>
                  ) : null}
                  {task ? (
                    <button
                      type="button"
                      className="btn"
                      disabled={running || submitting}
                      onClick={() => setTask('')}
                    >
                      清空任务
                    </button>
                  ) : null}
                  <span className="ed-hint">
                    {headless
                      ? '无头运行完成后在本页查看步骤与截图。'
                      : '启动后请切换到弹出的浏览器窗口观看自动操作。'}
                  </span>
                </div>
              </div>
            </div>
          </section>

          {/* 运行状态 / 结果 */}
          <section className="card ed-run-card" aria-labelledby="ed-run-title">
            <div className="card-h">
              <h2 className="card-title" id="ed-run-title">
                运行状态与结果
              </h2>
              {current ? (
                <>
                  <span className="card-sub mono">{current.run_id}</span>
                  <div className="more">
                    <span className={`badge ${statusBadge(current.status)}`}>
                      {running ? <span className="ed-pulse" aria-hidden="true" /> : null}
                      {STATUS_LABEL[current.status]}
                    </span>
                    <span className="badge b-plain mono">
                      {formatDuration(elapsedMs)}
                    </span>
                  </div>
                </>
              ) : (
                <span className="card-sub">暂无运行</span>
              )}
            </div>
            <div className="card-b">
              {!current ? (
                <div className="ed-empty">
                  <div className="ed-empty-icon" aria-hidden="true">
                    ▶
                  </div>
                  <div className="ed-empty-title">还没有 UI 自动化演示记录</div>
                  <p className="ed-empty-text">
                    点击上方「启动 UI 自动化探索」：模型将驱动浏览器依次登录、加购、使用 CUT30
                    优惠券、下单并支付，完成后这里展示每一步动作、最终结论与截图。
                  </p>
                </div>
              ) : (
                <>
                  {running ? (
                    <div className="ed-banner running" role="status">
                      <span className="ed-spinner" aria-hidden="true" />
                      <div>
                        <div className="ed-banner-title">浏览器正在执行探索任务…</div>
                        <p className="ed-banner-text">
                          {headless || current.plan.headless
                            ? '无头模式运行中，页面每秒刷新状态。'
                            : '已弹出真实浏览器窗口，请观看自动操作；完成后步骤与截图会显示在下方。'}
                          目标：<code>{current.plan.target_url}</code>
                        </p>
                      </div>
                    </div>
                  ) : null}

                  {current.status === 'failed' ? (
                    <div className="ed-banner failed" role="alert">
                      <div>
                        <div className="ed-banner-title">本次探索未成功完成</div>
                        <p className="ed-banner-text">
                          {current.error || result?.reason || '未知原因'}
                        </p>
                        {result?.final_result ? (
                          <p className="ed-banner-text">
                            已记录的最终输出：<code>{result.final_result}</code>
                          </p>
                        ) : null}
                      </div>
                    </div>
                  ) : null}

                  {result?.final_result ? (
                    <div className="ed-final">
                      <div className="ed-final-label">最终结果</div>
                      <div className="ed-final-text">{result.final_result}</div>
                    </div>
                  ) : null}

                  {result ? (
                    <div className="ed-stats">
                      <div className="ed-stat">
                        <span className="ed-stat-label">动作步骤</span>
                        <span className="ed-stat-value">{result.step_count}</span>
                      </div>
                      <div className="ed-stat">
                        <span className="ed-stat-label">截图证据</span>
                        <span className="ed-stat-value">{result.screenshots.length}</span>
                      </div>
                      <div className="ed-stat">
                        <span className="ed-stat-label">访问页面</span>
                        <span className="ed-stat-value">{result.visited_urls.length}</span>
                      </div>
                      <div className="ed-stat">
                        <span className="ed-stat-label">网络请求</span>
                        <span className="ed-stat-value">{result.network_count}</span>
                      </div>
                      <div className="ed-stat">
                        <span className="ed-stat-label">驱动耗时</span>
                        <span className="ed-stat-value">{formatDuration(result.duration_ms)}</span>
                      </div>
                    </div>
                  ) : null}

                  {result && result.steps.length > 0 ? (
                    <div className="ed-section">
                      <h3 className="ed-section-title">执行步骤</h3>
                      <div className="ed-tbl-wrap">
                        <table className="ed-tbl">
                          <thead>
                            <tr>
                              <th>#</th>
                              <th>动作</th>
                              <th>页面</th>
                              <th>状态</th>
                              <th>说明</th>
                            </tr>
                          </thead>
                          <tbody>
                            {result.steps.map(step => (
                              <tr key={step.index}>
                                <td className="mono">{step.index}</td>
                                <td className="ed-step-action">{step.action}</td>
                                <td className="mono ed-step-url">{step.url || '—'}</td>
                                <td>
                                  <span
                                    className={`badge ${
                                      step.status === 'ok'
                                        ? 'b-pass'
                                        : step.status === 'failed'
                                          ? 'b-fail'
                                          : 'b-plain'
                                    }`}
                                  >
                                    {step.status}
                                  </span>
                                </td>
                                <td className="ed-step-notes">{step.notes || '—'}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  ) : null}

                  {result && result.screenshots.length > 0 ? (
                    <div className="ed-section">
                      <h3 className="ed-section-title">
                        截图证据 <span className="ed-count">{result.screenshots.length} 张</span>
                      </h3>
                      <div className="ed-shots">
                        {result.screenshots.map((shot, index) => (
                          <ScreenshotCard key={shot.name} shot={shot} index={index} />
                        ))}
                      </div>
                    </div>
                  ) : null}

                  {result && result.visited_urls.length > 0 ? (
                    <details className="ed-details">
                      <summary>访问过的页面（{result.visited_urls.length}）</summary>
                      <ul className="ed-url-list mono">
                        {result.visited_urls.map(url => (
                          <li key={url}>{url}</li>
                        ))}
                      </ul>
                    </details>
                  ) : null}

                  <details className="ed-details">
                    <summary>任务与计划</summary>
                    <div className="ed-plan">
                      <div>
                        <span className="ed-label">任务说明</span>
                        <p>{current.plan.task}</p>
                      </div>
                      <div className="ed-plan-meta mono">
                        <span>target: {current.plan.target_url}</span>
                        <span>max_steps: {current.plan.max_steps}</span>
                        <span>time_budget_s: {current.plan.time_budget_s}</span>
                        <span>headless: {String(current.plan.headless)}</span>
                        <span>created_at: {formatDateTime(current.created_at)}</span>
                        {current.finished_at ? (
                          <span>finished_at: {formatDateTime(current.finished_at)}</span>
                        ) : null}
                      </div>
                    </div>
                  </details>
                </>
              )}
            </div>
          </section>
        </div>

        <aside className="ed-side">
          <section className="card">
            <div className="card-h">
              <h2 className="card-title">模型与运行环境</h2>
              <div className="more">
                <span className={`badge ${modelReady ? 'b-pass' : 'b-cv'}`}>
                  {model ? (modelReady ? '已配置' : '未配置') : '加载中'}
                </span>
              </div>
            </div>
            <div className="card-b">
              {model ? (
                <dl className="ed-kv">
                  <dt>模型</dt>
                  <dd className="mono">{model.model}</dd>
                  <dt>Provider</dt>
                  <dd className="mono">{model.provider}</dd>
                  <dt>Base URL</dt>
                  <dd className="mono ed-break">{model.base_url}</dd>
                  <dt>密钥来源</dt>
                  <dd className="mono">{model.key_source === 'env' ? '环境变量' : model.key_source}</dd>
                  <dt>引擎</dt>
                  <dd>browser-use（真实 Chromium）</dd>
                </dl>
              ) : (
                <p className="ed-muted">正在读取模型配置…</p>
              )}
              <p className="ed-note">
                演示入口仅允许 demo SUT 同源地址
                {allowedDomains.length > 0
                  ? ` 或白名单域名（${allowedDomains.join('、')}，含子域）`
                  : ''}
                ；模型密钥由控制进程环境变量提供，本页不回显、不保存
                密钥内容。
              </p>
            </div>
          </section>

          <section className="card">
            <div className="card-h">
              <h2 className="card-title">最近运行</h2>
              <span className="card-sub">{history.length} 条</span>
            </div>
            <div className="card-b flush">
              {history.length === 0 ? (
                <div className="ed-history-empty">暂无历史运行</div>
              ) : (
                <ul className="ed-history">
                  {history.map(run => (
                    <li key={run.run_id}>
                      <button
                        type="button"
                        className={`ed-history-item${
                          current?.run_id === run.run_id ? ' active' : ''
                        }`}
                        onClick={() => selectRun(run)}
                      >
                        <span className="ed-history-top">
                          <span className="mono">{run.run_id}</span>
                          <span className={`badge ${statusBadge(run.status)}`}>
                            {STATUS_LABEL[run.status]}
                          </span>
                        </span>
                        <span className="ed-history-sub">
                          {formatDateTime(run.created_at)}
                          {run.result ? ` · ${run.result.step_count} 步 · ${run.result.screenshots.length} 图` : ''}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>
        </aside>
      </div>
    </div>
  )
}
