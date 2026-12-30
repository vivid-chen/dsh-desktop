import { DEFAULT_INTRANET_ORIGIN } from '../../../packages/dsh-desktop-intranet-auth/index.mjs'

export type KnowledgeOperation =
  | { name: 'kb_list_spaces', arguments: { page: number, pageSize: number } }
  | { name: 'kb_search', arguments: { query: string, spaceIds: string[], limit: number } }
  | { name: 'kb_read_section', arguments: { spaceId: string, versionId: string, ordinal: number } }
  | { name: 'kb_browse_wiki', arguments: { spaceId: string, page: number } | { spaceId: string, slug: string } }
  | { name: 'kb_get_doc_relations', arguments: { spaceId: string, documentId: string, versionId: string } }

const endpoint = DEFAULT_INTRANET_ORIGIN + '/mcp'
const version = '2025-06-18'
const maxBytes = 1024 * 1024

export function check(ok: unknown): asserts ok {
  if (!ok) throw new Error('Invalid knowledge response')
}

export function id(value: unknown) {
  check(typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n)
  return value
}

export function integer(value: unknown, min = 1, max = 2147483647) {
  check(typeof value === 'number' && Number.isInteger(value) && value >= min && value <= max)
  return value
}

export function text(value: unknown) {
  check(typeof value === 'string' && value.trim() && !/[\ud800-\udfff]/u.test(value))
  return value
}

export function fields(data: unknown): Record<string, unknown> {
  check(data !== null && typeof data === 'object' && !Array.isArray(data))
  return data as Record<string, unknown>
}

async function read(response: Response, signal: AbortSignal) {
  check(response.body && Number(response.headers.get('content-length')) <= maxBytes)
  const reader = response.body.getReader()
  const cancel = () => { void reader.cancel().catch(() => { /* Already interrupted. */ }) }
  signal.addEventListener('abort', cancel, { once: true })
  try {
    const decoder = new TextDecoder('utf-8', { fatal: true })
    let bytes = 0
    let text = ''
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      bytes += value.byteLength
      check(bytes <= maxBytes)
      text += decoder.decode(value, { stream: true })
    }
    signal.throwIfAborted()
    return fields(JSON.parse(text + decoder.decode()))
  } finally {
    signal.removeEventListener('abort', cancel)
    cancel()
  }
}

/** Stateless Java MCP. The deadline covers the handshake, tool call and streamed body. */
export async function requestKnowledge(key: string, operation: KnowledgeOperation, parent: AbortSignal,
  transport: typeof fetch = fetch): Promise<unknown> {
  const controller = new AbortController()
  const signal = AbortSignal.any([controller.signal, parent])
  const timer = setTimeout(() => controller.abort(), 60000)
  async function post(method: string, params: object, id?: number): Promise<Record<string, unknown>> {
    signal.throwIfAborted()
    const headers = new Headers({ Authorization: 'Bearer ' + key, 'Content-Type': 'application/json',
      Accept: 'application/json, text/event-stream' })
    if (method !== 'initialize') headers.set('MCP-Protocol-Version', version)
    if (operation.name === 'kb_search') headers.set('X-AI-KB-Spaces', operation.arguments.spaceIds.join(','))
    else if (operation.name !== 'kb_list_spaces') headers.set('X-AI-KB-Spaces', operation.arguments.spaceId)
    const res = await transport(endpoint, {
      method: 'POST', redirect: 'error', credentials: 'omit', cache: 'no-store', signal, headers,
      body: JSON.stringify({ jsonrpc: '2.0', id, method, params })
    })
    try {
      check(!signal.aborted && !res.redirected && (!res.url || res.url === endpoint))
      if (!id) {
        check(res.status === 202)
        return {}
      }
      check(res.status === 200 && /^application\/json(?:\s*;|$)/i.test(res.headers.get('content-type') ?? ''))
      const rpc = await read(res, signal)
      check(rpc.jsonrpc === '2.0' && rpc.id === id && !('error' in rpc))
      return fields(rpc.result)
    } finally {
      if (!res.bodyUsed) void res.body?.cancel().catch(() => { /* Discard rejected responses. */ })
    }
  }
  async function run() {
    check(process.env.NODE_TLS_REJECT_UNAUTHORIZED !== '0' && /^[a-zA-Z0-9._~+/-]+=*$/.test(key))
    const init = await post('initialize', { protocolVersion: version, capabilities: {},
      clientInfo: { name: 'dsh-desktop', version: '1.0' } }, 1)
    const server = fields(init.serverInfo)
    check(init.protocolVersion === version && server.name === 'ai-mcp' &&
      typeof server.version === 'string' && server.version.trim())
    fields(fields(init.capabilities).tools)
    await post('notifications/initialized', {})
    const result = await post('tools/call', operation, 2)
    check(result.isError === false && Array.isArray(result.content) && result.content.length === 1)
    const item = fields(result.content[0])
    check(item.type === 'text' && typeof item.text === 'string')
    const value: unknown = JSON.parse(item.text)
    check(!signal.aborted && !JSON.stringify(value).includes(key))
    return value
  }
  const stopped = new Promise<never>((_, reject) => signal.addEventListener('abort', () => reject(), { once: true }))
  try {
    return await Promise.race([run(), stopped])
  } catch {
    throw new Error('Enterprise knowledge unavailable')
  } finally {
    clearTimeout(timer)
    controller.abort()
  }
}
