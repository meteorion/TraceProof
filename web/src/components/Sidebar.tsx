import { Fragment } from 'react'

import type { HealthState } from '../hooks/useHealth'
import { ROUTE_GROUPS, ROUTES } from '../router/routes'
import type { RouteId } from '../router/routes'
import { Icon } from './Icon'

function healthSummary(health: HealthState): { text: string; tone: '' | 'ok' | 'bad' } {
  if (health.status === 'online') {
    return { text: '控制进程正常', tone: 'ok' }
  }
  if (health.status === 'offline') {
    return { text: '控制进程不可达', tone: 'bad' }
  }
  return { text: '检查控制进程…', tone: '' }
}

export function Sidebar({ route, health }: { route: RouteId; health: HealthState }) {
  const summary = healthSummary(health)
  const version = health.health?.version ?? '0.0.1'

  return (
    <aside className="sidebar">
      <a className="brand" href="#/overview" aria-label="TraceProof 首页">
        <span className="logo" aria-hidden="true">
          <svg width="17" height="17" viewBox="0 0 17 17" fill="none">
            <path
              d="M2.5 8.6l3.4 3.3L7.8 4.6l2.4 5.6 1.6-2.4h2.7"
              stroke="#fff"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            <circle cx="13.6" cy="7.8" r="1.5" fill="#fff" />
          </svg>
        </span>
        <span>
          <span className="brand-name">TraceProof</span>
          <span className="brand-sub">用例生产与管控</span>
        </span>
      </a>

      <div className="proj" title="项目 / 应用 / 环境在 G3-2 接入">
        <div className="proj-ic" aria-hidden="true">
          本
        </div>
        <div className="proj-text">
          <div className="proj-name">本地工作区</div>
          <div className="proj-env idle">
            <span className="dot" />
            demo · 未接入项目
          </div>
        </div>
      </div>

      <nav className="nav" aria-label="主导航">
        {ROUTE_GROUPS.map((group) => (
          <Fragment key={group}>
            <div className="nav-group">{group}</div>
            {ROUTES.filter((r) => r.group === group).map((r) => {
              const active = r.id === route
              return (
                <a
                  key={r.id}
                  href={`#/${r.id}`}
                  className={`nav-item${active ? ' active' : ''}`}
                  aria-current={active ? 'page' : undefined}
                  data-route={r.id}
                >
                  <Icon name={r.icon} />
                  <span>{r.label}</span>
                </a>
              )
            })}
          </Fragment>
        ))}
      </nav>

      <div className="side-foot">
        <div className="lockrow">
          <span className="lock-pill">traceproof v{version}</span>
          <span className={`health-text ${summary.tone}`}>{summary.text}</span>
        </div>
        <div className="user">
          <div className="avatar" aria-hidden="true">
            本
          </div>
          <div>
            <div className="user-name">本地单用户</div>
            <div className="user-role">单机模式 · 仅 127.0.0.1</div>
          </div>
        </div>
      </div>
    </aside>
  )
}
