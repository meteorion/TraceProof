import type { ReactNode } from 'react'

export type IconName =
  | 'overview'
  | 'workbench'
  | 'library'
  | 'exec'
  | 'report'
  | 'sources'
  | 'eval'
  | 'explore'
  | 'check'
  | 'arrow'

const PATHS: Record<IconName, ReactNode> = {
  overview: (
    <>
      <rect x="2" y="2" width="5" height="5" rx="1.2" />
      <rect x="9" y="2" width="5" height="5" rx="1.2" />
      <rect x="2" y="9" width="5" height="5" rx="1.2" />
      <rect x="9" y="9" width="5" height="5" rx="1.2" />
    </>
  ),
  workbench: (
    <>
      <circle cx="8" cy="8" r="2.6" />
      <path d="M8 2v2.2M8 11.8V14M2 8h2.2M11.8 8H14" />
    </>
  ),
  library: (
    <>
      <rect x="2.2" y="3" width="11.6" height="2.6" rx="1" />
      <rect x="2.2" y="6.8" width="11.6" height="2.6" rx="1" />
      <rect x="2.2" y="10.6" width="7.4" height="2.6" rx="1" />
    </>
  ),
  exec: <path d="M4 3.2l8.2 4.8L4 12.8V3.2z" />,
  report: (
    <>
      <path d="M4 2.5h6l2.5 2.5v8.5H4z" />
      <path d="M6 8h4M6 10.5h4M6 5.5h2" />
    </>
  ),
  sources: (
    <>
      <ellipse cx="8" cy="4" rx="5" ry="2" />
      <path d="M3 4v4c0 1.1 2.2 2 5 2s5-.9 5-2V4M3 8v4c0 1.1 2.2 2 5 2s5-.9 5-2V8" />
    </>
  ),
  eval: <path d="M3 13V7M8 13V3M13 13V9" />,
  explore: (
    <>
      <rect x="2" y="3" width="12" height="8.5" rx="1.3" />
      <path d="M5 14h6M8 11.5V14M5.2 7.8l1.9-1.7 1.6 1.2 2.3-2.2" />
    </>
  ),
  check: <path d="M3.5 8.4l2.8 2.8 6.2-6.6" />,
  arrow: <path d="M3 8h9M9 5l3 3-3 3" />,
}

export function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.4}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {PATHS[name]}
    </svg>
  )
}
