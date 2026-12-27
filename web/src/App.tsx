import { useEffect } from 'react'

import { api, errorMessage } from './api/client'
import { Sidebar } from './components/Sidebar'
import { ToastProvider, useToast } from './components/Toast'
import type { ToastKind } from './components/Toast'
import { Topbar } from './components/Topbar'
import { ProjectProvider } from './context/ProjectContext'
import { useAppearance } from './hooks/useAppearance'
import { useHealth } from './hooks/useHealth'
import { EvalPage } from './pages/EvalPage'
import { ExecPage } from './pages/ExecPage'
import { ExploreDemoPage } from './pages/ExploreDemoPage'
import { LibraryPage } from './pages/LibraryPage'
import { OverviewPage } from './pages/OverviewPage'
import { ReportPage } from './pages/ReportPage'
import { SourcesPage } from './pages/SourcesPage'
import { WorkbenchPage } from './pages/WorkbenchPage'
import { currentRoute, navigate, parseHash, ROUTE_BY_ID, ROUTES, useRoute } from './router/routes'
import type { RouteId } from './router/routes'

/** 自动化验收 / 控制台调试钩子（只读 + 导航 / toast 触发，不存业务状态）。 */
interface ShellTestHook {
  routes: RouteId[]
  navigate: (route: RouteId) => void
  currentRoute: () => RouteId
  toast: (kind: ToastKind, message: string) => void
  refreshHealth: () => Promise<void>
  request: typeof api.request
  errorMessage: typeof errorMessage
}

declare global {
  interface Window {
    __tpShell?: ShellTestHook
  }
}

function PageForRoute({ route, health, refresh }: { route: RouteId; health: ReturnType<typeof useHealth>['state']; refresh: () => Promise<void> }) {
  switch (route) {
    case 'overview':
      return <OverviewPage route={route} health={health} onRefresh={() => void refresh()} />
    case 'workbench':
      return <WorkbenchPage />
    case 'library':
      return <LibraryPage />
    case 'exec':
      return <ExecPage />
    case 'report':
      return <ReportPage />
    case 'explore':
      return <ExploreDemoPage />
    case 'sources':
      return <SourcesPage />
    case 'eval':
      return <EvalPage />
  }
}

function Shell() {
  const route = useRoute()
  const meta = ROUTE_BY_ID[route]
  const appearance = useAppearance()
  const { state: health, refresh } = useHealth()
  const { toast } = useToast()

  useEffect(() => {
    document.title = `${meta.label} · TraceProof`
  }, [meta.label])

  // 空 hash 或非法路由统一回退到 #/overview
  useEffect(() => {
    const normalize = () => {
      if (parseHash(window.location.hash) === null) window.location.replace('#/overview')
    }
    normalize()
    window.addEventListener('hashchange', normalize)
    return () => window.removeEventListener('hashchange', normalize)
  }, [])

  useEffect(() => {
    window.__tpShell = {
      routes: ROUTES.map((r) => r.id),
      navigate,
      currentRoute,
      toast: (kind, message) => toast(kind, message),
      refreshHealth: () => refresh(),
      request: api.request,
      errorMessage,
    }
    return () => {
      delete window.__tpShell
    }
  }, [toast, refresh])

  return (
    <div className="app">
      <a
        className="skip-link"
        href="#main-content"
        onClick={(event) => {
          // 路由使用 hash，不能把 #main-content 写入地址栏；改为直接聚焦主内容。
          event.preventDefault()
          document.getElementById('main-content')?.focus()
        }}
      >
        跳到主内容
      </a>
      <Sidebar route={route} health={health} />
      <div className="main">
        <Topbar
          meta={meta}
          health={health}
          onRefresh={() => void refresh()}
          theme={appearance.theme}
          density={appearance.density}
          onToggleTheme={appearance.toggleTheme}
          onToggleDensity={appearance.toggleDensity}
        />
        <main className="pagewrap" id="main-content" tabIndex={-1}>
          <PageForRoute route={route} health={health} refresh={refresh} />
        </main>
      </div>
    </div>
  )
}

export default function App() {
  return (
    <ToastProvider>
      <ProjectProvider>
        <Shell />
      </ProjectProvider>
    </ToastProvider>
  )
}
