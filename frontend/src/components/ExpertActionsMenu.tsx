import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Zap } from 'lucide-react'

/** Native top-layer popover: header stacking contexts cannot cover the actions. */
export function ExpertActionsMenu({ children }: { children: ReactNode }) {
  const anchor = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)

  const position = () => {
    if (!anchor.current || !menu.current) return
    const rect = anchor.current.getBoundingClientRect()
    const width = Math.min(320, window.innerWidth - 24)
    const top = Math.max(12, Math.min(rect.bottom + 8, window.innerHeight - 60))
    Object.assign(menu.current.style, {
      width: `${width}px`, left: `${Math.max(12, Math.min(rect.right - width, window.innerWidth - width - 12))}px`,
      top: `${top}px`, maxHeight: `${Math.max(1, window.innerHeight - top - 12)}px`,
    })
  }

  useEffect(() => {
    if (!open) return
    position()
    const observer = new ResizeObserver(position)
    if (anchor.current) observer.observe(anchor.current)
    window.addEventListener('resize', position)
    window.addEventListener('scroll', position, true)
    window.visualViewport?.addEventListener('resize', position)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', position)
      window.removeEventListener('scroll', position, true)
      window.visualViewport?.removeEventListener('resize', position)
    }
  }, [open])

  const close = () => { menu.current?.hidePopover(); anchor.current?.focus({ preventScroll: true }) }
  return <>
    <button ref={anchor} className="expert-actions-toggle" type="button" popoverTarget="expert-action-menu"
      aria-expanded={open} aria-controls="expert-action-menu" onClick={position}>
      <Zap size={14} /> 操作
    </button>
    <div ref={menu} id="expert-action-menu" className="expert-controls" popover="auto" aria-label="专家操作"
      onClickCapture={event => {
        const button = event.target instanceof Element ? event.target.closest('button') : null
        if (button && !button.disabled) close()
      }}
      onBeforeToggle={event => { if (event.newState === 'open') position() }}
      onToggle={event => {
        const isOpen = event.newState === 'open'
        setOpen(isOpen)
        if (isOpen) menu.current?.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus({ preventScroll: true })
      }}>
      {children}
    </div>
  </>
}
