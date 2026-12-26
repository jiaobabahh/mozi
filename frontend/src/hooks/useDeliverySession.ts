import { useEffect, useState, useSyncExternalStore } from 'react'
import { createDeliverySession } from '../services/deliverySession'
import { onPlatform } from '../services/platformTransport'

const key = 'mozi-delivery-run'

export function savedDeliveryRun() {
  try { return sessionStorage.getItem(key) }
  catch { return null }
}

export function rememberDeliveryRun(id: string | null) {
  try {
    if (id === null) sessionStorage.removeItem(key)
    else sessionStorage.setItem(key, id)
    if (onPlatform() && id && /^[a-f0-9]{32}$/.test(id)) {
      window.history.replaceState(null, '', '/sky#run=' + id)
    }
  } catch {
    // Disabled browser storage must not turn a confirmed server write into a failed action.
  }
}

export function useDeliverySession(initialId: string | null, active: boolean) {
  const [session] = useState(() => createDeliverySession(initialId, { remember: rememberDeliveryRun }))
  const state = useSyncExternalStore(session.subscribe, session.getState)
  useEffect(() => active ? session.connect() : undefined, [session, active])
  return { session, state }
}

export type LiveDelivery = ReturnType<typeof useDeliverySession>
