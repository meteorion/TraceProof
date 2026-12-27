/**
 * 侧栏项目切换器（v0.8 / v0.9）。
 *
 * - 自定义按钮 + 浮层菜单（不使用原生 select）：role=listbox / option、aria-selected、
 *   当前项高亮勾选；只有打开时挂载浮层，避免多个浮层。
 * - 键盘：ArrowUp / ArrowDown / Home / End 在菜单项间移动焦点；Esc 关闭并回焦触发器；
 *   Tab 关闭；Enter / Space 选择当前聚焦的选项。
 * - 点击外部关闭；菜单通过 portal 挂到 body（侧栏 sticky 会形成 stacking context，
 *   且窄屏样式会隐藏项目卡），使用 fixed 定位锚定在触发器下方。
 * - 加载失败 / 空列表时给出状态与新建入口，不阻断页面导航。
 *
 * 产品边界：真实「项目上下文」切换（列表 / 新建来自 /api/projects）已接入各数据页。
 * 切换后数据页（Overview / Report / Sources / Exec / Library 等）会按当前项目重新加载；
 * Eval 页是平台级 seed-demo 基准，不随项目隔离，仅显示当前项目上下文。
 */
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import type { KeyboardEvent as ReactKeyboardEvent } from 'react'
import { createPortal } from 'react-dom'

import type { ProjectOut } from '../api/projects'
import { useProject } from '../context/ProjectContext'
import { NewProjectModal } from './NewProjectModal'
import { useToast } from './Toast'
import '../styles/project.css'

type OpenFocus = 'selected' | 'first' | 'last'

interface MenuPosition {
  top: number
  left: number
  width: number
  maxHeight: number
}

const MENU_WIDTH = 272
const MENU_GAP = 6
const VIEWPORT_EDGE = 12

function samePosition(a: MenuPosition, b: MenuPosition): boolean {
  return a.top === b.top && a.left === b.left && a.width === b.width && a.maxHeight === b.maxHeight
}

function projectInitial(name: string): string {
  const trimmed = name.trim()
  if (!trimmed) return '项'
  return (Array.from(trimmed)[0] ?? '项').toUpperCase()
}

