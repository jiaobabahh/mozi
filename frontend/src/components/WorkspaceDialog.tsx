import { useLayoutEffect, useRef, type ReactNode } from 'react'
import { onPlatform } from '../services/platformTransport'

interface ModalProps {
  onClose: () => void
  children: ReactNode
}

interface SurfaceProps extends ModalProps {
  titleId: string
  dismissOutside?: boolean
}

// Native modals keep keyboard focus and Escape local to the current operation.
// When the invoking menu has closed, return focus to its persistent toggle.
export function WorkspaceModal({ titleId, onClose, children, dismissOutside = true }: SurfaceProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => {
    const node = dialog.current
    if (!node) return
    node.showModal()
    node.querySelector('input')?.focus()
    return () => {
      node.close()
      if (document.activeElement === document.body) {
        document.querySelector<HTMLButtonElement>('.expert-actions-toggle')?.focus({ preventScroll: true })
      }
    }
  }, [])
  return (
    <dialog ref={dialog} className="mz-dialog" aria-labelledby={titleId}
      onCancel={event => { event.preventDefault(); onClose() }}
      onClick={event => { if (event.target === event.currentTarget && dismissOutside) onClose() }}>
      {children}
    </dialog>
  )
}

export function WorkspaceDialog({ kind, onClose, children }: ModalProps & { kind: 'intent' | 'result' }) {
  const intent = kind === 'intent'
  const title = intent ? 'ai-command-title' : 'dispatch-modal-title'
  const classes = 'glass-panel ' + (intent ? 'ai-command-panel' : 'dispatch-modal')
  if (onPlatform()) return (
    <WorkspaceModal titleId={title} onClose={onClose} dismissOutside={intent}>
      <section className={classes}>{children}</section>
    </WorkspaceModal>
  )
  return <>
    {intent && <button className="ai-command-backdrop" type="button" aria-label="关闭 AI 意图派单窗口" onClick={onClose} />}
    <div className={intent ? 'ai-command-dock' : 'dispatch-modal-backdrop'}>
      <section className={classes} role="dialog" aria-modal="true" aria-labelledby={title}>{children}</section>
    </div>
  </>
}
