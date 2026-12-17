// Hold (touch or mouse) or right-click: how the desk opens a thing's menu. A hold that moves turns
// back into a scroll, and the click that ends a hold is swallowed so it does not also tap.
import { useRef } from 'preact/hooks'

const HOLD_MS = 480
const SLOP_PX = 10

export function usePress(onMenu: () => void) {
  const s = useRef({ timer: 0, x: 0, y: 0, fired: false })
  const cancel = () => window.clearTimeout(s.current.timer)
  return {
    onPointerDown: (e: PointerEvent) => {
      if (e.pointerType === 'mouse' && e.button !== 0) return
      cancel()
      s.current.fired = false
      s.current.x = e.clientX
      s.current.y = e.clientY
      s.current.timer = window.setTimeout(() => {
        s.current.fired = true
        onMenu()
      }, HOLD_MS)
    },
    onPointerMove: (e: PointerEvent) => {
      if (Math.hypot(e.clientX - s.current.x, e.clientY - s.current.y) > SLOP_PX) cancel()
    },
    onPointerUp: cancel,
    onPointerCancel: cancel,
    onPointerLeave: cancel,
    onContextMenu: (e: MouseEvent) => {
      e.preventDefault()
      cancel()
      onMenu()
    },
    onClickCapture: (e: MouseEvent) => {
      if (s.current.fired) {
        e.preventDefault()
        e.stopPropagation()
        s.current.fired = false
      }
    },
  }
}

/** The emoji the desk offers for a reaction. */
export const REACTIONS = ['👍', '❤️', '😂', '😮', '🙏', '👎']
