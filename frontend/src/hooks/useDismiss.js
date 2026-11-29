import { useEffect } from 'react'

/** Call `onDismiss` on Escape or on a pointer press outside `ref` (menus, popovers). */
export function useDismiss(ref, onDismiss, active = true) {
  useEffect(() => {
    if (!active) return undefined
    const onKey = (event) => event.key === 'Escape' && onDismiss()
    const onPointer = (event) => ref.current && !ref.current.contains(event.target) && onDismiss()
    document.addEventListener('keydown', onKey)
    document.addEventListener('pointerdown', onPointer)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('pointerdown', onPointer)
    }
  }, [ref, onDismiss, active])
}

/** Ctrl/Cmd + key shortcut. */
export function useHotkey(key, handler) {
  useEffect(() => {
    const onKey = (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === key) {
        event.preventDefault()
        handler()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [key, handler])
}
