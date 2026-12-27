/**
 * 项目上下文（v0.8 / v0.9）：从真实项目 API 读取项目列表，选中项持久化到
 * `localStorage['tp-project']`，并支持新建真实项目后自动切换。
 *
 * 产品边界：当前只有「项目上下文切换」是真实的；各数据页的查询 API 尚未按 project
 * 参数化（后续需逐页 / 逐 API 接入 project 过滤），因此切换项目不会过滤或重载业务
 * 数据。切换后的 toast 会如实说明这一点，见 `ProjectSwitcher.tsx`。
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { errorMessage } from '../api/client'
import { createProject as apiCreateProject, listProjects } from '../api/projects'
import type { ProjectCreate, ProjectOut } from '../api/projects'

/** 当前项目 id 的持久化键（刷新后恢复）。 */
export const PROJECT_STORAGE_KEY = 'tp-project'

export type ProjectLoadStatus = 'loading' | 'ready' | 'error'

export interface ProjectContextValue {
  projects: ProjectOut[]
  currentProject: ProjectOut | null
  /** 项目列表加载状态；后端离线时为 error，但不阻断页面导航。 */
  status: ProjectLoadStatus
  /** 列表加载失败的消息（成功后清空）。 */
  error: string | null
  /** 重新读取项目列表：当前项目仍在列表时保留，否则回退到第一个项目。 */
  reload: () => Promise<void>
  /** 切换当前项目（仅接受列表内 id），同步写入 localStorage。 */
  selectProject: (id: string) => void
  /** 调用真实 POST /api/projects 创建项目，并自动切换为当前项目。 */
  createProject: (input: ProjectCreate) => Promise<ProjectOut>
}

const ProjectContext = createContext<ProjectContextValue | null>(null)

/**
 * 读取持久化的项目 id。隐私模式 / 存储被禁用时返回 null，不抛错。
 * 空字符串按无效值处理（后续会回退到第一个项目并修复存储）。
 */
function readStoredProjectId(): string | null {
  try {
    return window.localStorage.getItem(PROJECT_STORAGE_KEY)
  } catch {
    return null
  }
}

/** 写入 / 清除持久化项目 id；存储不可用时静默降级（仅失去刷新恢复能力）。 */
function persistProjectId(id: string | null): void {
  try {
    if (id === null) window.localStorage.removeItem(PROJECT_STORAGE_KEY)
    else window.localStorage.setItem(PROJECT_STORAGE_KEY, id)
  } catch {
    // localStorage 在隐私模式或配额已满时可能抛错，不阻断项目切换
  }
}

export function ProjectProvider({ children }: { children: ReactNode }) {
  const [projects, setProjects] = useState<ProjectOut[]>([])
  const [currentId, setCurrentId] = useState<string | null>(null)
  const [status, setStatus] = useState<ProjectLoadStatus>('loading')
  const [error, setError] = useState<string | null>(null)

  // 同步镜像：异步回调里读取最新列表 / 当前选择，避免闭包拿到旧值。
  const projectsRef = useRef<ProjectOut[]>([])
  const currentIdRef = useRef<string | null>(null)
  const requestSeqRef = useRef(0)

  const commitProjects = useCallback((next: ProjectOut[]) => {
    projectsRef.current = next
    setProjects(next)
  }, [])

  /** 设置当前项目并修复 localStorage（null 时清除；列表为空 / 无效值时都会走到）。 */
  const applyCurrent = useCallback((id: string | null) => {
    currentIdRef.current = id
    setCurrentId(id)
    persistProjectId(id)
  }, [])

  /**
   * 依据最新项目列表校正当前项目：
   * - 原选择 / 存储值仍在列表 → 保留
   * - 存储值无效（不在列表）或原项目已被移除 → 回退到第一个项目并写回 localStorage
   * - 列表为空 → 清除当前项目与 localStorage
   */
  const reconcileCurrent = useCallback(
    (items: ProjectOut[], preferredId: string | null) => {
      const found = preferredId !== null && items.some((project) => project.id === preferredId)
      const nextId = found ? preferredId : (items[0]?.id ?? null)
      applyCurrent(nextId)
    },
    [applyCurrent],
  )

  const load = useCallback(async () => {
    const seq = ++requestSeqRef.current
    setStatus('loading')
    setError(null)
    try {
      const data = await listProjects()
      if (seq !== requestSeqRef.current) return
      const fromServer = data.items
      // 保留刷新期间本地新建的项目，避免尚未进入服务端快照的新项目被覆盖丢失。
      const serverIds = new Set(fromServer.map((project) => project.id))
      const localOnly = projectsRef.current.filter((project) => !serverIds.has(project.id))
      const merged = [...fromServer, ...localOnly]
      commitProjects(merged)
      reconcileCurrent(merged, currentIdRef.current ?? readStoredProjectId())
      setError(null)
      setStatus('ready')
    } catch (err) {
      if (seq !== requestSeqRef.current) return
      // 不清空已有项目与当前选择：后端短暂离线时仍保留上下文、不阻断导航。
      setError(errorMessage(err))
      setStatus('error')
    }
  }, [commitProjects, reconcileCurrent])

  useEffect(() => {
    void load()
    return () => {
      // 卸载时让在途请求结果失效（StrictMode 重复挂载时也只应用最后一次结果）。
      requestSeqRef.current += 1
    }
  }, [load])

  const reload = useCallback(() => load(), [load])

  const selectProject = useCallback(
    (id: string) => {
      if (!projectsRef.current.some((project) => project.id === id)) return
      applyCurrent(id)
    },
    [applyCurrent],
  )

  const createProject = useCallback(
    async (input: ProjectCreate) => {
      const created = await apiCreateProject(input)
      const prev = projectsRef.current
      const exists = prev.some((project) => project.id === created.id)
      const next = exists
        ? prev.map((project) => (project.id === created.id ? created : project))
        : [...prev, created]
      commitProjects(next)
      applyCurrent(created.id)
      // 创建成功说明控制进程可达：清掉先前的列表加载错误；其余已有项目待下次 reload 补全。
      setError(null)
      setStatus('ready')
      return created
    },
    [applyCurrent, commitProjects],
  )

  const currentProject = useMemo(
    () => projects.find((project) => project.id === currentId) ?? null,
    [projects, currentId],
  )

  const value = useMemo<ProjectContextValue>(
    () => ({
      projects,
      currentProject,
      status,
      error,
      reload,
      selectProject,
      createProject,
    }),
    [projects, currentProject, status, error, reload, selectProject, createProject],
  )

  return <ProjectContext.Provider value={value}>{children}</ProjectContext.Provider>
}

export function useProject(): ProjectContextValue {
  const context = useContext(ProjectContext)
  if (!context) throw new Error('useProject 必须在 ProjectProvider 内使用')
  return context
}
