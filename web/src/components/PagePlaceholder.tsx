import type { ReactNode } from 'react'

import type { RouteMeta } from '../router/routes'

export interface BlueprintItem {
  title: string
  detail: string
}

export interface PageBlueprint {
  summary: string
  capabilities: BlueprintItem[]
  endpoints: string[]
  /** 接入说明（依赖里程碑 / Phase 边界）。 */
  note: string
}

function renderEndpoint(endpoint: string) {
  const index = endpoint.indexOf(' ')
  if (index <= 0) return endpoint
  return (
    <>
      <b>{endpoint.slice(0, index)}</b> {endpoint.slice(index + 1)}
    </>
  )
}

interface PlaceholderProps {
  meta: RouteMeta
  blueprint: PageBlueprint
  /** 额外占位交互（如执行中心的 SSE 探针），位于「本页将承载」卡片底部。 */
  extra?: ReactNode
}

/** 6 个业务页在 G0-3 的统一占位：说明将承载什么、计划端点与接入状态。 */
export function PagePlaceholder({ meta, blueprint, extra }: PlaceholderProps) {
  return (
    <>
      <header className="page-head">
        <div>
          <h1 className="page-title">{meta.label}</h1>
          <p className="page-sub">{blueprint.summary}</p>
        </div>
        <div className="head-actions">
          <span className="badge b-cv">
            <span className="dot" />
            骨架占位
          </span>
          <span className="tagx">{meta.milestone}</span>
        </div>
      </header>

      <div className="grid g-2-1">
        <section className="card" aria-labelledby={`plan-title-${meta.id}`}>
          <div className="card-h">
            <div>
              <h2 className="card-title" id={`plan-title-${meta.id}`}>
                本页将承载
              </h2>
              <p className="card-sub">PRD v0.6 · 功能页面地图 · 当前为 G0-3 占位，不含真实数据</p>
            </div>
          </div>
          <div className="card-b">
            <ol className="plan-list">
              {blueprint.capabilities.map((capability, index) => (
                <li className="plan-item" key={capability.title}>
                  <span className="plan-n">{String(index + 1).padStart(2, '0')}</span>
                  <div>
                    <div className="plan-t">{capability.title}</div>
                    <div className="plan-d">{capability.detail}</div>
                  </div>
                </li>
              ))}
            </ol>
            {extra}
          </div>
        </section>

        <div className="stack gap14">
          <section className="card" aria-labelledby={`state-title-${meta.id}`}>
            <div className="card-h">
              <h2 className="card-title" id={`state-title-${meta.id}`}>
                接入状态
              </h2>
            </div>
            <div className="card-b">
              <div className="meta-row">
                <span>路由</span>
                <span className="mono">#/{meta.id}</span>
              </div>
              <div className="meta-row">
                <span>目标里程碑</span>
                <span className="tagx">{meta.milestone}</span>
              </div>
              <div className="meta-row">
                <span>壳能力（G0-3）</span>
                <span>
                  <span className="badge b-pass">已就绪</span>
                </span>
              </div>
              <div className="meta-row">
                <span>业务数据与交互</span>
                <span>
                  <span className="badge b-draft">待接入</span>
                </span>
              </div>
            </div>
          </section>

          <section className="card" aria-labelledby={`api-title-${meta.id}`}>
            <div className="card-h">
              <div>
                <h2 className="card-title" id={`api-title-${meta.id}`}>
                  计划端点
                </h2>
                <p className="card-sub">执行计划 v2.0 §6.2 Phase 0 API 切片</p>
              </div>
            </div>
            <div className="card-b">
              <div className="endpoint-list">
                {blueprint.endpoints.map((endpoint) => (
                  <code className="endpoint" key={endpoint}>
                    {renderEndpoint(endpoint)}
                  </code>
                ))}
              </div>
            </div>
          </section>

          <div className="callout">
            <span className="k">说明</span>
            <span>{blueprint.note}</span>
          </div>
        </div>
      </div>
    </>
  )
}
