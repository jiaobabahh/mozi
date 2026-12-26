import { requestJson } from './api.ts'
import { isDeliverySnapshot, shouldPollDelivery, type DeliveryRunSnapshot } from './deliveryRuntime.ts'
import type { DeliveryPlan, DeliveryPoint } from './deliveryPlayback.ts'

type Action = 'create' | 'import' | 'control' | 'orders' | 'zones' | 'faults' | 'save'
const keyFields: Partial<Record<Action, 'id' | 'request_id'>> = {
  create: 'request_id', import: 'request_id', orders: 'request_id', zones: 'id', faults: 'id',
}
interface SessionState {
  runId: string | null
  snapshot: (DeliveryRunSnapshot & { plan: DeliveryPlan }) | null
  selectedId: string | null
  actionError: string | null
  syncError: string | null
  historyRefresh: number
  busy: boolean
  replay: boolean
}

interface Options {
  request?: typeof requestJson
  remember: (id: string | null) => void
  clock?: Pick<Window, 'setTimeout' | 'clearTimeout'>
}

const runs = '/api/delivery/runs'
const runPath = (id: string) => `${runs}/${encodeURIComponent(id)}`
const isPoint = (p: DeliveryPoint) => p && [p.lon, p.lat, p.alt].every(Number.isFinite)

function usablePlan(plan: DeliveryPlan) {
  return plan && isPoint(plan.center) && Array.isArray(plan.stations) && plan.stations.every(isPoint)
    && Array.isArray(plan.drones) && plan.drones.every(d => isPoint(d?.home))
    && Array.isArray(plan.obstacles) && plan.obstacles.every(o => Array.isArray(o?.corners) && o.corners.every(isPoint))
    && Array.isArray(plan.optimized?.jobs) && plan.optimized.jobs.every(job =>
      isPoint(job?.pickup) && isPoint(job.dropoff) && Array.isArray(job.timeline) && job.timeline.length && job.timeline.every(isPoint))
}

