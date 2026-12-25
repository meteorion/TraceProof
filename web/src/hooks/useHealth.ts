/** 控制进程健康检查：挂载即查 + 轮询，状态变化时发 toast（不可达 / 恢复）。 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { api, errorMessage } from '../api/client'
import type { Health } from '../api/types'
import { useToast } from '../components/Toast'

export type HealthStatus = 'checking' | 'online' | 'offline'

export interface HealthState {
  status: HealthStatus
  health?: Health
  error?: string
  checkedAt?: number
}

const POLL_MS = 15000

export interface UseHealthResult {
  state: HealthState
  refresh: () => Promise<void>
}

export function useHealth(): UseHealthResult {
  const { toast } = useToast()
  const [state, setState] = useState<HealthState>({ status: 'checking' })
  const statusRef = useRef<HealthStatus>('checking')

  const refresh = useCallback(async () => {
    const previous = statusRef.current
    try {
      const health = await api.get<Health>('/health', { timeoutMs: 4000 })
      statusRef.current = 'online'
      setState({ status: 'online', health, checkedAt: Date.now() })
      if (previous === 'offline') toast('ok', `控制进程已恢复（${health.service} v${health.version}）`)
    } catch (error) {
      const message = errorMessage(error)
      statusRef.current = 'offline'
      setState({ status: 'offline', error: message, checkedAt: Date.now() })
      if (previous !== 'offline') toast('err', `控制进程不可达：${message}`)
    }
  }, [toast])

  useEffect(() => {
    void refresh()
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refresh()
    }, POLL_MS)
    return () => window.clearInterval(timer)
  }, [refresh])

  return { state, refresh }
}
