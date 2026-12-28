import { requestJson } from './api.ts'
import { faultTargets } from './continuousDispatch.ts'
import { indexAirways, validNetwork, validOptimization, type AirwayChoice } from './cityAirways.ts'
import { isDeliverySnapshot, shouldPollDelivery, type DeliveryRunSnapshot } from './deliveryRuntime.ts'
import type { DeliveryPlan, DeliveryPoint } from './deliveryPlayback.ts'

type Action = 'create' | 'import' | 'control' | 'orders' | 'zones' | 'faults' | 'save' | 'airways'
const keyFields: Partial<Record<Action, 'id' | 'request_id'>> = {
  create: 'request_id', import: 'request_id', orders: 'request_id', zones: 'id', faults: 'id',
  airways: 'request_id',
}
interface SessionState {
  runId: string | null
  snapshot: (DeliveryRunSnapshot & { plan: DeliveryPlan }) | null
  selectedId: string | null
  airwayChoices: AirwayChoice[]
  selectedEdge: string | null
  actionError: string | null
  syncError: string | null
  historyRefresh: number
  sourceRefresh: number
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
    && (plan.network === undefined || validNetwork(plan.network))
    && (plan.optimized?.optimization === undefined || validOptimization(plan.optimized.optimization))
    && Array.isArray(plan.drones) && plan.drones.every(d => isPoint(d?.home))
    && Array.isArray(plan.obstacles) && plan.obstacles.every(o => Array.isArray(o?.corners) && o.corners.every(isPoint))
    && Array.isArray(plan.optimized?.jobs) && plan.optimized.jobs.every(job =>
      isPoint(job?.pickup) && isPoint(job.dropoff) && Array.isArray(job.timeline) && job.timeline.length && job.timeline.every(isPoint)
      && (job.manifest === undefined || (Array.isArray(job.manifest) && job.manifest.length === 2
        && job.manifest[0]?.id === job.id && job.manifest[0].id !== job.manifest[1]?.id
        && job.manifest.every(stop => typeof stop?.id === 'string' && isPoint(stop.dropoff)
          && Number.isFinite(stop.delivered_at) && Number.isFinite(stop.battery_at_delivery))))
      && (job.separation_seconds === undefined || (Number.isFinite(job.separation_seconds) && job.separation_seconds >= 0)))
}

