/**
 * 内网 dsh-market 插件核心（feat-064 T09）：
 *  - 匿名读 Format-1 索引 /ai/market/linux/index.json（不签名，不送 Key）
 *  - 安装/下载走 /ai/market/artifacts/{name}/{version}?platform=linux_amd64 + AGENT Key Bearer
 *  - 禁止公网 catalog / 非内网源，禁止把 Key 发给公网或日志
 */
export const DEFAULT_INTRANET_BASE_URL = 'https://192.168.6.233:8443/ai/market/'
export const MAX_ARTIFACT_BYTES = 200 * 1024 * 1024
const FETCH_TIMEOUT_MS = 30_000

function fail(code, message) {
  return Object.assign(new Error(message), { code })
}

function isLoopback(host) {
  return host === '127.0.0.1' || host === 'localhost' || host === '[::1]'
}

/** 只允许现场内网主机（或本机测试 loopback）；公网 catalog 一律拒绝（D-064-18）。 */
export function assertIntranetBaseUrl(raw) {
  const base = typeof raw === 'string' && raw.trim() ? raw.trim() : DEFAULT_INTRANET_BASE_URL
  let url
  try { url = new URL(base) } catch { throw fail('E_BASE_URL', 'Invalid intranet market URL') }
  const host = url.hostname.toLowerCase()
  const allowed = url.origin === new URL(DEFAULT_INTRANET_BASE_URL).origin ||
    (isLoopback(host) && (url.protocol === 'http:' || url.protocol === 'https:'))
  if (!allowed || url.username || url.password || url.search || url.hash ||
      !['/ai/market', '/ai/market/'].includes(url.pathname)) {
    throw fail('E_PUBLIC_SOURCE', 'Market source must be intranet')
  }
  return url.origin + '/ai/market/'
}

export function isValidPluginName(name) {
  return typeof name === 'string' && name.length > 0 && name.length <= 64 &&
    !name.includes('/') && /^[a-z0-9][a-z0-9._-]*$/i.test(name)
}

export function resolveArtifactUrl({ baseUrl = DEFAULT_INTRANET_BASE_URL, name, version }) {
  if (!isValidPluginName(name)) throw fail('E_PLUGIN_NAME', 'Invalid plugin name')
  if (typeof version !== 'string' || !/^[a-z0-9][a-z0-9._+-]{0,127}$/i.test(version)) {
    throw fail('E_VERSION', 'Invalid plugin version')
  }
  const base = assertIntranetBaseUrl(baseUrl)
  return `${base}artifacts/${encodeURIComponent(name)}/${encodeURIComponent(version.trim())}?platform=linux_amd64`
}

// Apply the same deadline to headers and body, including transports that ignore abort.
async function fetchBytes(url, fetchImpl, timeoutMs, limit, headers) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(fail('E_TIMEOUT', 'Market timeout')), timeoutMs)
  const deadline = new Promise((_, reject) => {
    controller.signal.addEventListener('abort', () => reject(controller.signal.reason), { once: true })
  })
  let reader
  try {
    const response = await Promise.race([deadline, fetchImpl(url, {
      method: 'GET', headers, signal: controller.signal, redirect: 'error', credentials: 'omit', cache: 'no-store'
    })])
    if (!response || response.redirected || (response.url && response.url !== url)) {
      throw fail('E_HTTP', 'Unexpected market response')
    }
    if (headers && [401, 403].includes(response.status)) throw fail('E_UNAUTHORIZED', 'Artifact download denied')
    if (response.status !== 200 || !response.body) throw fail(headers ? 'E_HTTP' : 'E_INDEX_HTTP', 'Market request failed')
    const tooLarge = () => fail('E_TOO_LARGE', 'Market response exceeds size limit')
    if (Number(response.headers.get('content-length')) > limit) throw tooLarge()
    reader = response.body.getReader()
    let size = 0
    const chunks = []
    for (;;) {
      const { done, value } = await Promise.race([deadline, reader.read()])
      if (done) break
      size += value.byteLength
      if (size > limit) throw tooLarge()
      chunks.push(value)
    }
    const bytes = new Uint8Array(size)
    let offset = 0
    for (const chunk of chunks) {
      bytes.set(chunk, offset)
      offset += chunk.byteLength
    }
    return { bytes, url, contentType: response.headers.get('content-type') }
  } finally {
    clearTimeout(timer)
    controller.abort()
    void reader?.cancel().catch(() => {})
  }
}

/** 匿名读取 Format-1 索引；返回规范化的插件/版本列表。 */
export async function listPlugins({
  baseUrl = DEFAULT_INTRANET_BASE_URL,
  fetchImpl = globalThis.fetch,
  timeoutMs = FETCH_TIMEOUT_MS
} = {}) {
  const base = assertIntranetBaseUrl(baseUrl)
  const url = new URL('linux/index.json', base).href
  const { bytes } = await fetchBytes(url, fetchImpl, timeoutMs, 2 * 1024 * 1024)
  let doc
  try { doc = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)) }
  catch { throw fail('E_INDEX_JSON', 'Invalid market index JSON') }
  return normalizeFormat1(doc)
}

export function normalizeFormat1(doc) {
  if (!doc || typeof doc !== 'object' || doc.format !== 1 || !Array.isArray(doc.plugins)) {
    throw fail('E_FORMAT', 'Expected Format-1 market index (format=1, plugins[])')
  }
  const out = []
  for (const plugin of doc.plugins) {
    if (!plugin || !isValidPluginName(plugin.name) || !Array.isArray(plugin.versions) || plugin.versions.length === 0) {
      continue
    }
    const versions = []
    for (const v of plugin.versions) {
      if (!v || typeof v.version !== 'string' || !v.version.trim() ||
          typeof v.publishTimestamp !== 'number' || !Number.isFinite(v.publishTimestamp) ||
          !v.source || v.source.type !== 'npm' || [plugin, v, v.source].some(item =>
            (item.platform !== undefined && item.platform !== 'linux_amd64') ||
            (item.format !== undefined && item.format !== 'dsh_npm'))) {
        continue
      }
      versions.push({ version: v.version, publishTimestamp: v.publishTimestamp, source: { type: 'npm' } })
    }
    if (!versions.length) continue
    out.push({
      name: plugin.name,
      title: typeof plugin.title === 'string' ? plugin.title : undefined,
      description: typeof plugin.description === 'string' ? plugin.description : undefined,
      versions
    })
  }
  return out
}

/** 带 AGENT Key 下载 linux_amd64 制品；无 Key 拒绝，401/403 报 E_UNAUTHORIZED。 */
export async function downloadArtifact({
  baseUrl = DEFAULT_INTRANET_BASE_URL,
  name,
  version,
  agentKey,
  fetchImpl = globalThis.fetch,
  timeoutMs = FETCH_TIMEOUT_MS,
  maxBytes = MAX_ARTIFACT_BYTES
}) {
  const key = typeof agentKey === 'string' ? agentKey.trim() : ''
  if (!key) throw fail('E_NO_KEY', 'AGENT Key is required to download artifacts')
  const url = resolveArtifactUrl({ baseUrl, name, version })
  const limit = Number.isSafeInteger(maxBytes) && maxBytes > 0 ? Math.min(MAX_ARTIFACT_BYTES, maxBytes) : 0
  return fetchBytes(url, fetchImpl, timeoutMs, limit, { Authorization: `Bearer ${key}` })
}
