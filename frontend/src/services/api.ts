import { simulationFetch } from './platformTransport.ts'

// Cover both response headers and body reads with the same deadline.
// Mutations are never retried: a timeout does not mean the server rolled back.
//
// 网关类状态码（502/503/504）代表“前端到后端的连接本身有问题”：Vite 开发代理或
// nginx 在连不上 backend 时会返回空响应体，此时报“无效数据”会掩盖真实原因，
// 必须给出可以直接照做的中文提示。
const GATEWAY_MESSAGES: Record<number, string> = {
  502: '后端服务不可达（网关 502）：请确认 backend 已启动并监听 127.0.0.1:8001 后重试',
  503: '后端服务暂不可用（503）：服务可能正在重启，请稍后重试',
  504: '后端服务响应超时（504）：请检查后端负载后重试',
}

function describeFailure(status: number) {
  return GATEWAY_MESSAGES[status] ?? `服务器返回 ${status}`
}

export async function requestJson(
  url: string,
  options: RequestInit = {},
  timeoutMs = 15000,
): Promise<unknown> {
  const writes = !['GET', 'HEAD', 'OPTIONS'].includes((options.method ?? 'GET').toUpperCase())
  const controller = new AbortController()
  const abort = () => controller.abort(options.signal?.reason)
  if (options.signal?.aborted) abort()
  else options.signal?.addEventListener('abort', abort, { once: true })
  let timedOut = false
  let responded = false
  const timer = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)
  try {
    const response = await simulationFetch(url, { ...options, signal: controller.signal })
    responded = true
    const body = await response.text()
    let payload: unknown
    try {
      payload = JSON.parse(body)
    } catch {
      // 网关错误（502/503/504）的响应体是空的或 HTML，这里要保留状态码语义。
      throw new Error(response.ok ? '服务器返回了无效数据' : describeFailure(response.status))
    }
    if (!response.ok) {
      const detail = typeof payload === 'object' && payload !== null &&
        'detail' in payload && typeof payload.detail === 'string'
        ? payload.detail : describeFailure(response.status)
      throw new Error(detail)
    }
    return payload
  } catch (error) {
    if (timedOut) {
      throw new Error(writes
        ? '请求超时，请先查看任务及实时状态，确认结果后再操作'
        : '请求超时，请检查后端连接')
    }
    if (writes && error instanceof TypeError && !controller.signal.aborted) {
      throw new Error('连接中断，操作结果尚未确认。请先查看最新状态或历史记录，确认结果后再操作。')
    }
    // fetch 本身失败（后端未启动 / 端口不通 / 开发代理不可达）只会抛 TypeError，
    // 直接透传会让用户看到 “Failed to fetch”，这里统一转成可照做的中文提示。
    if (!responded && error instanceof TypeError) {
      throw new Error('无法连接后端服务：请确认 backend 已启动（默认监听 127.0.0.1:8001）')
    }
    throw error
  } finally {
    clearTimeout(timer)
    options.signal?.removeEventListener('abort', abort)
  }
}
