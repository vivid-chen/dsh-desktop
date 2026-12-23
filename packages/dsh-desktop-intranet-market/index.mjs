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
  const allowed = (host === '192.168.6.233' && url.protocol === 'https:') ||
    (isLoopback(host) && (url.protocol === 'http:' || url.protocol === 'https:'))
  if (!allowed || url.username || url.password) {
    throw fail('E_PUBLIC_SOURCE', `Market source must be intranet: ${base}`)
  }
  return url.href.endsWith('/') ? url.href : url.href + '/'
}

export function isValidPluginName(name) {
  return typeof name === 'string' && name.length > 0 && name.length <= 64 &&
    !name.includes('/') && /^[a-z0-9][a-z0-9._-]*$/i.test(name)
}

export function resolveArtifactUrl({ baseUrl = DEFAULT_INTRANET_BASE_URL, name, version }) {
  assertIntranetBaseUrl(baseUrl)
  if (!isValidPluginName(name)) throw fail('E_PLUGIN_NAME', 'Invalid plugin name')
  if (typeof version !== 'string' || !version.trim()) throw fail('E_VERSION', 'Invalid plugin version')
  const base = assertIntranetBaseUrl(baseUrl)
  return `${base}artifacts/${encodeURIComponent(name)}/${encodeURIComponent(version.trim())}?platform=linux_amd64`
}

/** 匿名读取 Format-1 索引；返回规范化的插件/版本列表。 */
export async function listPlugins({
  baseUrl = DEFAULT_INTRANET_BASE_URL,
  fetchImpl = globalThis.fetch,
  timeoutMs = FETCH_TIMEOUT_MS
} = {}) {
  const base = assertIntranetBaseUrl(baseUrl)
  const url = new URL('linux/index.json', base).href
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  let response
  try {
    // 索引与签名匿名：不携带 Authorization，不向第三方镜像转发地址。
    response = await fetchImpl(url, { method: 'GET', signal: controller.signal })
  } finally {
    clearTimeout(timer)
  }
  if (!response || response.status !== 200) {
    throw fail('E_INDEX_HTTP', `Market index HTTP ${response ? response.status : 0}`)
  }
  let doc
  try { doc = await response.json() } catch { throw fail('E_INDEX_JSON', 'Invalid market index JSON') }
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
          !v.source || v.source.type !== 'npm') {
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
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  let response
  try {
    response = await fetchImpl(url, {
      method: 'GET',
      headers: { Authorization: `Bearer ${key}` },
      signal: controller.signal
    })
  } finally {
    clearTimeout(timer)
  }
  if (!response) throw fail('E_HTTP', 'No response from artifact endpoint')
  if (response.status === 401 || response.status === 403) {
    throw fail('E_UNAUTHORIZED', `Artifact download denied: HTTP ${response.status}`)
  }
  if (response.status !== 200) throw fail('E_HTTP', `Artifact download HTTP ${response.status}`)
  if (response.headers && Number(response.headers.get('content-length')) > maxBytes) {
    throw fail('E_TOO_LARGE', 'Artifact exceeds size limit')
  }
  const bytes = new Uint8Array(await response.arrayBuffer())
  if (bytes.byteLength > maxBytes) throw fail('E_TOO_LARGE', 'Artifact exceeds size limit')
  return { bytes, url, contentType: response.headers ? response.headers.get('content-type') : null }
}
