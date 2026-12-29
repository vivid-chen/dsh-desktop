import { randomBytes } from 'node:crypto'
import { once } from 'node:events'
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http'
import { enterpriseGateway } from './intranet-models'
import { citationSessionHeader, isCitationSessionId, type EnterpriseModelRoute } from '../../shared/intranet-model-route'
import type { CitationTurn, createCitations } from './intranet-citations'

type WithAgent = (use: (token: string, session: AbortSignal, invalidate: () => void) => Promise<void>) => Promise<void>
const path = '/v1/chat/completions'
const gateway = enterpriseGateway + '/chat/completions'
const limit = 16 * 1024 * 1024

function fail(res: ServerResponse, status: number) {
  if (res.writableEnded || res.destroyed) return
  if (res.headersSent) { res.destroy(); return }
  res.writeHead(status, { 'Content-Type': 'application/json', Connection: 'close' })
  res.end('{"error":{"message":"Enterprise model request failed"}}')
}

async function bodyOf(req: IncomingMessage) {
  const parts: Buffer[] = []
  let size = 0
  for await (const part of req.iterator({ destroyOnReturn: false })) {
    size += part.length
    if (size > limit) return
    parts.push(part)
  }
  return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(parts))) as unknown
}

// Validate each SSE data line before forwarding. Never reflect an upstream error envelope.
async function pipeEvents(body: ReadableStream<Uint8Array>, res: ServerResponse, signal: AbortSignal, token: string,
  turn?: CitationTurn) {
  const reader = body.getReader()
  const cancel = () => { void reader.cancel().catch(() => {}) }
  const decode = new TextDecoder('utf-8', { fatal: true })
  let pending = ''
  let cited = false
  let toolCall = false
  const tools = new Set<string>()
  const meta: { id?: string, model?: string, created?: number } = {}
  async function write(data: string) {
    signal.throwIfAborted()
    if (!res.headersSent) res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store' })
    if (!res.write('data: ' + data + '\n\n')) await once(res, 'drain', { signal })
  }
  async function footer() {
    if (!turn || toolCall || cited) return
    cited = true
    await write(JSON.stringify({ ...meta, object: 'chat.completion.chunk',
      choices: [{ index: 0, delta: { content: turn.footer }, finish_reason: null }] }))
  }
  signal.addEventListener('abort', cancel, { once: true })
  try {
    while (!signal.aborted) {
      const chunk = await reader.read()
      signal.throwIfAborted()
      if (chunk.done && !pending) break
      pending += chunk.done ? decode.decode() + '\n' : decode.decode(chunk.value, { stream: true })
      const lines = pending.split('\n')
      pending = lines.pop()!
      if (pending.length > limit) break
      for (const raw of lines) {
        const line = raw.trim()
        if (!line || line.startsWith(':') || line.startsWith('event:')) continue
        if (!line.startsWith('data:')) throw new Error('Invalid stream')
        let data = line.slice(5).trim()
        if (data !== '[DONE]') {
          const value = JSON.parse(data)
          data = JSON.stringify(value)
          if (!Array.isArray(value?.choices) || value.error || data.includes(token)) throw new Error('Invalid chunk')
          if (turn) {
            const choice = value.choices[0]
            if (typeof value.id === 'string') meta.id = value.id
            if (typeof value.model === 'string') meta.model = value.model
            if (typeof value.created === 'number') meta.created = value.created
            const delta = choice?.delta
            const calls = delta?.tool_calls
            if (Array.isArray(calls)) for (const call of calls) {
              if (typeof call?.id === 'string' && call.id.length <= 256 && tools.size < 128) tools.add(call.id)
            }
            const finish = choice?.finish_reason
            if (calls?.length || delta?.function_call || finish === 'tool_calls' || finish === 'function_call') toolCall = true
            if (finish && !toolCall && !cited) {
              // Some gateways put the last text and stop in a single event. Keep usage on the original stop.
              if (typeof delta?.content === 'string' && delta.content) {
                await write(JSON.stringify({ ...meta, object: 'chat.completion.chunk',
                  choices: [{ index: 0, delta, finish_reason: null }] }))
                choice.delta = {}
                data = JSON.stringify(value)
              }
              await footer()
            }
          }
        } else if (turn) {
          await footer()
          if (toolCall) turn.saveTools([...tools])
        }
        await write(data)
        if (data === '[DONE]') { res.end(); return }
      }
    }
    throw new Error('Incomplete stream')
  } finally {
    signal.removeEventListener('abort', cancel)
    cancel()
  }
}

