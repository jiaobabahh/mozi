import {
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from 'react'

interface FloatingPanelProps {
  as?: 'div' | 'aside'
  className: string
  title: string
  children: ReactNode
  minWidth?: number
  minHeight?: number
  keepHeightOnMove?: boolean
  managed?: boolean
}

interface PanelLayout {
  left: number
  top: number
  width: number
  height: number
  widthResized: boolean
  heightResized: boolean
}

interface PointerSession {
  kind: 'move' | 'resize'
  edge?: ResizeEdge
  pointerId: number
  startX: number
  startY: number
  layout: PanelLayout
}

type ResizeEdge = 'n' | 'ne' | 'e' | 'se' | 's' | 'sw' | 'w' | 'nw'

const resizeEdges: { edge: ResizeEdge; label: string; orientation: 'horizontal' | 'vertical' }[] = [
  { edge: 'n', label: '上边缘', orientation: 'horizontal' },
  { edge: 'ne', label: '右上角', orientation: 'vertical' },
  { edge: 'e', label: '右边缘', orientation: 'vertical' },
  { edge: 'se', label: '右下角', orientation: 'vertical' },
  { edge: 's', label: '下边缘', orientation: 'horizontal' },
  { edge: 'sw', label: '左下角', orientation: 'vertical' },
  { edge: 'w', label: '左边缘', orientation: 'vertical' },
  { edge: 'nw', label: '左上角', orientation: 'vertical' },
]

const clamp = (value: number, min: number, max: number) =>
  Math.min(Math.max(value, min), max)

const clampSize = (size: number, minimum: number, available: number) => {
  const maximum = Math.max(1, available)
  return clamp(size, Math.min(minimum, maximum), maximum)
}

export function FloatingPanel({
  as = 'div',
  className,
  title,
  children,
  minWidth = 280,
  minHeight = 100,
  keepHeightOnMove = false,
  managed = false,
}: FloatingPanelProps) {
  const panelRef = useRef<HTMLElement | null>(null)
  const pointerSessionRef = useRef<PointerSession | null>(null)
  const layoutRef = useRef<PanelLayout | null>(null)
  const [layout, setLayout] = useState<PanelLayout | null>(null)
  const [isMoving, setIsMoving] = useState(false)

  const getCurrentLayout = () => {
    const panel = panelRef.current
    const parent = panel?.parentElement
    if (!panel || !parent) return null
    const panelRect = panel.getBoundingClientRect()
    const parentRect = parent.getBoundingClientRect()
    return {
      left: panelRect.left - parentRect.left,
      top: panelRect.top - parentRect.top,
      width: panelRect.width,
      height: panelRect.height,
      widthResized: layoutRef.current?.widthResized ?? false,
      heightResized: layoutRef.current?.heightResized ?? false,
    }
  }

  const resizeLayout = (
    current: PanelLayout,
    edge: ResizeEdge,
    deltaX: number,
    deltaY: number,
    parentWidth: number,
    parentHeight: number,
  ): PanelLayout => {
    let { left, top, width, height } = current

    if (edge.includes('e')) {
      width = clampSize(width + deltaX, minWidth, parentWidth - left)
    }
    if (edge.includes('s')) {
      height = clampSize(height + deltaY, minHeight, parentHeight - top)
    }
    if (edge.includes('w')) {
      const fixedRight = current.left + current.width
      const minLeft = Math.max(0, fixedRight - Math.min(minWidth, fixedRight))
      left = clamp(current.left + deltaX, 0, minLeft)
      width = fixedRight - left
    }
    if (edge.includes('n')) {
      const fixedBottom = current.top + current.height
      const minTop = Math.max(0, fixedBottom - Math.min(minHeight, fixedBottom))
      top = clamp(current.top + deltaY, 0, minTop)
      height = fixedBottom - top
    }

    return {
      left,
      top,
      width,
      height,
      widthResized: current.widthResized || edge.includes('e') || edge.includes('w'),
      heightResized: current.heightResized || edge.includes('n') || edge.includes('s'),
    }
  }

  const handleKeyboardAdjust = (
    event: KeyboardEvent<HTMLElement>,
    kind: PointerSession['kind'],
    edge?: ResizeEdge,
  ) => {
    if (!event.key.startsWith('Arrow')) return
    const panel = panelRef.current
    const parent = panel?.parentElement
    const currentLayout = getCurrentLayout()
    if (!panel || !parent || !currentLayout) return

    event.preventDefault()
    const parentRect = parent.getBoundingClientRect()
    const distance = event.shiftKey ? 40 : 10
    const horizontal = event.key === 'ArrowLeft' ? -distance : event.key === 'ArrowRight' ? distance : 0
    const vertical = event.key === 'ArrowUp' ? -distance : event.key === 'ArrowDown' ? distance : 0
    const nextLayout = kind === 'move'
      ? {
          ...currentLayout,
          left: clamp(currentLayout.left + horizontal, 0, Math.max(0, parentRect.width - currentLayout.width)),
          top: clamp(currentLayout.top + vertical, 0, Math.max(0, parentRect.height - currentLayout.height)),
        }
      : resizeLayout(
          currentLayout,
          edge ?? 'se',
          horizontal,
          vertical,
          parentRect.width,
          parentRect.height,
        )

    layoutRef.current = nextLayout
    setLayout(nextLayout)
  }

  const beginPointer = (
    event: PointerEvent<HTMLElement>,
    kind: PointerSession['kind'],
    edge?: ResizeEdge,
  ) => {
    const panel = panelRef.current
    const parent = panel?.parentElement
    if (!panel || !parent || event.button !== 0) return

    if (kind === 'move') {
      const target = event.target
      if (!(target instanceof Element)) return
      if (target.closest('button, a, input, select, textarea, [role="button"], [data-panel-no-drag]')) return
      if (!target.closest('.panel-heading, .air-ground-heading')) {
        let ancestor: Element | null = target
        while (ancestor) {
          const style = window.getComputedStyle(ancestor)
          const canScrollY = /(auto|scroll)/.test(style.overflowY) && ancestor.scrollHeight > ancestor.clientHeight
          const canScrollX = /(auto|scroll)/.test(style.overflowX) && ancestor.scrollWidth > ancestor.clientWidth
          if (canScrollY || canScrollX) return
          if (ancestor === panel) break
          ancestor = ancestor.parentElement
        }
      }
    }

    event.preventDefault()
    event.stopPropagation()
    const currentLayout = getCurrentLayout()
    if (!currentLayout) return

    pointerSessionRef.current = {
      kind,
      edge,
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      layout: currentLayout,
    }
    layoutRef.current = currentLayout
    setLayout(currentLayout)
    setIsMoving(kind === 'move')
    panel.setPointerCapture(event.pointerId)
  }

  const movePointer = (event: PointerEvent<HTMLElement>) => {
    const session = pointerSessionRef.current
    const panel = panelRef.current
    const parent = panel?.parentElement
    if (!session || session.pointerId !== event.pointerId || !panel || !parent) return

    const parentRect = parent.getBoundingClientRect()
    const deltaX = event.clientX - session.startX
    const deltaY = event.clientY - session.startY
    const nextLayout = session.kind === 'move'
      ? {
          ...session.layout,
          left: clamp(
            session.layout.left + deltaX,
            0,
            Math.max(0, parentRect.width - session.layout.width),
          ),
          top: clamp(
            session.layout.top + deltaY,
            0,
            Math.max(0, parentRect.height - session.layout.height),
          ),
        }
      : resizeLayout(
          session.layout,
          session.edge ?? 'se',
          deltaX,
          deltaY,
          parentRect.width,
          parentRect.height,
        )

    layoutRef.current = nextLayout
    setLayout(nextLayout)
  }

  const endPointer = (event: PointerEvent<HTMLElement>) => {
    if (pointerSessionRef.current?.pointerId !== event.pointerId) return
    pointerSessionRef.current = null
    setIsMoving(false)
    if (panelRef.current?.hasPointerCapture(event.pointerId)) {
      panelRef.current.releasePointerCapture(event.pointerId)
    }
  }

  const panelStyle: CSSProperties = layout && !managed
    ? {
        left: layout.left,
        top: layout.top,
        right: 'auto',
        bottom: 'auto',
        width: layout.width,
        height: layout.heightResized || keepHeightOnMove ? layout.height : undefined,
      }
    : {}

  const panelEvents = {
    onPointerDown: (event: PointerEvent<HTMLElement>) => beginPointer(event, 'move'),
    onPointerMove: movePointer,
    onPointerUp: endPointer,
    onPointerCancel: endPointer,
    onKeyDown: (event: KeyboardEvent<HTMLElement>) => {
      if (event.target === event.currentTarget) handleKeyboardAdjust(event, 'move')
    },
  }

  const content = (
    <>
      {children}
      {!managed && resizeEdges.map(({ edge, label, orientation }) => (
        <div
          key={edge}
          className={`floating-panel-resize-edge edge-${edge}`}
          role="separator"
          aria-orientation={orientation}
          aria-label={`调整${title}${label}`}
          tabIndex={0}
          onPointerDown={(event) => beginPointer(event, 'resize', edge)}
          onKeyDown={(event) => handleKeyboardAdjust(event, 'resize', edge)}
        />
      ))}
    </>
  )

  const classNames = [
    'floating-panel',
    !managed && layout?.widthResized ? 'is-width-resized' : '',
    !managed && layout?.heightResized ? 'is-height-resized' : '',
    isMoving ? 'is-moving' : '',
    className,
  ].filter(Boolean).join(' ')

  return as === 'aside' ? (
    <aside
      ref={(node) => { panelRef.current = node }}
      className={classNames}
      style={panelStyle}
      aria-label={title}
      tabIndex={managed ? undefined : 0}
      {...(managed ? {} : panelEvents)}
    >
      {content}
    </aside>
  ) : (
    <div
      ref={(node) => { panelRef.current = node }}
      className={classNames}
      style={panelStyle}
      aria-label={title}
      tabIndex={managed ? undefined : 0}
      {...(managed ? {} : panelEvents)}
    >
      {content}
    </div>
  )
}