/** One owner for the visible run, its matching map revision, and the next read. */
export function createDeliverySession(initialId: string | null, { request = requestJson, remember, clock = globalThis }: Options) {
  let state: SessionState = {
    runId: initialId, snapshot: null, selectedId: null, actionError: null, syncError: null,
    airwayChoices: [], selectedEdge: null,
    historyRefresh: 0, sourceRefresh: 0, busy: false, replay: false,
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
  let routes: ReturnType<typeof indexAirways> | undefined
  let pinnedEdge: string | null = null
  const pendingKeys = new Map<Action | 'sync', { scope: string | null; id: string }>()

  function requestId(action: Action | 'sync', scope: string | null) {
    const pending = pendingKeys.get(action)
    if (pending?.scope === scope) return pending.id
    const id = crypto.randomUUID()
    pendingKeys.set(action, { scope, id })
    return id
  }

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
    const unchanged = same && value.revision === state.snapshot?.revision &&
      (!value.plan || value.plan.network?.revision === state.snapshot?.plan.network?.revision)
    if (same && state.snapshot && (value.revision < state.snapshot.revision ||
      value.plan?.network && state.snapshot.plan.network && value.plan.network.revision < state.snapshot.plan.network.revision)) {
      throw new Error('收到旧版本的运行状态，请刷新')
    }
    // Control replies often repeat the full plan. Keep object identity stable so
    // Cesium doesn't rebuild a scene on pause, speed change or checkpoint save.
    const plan = unchanged ? state.snapshot?.plan : value.plan
    if (!plan || (requirePlan && !value.plan) || (value.plan !== undefined && !usablePlan(value.plan))
      || (value.continuous?.city_network && !plan.network)) {
      throw new Error('缺少该版本的完整航线，正在重新读取')
    }
    const snapshot = { ...value, plan }
    // A linked task can already be selected while it is waiting for its release.
    const inputs = value.continuous ? value.input_events : undefined
    const selectedId = same && (value.orders.some(order => order.id === state.selectedId)
      || inputs?.some(event => event.order_id === state.selectedId))
      ? state.selectedId : plan.optimized.jobs[0]?.id ?? inputs?.[0]?.order_id ?? null
    if (!same) remember(value.id)
    if (!unchanged) routes = plan.network && indexAirways(plan.network, plan.optimized.jobs)
    const airwayChoices = routes && value.state !== 'STOPPED' ? routes(value.time) : []
    if (!same || !airwayChoices.some(choice => choice.edge.id === pinnedEdge)) pinnedEdge = null
    const selectedEdge = pinnedEdge ?? airwayChoices[0]?.edge.id ?? null
    needPlan = false
    publish({ ...changes, runId: value.id, snapshot, selectedId, airwayChoices, selectedEdge, syncError: null })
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
    if (state.snapshot?.dispatch_snapshot && (action === 'orders' || action === 'zones' || action === 'faults')) {
      publish({ actionError: '快照航线已固定。调整调度条件后请在运行中心重新推演。' })
      return
    }
    const run = state.snapshot
    if (action === 'airways' && (!run?.continuous?.city_network || !run.continuous.coordinated
      || !['RUNNING', 'PAUSED'].includes(run.state) || !run.plan.network
      || body.revision !== run.plan.network.revision || body.edge_id !== state.selectedEdge
      || !state.airwayChoices.some(({ edge }) => edge.id === body.edge_id && body.closed === !edge.closed))) {
      publish({ actionError: '该航段已不可调整，请确认最新航线并重新选择。' })
      return
    }
    if (run?.continuous && (action === 'zones' || action === 'faults') && !(action === 'faults'
      && run.state === 'PAUSED' && body.kind === 'DRONE_FAILURE' && body.at === run.time
      && faultTargets(run).some(drone => drone.id === body.drone_id))) {
      publish({ actionError: run.continuous.coordinated ? '协同调度仅支持暂停后对当前执行任务的设备安排故障。'
        : '连续调度支持动态插单。禁飞区和故障演练请使用独立仿真。' })
      return
    }
    const url = action === 'import' ? '/api/delivery/scenes/import'
      : action === 'create' ? runs : `${runPath(runId!)}/${action}`
    return perform(async signal => {
      // A timeout can follow a successful commit. Reuse the key only when the
      // operator retries, and leave existing identifiers (e.g. zone removal) alone.
      if (action === 'airways') pinnedEdge = state.selectedEdge
      const field = keyFields[action]
      const generate = field && !(field in body)
      const scope = creates ? null : runId
      let payload = body
      if (generate) {
        const key = action === 'airways' ? JSON.stringify([scope, body.edge_id, body.closed, body.revision])
          : action === 'faults' && run?.continuous ? JSON.stringify([scope, body.drone_id, body.at]) : scope
        payload = { ...body, [field]: requestId(action, key) }
      }
      const result = await request(url, {
        signal, method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
      })
      if (signal.aborted) return
      const accepted = accept(result, scope, creates || action === 'airways', {
        historyRefresh: state.historyRefresh + 1, actionError: null,
      })
      if (generate) pendingKeys.delete(action)
      // Concurrent inserts or a retried request can put a different order last.
      const submitted = action === 'orders' && accepted.continuous
        ? accepted.input_events?.find(event => event.request_id === payload.request_id) : undefined
      return { ...accepted, submitted }
    })
  }

  // Explicit import only. Polling state and refreshing the authorized source
  // labels are reads, and must never consume more orders on their own.
  async function syncWaiting() {
    const run = state.snapshot
    if (!run?.continuous?.coordinated || run.continuous.source !== 'orders' || run.state === 'STOPPED') return
    const receipt = await perform(async signal => {
      const response = await request('/api/platform/runs/' + encodeURIComponent(run.id) + '/sync', {
        signal, method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request_id: requestId('sync', run.id) }),
      }) as { added: number; skipped: number }
      if (signal.aborted) return
      if (![response?.added, response?.skipped].every(n => Number.isSafeInteger(n) && n >= 0)) {
        throw new Error('同步回执无效，请核对任务清单')
      }
      pendingKeys.delete('sync')
      needPlan = true
      publish({ sourceRefresh: state.sourceRefresh + 1, historyRefresh: state.historyRefresh + 1 })
      return response
    })
    if (receipt && run.id === state.runId) void poll(true)
    return receipt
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
    routes = undefined
    pinnedEdge = null
    publish({ runId: null, snapshot: null, selectedId: null, selectedEdge: null, airwayChoices: [], syncError: null, actionError: null })
  }

  return {
    getState: () => state, subscribe, connect, setReplay, open, mutate, syncWaiting, exportScene, clear,
    fail: (actionError: string) => publish({ actionError }),
    select: (selectedId: string) => publish({ selectedId }),
    selectEdge: (selectedEdge: string) => {
      if (state.airwayChoices.some(choice => choice.edge.id === selectedEdge)) {
        pinnedEdge = selectedEdge
        publish({ selectedEdge })
      }
    },
    refresh: () => state.runId ? void poll(true) : publish({ actionError: null }),
  }
}
