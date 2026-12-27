/**
 * 对话框无障碍行为：初始焦点、Tab 焦点陷阱、Esc 关闭、关闭后恢复触发元素焦点。
 *
 * 用法：
 *   const { containerRef } = useDialogBehavior(open, onClose)
 *   <div role="dialog" aria-modal="true" ref={containerRef} tabIndex={-1}>...</div>
 *
 * - 优先聚焦容器内的 `[data-autofocus]`，否则第一个可聚焦元素，再否则聚焦容器本身。
 * - `active` 为 false 时不劫持焦点；关闭（或卸载）时把焦点还给打开前的元素。
 * - 打开期间锁定 body 滚动。
 */

import { useEffect, useRef } from 'react'
import type { RefObject } from 'react'

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  'summary',
  '[tabindex]:not([tabindex="-1"])',
].join(', ')

export function getFocusableElements(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(element => {
    if (element.hasAttribute('hidden')) return false
    if (element.getAttribute('aria-hidden') === 'true') return false
    return element.getClientRects().length > 0
  })
}

export function useDialogBehavior<T extends HTMLElement = HTMLDivElement>(
  active: boolean,
  onClose: () => void,
): { containerRef: RefObject<T | null> } {
  const containerRef = useRef<T>(null)
  const onCloseRef = useRef(onClose)
  useEffect(() => {
    onCloseRef.current = onClose
  }, [onClose])

  useEffect(() => {
    if (!active) return undefined
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const focusTimer = window.setTimeout(() => {
      const container = containerRef.current
      if (!container) return
      const preferred = container.querySelector<HTMLElement>('[data-autofocus]')
      const target = preferred ?? getFocusableElements(container)[0] ?? container
      target.focus({ preventScroll: true })
    }, 0)

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab') return
      const container = containerRef.current
      if (!container) return
      const focusable = getFocusableElements(container)
      if (focusable.length === 0) {
        event.preventDefault()
        container.focus({ preventScroll: true })
        return
      }
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      const activeElement = document.activeElement
      if (event.shiftKey && (activeElement === first || !container.contains(activeElement))) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }

    document.addEventListener('keydown', onKeyDown)
    return () => {
      window.clearTimeout(focusTimer)
      document.removeEventListener('keydown', onKeyDown)
      document.body.style.overflow = previousOverflow
      if (previousFocus && document.contains(previousFocus)) previousFocus.focus({ preventScroll: true })
    }
  }, [active])

  return { containerRef }
}
