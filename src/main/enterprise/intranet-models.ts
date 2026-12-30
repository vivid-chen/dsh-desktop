import { isEnterpriseModelId } from '../../shared/intranet-model-route'
import type { MessageBoxOptions } from 'electron'
import { desktopLocale } from '../../shared/desktop-locale'

export const enterpriseGateway = 'https://ai.lan/v1'
const endpoint = enterpriseGateway + '/models'
const maxBytes = 512 * 1024
const maxModels = 100
const pageSize = 10
type Catalog = { kind: 'ready', ids: string[], truncated: boolean } |
  { kind: 'empty' | 'invalid' | 'expired' | 'denied' | 'quota' | 'unavailable' | 'timeout' }

async function decode(response: Response, credential: string): Promise<Catalog> {
  if (!response.body || Number(response.headers.get('content-length')) > maxBytes) return { kind: 'invalid' }
  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  let length = 0
  let text = ''
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      length += value.byteLength
      if (length > maxBytes) return { kind: 'invalid' }
      text += decoder.decode(value, { stream: true })
    }
    const payload: unknown = JSON.parse(text + decoder.decode())
    if (!payload || typeof payload !== 'object' || !('data' in payload) || !Array.isArray(payload.data)) return { kind: 'invalid' }
    if (payload.data.length === 0) return { kind: 'empty' }
    const ids = new Set<string>()
    for (const row of payload.data) {
      const id: unknown = row?.id
      if (!isEnterpriseModelId(id) || id.includes(credential)) continue
      if (ids.size === maxModels && !ids.has(id)) return { kind: 'ready', ids: [...ids], truncated: true }
      ids.add(id)
    }
    return ids.size ? { kind: 'ready', ids: [...ids], truncated: false } : { kind: 'invalid' }
  } catch {
    return { kind: 'invalid' }
  } finally {
    void reader.cancel().catch(() => { /* The request may have been cancelled already. */ })
  }
}

/** Only this constant destination receives the current account credential. */
export async function queryModels(credential: string, parent: AbortSignal, transport: typeof fetch = fetch): Promise<Catalog> {
  if (parent.aborted || process.env.NODE_TLS_REJECT_UNAUTHORIZED === '0') return { kind: 'unavailable' }
  const controller = new AbortController()
  const signal = AbortSignal.any([controller.signal, parent])
  const timer = setTimeout(() => controller.abort(), 12000)
  const stopped = new Promise<Catalog>(resolve => signal.addEventListener('abort',
    () => resolve({ kind: 'timeout' }), { once: true }))
  try {
    const request = transport(endpoint, {
      method: 'GET', redirect: 'error', credentials: 'omit', cache: 'no-store', signal,
      headers: { Authorization: 'Bearer ' + credential, Accept: 'application/json' }
    }).then(async (res): Promise<Catalog> => {
      if (signal.aborted || res.redirected || (res.url && res.url !== endpoint)) return { kind: 'unavailable' }
      if (res.status === 401) return { kind: 'expired' }
      if (res.status === 403) return { kind: 'denied' }
      if (res.status === 429) return { kind: 'quota' }
      if (res.status !== 200) return { kind: 'unavailable' }
      return decode(res, credential)
    })
    return await Promise.race([request, stopped])
  } catch {
    return { kind: 'unavailable' }
  } finally {
    clearTimeout(timer)
    controller.abort()
  }
}

const messages = {
  zh: {
    title: '企业可用模型', close: '关闭', refresh: '刷新', next: '下一页', previous: '上一页',
    empty: '网关已连接，当前账号暂无可用模型。', invalid: '模型目录格式异常或过大，请联系管理员。',
    expired: '企业登录已失效，请重新登录。', denied: '当前账号无权查看模型目录。',
    quota: '请求受限，请稍后再试或核对配额。', unavailable: '无法连接模型网关，请检查内网和证书。',
    timeout: '查询超时，请稍后重试。', ready: '网关已连接', limited: '仅显示前 100 个模型'
  },
  en: {
    title: 'Enterprise models', close: 'Close', refresh: 'Refresh', next: 'Next', previous: 'Previous',
    empty: 'Connected. No models available for this account.', invalid: 'Invalid or oversized model directory.',
    expired: 'Enterprise sign-in expired. Sign in again.', denied: 'This account cannot view the model directory.',
    quota: 'Request limited. Retry later or check your quota.', unavailable: 'Gateway unavailable. Check the network and certificate.',
    timeout: 'Request timed out. Try again later.', ready: 'Connected', limited: 'Showing first 100 models'
  }
}

export async function presentCatalog(locale: string, catalog: Catalog, signal: AbortSignal,
  show: (options: MessageBoxOptions) => Promise<{ response: number }>) {
  const text = messages[desktopLocale(locale) === 'zh' ? 'zh' : 'en']
  let page = 0
  while (!signal.aborted) {
    const buttons = [text.close]
    if (catalog.kind !== 'expired') buttons.push(text.refresh)
    let message = text[catalog.kind]
    let detail: string | undefined
    if (catalog.kind === 'ready') {
      const pages = Math.ceil(catalog.ids.length / pageSize)
      message += ' · ' + (catalog.truncated ? text.limited : catalog.ids.length) + ' · ' + (page + 1) + '/' + pages
      detail = catalog.ids.slice(page * pageSize, (page + 1) * pageSize).join('\n')
      if (page > 0) buttons.push(text.previous)
      if (page + 1 < pages) buttons.push(text.next)
    }
    const { response } = await show({ title: text.title, message, detail, buttons, defaultId: 0, cancelId: 0, signal })
    if (signal.aborted) return false
    if (buttons[response] === text.refresh) return true
    if (buttons[response] === text.next) page++
    else if (buttons[response] === text.previous) page--
    else return false
  }
  return false
}
