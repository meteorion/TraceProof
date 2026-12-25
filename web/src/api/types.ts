/** 控制进程 API 类型（随 G0-4 契约 v0 扩展）。 */

export interface Health {
  status: string
  service: string
  version: string
}

/** 统一错误信封（G0-4 冻结）：`{ error: { code, message, details? }, trace_id? }`。同时兼容 FastAPI 默认 `detail`。 */
export interface ApiErrorEnvelope {
  error?: {
    code?: string
    message?: string
    details?: unknown
  }
  code?: string
  message?: string
  detail?: unknown
  trace_id?: string
}