/** One owner for the visible run, its matching map revision, and the next read. */
export function createDeliverySession(initialId: string | null, { request = requestJson, remember, clock = globalThis }: Options) {
  let state: SessionState = {
    runId: initialId, snapshot: null, selectedId: null, actionError: null, syncError: null,
    historyRefresh: 0, busy: false, replay: false,
  }
  const listeners = new Set<() => void>()
  function publish(changes: Partial<SessionState>) {
    state = { ...state, ...changes }
    for (const notify of listeners) notify()
  }
  function subscribe(notify: () => void) {
    listeners.add(notify)
    return () => { listeners.delete(notify) }
  }

  let active = false
  let timer: number | undefined
  let read: AbortController | undefined
  let operation: AbortController | undefined
  let needPlan = true
  const pendingKeys = new Map<Action, { scope: string | null; id: string }>()

  function cancelRead() {
    clock.clearTimeout(timer)
    timer = undefined
    read?.abort()
    read = undefined
  }

  function schedule() {
    if (!active || operation || state.replay || !state.runId || !shouldPollDelivery(state.snapshot)) return
    clock.clearTimeout(timer)
    timer = clock.setTimeout(() => void poll(), 500)
  }

  function accept(value: unknown, expected: string | null, requirePlan: boolean, changes: Partial<SessionState>) {
    if (!isDeliverySnapshot(value) || !value.id || !Number.isSafeInteger(value.revision) || value.revision < 0
      || !Number.isFinite(value.time) || !value.metrics || !Array.isArray(value.events) || !Array.isArray(value.zones)
      || !value.drones.every(drone => isPoint(drone?.position))) throw new Error('运行状态格式不正确')
    if (expected !== null && value.id !== expected) throw new Error('返回的运行实例不匹配，请重新打开')
    const same = state.snapshot?.id === value.id
    const unchanged = same && value.revision === state.snapshot?.revision
    if (same && state.snapshot && value.revision < state.snapshot.revision) {
      throw new Error('收到旧版本的运行状态，请刷新')
    }
    // Control replies often repeat the full plan. Keep object identity stable so
    // Cesium doesn't rebuild a scene on pause, speed change or checkpoint save.
    const plan = unchanged ? state.snapshot?.plan : value.plan
    if (!plan || (requirePlan && !value.plan) || (value.plan !== undefined && !usablePlan(value.plan))) {
      throw new Error('缺少该版本的完整航线，正在重新读取')
    }
    const snapshot = { ...value, plan }
    const selectedId = same && value.orders.some(order => order.id === state.selectedId)
      ? state.selectedId : plan.optimized.jobs[0]?.id ?? null
    if (!same) remember(value.id)
    needPlan = false
    publish({ ...changes, runId: value.id, snapshot, selectedId, syncError: null })
    return snapshot
  }

  async function poll(manual = false) {
    const { runId, replay, snapshot } = state
    if (!active || !runId || replay || operation || (!manual && !shouldPollDelivery(snapshot))) return
    cancelRead()
    const controller = read = new AbortController()
    const revision = needPlan || !snapshot ? -1 : snapshot.revision
    try {
      const result = await request(`${runPath(runId)}?revision=${revision}`, { signal: controller.signal })
      if (read !== controller) return
      accept(result, runId, revision === -1, manual ? { actionError: null } : {})
    } catch (cause) {
      if (read !== controller) return
      needPlan = true
      publish({ syncError: cause instanceof Error ? cause.message : '状态刷新失败' })
    } finally {
      if (read === controller) {
        read = undefined
        schedule()
      }
    }
  }

  // Interrupt the read, never repeat a POST. The operation token also guards
  // against delayed completions after a component unmount or StrictMode restart.
  async function perform<T>(work: (signal: AbortSignal) => Promise<T>) {
    if (!active || operation || state.replay) return
    cancelRead()
    const controller = operation = new AbortController()
    publish({ busy: true, actionError: null })
    try {
      const result = await work(controller.signal)
      if (operation === controller) return result
    } catch (cause) {
      if (operation === controller) {
        needPlan = true
        publish({ actionError: cause instanceof Error ? cause.message : '操作失败，请刷新状态后确认结果' })
      }
    } finally {
      if (operation === controller) {
        operation = undefined
        publish({ busy: false })
        schedule()
      }
    }
  }

  function mutate(action: Action, body: Record<string, unknown>) {
    const { runId } = state
    const creates = action === 'create' || action === 'import'
    if (!creates && !runId) return
    const url = action === 'import' ? '/api/delivery/scenes/import'
      : action === 'create' ? runs : `${runPath(runId!)}/${action}`
    return perform(async signal => {
      // A timeout can follow a successful commit. Reuse the key only when the
      // operator retries, and leave existing identifiers (e.g. zone removal) alone.
      const field = keyFields[action]
      const generate = field && !(field in body)
      const scope = creates ? null : runId
      let payload = body
      if (generate) {
        const pending = pendingKeys.get(action)
        const id = pending?.scope === scope ? pending.id : crypto.randomUUID()
        pendingKeys.set(action, { scope, id })
        payload = { ...body, [field]: id }
      }
      const result = await request(url, {
        signal, method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
      })
      if (signal.aborted) return
      const accepted = accept(result, scope, creates, {
        historyRefresh: state.historyRefresh + 1, actionError: null,
      })
      if (generate) pendingKeys.delete(action)
      return accepted
    })
  }

  async function open(id: string) {
    await perform(async signal => {
      const result = await request(runPath(id), { signal })
      if (!signal.aborted) accept(result, id, true, { actionError: null })
    })
  }

  function exportScene() {
    const { runId } = state
    if (runId) return perform(signal => request(`${runPath(runId)}/export`, { signal }))
  }

  function connect() {
    active = true
    if (state.busy || state.replay) publish({ busy: false, replay: false })
    void poll()
    return () => {
      active = false
      cancelRead()
      operation?.abort()
      operation = undefined
    }
  }

  function setReplay(replay: boolean) {
    if (operation || replay === state.replay) return
    cancelRead()
    publish({ replay })
    if (!replay) void poll()
  }

  function clear() {
    if (operation || state.replay) return
    cancelRead()
    remember(null)
    needPlan = true
    publish({ runId: null, snapshot: null, selectedId: null, syncError: null, actionError: null })
  }

  return {
    getState: () => state, subscribe, connect, setReplay, open, mutate, exportScene, clear,
    fail: (actionError: string) => publish({ actionError }),
    select: (selectedId: string) => publish({ selectedId }),
    refresh: () => state.runId ? void poll(true) : publish({ actionError: null }),
  }
}
