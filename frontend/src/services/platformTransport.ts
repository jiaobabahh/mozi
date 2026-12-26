/** Shared only by the integrated local build. Never send credentials to map providers. */
export function onPlatform(): boolean {
  return typeof document !== 'undefined' && document.documentElement?.dataset?.platform === 'sky'
}

export function platformSession() {
  return onPlatform() ? sessionStorage.getItem('mozi.web.session') : null
}

export function simulationFetch(url: string, options: RequestInit = {}) {
  if (!onPlatform()) return fetch(url, options)
  const target = new URL(url, window.location.href)
  if (target.origin !== window.location.origin || !target.pathname.startsWith('/api/')) {
    throw new Error('仿真请求必须使用本机平台接口')
  }
  const headers = new Headers(options.headers)
  const session = platformSession()
  if (session) headers.set('Authorization', 'Bearer ' + session)
  return fetch(url, { ...options, headers, redirect: 'error' })
}
