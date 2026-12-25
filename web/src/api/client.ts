/** API client：fetch 封装、超时 / 取消、错误归一化（ApiError）与 Idempotency-Key 支持。 */

export type QueryValue = string | number | boolean | null | undefined

export type ApiErrorKind = 'http' | 'network' | 'timeout' | 'aborted' | 'invalid_response'

export interface ApiErrorInit {
  status?: number
  code?: string
  kind?: ApiErrorKind
  details?: unknown
  traceId?: string
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly kind: ApiErrorKind
  readonly details?: unknown
  readonly traceId?: string

  constructor(message: string, init: ApiErrorInit = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = init.status ?? 0
    this.code = init.code ?? 'unknown_error'
    this.kind = init.kind ?? 'http'
    this.details = init.details
    this.traceId = init.traceId
  }
}

export type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

export interface RequestOptions {
  method?: HttpMethod
  body?: unknown
  query?: Record<string, QueryValue>
  headers?: Record<string, string>
  /** 超时毫秒；<= 0 表示不超时。默认 15000。 */
  timeoutMs?: number
  signal?: AbortSignal
  /** 写请求幂等键（创建任务等场景，执行计划 §6.2）。 */
  idempotencyKey?: string
}

type MethodlessOptions = Omit<RequestOptions, 'method' | 'body'>

const DEFAULT_TIMEOUT_MS = 15000

/** 拼接 `/api` 前缀与查询串（自动跳过 null / undefined / 空串）。 */
export function apiUrl(path: string, query?: Record<string, QueryValue>): string {
  const isAbsoluteApi = path === '/api' || path.startsWith('/api/') || path.startsWith('/api?')
  const base = isAbsoluteApi ? path : `/api${path.startsWith('/') ? '' : '/'}${path}`
  if (!query) return base
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== null && value !== undefined && value !== '') params.set(key, String(value))
  }
  const qs = params.toString()
  if (!qs) return base
  return `${base}${base.includes('?') ? '&' : '?'}${qs}`
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

interface ExtractedError {
  code: string
  message: string
  details?: unknown
  traceId?: string
}

function extractError(parsed: unknown, status: number, headerTraceId: string | null): ExtractedError {
  let code = `http_${status}`
  let message = status === 422 ? '请求参数校验失败（HTTP 422）' : `请求失败（HTTP ${status}）`
  let details: unknown
  let traceId: string | undefined = headerTraceId ?? undefined

  const record = asRecord(parsed)
  if (record) {
    const nested = asRecord(record.error)
    if (nested) {
      if (typeof nested.code === 'string' && nested.code) code = nested.code
      if (typeof nested.message === 'string' && nested.message) message = nested.message
      if (nested.details !== undefined) details = nested.details
    } else {
      if (typeof record.code === 'string' && record.code) code = record.code
      if (typeof record.message === 'string' && record.message) message = record.message
      else if (typeof record.detail === 'string' && record.detail) message = record.detail
      else if (record.detail !== undefined) details = record.detail
    }
    if (typeof record.trace_id === 'string' && record.trace_id) traceId = record.trace_id
  } else if (typeof parsed === 'string' && parsed.trim()) {
    message = parsed.trim().slice(0, 200)
  }

  return { code, message, details, traceId }
}

async function parseBody(response: Response): Promise<unknown> {
  if (response.status === 204) return undefined
  const text = await response.text()
  if (!text) return undefined
  const contentType = response.headers.get('content-type') ?? ''
  if (!contentType.includes('json')) return text
  try {
    return JSON.parse(text) as unknown
  } catch {
    throw new ApiError('控制进程返回的 JSON 无法解析', {
      status: response.status,
      code: 'invalid_response',
      kind: 'invalid_response',
    })
  }
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const {
    method = 'GET',
    body,
    query,
    headers,
    timeoutMs = DEFAULT_TIMEOUT_MS,
    signal,
    idempotencyKey,
  } = options

  const controller = new AbortController()
  let timedOut = false
  let abortedByCaller = false

  const timer =
    timeoutMs > 0
      ? window.setTimeout(() => {
          timedOut = true
          controller.abort()
        }, timeoutMs)
      : undefined

  const onCallerAbort = () => {
    abortedByCaller = true
    controller.abort()
  }
  if (signal) {
    if (signal.aborted) onCallerAbort()
    else signal.addEventListener('abort', onCallerAbort, { once: true })
  }

  const finalHeaders: Record<string, string> = { Accept: 'application/json', ...headers }
  if (idempotencyKey) finalHeaders['Idempotency-Key'] = idempotencyKey

  let payload: BodyInit | undefined
  if (body !== undefined) {
    if (typeof body === 'string' || body instanceof FormData || body instanceof Blob) {
      payload = body
    } else {
      payload = JSON.stringify(body)
      if (!finalHeaders['Content-Type']) finalHeaders['Content-Type'] = 'application/json'
    }
  }

  try {
    const response = await fetch(apiUrl(path, query), {
      method,
      headers: finalHeaders,
      body: payload,
      signal: controller.signal,
    })
    const parsed = await parseBody(response)
    if (!response.ok) {
      const info = extractError(parsed, response.status, response.headers.get('x-trace-id'))
      throw new ApiError(info.message, {
        status: response.status,
        code: info.code,
        kind: 'http',
        details: info.details,
        traceId: info.traceId,
      })
    }
    return parsed as T
  } catch (error) {
    if (error instanceof ApiError) throw error
    if (timedOut) {
      throw new ApiError(`请求超时（${timeoutMs} ms）`, { code: 'timeout', kind: 'timeout' })
    }
    if (abortedByCaller || (error instanceof DOMException && error.name === 'AbortError')) {
      throw new ApiError('请求已取消', { code: 'aborted', kind: 'aborted' })
    }
    throw new ApiError('无法连接控制进程（请确认 traceproof start 正在运行）', {
      code: 'network_error',
      kind: 'network',
      details: error instanceof Error ? error.message : String(error),
    })
  } finally {
    if (timer !== undefined) window.clearTimeout(timer)
    if (signal) signal.removeEventListener('abort', onCallerAbort)
  }
}

export const api = {
  get: <T>(path: string, options: MethodlessOptions = {}) => request<T>(path, { ...options, method: 'GET' }),
  post: <T>(path: string, body?: unknown, options: MethodlessOptions = {}) =>
    request<T>(path, { ...options, method: 'POST', body }),
  put: <T>(path: string, body?: unknown, options: MethodlessOptions = {}) =>
    request<T>(path, { ...options, method: 'PUT', body }),
  patch: <T>(path: string, body?: unknown, options: MethodlessOptions = {}) =>
    request<T>(path, { ...options, method: 'PATCH', body }),
  del: <T>(path: string, options: MethodlessOptions = {}) => request<T>(path, { ...options, method: 'DELETE' }),
  request,
}

/** 把任意异常转换为适合 toast / 行内展示的短消息。 */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.traceId ? `${error.message}（trace ${error.traceId}）` : error.message
  }
  if (error instanceof Error) return error.message
  return String(error)
}
