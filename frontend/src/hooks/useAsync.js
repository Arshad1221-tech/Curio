import { useCallback, useEffect, useRef, useState } from 'react'

/**
 * Run an async loader with cancellation and stale-response protection.
 * `loader(signal)` is re-run whenever `deps` change; `reload()` re-runs it
 * while keeping the previous data visible (no flashing skeletons).
 */
export function useAsync(loader, deps = [], { enabled = true } = {}) {
  const [state, setState] = useState({ data: undefined, error: null, loading: enabled })
  const runId = useRef(0)
  const loaderRef = useRef(loader)
  loaderRef.current = loader

  const run = useCallback(() => {
    if (!enabled) return () => {}
    const id = ++runId.current
    const controller = new AbortController()
    setState((s) => ({ ...s, loading: true, error: null }))
    Promise.resolve()
      .then(() => loaderRef.current(controller.signal))
      .then((data) => {
        if (id === runId.current) setState({ data, error: null, loading: false })
      })
      .catch((error) => {
        if (error?.name === 'AbortError' || id !== runId.current) return
        setState((s) => ({ ...s, error, loading: false }))
      })
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, ...deps])

  useEffect(() => run(), [run])

  return { ...state, reload: run, setData: (data) => setState((s) => ({ ...s, data })) }
}
