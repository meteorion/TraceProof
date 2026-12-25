import { Icon } from '../components/Icon'
import type { HealthState } from '../hooks/useHealth'
import { ROUTES } from '../router/routes'
import type { RouteId } from '../router/routes'

interface OverviewPageProps {
  route: RouteId
  health: HealthState
  onRefresh: () => void
}

const SHELL_CAPABILITIES = [
  {
    name: '路由与导航',
    desc: '7 页 hash 路由、侧栏分组导航、当前页高亮、非法路由回退总览。',
  },
  {
    name: 'API client',
    desc: 'fetch 封装、超时 / 取消、ApiError 归一化、Idempotency-Key 支持。',
  },
  {
    name: 'SSE hook',
    desc: 'EventSource 连接、18 个核心事件监听、指数退避重连、最近事件缓存。',
  },
  {
    name: '错误 toast',
    desc: '全局轻提示（ok / warn / err / info），自动消失并可手动关闭。',
  },
  {
    name: '主题与紧凑密度',
    desc: '沿用原型 CSS 变量；light / dark 与 comfortable / dense 本地持久化。',
  },
]

function formatTime(timestamp?: number): string {
  if (!timestamp) return '—'
  const date = new Date(timestamp)
  return [date.getHours(), date.getMinutes(), date.getSeconds()]
    .map((n) => String(n).padStart(2, '0'))
    .join(':')
}

export function OverviewPage({ route, health, onRefresh }: OverviewPageProps) {
  const status = health.status
  const statusLabel = status === 'online' ? '正常' : status === 'offline' ? '不可达' : '检查中'
  const statusDot = status === 'online' ? 'd-pass' : status === 'offline' ? 'd-fail' : 'd-idle'
  const checked = health.checkedAt ? `最近检查 ${formatTime(health.checkedAt)}` : '正在检查…'

  return (
    <>
      <header className="page-head">
        <div>
          <h1 className="page-title">项目总览</h1>
          <p className="page-sub">
            本地工作区 · Web 壳（G0-3）已就绪 · 环境健康度与最近运行将在后续里程碑接入
          </p>
        </div>
        <div className="head-actions">
          <span className="tagx">MS0 · G0-3</span>
        </div>
      </header>

      <div className="grid g4">
        <div className="kpi">
          <div className="kpi-label">
            <span className={`dot ${statusDot}`} />
            控制进程
          </div>
          <div className={`kpi-value st-${status}`}>{statusLabel}</div>
          <div className="kpi-note">
            {health.status === 'offline'
              ? health.error
              : `GET /api/health · ${checked}`}{' '}
            <button type="button" className="linkbtn" onClick={onRefresh}>
              重新检查
            </button>
          </div>
        </div>

        <div className="kpi">
          <div className="kpi-label">已就绪路由</div>
          <div className="kpi-value">
            7<small>页</small>
          </div>
          <div className="kpi-note">hash 路由 · 当前 #/{route}</div>
        </div>

        <div className="kpi">
          <div className="kpi-label">待业务接入</div>
          <div className="kpi-value">
            6<small>页</small>
          </div>
          <div className="kpi-note">生成 · 用例库 · 执行 · 报告 · 数据源 · 评测</div>
        </div>

        <div className="kpi">
          <div className="kpi-label">下一步</div>
          <div className="kpi-value">
            G0-4<small>契约 v0</small>
          </div>
          <div className="kpi-note">OpenAPI / 统一错误信封 / 事件清单 / 样例契约</div>
        </div>
      </div>

      <div className="grid g-2-1 mt">
        <section className="card" aria-labelledby="sitemap-title">
          <div className="card-h">
            <div>
              <h2 className="card-title" id="sitemap-title">
                页面地图
              </h2>
              <p className="card-sub">PRD v0.6 §5 · 点行进入对应页面</p>
            </div>
            <span className="more">7 页</span>
          </div>
          <div className="card-b">
            {ROUTES.map((item) => {
              const current = item.id === route
              return (
                <a
                  key={item.id}
                  href={`#/${item.id}`}
                  className={`lrow link-row${current ? ' current' : ''}`}
                  data-route={item.id}
                  aria-current={current ? 'page' : undefined}
                >
                  <span className="lrow-ico">
                    <Icon name={item.icon} />
                  </span>
                  <span className="lrow-main">
                    <span className="lrow-name">{item.label}</span>
                    <span className="lrow-meta">{item.summary}</span>
                  </span>
                  <span className="lrow-side">
                    {current && <span className="badge b-brand">当前</span>}
                    <span className="tagx">{item.milestone}</span>
                    <Icon name="arrow" size={14} />
                  </span>
                </a>
              )
            })}
          </div>
        </section>

        <div className="stack gap14">
          <section className="card" aria-labelledby="caps-title">
            <div className="card-h">
              <div>
                <h2 className="card-title" id="caps-title">
                  G0-3 壳能力
                </h2>
                <p className="card-sub">骨架已就绪，后续页面直接复用</p>
              </div>
              <span className="badge b-pass">5 / 5</span>
            </div>
            <div className="card-b">
              {SHELL_CAPABILITIES.map((capability) => (
                <div className="cap-row" key={capability.name}>
                  <span className="cap-check">
                    <Icon name="check" size={11} />
                  </span>
                  <div>
                    <div className="cap-name">{capability.name}</div>
                    <div className="cap-desc">{capability.desc}</div>
                  </div>
                </div>
              ))}
            </div>
          </section>

          <div className="callout">
            <span className="k">下一步</span>
            <span>
              <b>G0-4 契约 v0</b>：Pydantic v2 模型与 JSON Schema 导出（CaseSpec / EvidencePack / Verdict 五态 /
              RunManifest / Task / Event 等），随后 G0-6 技术 spike S1–S4。
            </span>
          </div>
        </div>
      </div>
    </>
  )
}
