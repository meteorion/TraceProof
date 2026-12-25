/** 浅 / 暗主题与舒适 / 紧凑密度：写入 `<html data-theme data-density>` 并持久化。 */

import { useCallback, useEffect, useState } from 'react'

export type Theme = 'light' | 'dark'
export type Density = 'comfortable' | 'dense'

export const THEME_KEY = 'traceproof.theme'
export const DENSITY_KEY = 'traceproof.density'

function readStored<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  try {
    const value = localStorage.getItem(key)
    return value && (allowed as readonly string[]).includes(value) ? (value as T) : fallback
  } catch {
    return fallback
  }
}

function writeStored(key: string, value: string): void {
  try {
    localStorage.setItem(key, value)
  } catch {
    // 隐私模式等不可写场景忽略
  }
}

export interface Appearance {
  theme: Theme
  density: Density
  toggleTheme: () => void
  toggleDensity: () => void
}

export function useAppearance(): Appearance {
  const [theme, setTheme] = useState<Theme>(() =>
    readStored(THEME_KEY, ['light', 'dark'] as const, 'light'),
  )
  const [density, setDensity] = useState<Density>(() =>
    readStored(DENSITY_KEY, ['comfortable', 'dense'] as const, 'comfortable'),
  )

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme)
    writeStored(THEME_KEY, theme)
  }, [theme])

  useEffect(() => {
    document.documentElement.setAttribute('data-density', density)
    writeStored(DENSITY_KEY, density)
  }, [density])

  const toggleTheme = useCallback(() => setTheme((t) => (t === 'dark' ? 'light' : 'dark')), [])
  const toggleDensity = useCallback(
    () => setDensity((d) => (d === 'dense' ? 'comfortable' : 'dense')),
    [],
  )

  return { theme, density, toggleTheme, toggleDensity }
}
