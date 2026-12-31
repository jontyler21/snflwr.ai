'use client'

import { createContext, useContext, useMemo, useState, type ReactNode } from 'react'
import { useReducedMotion } from 'framer-motion'

const Paused = createContext<{ paused: boolean; toggle: () => void }>({
  paused: false,
  toggle: () => {},
})

/** Lets a visitor stop everything on the page that moves by itself. */
export function MotionProvider({ children }: { children: ReactNode }) {
  const [paused, setPaused] = useState(false)
  const value = useMemo(() => ({ paused, toggle: () => setPaused((was) => !was) }), [paused])
  return <Paused.Provider value={value}>{children}</Paused.Provider>
}

/** True when nothing may move by itself: the visitor paused it here or in their system. */
export function useStill(): boolean {
  const prefersReducedMotion = useReducedMotion()
  return useContext(Paused).paused || !!prefersReducedMotion
}

/**
 * Movement that starts by itself and goes on needs a way to stop it (WCAG 2.2.2). It keeps
 * some people from reading what is beside it.
 */
export function PauseMotion() {
  const { paused, toggle } = useContext(Paused)
  const label = paused ? 'Resume the moving background' : 'Pause the moving background'
  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={label}
      title={label}
      className="motion-reduce:hidden fixed bottom-4 left-4 z-40 inline-flex items-center justify-center w-10 h-10 rounded-full border border-white/50 bg-[#070708] text-white/80 hover:text-white hover:border-white transition-colors"
    >
      <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
        {paused ? <path d="M6 3l15 9-15 9z" /> : <path d="M5 3h5v18H5zM14 3h5v18h-5z" />}
      </svg>
    </button>
  )
}
