import { useCallback, useState } from 'react'

/**
 * State kept in this browser between visits: a preference, never data. What cannot be read, or
 * fails `accept`, gives `initial`; what cannot be written is simply not kept.
 */
export function useStored<T>(key: string, initial: T, accept: (value: unknown) => value is T) {
  const [value, setValue] = useState<T>(() => {
    try {
      const stored: unknown = JSON.parse(localStorage.getItem(key) ?? 'null')
      return accept(stored) ? stored : initial
    } catch {
      return initial
    }
  })
  const store = useCallback(
    (next: T) => {
      setValue(next)
      try {
        localStorage.setItem(key, JSON.stringify(next))
      } catch {
        // Private browsing or a full storage: the choice lasts until the page is closed.
      }
    },
    [key],
  )
  return [value, store] as const
}
