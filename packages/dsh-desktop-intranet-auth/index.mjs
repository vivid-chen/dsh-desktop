/**
 * DSH 内网授权（feat-064 T13）：8443 授权页 + loopback + 设备码。
 * 只与内网 8443（或本机测试 loopback）通信，把 AGENT Key 交给内网 dsh-market 插件；
 * Key 不写日志、不写错误文本、不发给公网。
 */
import { createServer } from 'node:http'
import { randomBytes } from 'node:crypto'
import { execFile } from 'node:child_process'
import { listPlugins, downloadArtifact } from '../dsh-desktop-intranet-market/index.mjs'

export const DEFAULT_INTRANET_ORIGIN = 'https://192.168.6.233:8443'

function fail(code, message) {
  return Object.assign(new Error(message), { code })
}

export function assertIntranetOrigin(raw) {
  const value = typeof raw === 'string' && raw.trim() ? raw.trim() : DEFAULT_INTRANET_ORIGIN
  let url
  try { url = new URL(value) } catch { throw fail('E_BASE_URL', 'Invalid intranet origin') }
  const host = url.hostname.toLowerCase()
  const loopback = host === '127.0.0.1' || host === 'localhost' || host === '[::1]'
  const allowed = (host === '192.168.6.233' && url.port === '8443' && url.protocol === 'https:') ||
    (loopback && (url.protocol === 'http:' || url.protocol === 'https:'))
  if (!allowed || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw fail('E_PUBLIC_SOURCE', `Auth origin must be intranet: ${value}`)
  }
  return url.origin
}

async function postJSON(fetchImpl, endpoint, payload, timeoutMs) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetchImpl(endpoint, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
      signal: controller.signal
    })
    const text = await response.text()
    if (!response.ok) throw fail('E_AUTH_HTTP', `Auth endpoint HTTP ${response.status}: ${text}`)
    try { return JSON.parse(text) } catch { throw fail('E_AUTH_JSON', 'Invalid auth JSON') }
  } finally {
    clearTimeout(timer)
  }
}

/** 用 loopback 回调 code 换取 AGENT Key（/ai/oauth/token，匿名）。 */
export async function exchangeCode({ origin, code, redirectUri, fetchImpl = globalThis.fetch, timeoutMs = 15_000 }) {
  const base = assertIntranetOrigin(origin)
  if (!code || !redirectUri || !redirectUri.startsWith('http://127.0.0.1:')) {
    throw fail('E_CALLBACK', 'Invalid loopback callback')
  }
  const out = await postJSON(fetchImpl, base + '/ai/oauth/token', { code, redirect_uri: redirectUri }, timeoutMs)
  if (typeof out.accessToken !== 'string' || !out.accessToken.trim()) {
    throw fail('E_NO_TOKEN', 'Auth endpoint did not return accessToken')
  }
  return out.accessToken.trim()
}

/** 启动 127.0.0.1 临时回调并打开 8443 授权页；openBrowser 可注入以便测试。 */
export async function loopbackAuth({
  origin = DEFAULT_INTRANET_ORIGIN,
  fetchImpl = globalThis.fetch,
  openBrowser,
  timeoutMs = 180_000
} = {}) {
  const base = assertIntranetOrigin(origin)
  const state = randomBytes(16).toString('hex')
  const server = createServer((req, res) => {
    const u = new URL(req.url, 'http://127.0.0.1')
    if (u.pathname !== '/callback' || u.searchParams.get('state') !== state || !u.searchParams.get('code')) {
      res.writeHead(400, { 'content-type': 'text/plain; charset=utf-8' })
      res.end('invalid callback')
      return
    }
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
    res.end('<html><body>登录成功，可关闭此窗口。</body></html>')
    resolveCallback({ code: u.searchParams.get('code'), redirectUri })
  })
  let resolveCallback
  const callback = new Promise(resolve => { resolveCallback = resolve })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const port = server.address().port
  const redirectUri = `http://127.0.0.1:${port}/callback`
  const authorizeURL = `${base}/ai/oauth/authorize?redirect_uri=${encodeURIComponent(redirectUri)}` +
    `&state=${encodeURIComponent(state)}&client=dsh-desktop`
  const timer = setTimeout(() => resolveCallback(null), timeoutMs)
  try {
    if (openBrowser) await openBrowser(authorizeURL)
    else execFile('xdg-open', [authorizeURL], () => {})
    const result = await callback
    if (!result) throw fail('E_TIMEOUT', 'Intranet authorization timed out')
    const agentKey = await exchangeCode({ origin: base, ...result, fetchImpl })
    return { agentKey, authorizeURL }
  } finally {
    clearTimeout(timer)
    await new Promise(resolve => server.close(resolve))
  }
}

/** 设备码模式：返回 userCode/authorizeURL 并轮询换取 AGENT Key。 */
export async function deviceAuth({
  origin = DEFAULT_INTRANET_ORIGIN,
  fetchImpl = globalThis.fetch,
  pollIntervalMs = 5000,
  timeoutMs = 300_000
} = {}) {
  const base = assertIntranetOrigin(origin)
  const started = await postJSON(fetchImpl, base + '/ai/oauth/device/start', {}, timeoutMs)
  if (!started.deviceCode || !started.userCode) throw fail('E_DEVICE', 'Invalid device start response')
  const interval = started.interval > 0 ? Math.min(started.interval * 1000, 30_000) : pollIntervalMs
  const deadline = Date.now() + Math.min(started.expiresIn > 0 ? started.expiresIn * 1000 : timeoutMs, timeoutMs)
  const authorizeURL = `${base}/ai/oauth/authorize?mode=device`
  while (Date.now() < deadline) {
    const res = await fetchImpl(base + '/ai/oauth/device/token', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ deviceCode: started.deviceCode })
    })
    const text = await res.text()
    if (res.ok) {
      let out
      try { out = JSON.parse(text) } catch { throw fail('E_AUTH_JSON', 'Invalid device token JSON') }
      if (typeof out.accessToken === 'string' && out.accessToken.trim()) {
        return { agentKey: out.accessToken.trim(), userCode: started.userCode, authorizeURL }
      }
      throw fail('E_NO_TOKEN', 'Device token response missing accessToken')
    }
    if (!text.includes('authorization_pending')) {
      throw fail('E_AUTH_HTTP', `Device token HTTP ${res.status}: ${text}`)
    }
    await new Promise(resolve => setTimeout(resolve, interval))
  }
  throw fail('E_TIMEOUT', 'Device authorization timed out')
}

/** 将 AGENT Key 注入内网 dsh-market 插件；Key 仅存在于返回闭包内。 */
export function createAuthenticatedMarket({ origin = DEFAULT_INTRANET_ORIGIN, agentKey, fetchImpl = globalThis.fetch }) {
  const base = assertIntranetOrigin(origin)
  const marketBase = `${base}/ai/market/`
  const key = typeof agentKey === 'string' ? agentKey.trim() : ''
  if (!key) throw fail('E_NO_KEY', 'AGENT Key is required')
  return {
    baseUrl: marketBase,
    listPlugins: () => listPlugins({ baseUrl: marketBase, fetchImpl }),
    downloadArtifact: (name, version) =>
      downloadArtifact({ baseUrl: marketBase, name, version, agentKey: key, fetchImpl })
  }
}
