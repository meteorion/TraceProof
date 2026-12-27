/** 轻量 hash 路由：不引入依赖，Vite dev 与 FastAPI 静态托管下行为一致。 */

import { useSyncExternalStore } from 'react'

import type { IconName } from '../components/Icon'

export type RouteId =
  | 'overview'
  | 'workbench'
  | 'library'
  | 'exec'
  | 'explore'
  | 'report'
  | 'sources'
  | 'eval'
export type RouteGroup = '工作台' | '运行' | '配置'

export interface RouteMeta {
  id: RouteId
  label: string
  group: RouteGroup
  icon: IconName
  /** 页面标题下方的短说明，同时用于项目总览的页面地图。 */
  summary: string
  /** 接入真实交互 / 数据的里程碑（G0-3 只落壳）。 */
  milestone: string
}

export const ROUTE_GROUPS: RouteGroup[] = ['工作台', '运行', '配置']

export const ROUTES: RouteMeta[] = [
  {
    id: 'overview',
    label: '项目总览',
    group: '工作台',
    icon: 'overview',
    summary: '控制进程状态、页面地图与 G0-3 壳能力自检',
    milestone: 'G0-3',
  },
  {
    id: 'workbench',
    label: '生成工作台',
    group: '工作台',
    icon: 'workbench',
    summary: '入口 → AI 拆解 → 确认点 → 草稿 → 评审 / 编译 / dry-run / 入库',
    milestone: 'G3-7',
  },
  {
    id: 'library',
    label: '用例库',
    group: '工作台',
    icon: 'library',
    summary: '测试集（动态 / 静态 / 归档）、用例版本、断言与定位器、引用反查',
    milestone: 'G4-6',
  },
  {
    id: 'exec',
    label: '执行中心',
    group: '运行',
    icon: 'exec',
    summary: '运行队列、并行与重试、SSE 实时进度、运行清单与成本',
    milestone: 'G4-6',
  },
  {
    id: 'explore',
    label: 'UI 自动化',
    group: '运行',
    icon: 'explore',
    summary: 'browser-use 真实模型驱动 demo SUT，实时观看操作、步骤与截图回放',
    milestone: 'T3-3',
  },
  {
    id: 'report',
    label: '报告与证据',
    group: '运行',
    icon: 'report',
    summary: '报告总览、失败与缺证用例、证据查看器、人工确认与改判',
    milestone: 'G2-4',
  },
  {
    id: 'sources',
    label: '数据源',
    group: '配置',
    icon: 'sources',
    summary: '项目 / 应用 / 环境、密钥保险箱、脱敏与出网白名单',
    milestone: 'G3-2',
  },
  {
    id: 'eval',
    label: '评测与设置',
    group: '配置',
    icon: 'eval',
    summary: '种子缺陷基准、评测指标、模型与版本信息、审计校验',
    milestone: 'G5-4',
  },
]

export const ROUTE_BY_ID = Object.fromEntries(ROUTES.map((r) => [r.id, r])) as Record<RouteId, RouteMeta>

export function isRouteId(value: string): value is RouteId {
  return Object.prototype.hasOwnProperty.call(ROUTE_BY_ID, value)
}

/** 解析 `#/route`（忽略查询串与尾斜杠）；非法或空返回 null。 */
export function parseHash(hash: string): RouteId | null {
  const raw = hash.replace(/^#\/?/, '').split('?')[0].replace(/\/+$/, '')
  return isRouteId(raw) ? raw : null
}

/** 当前路由；非法 hash 时回退总览（外壳会顺手把地址栏改回 `#/overview`）。 */
export function currentRoute(): RouteId {
  if (typeof window === 'undefined') return 'overview'
  return parseHash(window.location.hash) ?? 'overview'
}

export function navigate(route: RouteId): void {
  if (window.location.hash === `#/${route}`) return
  window.location.hash = `#/${route}`
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener('hashchange', onChange)
  return () => window.removeEventListener('hashchange', onChange)
}

export function useRoute(): RouteId {
  return useSyncExternalStore(subscribe, currentRoute, () => 'overview')
}
