/** SSE hook：订阅 `/api/events/stream`，解析核心事件，断线指数退避重连。 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { apiUrl } from './client'

export type SseStatus = 'idle' | 'connecting' | 'open' | 'error'

export interface SseEvent {
  id?: string
  event: string
  /** JSON.parse 成功时为对象，否则保留原始文本。 */
  data: unknown
  raw: string
  receivedAt: number
}

export interface UseEventStreamOptions {
  taskId?: string
  runId?: string
  enabled?: boolean
  /** 最多保留最近 N 条事件，默认 50。 */
  maxEvents?: number
  /** 连续失败最大重试次数，默认 3（每次重试前关闭旧连接并指数退避）。 */
  maxRetries?: number
  onEvent?: (event: SseEvent) => void
}

export interface EventStreamState {
  status: SseStatus
  events: SseEvent[]
  lastError: string | null
  /** 当前连续重试次数（onopen 后归零）。 */
  retries: number
  clear: () => void
}

/** 执行计划 §6.4 的核心事件名（命名事件走 addEventListener，默认 message 走 onmessage）。 */
export const CORE_EVENTS = [
  'task.created',
  'task.confirmed',
  'task.start_requested',
  'task.queued',
  'stage.started',
  'stage.completed',
  'stage.failed',
  'stage.waiting_human',
  'human.requested',
  'human.resolved',
  'run.manifest.created',
  'run.started',
  'run.completed',
  'verdict.computed',
  'artifact.produced',
  'task.succeeded',
  'task.failed',
  'task.cancelled',
] as const

const DEFAULT_MAX_EVENTS = 50
const DEFAULT_MAX_RETRIES = 3

export function useEventStream(options: UseEventStreamOptions): EventStreamState {
  const {
    taskId,
    runId,
    enabled = false,
    maxEvents = DEFAULT_MAX_EVENTS,
    maxRetries = DEFAULT_MAX_RETRIES,
    onEvent,
  } = options

  const [status, setStatus] = useState<SseStatus>(enabled ? 'connecting' : 'idle')
  const [events, setEvents] = useState<SseEvent[]>([])
  const [lastError, setLastError] = useState<string | null>(null)
  const [retries, setRetries] = useState(0)

  const onEventRef = useRef(onEvent)
  useEffect(() => {
    onEventRef.current = onEvent
  }, [onEvent])

  const clear = useCallback(() => setEvents([]), [])

  useEffect(() => {
    if (!enabled) {
      setStatus('idle')
      setLastError(null)
      setRetries(0)
      return
    }

    let disposed = false
    let source: EventSource | null = null
    let retryTimer: number | undefined
    let attempt = 0

    const connect = () => {
      if (disposed) return
      setStatus('connecting')
      const url = apiUrl('/events/stream', { task_id: taskId, run_id: runId })
      source = new EventSource(url)

      const handle = (eventName: string) => (rawEvent: Event) => {
        if (disposed) return
        const message = rawEvent as MessageEvent
        const raw = typeof message.data === 'string' ? message.data : String(message.data)
        let data: unknown = raw
        try {
          data = JSON.parse(raw) as unknown
        } catch {
          // 保留原始文本
        }
        const event: SseEvent = {
          id: message.lastEventId || undefined,
          event: eventName,
          data,
          raw,
          receivedAt: Date.now(),
        }
        setEvents((prev) =>
          prev.length >= maxEvents ? [...prev.slice(prev.length - maxEvents + 1), event] : [...prev, event],
        )
        onEventRef.current?.(event)
      }

      source.onmessage = handle('message')
      for (const name of CORE_EVENTS) source.addEventListener(name, handle(name))

      source.onopen = () => {
        if (disposed) return
        attempt = 0
        setRetries(0)
        setLastError(null)
        setStatus('open')
      }

      source.onerror = () => {
        if (disposed) return
        source?.close()
        source = null
        setLastError('事件流不可用（/api/events/stream 未就绪或连接中断）')
        if (attempt >= maxRetries) {
          setStatus('error')
          return
        }
        attempt += 1
        setRetries(attempt)
        setStatus('connecting')
        const delay = Math.min(1000 * 2 ** (attempt - 1), 15000)
        retryTimer = window.setTimeout(connect, delay)
      }
    }

    connect()

    return () => {
      disposed = true
      if (retryTimer !== undefined) window.clearTimeout(retryTimer)
      source?.close()
    }
  }, [enabled, taskId, runId, maxEvents, maxRetries])

  return { status, events, lastError, retries, clear }
}
