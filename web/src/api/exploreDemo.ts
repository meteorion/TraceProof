/** UI 自动化探索演示 API（browser-use 真实模型 + demo SUT）。 */

import { api } from './client'

export interface ExploreDemoModel {
  provider: string
  model: string
  base_url: string
  key_source: string
  configured: boolean
}

export interface ExploreDemoModelResponse {
  model: ExploreDemoModel
  default_task: string
  allowed_domains: string[]
}

export interface ExploreResultStep {
  index: number
  action: string
  url: string | null
  status: string
  notes: string
}

export interface ExploreResultScreenshot {
  name: string
  file?: string
  step?: number
  size_bytes?: number
  media_type?: string
  url?: string
}

export interface ExploreDemoPlan {
  target_url: string
  task: string
  max_steps: number
  time_budget_s: number
  headless: boolean
  domain_allowlist?: string[]
}

export interface ExploreResultSummary {
  status: string
  reason: string | null
  final_result: string | null
  driver: string
  duration_ms: number
  started_at: string | null
  finished_at: string | null
  step_count: number
  steps: ExploreResultStep[]
  visited_urls: string[]
  screenshots: ExploreResultScreenshot[]
  network_count: number
  console_count: number
  plan: ExploreDemoPlan | null
}

export type ExploreRunStatus = 'running' | 'succeeded' | 'failed' | 'cancelled'

export interface ExploreDemoRun {
  run_id: string
  status: ExploreRunStatus
  phase?: string
  created_at: string
  finished_at: string | null
  plan: ExploreDemoPlan
  result: ExploreResultSummary | null
  error: string | null
  model?: ExploreDemoModel
}

export interface ExploreDemoStartInput {
  target_url?: string | null
  task?: string | null
  max_steps?: number | null
  time_budget_s?: number | null
  headless?: boolean
}

export const getExploreDemoModel = (signal?: AbortSignal) =>
  api.get<ExploreDemoModelResponse>('/explore-demo/model', { signal })

export const startExploreDemoRun = (input: ExploreDemoStartInput) =>
  api.post<ExploreDemoRun>('/explore-demo/runs', input, { timeoutMs: 30000 })

export const getExploreDemoRun = (runId: string, signal?: AbortSignal) =>
  api.get<ExploreDemoRun>(`/explore-demo/runs/${encodeURIComponent(runId)}`, { signal })

export const listExploreDemoRuns = (limit = 20, signal?: AbortSignal) =>
  api.get<{ runs: ExploreDemoRun[]; total: number }>('/explore-demo/runs', {
    query: { limit },
    signal,
  })
