/**
 * 工作台任务详情面板（B3）：阶段进度、探索轨迹、AI 预审说明、编译产物元数据。
 *
 * 只渲染 GET /api/tasks/{task_id} 真实返回的数据：
 * - explore 阶段没有输出时不伪造步骤 / 截图；截图只展示元数据，不渲染图片（无 artifact-bytes 接口）。
 * - pre_review（AI 预审）是 P1，未接入执行器，仅给出诚实说明，不伪造评分 / 结论。
 * - 编译 / dry-run 只展示 artifacts 元数据与路径，不冒充源码预览。
 */
import type {
  CompileResponse,
  DryRunResponse,
  JsonRecord,
  TaskArtifactOut,
  TaskDetail,
  TaskStageOut,
} from '../api/generation'

function display(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

function fmtTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function shortHash(value: string | null | undefined, length = 12): string {
  if (!value) return '—'
  return value.length <= length ? value : `${value.slice(0, length)}…`
}

function stageStatusBadge(status: string): string {
  switch (status) {
    case 'done':
      return 'b-pass'
    case 'failed':
    case 'cancelled':
      return 'b-fail'
    case 'running':
      return 'b-info'
    case 'waiting_human':
      return 'b-cv'
    default:
      return 'b-draft'
  }
}

export interface ExploreStepView {
  index: number
  action: string
  url: string
  status: string
  notes: string
}

export interface ExploreShotView {
  name: string
  file: string
  step: number | null
  sizeBytes: number | null
  mediaType: string
}

function parseExploreSteps(output: JsonRecord): ExploreStepView[] {
  const raw = output.steps
  if (!Array.isArray(raw)) return []
  const steps: ExploreStepView[] = []
  raw.forEach((item, position) => {
    if (!item || typeof item !== 'object') return
    const record = item as JsonRecord
    const index =
      typeof record.index === 'number' && Number.isFinite(record.index) ? record.index : position + 1
    steps.push({
      index,
      action: display(record.action),
      url: display(record.url),
      status: display(record.status),
      notes: display(record.notes),
    })
  })
  return steps
}

function parseExploreShots(output: JsonRecord): ExploreShotView[] {
  const raw = output.screenshots
  if (!Array.isArray(raw)) return []
  const shots: ExploreShotView[] = []
  raw.forEach((item) => {
    if (!item || typeof item !== 'object') return
    const record = item as JsonRecord
    shots.push({
      name: display(record.name),
      file: display(record.file),
      step: typeof record.step === 'number' && Number.isFinite(record.step) ? record.step : null,
      sizeBytes:
        typeof record.size_bytes === 'number' && Number.isFinite(record.size_bytes)
          ? record.size_bytes
          : null,
      mediaType: display(record.media_type),
    })
  })
  return shots
}

/** 阶段进度：来自任务详情的 stages（intake / explore / pre_review / review / compile / dry_run / commit）。 */
export function TaskStagePanel({ detail }: { detail: TaskDetail }) {
  const stages: TaskStageOut[] = [...(detail.stages ?? [])].sort((a, b) => a.seq - b.seq)
  return (
    <div className="wb-detail-panel" aria-labelledby="wb-stages-title">
      <div className="wb-detail-head">
        <h3 className="wb-detail-title" id="wb-stages-title">
          阶段进度
        </h3>
        <span className="tagx">task detail · stages</span>
      </div>
      {stages.length === 0 ? (
        <div className="wb-empty">任务详情没有返回 stages。</div>
      ) : (
        <div className="wb-stage-list" role="list" aria-label="任务阶段">
          {stages.map((stage) => (
            <div className="wb-stage-item" role="listitem" key={stage.id}>
              <div className="wb-stage-head">
                <span className="wb-stage-seq">{stage.seq + 1}</span>
                <span className="wb-stage-name">{stage.name}</span>
                <span className="tagx mono">{stage.key}</span>
                <span className={`badge ${stageStatusBadge(stage.status)}`}>{stage.status}</span>
              </div>
              <div className="wb-stage-meta">
                <span>executor {stage.executor ?? '—'}</span>
                <span>attempt {stage.attempt}</span>
                <span>started {fmtTime(stage.started_at)}</span>
                <span>ended {fmtTime(stage.ended_at)}</span>
                {Object.keys(stage.output ?? {}).length > 0 && (
                  <span>output keys: {Object.keys(stage.output).join(', ')}</span>
                )}
              </div>
              {stage.error && (
                <div className="wb-feedback fail" role="alert">
                  <span className="wb-feedback-mark" aria-hidden="true">
                    ×
                  </span>
                  <div className="wb-feedback-main">
                    <div className="wb-feedback-title">
                      {stage.error.code}：{stage.error.message}
                    </div>
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

/** AI 预审（pre_review）：P1，未接入执行器，不伪造评分 / 结论。 */
export function AiPreReviewPanel({ detail }: { detail: TaskDetail }) {
  const stage = detail.stages.find((item) => item.key === 'pre_review') ?? null
  const outputKeys = stage ? Object.keys(stage.output ?? {}) : []
  return (
    <div className="wb-detail-panel" aria-labelledby="wb-pre-review-title">
      <div className="wb-detail-head">
        <h3 className="wb-detail-title" id="wb-pre-review-title">
          AI 预审
        </h3>
        <span className="badge b-cv">P1 · 未接入</span>
      </div>
      <div className="wb-notice" role="note">
        AI 预审是 Phase 1 规划项：当前后端 <span className="mono">pre_review</span> 阶段没有真实执行器与输出，本页不展示预审评分、结论或建议，也不会用占位数据代替。真实的用例评审、编译与 dry-run
        校验在各自接口中独立展示。
      </div>
      <div className="wb-hint">
        pre_review 阶段：
        {stage ? `${stage.status}（executor ${stage.executor ?? '—'}）` : '任务详情未返回该阶段'}
        {outputKeys.length > 0 ? ` · output keys: ${outputKeys.join(', ')}` : ' · 无输出'}
      </div>
    </div>
  )
}

/** 探索轨迹：只渲染 explore 阶段真实输出的 steps / notes / 截图元数据。 */
export function ExploreTrajectoryPanel({ detail }: { detail: TaskDetail }) {
  const stage = detail.stages.find((item) => item.key === 'explore') ?? null
  const output = stage?.output ?? {}
  const steps = parseExploreSteps(output)
  const shots = parseExploreShots(output)
  const visited = Array.isArray(output.visited_urls)
    ? output.visited_urls.map((item) => display(item)).filter(Boolean)
    : []
  const artifacts = detail.artifacts.filter(
    (item) =>
      item.kind === 'explore' || item.kind === 'explore_result' || item.kind === 'screenshot',
  )

  const meta: Array<{ label: string; value: string }> = []
  if (stage) {
    meta.push({
      label: '阶段',
      value: `${stage.status}${stage.executor ? ` · ${stage.executor}` : ''}`,
    })
  }
  const outputFields: Array<[string, string]> = [
    ['探索状态', 'status'],
    ['driver', 'driver'],
    ['step_count', 'step_count'],
    ['duration_ms', 'duration_ms'],
    ['reason', 'reason'],
    ['final_result', 'final_result'],
  ]
  for (const [label, key] of outputFields) {
    const value = output[key]
    if (value !== undefined && value !== null && value !== '') {
      meta.push({ label, value: display(value) })
    }
  }

  return (
    <div className="wb-detail-panel" aria-labelledby="wb-explore-title">
      <div className="wb-detail-head">
        <h3 className="wb-detail-title" id="wb-explore-title">
          探索轨迹（explore）
        </h3>
        <span className="tagx">explore stage output</span>
      </div>
      {!stage ? (
        <div className="wb-empty">任务详情没有 explore 阶段（旧任务或阶段未初始化），暂无探索轨迹。</div>
      ) : (
        <>
          {meta.length > 0 && (
            <div className="wb-kv-row">
              {meta.map((item) => (
                <span className="tagx" key={item.label}>
                  {item.label} {item.value}
                </span>
              ))}
            </div>
          )}
          {stage.error && (
            <div className="wb-feedback fail" role="alert">
              <span className="wb-feedback-mark" aria-hidden="true">
                ×
              </span>
              <div className="wb-feedback-main">
                <div className="wb-feedback-title">
                  {stage.error.code}：{stage.error.message}
                </div>
              </div>
            </div>
          )}
          {steps.length > 0 ? (
            <ol className="wb-trail" aria-label="探索步骤">
              {steps.map((step, position) => (
                <li className="wb-trail-item" key={`${step.index}-${position}`}>
                  <span className="wb-trail-index">{step.index}</span>
                  <div className="wb-trail-body">
                    <div className="wb-trail-head">
                      <span className="wb-trail-action">{step.action || '（无 action）'}</span>
                      {step.status && <span className="badge b-draft">{step.status}</span>}
                    </div>
                    {step.url && <div className="wb-trail-url mono">{step.url}</div>}
                    {step.notes && <div className="wb-trail-notes">{step.notes}</div>}
                  </div>
                </li>
              ))}
            </ol>
          ) : (
            <div className="wb-empty">
              {Object.keys(output).length === 0
                ? `explore 阶段尚无输出（当前状态：${stage.status}）。等待真实探索执行后，这里会展示步骤、备注与截图元数据。`
                : 'explore 阶段输出中没有 steps 字段，暂无轨迹步骤。'}
            </div>
          )}
          {shots.length > 0 ? (
            <div>
              <div className="wb-label">截图元数据（{shots.length}）</div>
              <ul className="wb-shots">
                {shots.map((shot, position) => (
                  <li className="wb-shot" key={`${shot.file || shot.name || 'shot'}-${position}`}>
                    <span className="badge b-draft">step {shot.step ?? '—'}</span>
                    <span className="mono">{shot.name || shot.file || '（未命名）'}</span>
                    <span className="wb-hint">
                      {shot.mediaType || '类型未知'} ·{' '}
                      {shot.sizeBytes !== null ? `${shot.sizeBytes} bytes` : '大小未知'}
                    </span>
                    {shot.file && <span className="mono wb-small wb-shot-file">{shot.file}</span>}
                  </li>
                ))}
              </ul>
              <div className="wb-hint">仅展示截图元数据；当前没有 artifact-bytes 接口，因此不渲染缩略图或伪造图片。</div>
            </div>
          ) : (
            <div className="wb-hint">暂无截图元数据。</div>
          )}
          {visited.length > 0 && (
            <div>
              <div className="wb-label">访问过的 URL（{visited.length}）</div>
              <ul className="wb-url-list">
                {visited.map((url, position) => (
                  <li className="mono wb-small" key={`${url}-${position}`}>
                    {url}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {artifacts.length > 0 && (
            <div>
              <div className="wb-label">探索相关产物元数据（{artifacts.length}）</div>
              <ul className="wb-artifact-list">
                {artifacts.map((artifact) => (
                  <li className="wb-artifact" key={artifact.id}>
                    <div className="wb-kv-row">
                      <span className="badge b-draft">{artifact.kind}</span>
                      <span className="mono">{artifact.name}</span>
                      <span className="tagx">status {artifact.status}</span>
                      {artifact.sha256 && (
                        <span className="tagx mono" title={artifact.sha256}>
                          sha256 {shortHash(artifact.sha256)}
                        </span>
                      )}
                      <span className="tagx">created {fmtTime(artifact.created_at)}</span>
                    </div>
                    {Object.keys(artifact.meta ?? {}).length > 0 && (
                      <div className="wb-kv-row wb-meta-tags">
                        {Object.entries(artifact.meta).map(([key, value]) => (
                          <span className="tagx mono" key={key}>
                            {key} {display(value)}
                          </span>
                        ))}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </div>
  )
}

const COMPILE_META_KEYS = [
  'case_id',
  'version',
  'spec_hash',
  'spec_path',
  'test_path',
  'spec_sha256',
  'test_sha256',
  'dry_run_status',
  'passed',
  'flaky',
  'needs_revision',
  'attempts',
] as const

function artifactMetaTags(artifact: TaskArtifactOut): Array<{ label: string; value: string }> {
  const meta = artifact.meta ?? {}
  const tags: Array<{ label: string; value: string }> = []
  for (const key of COMPILE_META_KEYS) {
    const value = meta[key]
    if (value !== undefined && value !== null && value !== '') {
      tags.push({ label: key, value: display(value) })
    }
  }
  return tags
}

export interface CompileArtifactsPanelProps {
  detail: TaskDetail
  /** 步骤 4 当前选中版本的编译结果（来自 compile 接口，与任务 artifacts 分开显示）。 */
  currentCompile?: CompileResponse
  currentDryRun?: DryRunResponse
}

/** 编译 / dry-run 产物：真实 artifacts 元数据 + 步骤 4 已拿到的路径，不冒充源码预览。 */
export function CompileArtifactsPanel({
  detail,
  currentCompile,
  currentDryRun,
}: CompileArtifactsPanelProps) {
  const compiled = detail.artifacts.filter(
    (item) => item.kind === 'compile' || item.kind === 'dry_run',
  )
  const others = detail.artifacts.filter(
    (item) =>
      item.kind !== 'compile' &&
      item.kind !== 'dry_run' &&
      item.kind !== 'explore' &&
      item.kind !== 'explore_result' &&
      item.kind !== 'screenshot',
  )
  const hasLive = Boolean(currentCompile || currentDryRun)

  return (
    <div className="wb-detail-panel" aria-labelledby="wb-compile-artifacts-title">
      <div className="wb-detail-head">
        <h3 className="wb-detail-title" id="wb-compile-artifacts-title">
          编译产物与 dry-run 元数据
        </h3>
        <span className="tagx">artifacts metadata · 无源码内容</span>
      </div>
      {compiled.length === 0 ? (
        <div className="wb-empty">
          任务详情暂无 compile / dry_run 产物元数据（阶段尚未执行或尚未写入 artifacts）。这里只展示真实返回的元数据与路径，不伪造源码预览。
        </div>
      ) : (
        <ul className="wb-artifact-list">
          {compiled.map((artifact) => {
            const tags = artifactMetaTags(artifact)
            return (
              <li className="wb-artifact" key={artifact.id}>
                <div className="wb-kv-row">
                  <span className={`badge ${artifact.kind === 'compile' ? 'b-info' : 'b-cv'}`}>
                    {artifact.kind}
                  </span>
                  <span className="mono">{artifact.name}</span>
                  <span className="tagx">status {artifact.status}</span>
                  {artifact.sha256 && (
                    <span className="tagx mono" title={artifact.sha256}>
                      sha256 {shortHash(artifact.sha256)}
                    </span>
                  )}
                  <span className="tagx">created {fmtTime(artifact.created_at)}</span>
                </div>
                {tags.length > 0 && (
                  <div className="wb-kv-row wb-meta-tags">
                    {tags.map((tag) => (
                      <span className="tagx mono" key={tag.label}>
                        {tag.label} {tag.value}
                      </span>
                    ))}
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
      {others.length > 0 && (
        <div>
          <div className="wb-label">其他产物元数据（{others.length}）</div>
          <ul className="wb-artifact-list">
            {others.map((artifact) => (
              <li className="wb-artifact" key={artifact.id}>
                <div className="wb-kv-row">
                  <span className="badge b-draft">{artifact.kind}</span>
                  <span className="mono">{artifact.name}</span>
                  <span className="tagx">status {artifact.status}</span>
                  <span className="tagx">created {fmtTime(artifact.created_at)}</span>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
      {hasLive && (
        <div className="wb-compile-live">
          <div className="wb-label">本页编译 / dry-run 结果（步骤 4 接口返回，非任务 artifacts）</div>
          {currentCompile && (
            <div className="wb-kv-row">
              <span className="tagx">
                compile {currentCompile.case_id}@v{currentCompile.version} · {currentCompile.status}
              </span>
              <span className="tagx mono">spec_path {currentCompile.spec_path}</span>
              <span className="tagx mono">test_path {currentCompile.test_path}</span>
            </div>
          )}
          {currentDryRun && (
            <div className="wb-kv-row">
              <span className="tagx">
                dry-run {currentDryRun.case_id}@v{currentDryRun.version} · {currentDryRun.status}
              </span>
              {currentDryRun.attempts.map((attempt) => (
                <span className="tagx" key={attempt.attempt}>
                  attempt {attempt.attempt} · {attempt.status}
                  {attempt.duration_ms !== null ? ` · ${attempt.duration_ms}ms` : ''}
                </span>
              ))}
              <span className="tagx">
                flaky {String(currentDryRun.flaky)} · needs_revision {String(currentDryRun.needs_revision)}
              </span>
            </div>
          )}
        </div>
      )}
      <div className="wb-hint">
        仅展示编译 / dry-run 的产物元数据与路径；当前没有 artifact-bytes 接口，因此不提供源码内容预览。
      </div>
    </div>
  )
}
