import { useProject } from '../context/ProjectContext'
import type { Density, Theme } from '../hooks/useAppearance'
import type { HealthState } from '../hooks/useHealth'
import type { RouteMeta } from '../router/routes'

interface TopbarProps {
  meta: RouteMeta
  health: HealthState
  onRefresh: () => void
  theme: Theme
  density: Density
  onToggleTheme: () => void
  onToggleDensity: () => void
}

function healthPill(health: HealthState): string {
  if (health.status === 'online' && health.health) {
    return `控制进程 v${health.health.version} · 正常`
  }
  if (health.status === 'offline') return '控制进程不可达'
  return '检查控制进程…'
}

export function Topbar({
  meta,
  health,
  onRefresh,
  theme,
  density,
  onToggleTheme,
  onToggleDensity,
}: TopbarProps) {
  const dark = theme === 'dark'
  const dense = density === 'dense'
  const { currentProject, status } = useProject()
  const projectLabel = currentProject?.name ?? (status === 'loading' ? '加载项目…' : '未选择项目')
  const projectTitle = currentProject ? `${currentProject.name}（${currentProject.id}）` : projectLabel

  return (
    <header className="topbar">
      <div className="crumbs">
        <span>TraceProof</span>
        <span className="sep">/</span>
        <span
          className={`tp-crumb-project${currentProject ? '' : ' is-empty'}`}
          title={projectTitle}
        >
          {projectLabel}
        </span>
        <span className="sep">/</span>
        <b>{meta.label}</b>
        <span className="sep">·</span>
        <span className="mono">#/{meta.id}</span>
      </div>

      <button
        type="button"
        className={`top-env state-${health.status}`}
        onClick={onRefresh}
        title={
          health.status === 'offline'
            ? `控制进程不可达：${health.error ?? '未知错误'}（点击重试）`
            : '点击重新检查控制进程（GET /api/health）'
        }
      >
        <span className="dot" />
        {healthPill(health)}
      </button>

      <div className="top-acts">
        <button
          type="button"
          className="btn mini"
          aria-pressed={dark}
          aria-label={dark ? '切换为浅色主题' : '切换为暗色主题'}
          title={dark ? '切换为浅色主题' : '切换为暗色主题'}
          onClick={onToggleTheme}
        >
          {dark ? '浅色' : '暗色'}
        </button>
        <button
          type="button"
          className="btn mini"
          aria-pressed={dense}
          aria-label={dense ? '切换为舒适密度' : '切换为紧凑密度'}
          title={dense ? '切换为舒适密度' : '切换为紧凑密度'}
          onClick={onToggleDensity}
        >
          {dense ? '舒适' : '紧凑'}
        </button>
      </div>

      <button
        type="button"
        className="btn top-action"
        onClick={() => {
          window.location.hash = '#/workbench'
        }}
      >
        ＋ 新建生成任务
      </button>
      <button
        type="button"
        className="btn primary top-action"
        onClick={() => {
          window.location.hash = '#/exec'
        }}
      >
        ▶ 运行回归
      </button>
    </header>
  )
}
