import { createContext, useContext, type ReactNode } from 'react'
import { useStore } from 'zustand'
import type { AppState, AppStore } from './store'

const StoreContext = createContext<AppStore | null>(null)

/** Makes one app store available to `useApp` / `useAppStore` below it. */
export function StoreProvider({ store, children }: { store: AppStore; children?: ReactNode }) {
  return <StoreContext.Provider value={store}>{children}</StoreContext.Provider>
}

/** The raw store, for `getState()` and actions. */
export function useAppStore(): AppStore {
  const s = useContext(StoreContext)
  if (!s) throw new Error('useAppStore needs a <StoreProvider> above it')
  return s
}

/**
 * Subscribe to a slice of the store; the component re-renders when the slice changes (Object.is).
 * Wrap selectors that build objects or arrays in `useShallow` from 'zustand/react/shallow'.
 */
export function useApp<T>(selector: (s: AppState) => T): T {
  return useStore(useAppStore(), selector)
}