export async function startRelay(grantId: string, withAgent: WithAgent, transport: typeof fetch = fetch,
  citations?: ReturnType<typeof createCitations>) {
  const ticket = randomBytes(32).toString('base64url')
  const lifetime = new AbortController()
  let models = new Set<string>()
  let port = 0
  async function handle(req: IncomingMessage, res: ServerResponse) {
    const h = req.headersDistinct
    if (lifetime.signal.aborted || req.method !== 'POST' || req.url !== path ||
        h.host?.length !== 1 || h.host[0] !== '127.0.0.1:' + port || h.origin || h.cookie || h['proxy-authorization'] ||
        h.authorization?.length !== 1 || h.authorization[0] !== 'Bearer ' + ticket) return fail(res, 403)
    if (h['content-type']?.length !== 1 || !/^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(req.headers['content-type'] ?? '') ||
        h['content-encoding']) return fail(res, 415)
    if (Number(req.headers['content-length']) > limit) return fail(res, 413)
    const local = new AbortController()
    res.once('close', () => local.abort())
    const body = await bodyOf(req).catch(() => null)
    if (body === undefined) return fail(res, 413)
    if (!body || typeof body !== 'object' || !('model' in body) || typeof body.model !== 'string' || !models.has(body.model) ||
        !('stream' in body) || body.stream !== true || !('messages' in body) || !Array.isArray(body.messages) || !body.messages.length ||
        !body.messages.every(m => typeof m?.role === 'string')) return fail(res, 400)
    if (lifetime.signal.aborted || local.signal.aborted || process.env.NODE_TLS_REJECT_UNAUTHORIZED === '0') return fail(res, 503)
    try {
      await withAgent(async (token, session, invalidate) => {
        const active = AbortSignal.any([session, local.signal, lifetime.signal])
        const id = h[citationSessionHeader]?.length === 1 ? h[citationSessionHeader]?.[0] : undefined
        const turn = isCitationSessionId(id) && Array.isArray(body.messages)
          ? await citations?.prepare(id, body.messages, active) : undefined
        const signal = turn?.signal ?? active
        signal.throwIfAborted()
        const upstream = await transport(gateway, {
          method: 'POST', redirect: 'error', credentials: 'omit', signal,
          body: JSON.stringify(turn ? { ...body, messages: turn.messages } : body),
          headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json', Accept: 'text/event-stream' }
        })
        const status = upstream.redirected || (upstream.url && upstream.url !== gateway) ? 502 : upstream.status
        if (signal.aborted || status !== 200 || !upstream.body ||
            !/^text\/event-stream(?:;|$)/i.test(upstream.headers.get('content-type') ?? '')) {
          void upstream.body?.cancel().catch(() => {})
          signal.throwIfAborted()
          fail(res, [401, 403, 429].includes(status) ? status : 502)
          if (status === 401) invalidate()
          return
        }
        await pipeEvents(upstream.body, res, signal, token, turn)
      })
    } finally { local.abort() }
  }
  const server = createServer({ headersTimeout: 10000, requestTimeout: 30000 }, (req, res) => {
    void handle(req, res).catch(() => fail(res, 502))
  })
  server.maxConnections = 32
  server.setTimeout(10 * 60 * 1000)
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  server.unref()
  const address = server.address()
  if (!address || typeof address === 'string') { server.close(); throw new Error('No local listener') }
  port = address.port
  return {
    update(modelIds: string[]): EnterpriseModelRoute {
      models = new Set(modelIds)
      return { port, ticket, grantId, modelIds: [...modelIds] }
    },
    close() { lifetime.abort(); server.close(); server.closeAllConnections() }
  }
}
