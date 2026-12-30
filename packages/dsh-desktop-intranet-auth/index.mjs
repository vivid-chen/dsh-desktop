/**
 * DSH 内网授权（feat-064 T13）：业务域名授权页 + loopback + 设备码。
 * 只与内网业务域名（或本机测试 loopback）通信，把 AGENT Key 交给内网 dsh-market 插件；
 * Key 不写日志、不写错误文本、不发给公网。
 */
import { createServer } from 'node:http'
import { randomBytes } from 'node:crypto'
import { execFile } from 'node:child_process'
import { setTimeout as sleep } from 'node:timers/promises'
import { listPlugins, downloadArtifact } from '../dsh-desktop-intranet-market/index.mjs'

export const DEFAULT_INTRANET_ORIGIN = 'https://agent.lan'

function fail(code, message) {
  return Object.assign(new Error(message), { code })
}

export function assertIntranetOrigin(raw) {
  const value = typeof raw === 'string' && raw.trim() ? raw.trim() : DEFAULT_INTRANET_ORIGIN
  let url
  try { url = new URL(value) } catch { throw fail('E_BASE_URL', 'Invalid intranet origin') }
  const host = url.hostname.toLowerCase()
  const loopback = host === '127.0.0.1' || host === 'localhost' || host === '[::1]'
  const allowed = (url.origin === DEFAULT_INTRANET_ORIGIN && url.protocol === 'https:') ||
    (loopback && (url.protocol === 'http:' || url.protocol === 'https:'))
  if (!allowed || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw fail('E_PUBLIC_SOURCE', 'Auth origin must be intranet')
  }
  return url.origin
}

async function bounded(parent, timeoutMs, run) {
  const controller = new AbortController()
  const { signal } = controller
  const cancel = () => controller.abort()
  const timer = setTimeout(cancel, timeoutMs)
  parent?.addEventListener('abort', cancel, { once: true })
  try {
    if (parent?.aborted) throw fail('E_CANCEL', 'Cancelled')
    const aborted = new Promise((_, reject) => signal.addEventListener('abort', () => reject(fail('E_TIMEOUT', 'Authorization stopped')), { once: true }))
    return await Promise.race([aborted, run(signal)])
  } finally {
    clearTimeout(timer)
    parent?.removeEventListener('abort', cancel)
    cancel()
  }
}

async function postJSON(fetchImpl, endpoint, payload, signal, polling = false) {
  let response, data
  try {
    response = await fetchImpl(endpoint, {
      method: 'POST', redirect: 'error', credentials: 'omit', cache: 'no-store', signal,
      headers: { 'content-type': 'application/json' }, body: JSON.stringify(payload)
    })
    if (response.redirected || (response.url && response.url !== endpoint)) throw fail('E_AUTH_HTTP', 'Unexpected response origin')
    if (response.ok || (polling && response.status === 409)) data = await response.json()
  } catch { throw fail('E_AUTH_HTTP', 'Authorization request failed') }
  if (polling && response.status === 409 && data?.error === 'authorization_pending') return null
  if (!response.ok || !data) throw fail('E_AUTH_HTTP', `Auth endpoint HTTP ${response.status}`)
  return data
}

/** Pick only optional display fields from the grant or its encrypted record. */
export function readIntranetIdentity(data) {
  const text = value => typeof value === 'string'
    ? value.replace(/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g, '').trim().slice(0, 256) : ''
  const nickName = text(data?.nickName)
  const userName = text(data?.userName)
  return { ...(nickName && { nickName }), ...(userName && { userName }) }
}

function grant(data) {
  if (typeof data?.accessToken !== 'string' || !data.accessToken.trim()) throw fail('E_NO_TOKEN', 'Missing access token')
  return { agentKey: data.accessToken.trim(), ...readIntranetIdentity(data) }
}

export async function exchangeCode(options) {
  return (await exchangeGrant(options)).agentKey
}