function MenuChevron() {
  return (
    <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true">
      <path
        d="M2.5 4.5 6 8l3.5-3.5"
        stroke="currentColor"
        strokeWidth="1.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

export function ProjectSwitcher() {
  const { projects, currentProject, status, error, reload, selectProject } = useProject()
  const { toast } = useToast()

  const [open, setOpen] = useState(false)
  const [creating, setCreating] = useState(false)
  const [menuPos, setMenuPos] = useState<MenuPosition | null>(null)

  const wrapRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const pendingFocusRef = useRef<OpenFocus>('selected')

  const rawId = useId()
  const menuId = `tp-project-menu-${rawId.replace(/:/g, '')}`

  const loading = status === 'loading'
  const failed = status === 'error'
  const hasProjects = projects.length > 0

  /** 计算 fixed 浮层位置：优先向下，空间不足时翻到触发器上方；限制在视口内。 */
  const measureMenuPosition = useCallback((): MenuPosition | null => {
    const trigger = triggerRef.current
    if (!trigger) return null
    const rect = trigger.getBoundingClientRect()
    const viewportW = window.innerWidth
    const viewportH = window.innerHeight
    const width = Math.min(MENU_WIDTH, Math.max(160, viewportW - VIEWPORT_EDGE * 2))
    const left = Math.min(Math.max(VIEWPORT_EDGE, rect.left), Math.max(VIEWPORT_EDGE, viewportW - width - VIEWPORT_EDGE))
    const menu = menuRef.current
    const measuredHeight = menu ? Math.max(menu.offsetHeight, menu.scrollHeight) : 0
    let top = rect.bottom + MENU_GAP
    if (measuredHeight > 0 && top + measuredHeight > viewportH - VIEWPORT_EDGE) {
      const above = rect.top - MENU_GAP - measuredHeight
      if (above >= VIEWPORT_EDGE) top = above
    }
    return {
      top,
      left,
      width,
      maxHeight: Math.max(120, viewportH - top - VIEWPORT_EDGE),
    }
  }, [])

  const closeMenu = useCallback((returnFocus: boolean) => {
    setOpen(false)
    if (returnFocus) triggerRef.current?.focus()
  }, [])

  const openMenu = useCallback(
    (mode: OpenFocus) => {
      // 打开前先按触发器 rect 放置，菜单挂载后再按实际高度微调（layout effect）。
      setMenuPos(measureMenuPosition())
      pendingFocusRef.current = mode
      setOpen(true)
    },
    [measureMenuPosition],
  )

  // 菜单挂载后 / 列表内容变化时按实际高度校正位置（翻转到上方、限制最大高度）。
  useLayoutEffect(() => {
    if (!open) return
    const next = measureMenuPosition()
    if (!next) return
    setMenuPos((prev) => (prev && samePosition(prev, next) ? prev : next))
  }, [open, measureMenuPosition, projects.length, status])

  // 打开后聚焦：当前项目（或首项）；ArrowUp 打开时聚焦末项（新建入口）。
  useEffect(() => {
    if (!open) return
    const menu = menuRef.current
    if (!menu) return
    const items = Array.from(menu.querySelectorAll<HTMLElement>('[data-tp-proj-item]'))
    if (items.length === 0) {
      menu.focus()
      return
    }
    const mode = pendingFocusRef.current
    let target: HTMLElement | undefined
    if (mode === 'last') {
      target = items[items.length - 1]
    } else if (mode === 'first') {
      target = items[0]
    } else {
      const currentId = currentProject?.id
      target = (currentId ? items.find((item) => item.dataset.projectId === currentId) : undefined) ?? items[0]
    }
    target?.focus()
  }, [open])

  // 视口 / 祖先容器滚动时跟随触发器（菜单 fixed 定位，不随页面自动移动）。
  useEffect(() => {
    if (!open) return
    const handleReposition = () => {
      const next = measureMenuPosition()
      if (!next) return
      setMenuPos((prev) => (prev && samePosition(prev, next) ? prev : next))
    }
    window.addEventListener('resize', handleReposition)
    window.addEventListener('scroll', handleReposition, true)
    return () => {
      window.removeEventListener('resize', handleReposition)
      window.removeEventListener('scroll', handleReposition, true)
    }
  }, [open, measureMenuPosition])

  // 点击外部关闭（菜单 portal 在 body 下，需同时检查包裹层与菜单本身）。
  useEffect(() => {
    if (!open) return
    const onMouseDown = (event: MouseEvent) => {
      const target = event.target
      if (!(target instanceof Node)) return
      if (wrapRef.current?.contains(target)) return
      if (menuRef.current?.contains(target)) return
      closeMenu(false)
    }
    document.addEventListener('mousedown', onMouseDown)
    return () => document.removeEventListener('mousedown', onMouseDown)
  }, [open, closeMenu])

  // Esc 关闭并回焦触发器（挂在 document 上：点击菜单空白处后焦点也在菜单内）。
  useEffect(() => {
    if (!open) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        closeMenu(true)
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [open, closeMenu])

  const focusMenuItems = () => {
    const menu = menuRef.current
    return menu ? Array.from(menu.querySelectorAll<HTMLElement>('[data-tp-proj-item]')) : []
  }

  const handleSelect = (project: ProjectOut) => {
    const wasCurrent = currentProject?.id === project.id
    closeMenu(true)
    if (wasCurrent) return
    selectProject(project.id)
    // 各数据页监听全局项目上下文，切换后会按当前项目重新加载；
    // Eval 为平台级基准（不随项目隔离）。
    toast('ok', `已切换当前项目：${project.name}（各数据页按当前项目重新加载；评测为平台级基准，不随项目隔离）`)
  }

  const handleCreateClick = () => {
    // 先关菜单，再打开弹窗；关闭弹窗时聚焦回到触发器（见 closeCreateModal）。
    closeMenu(false)
    setCreating(true)
  }

  const closeCreateModal = useCallback(() => {
    setCreating(false)
    window.requestAnimationFrame(() => triggerRef.current?.focus())
  }, [])

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const key = event.key
    const target = event.target as HTMLElement
    const isTrigger = target === triggerRef.current

    if (key === 'Tab') {
      if (!open) return
      // Tab 关闭菜单并回焦触发器；不 preventDefault，浏览器据此继续移动到下一个/上一个元素。
      closeMenu(true)
      return
    }

    if (key === 'ArrowDown' || key === 'ArrowUp' || key === 'Home' || key === 'End') {
      if (!open) {
        if (isTrigger && (key === 'ArrowDown' || key === 'ArrowUp')) {
          event.preventDefault()
          openMenu(key === 'ArrowUp' ? 'last' : 'selected')
        }
        return
      }
      const items = focusMenuItems()
      if (items.length === 0) return
      event.preventDefault()
      const activeIndex = items.indexOf(document.activeElement as HTMLElement)
      let nextIndex: number
      if (key === 'Home') nextIndex = 0
      else if (key === 'End') nextIndex = items.length - 1
      else if (key === 'ArrowDown') nextIndex = activeIndex < 0 ? 0 : (activeIndex + 1) % items.length
      else nextIndex = activeIndex < 0 ? items.length - 1 : (activeIndex - 1 + items.length) % items.length
      items[nextIndex]?.focus()
      return
    }

    // `event.code === 'Space'`：部分键盘/输入法或自动化通道下 Space 的 key 为空，按物理键兜底。
    if ((key === 'Enter' || key === ' ' || event.code === 'Space') && !isTrigger) {
      const option = target.closest<HTMLElement>('[role="option"]')
      if (option && menuRef.current?.contains(option)) {
        event.preventDefault()
        const project = projects.find((item) => item.id === option.dataset.projectId)
        if (project) handleSelect(project)
      }
    }
  }

  // ---- 触发器显示状态（真实数据，无环境 / commit 字段） ----
  let triggerTitle: string
  let triggerSub: string
  let triggerTone: '' | 'idle' | 'bad' | 'loading'
  let triggerIcon: string
  if (currentProject) {
    triggerTitle = currentProject.name
    triggerSub = currentProject.id
    triggerTone = ''
    triggerIcon = projectInitial(currentProject.name)
  } else if (loading) {
    triggerTitle = '加载项目…'
    triggerSub = '正在读取项目列表'
    triggerTone = 'loading'
    triggerIcon = '…'
  } else if (failed) {
    triggerTitle = '项目加载失败'
    triggerSub = '打开菜单重试或新建项目'
    triggerTone = 'bad'
    triggerIcon = '!'
  } else {
    triggerTitle = '未选择项目'
    triggerSub = '暂无项目 · 点击新建'
    triggerTone = 'idle'
    triggerIcon = '项'
  }

  const triggerLabel = currentProject
    ? `切换项目（当前：${currentProject.name}）`
    : failed
      ? '项目加载失败，打开菜单重试或新建项目'
      : loading
        ? '正在加载项目，打开项目菜单'
        : '选择或新建项目'

  return (
    <div className="tp-proj-wrap" ref={wrapRef} onKeyDown={handleKeyDown}>
      <button
        ref={triggerRef}
        type="button"
        className={`tp-proj-trigger${open ? ' is-open' : ''}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        aria-label={triggerLabel}
        title={currentProject?.description ? `${currentProject.name}：${currentProject.description}` : undefined}
        onClick={() => {
          if (open) closeMenu(true)
          else openMenu('selected')
        }}
      >
        <span
          className={`tp-proj-ic${triggerTone ? ` is-${triggerTone}` : ''}`}
          aria-hidden="true"
        >
          {triggerIcon}
        </span>
        <span className="tp-proj-text">
          <span className="tp-proj-name">{triggerTitle}</span>
          <span className={`tp-proj-sub${triggerTone ? ` is-${triggerTone}` : ''}`}>
            <span className="tp-proj-dot" aria-hidden="true" />
            <span className="tp-proj-sub-text">{triggerSub}</span>
          </span>
        </span>
        <span className="tp-proj-chev" aria-hidden="true">
          <MenuChevron />
        </span>
      </button>

      {open
        ? createPortal(
            <div
              ref={menuRef}
              id={menuId}
              className="tp-proj-menu"
              role="listbox"
              aria-label="项目列表"
              tabIndex={-1}
              style={{
                top: menuPos?.top ?? 0,
                left: menuPos?.left ?? VIEWPORT_EDGE,
                width: menuPos?.width ?? MENU_WIDTH,
                maxHeight: menuPos?.maxHeight,
              }}
              onMouseDown={(event) => {
                // 点击菜单空白处时保持键盘焦点在菜单内，避免 Esc / 方向键失效。
                const target = event.target as HTMLElement
                if (target === event.currentTarget) return
                if (target.closest('[data-tp-proj-item]')) return
                event.preventDefault()
                menuRef.current?.focus()
              }}
            >
              {loading && !hasProjects ? (
                <div className="tp-proj-state" role="status">
                  正在加载项目…
                </div>
              ) : null}

              {failed ? (
                <div className="tp-proj-error" role="alert">
                  <div className="tp-proj-error-msg">
                    <strong>{hasProjects ? '刷新项目列表失败' : '项目列表加载失败'}</strong>
                    <span>{error ?? '无法连接控制进程'}</span>
                  </div>
                  <button
                    type="button"
                    className="tp-proj-retry"
                    data-tp-proj-item
                    onClick={() => void reload()}
                  >
                    重试
                  </button>
                </div>
              ) : null}

              {!loading && !failed && !hasProjects ? (
                <div className="tp-proj-empty">
                  <div className="tp-proj-empty-title">还没有项目</div>
                  <div className="tp-proj-empty-sub">新建一个项目作为当前上下文。</div>
                </div>
              ) : null}

              {projects.map((project) => {
                const selected = project.id === currentProject?.id
                return (
                  <div
                    key={project.id}
                    id={`${menuId}-opt-${project.id}`}
                    role="option"
                    aria-selected={selected}
                    tabIndex={-1}
                    className={`tp-proj-opt${selected ? ' is-current' : ''}`}
                    data-tp-proj-item
                    data-project-id={project.id}
                    title={project.description ?? undefined}
                    onClick={() => handleSelect(project)}
                  >
                    <span className="tp-proj-opt-ic" aria-hidden="true">
                      {projectInitial(project.name)}
                    </span>
                    <span className="tp-proj-opt-main">
                      <span className="tp-proj-opt-name">{project.name}</span>
                      <span className="tp-proj-opt-id">{project.id}</span>
                    </span>
                    <span className="tp-proj-opt-check" aria-hidden="true">
                      {selected ? '✓' : ''}
                    </span>
                  </div>
                )
              })}

              <div className="tp-proj-menu-sep" role="presentation" />
              <button
                type="button"
                className="tp-proj-new"
                data-tp-proj-item
                onClick={handleCreateClick}
              >
                <span className="tp-proj-new-plus" aria-hidden="true">
                  ＋
                </span>
                <span>新建项目</span>
              </button>
            </div>,
            document.body,
          )
        : null}

      {creating ? <NewProjectModal onClose={closeCreateModal} /> : null}
    </div>
  )
}
