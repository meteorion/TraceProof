import { useState } from 'react'

import { useEventStream } from '../api/sse'

const STATUS_META: Record<string, { badge: string; label: string }> = {
  idle: { badge: 'b-draft', label: '未连接' },
  connecting: { badge: 'b-cv', label: '连接中' },
  open: { badge: 'b-pass', label: '已连接' },
  error: { badge: 'b-fail', label: '不可用' },
}

/** 执行中心占位页里的 SSE 探针：验证壳内 EventSource 连接、失败展示与重连逻辑。 */
export function SseProbe() {
  const [enabled, setEnabled] = useState(false)
  const stream = useEventStream({ enabled, maxRetries: 1, maxEvents: 20 })
  const meta = STATUS_META[stream.status] ?? STATUS_META.idle

  return (
    <section className="probe" aria-label="SSE 事件流探针">
      <div className="spread">
        <div>
          <div className="probe-title">SSE 事件流探针</div>
          <div className="probe-sub">
            <code className="mono">GET /api/events/stream</code>：事件流在 MS1 接入，这里先验证壳内
            EventSource 连接、失败提示与重连。
          </div>
        </div>
        <button type="button" className="btn sm" onClick={() => setEnabled((v) => !v)}>
          {enabled ? '断开' : '连接探测'}
        </button>
      </div>

      <div className="probe-row">
        <span className={`badge ${meta.badge}`}>
          <span className="dot" />
          {meta.label}
        </span>
        {stream.retries > 0 && <span className="muted">已重试 {stream.retries} 次</span>}
        <span className="muted">已收 {stream.events.length} 条事件</span>
        {stream.events.length > 0 && (
          <button type="button" className="linkbtn" onClick={stream.clear}>
            清空
          </button>
        )}
      </div>

      {stream.status === 'error' && stream.lastError && <div className="probe-err">{stream.lastError}</div>}

      {stream.events.length > 0 && (
        <ul className="probe-events">
          {stream.events.map((event, index) => (
            <li key={`${event.receivedAt}-${index}`}>
              <span className="mono">{event.event}</span>{' '}
              <span className="muted">{event.raw.slice(0, 120)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
