import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'

/**
 * Hand-rolled list windowing: fixed row height, the rows in view plus `overscan` either side. Attach `listRef` and
 * `onScroll` to the scrolling element and render rows `first..last` at `top = index * rowH` inside a box of
 * `totalHeight`. The visible height is kept by a ResizeObserver.
 */
export function useWindowedRows(count: number, rowH: number, overscan: number) {
  const listRef = useRef<HTMLDivElement>(null)
  const [scrollTop, setScrollTop] = useState(0)
  const [height, setHeight] = useState(0)

  useLayoutEffect(() => {
    const el = listRef.current
    if (!el) return
    setHeight(el.clientHeight)
    const ro = new ResizeObserver((entries) => setHeight(entries[entries.length - 1].contentRect.height))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  // A shrinking list can leave the scroll position past its end.
  useEffect(() => { if (listRef.current && scrollTop > count * rowH) listRef.current.scrollTop = 0 }, [count, rowH, scrollTop])

  const scrollToTop = useCallback(() => {
    setScrollTop(0)
    if (listRef.current) listRef.current.scrollTop = 0
  }, [])
  const onScroll = useCallback((e: { currentTarget: { scrollTop: number } }) => setScrollTop(e.currentTarget.scrollTop), [])

  return {
    listRef, onScroll, scrollToTop,
    first: Math.max(0, Math.floor(scrollTop / rowH) - overscan),
    last: Math.min(count, Math.ceil((scrollTop + height) / rowH) + overscan),
    totalHeight: count * rowH,
  }
}