async function exchangeGrant({ origin, code, redirectUri, fetchImpl = globalThis.fetch, timeoutMs = 15_000, signal }) {
  const base = assertIntranetOrigin(origin)
  const port = /^http:\/\/127\.0\.0\.1:(\d+)(?:[/?#]|$)/.exec(redirectUri)?.[1]
  if (!code || !port || Number(port) < 1 || Number(port) > 65535 || !URL.canParse(redirectUri)) {
    throw fail('E_CALLBACK', 'Invalid callback')
  }
  return bounded(signal, timeoutMs, async active =>
    grant(await postJSON(fetchImpl, base + '/ai/oauth/token', { code, redirect_uri: redirectUri }, active)))
}

export async function loopbackAuth({
  origin = DEFAULT_INTRANET_ORIGIN, fetchImpl = globalThis.fetch, openBrowser, timeoutMs = 180_000, signal
} = {}) {
  const base = assertIntranetOrigin(origin)
  const state = randomBytes(16).toString('hex')
  let accepted = false
  const server = createServer()
  try {
    return await bounded(signal, timeoutMs, async active => {
      await new Promise((resolve, reject) => {
        server.once('error', () => reject(fail('E_LISTEN', 'Callback unavailable')))
        server.listen({ port: 0, host: '127.0.0.1', signal: active }, resolve)
      })
      if (active.aborted) return
      const redirectUri = `http://127.0.0.1:${server.address().port}/callback`
      const authorizeURL = `${base}/ai/oauth/authorize?redirect_uri=${encodeURIComponent(redirectUri)}&state=${state}&client=dsh-desktop`
      const callback = new Promise(resolve => server.on('request', (req, res) => {
        const params = new URLSearchParams(req.url.slice('/callback?'.length))
        const code = params.get('code')
        const valid = !accepted && req.method === 'GET' && req.url.startsWith('/callback?') &&
          req.headers.host === new URL(redirectUri).host && params.getAll('state').length === 1 &&
          params.get('state') === state && params.getAll('code').length === 1 && code
        res.writeHead(valid ? 200 : 400, { 'content-type': 'text/plain; charset=utf-8', 'cache-control': 'no-store', connection: 'close' })
        res.end(valid ? '已收到回调，请返回客户端查看登录结果。Callback received. Check the desktop app.' : 'Invalid callback')
        if (valid) { accepted = true; resolve(code) }
      }))
      try {
        if (openBrowser) await openBrowser(authorizeURL)
        else await new Promise((resolve, reject) => execFile('xdg-open', [authorizeURL], { signal: active }, err => err ? reject(err) : resolve()))
      } catch { throw fail('E_BROWSER', 'Cannot open browser') }
      const code = await callback
      const result = await exchangeGrant({ origin: base, code, redirectUri, fetchImpl, signal: active })
      return { ...result, authorizeURL }
    })
  } finally {
    server.close()
    server.closeAllConnections()
  }
}

export async function deviceAuth({
  origin = DEFAULT_INTRANET_ORIGIN, fetchImpl = globalThis.fetch, pollIntervalMs = 5000,
  timeoutMs = 300_000, signal, onCode
} = {}) {
  const base = assertIntranetOrigin(origin)
  return bounded(signal, timeoutMs, async active => {
    const started = await postJSON(fetchImpl, base + '/ai/oauth/device/start', {}, active)
    if (!started.deviceCode || typeof started.userCode !== 'string' || !/^[A-Z0-9]{8}$/.test(started.userCode)) {
      throw fail('E_DEVICE', 'Invalid device response')
    }
    const interval = started.interval > 0 ? Math.min(started.interval * 1000, 30_000) : pollIntervalMs
    const authorizeURL = base + '/ai/oauth/authorize?mode=device'
    return bounded(active, started.expiresIn > 0 ? started.expiresIn * 1000 : timeoutMs, async poll => {
      try { await onCode?.(started.userCode, authorizeURL) }
      catch { throw fail('E_BROWSER', 'Cannot open authorization page') }
      while (!poll.aborted) {
        const data = await postJSON(fetchImpl, base + '/ai/oauth/device/token', { deviceCode: started.deviceCode }, poll, true)
        if (data) return { ...grant(data), userCode: started.userCode, authorizeURL }
        await sleep(interval, undefined, { signal: poll })
      }
      throw fail('E_CANCEL', 'Cancelled')
    })
  })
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
