import { afterEach, expect, it, vi } from 'vitest'
import { createIntranetAccount } from '../../src/main/enterprise/intranet-account'
import { parseEnterpriseModelRoute, type EnterpriseModelRoute, type EnterpriseModelRouteMessage } from '../../src/shared/intranet-model-route'

const month = 30 * 86400000
const chat = '/v1/chat/completions'
const first = 'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
const done = 'data: [DONE]\n\n'
const secret = 'synthetic-agent'
const sse = { headers: { 'content-type': 'text/event-stream', 'set-cookie': 'hidden', location: 'hidden' } }
const disposers: (() => void)[] = []
afterEach(() => { for (const dispose of disposers.splice(0)) dispose() })

function setup() {
  let time = 100
  let record: { key: string, lastActive: number, grantId?: string } | undefined
  const events: EnterpriseModelRouteMessage[] = []
  const upstream = vi.fn(async (_url: string, _options?: RequestInit) => new Response(first + done, sse))
  const catalog = vi.fn(async () => Response.json({ data: [{ id: 'demo' }] }))
  const start = () => {
    const account = createIntranetAccount('linux', false, {
      storage: () => ({ read: () => record, write: data => { record = data; return true }, remove: () => { record = undefined; return true } }),
      now: () => time, open: async () => {}, show: async opts => ({ response: opts.title === '企业账号' ? 1 : 0 }),
      fetchImpl: async (url, opts) => String(url).includes('/ai/oauth/')
        ? Response.json({ userCode: 'TEST1234', deviceCode: 'hidden', accessToken: secret })
        : String(url).endsWith('/models') ? catalog() : upstream(String(url), opts)
    })!
    disposers.push(account.dispose)
    return account
  }
  const account = start()
  const publish = (e: EnterpriseModelRouteMessage) => { events.push(e) }
  const detach = account.attachHost(publish)
  const route = async () => {
    await vi.waitFor(() => expect(events.at(-1)?.route).toBeTruthy())
    return events.at(-1)!.route!
  }
  const login = async () => { await account.login('device', 'zh'); return route() }
  return { start, login, account, catalog, upstream, events, publish, detach, route, advance(ms: number) { time += ms } }
}

const send = (r: EnterpriseModelRoute, headers: Record<string, string> = {}, patch = {}, path = chat) =>
  fetch('http://127.0.0.1:' + r.port + path, {
    method: 'POST', headers: { authorization: 'Bearer ' + r.ticket, 'content-type': 'application/json', ...headers },
    body: JSON.stringify({ model: 'demo', stream: true, messages: [{ role: 'user', content: 'hi' }], ...patch })
  })

it.each(['direct', 'tool'])('limits MCP to the selected session and cites before stop, including %s answers', async mode => {
  const s = setup()
  const route = await s.login()
  const header = { 'X-DSH-Chat-Session': 'room' }
  expect(await (await send(route, header)).text()).toBe(first + done)
  s.account.citationScope('room')!.set(['3'])
  expect(await (await send(route, { 'X-DSH-Chat-Session': 'else' })).text()).toBe(first + done)
  expect(await (await send(route)).text()).toBe(first + done)
  expect(s.upstream).toHaveBeenCalledTimes(3)
  const hit = { spaceId: '3', versionId: '44', documentId: '55', title: 'Handbook', heading: '',
    text: 'evidence-only', page: 2, lineStart: 4, lineEnd: 8, ordinal: 0 }
  const rpc = (id: number, result: object) => Response.json({ jsonrpc: '2.0', id, result })
  const stop = 'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
  const usage = 'data: {"choices":[],"usage":{"total_tokens":11}}\n\n'
  const tool = 'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"id":"call_01"}]},"finish_reason":"tool_calls"}]}\n\n'
  s.upstream.mockClear().mockResolvedValueOnce(rpc(1, { protocolVersion: '2025-06-18',
    serverInfo: { name: 'ai-mcp', version: '1' }, capabilities: { tools: {} } }))
    .mockResolvedValueOnce(new Response(null, { status: 202 }))
    .mockResolvedValueOnce(rpc(2, { isError: false, content: [{ type: 'text', text: JSON.stringify({ degraded: false, hits: [hit] }) }] }))
  if (mode === 'tool') {
    s.upstream.mockResolvedValueOnce(new Response(tool + done, sse))
    expect(await (await send(route, header)).text()).toBe(tool + done)
  }
  s.upstream.mockResolvedValueOnce(new Response(first + stop + usage + done, sse))
  const continuation = { messages: [{ role: 'user', content: 'hi' }, { role: 'assistant', tool_calls: [{ id: 'call_01' }] },
    { role: 'tool', tool_call_id: 'call_01', content: 'result' }] }
  const output = await (await send(route, header, mode === 'tool' ? continuation : {})).text()
  expect(output).toMatch(/Handbook.*2.*4.*8/)
  expect(output).not.toContain('evidence-only')
  expect(output.indexOf('Handbook')).toBeLessThan(output.indexOf('finish_reason":"stop'))
  expect(output.endsWith(stop + usage + done)).toBe(true)
  const calls = s.upstream.mock.calls
  expect(calls).toHaveLength(mode === 'tool' ? 5 : 4)
  expect(String(calls.at(-1)?.[1]?.body)).toContain('evidence-only')
  expect(JSON.parse(String(calls[2]?.[1]?.body)).params).toMatchObject({ name: 'kb_search', arguments: { query: 'hi', spaceIds: ['3'] } })
  expect(String(calls[3]?.[1]?.body)).toContain('evidence-only')
  expect(new Headers(calls[3]?.[1]?.headers).has('X-DSH-Chat-Session')).toBe(false)
  s.account.citationScope('room')!.set([])
  expect(await (await send(route, header)).text()).toBe(first + done)
})

it('puts a service notice before stop even when the last token and finish share one event', async () => {
  const s = setup()
  const route = await s.login()
  s.account.citationScope('room')!.set(['3'])
  const finish = 'data: {"choices":[{"index":0,"delta":{"content":"answer"},"finish_reason":"stop"}]}\n\n'
  s.upstream.mockRejectedValueOnce(new Error('sensitive')).mockResolvedValueOnce(new Response(finish + done, sse))
  const output = await (await send(route, { 'X-DSH-Chat-Session': 'room' })).text()
  expect(output).toMatch(/answer[\s\S]+暂不可用[\s\S]+finish_reason":"stop/)
  expect(output).not.toContain('sensitive')
  expect(output.match(/answer/g)).toHaveLength(1)
})

it('publishes only a validated route, rotates host tickets and never renews on automatic discovery', async () => {
  const s = setup()
  expect(s.catalog).not.toHaveBeenCalled()
  const a = await s.login()
  expect(parseEnterpriseModelRoute(s.events.at(-1))).toEqual(s.events.at(-1))
  expect(parseEnterpriseModelRoute({ ...s.events.at(-1), route: { ...a, url: 'untrusted' } })).toBeUndefined()
  expect(JSON.stringify(s.events)).not.toContain(secret)
  s.account.attachHost(s.publish)
  s.detach()
  const b = await s.route()
  expect(b.ticket).not.toBe(a.ticket)
  expect(b.grantId).toBe(a.grantId)
  await expect(send(a)).rejects.toThrow()
  s.account.dispose()
  s.advance(month - 1)
  const next = s.start()
  next.attachHost(s.publish)
  expect((await s.route()).grantId).toBe(a.grantId)
  expect(s.catalog).toHaveBeenCalledTimes(3)
  s.advance(1)
  expect(next.menu('en').label).toContain('Signed out')
  expect(s.events.at(-1)?.route).toBeNull()
})

it('rejects untrusted requests locally and rebuilds only the fixed inference request', async () => {
  const s = setup()
  const a = await s.login()
  for (const attempt of [send(a, { origin: 'null' }), send(a, { authorization: 'Bearer wrong' }),
    send(a, {}, {}, chat + '?x'), send(a, {}, { model: 'other' }), send(a, {}, { stream: false }),
    send(a, { 'content-type': 'text/plain' }), send(a, {}, { messages: [] })]) expect((await attempt).ok).toBe(false)
  expect(s.upstream).not.toHaveBeenCalled()
  const r = await send(a, { 'x-other': 'hidden' })
  expect(await r.text()).toBe(first + done)
  expect(r.headers.get('location') || r.headers.get('set-cookie')).toBeNull()
  const [url, opts] = s.upstream.mock.calls[0]!
  expect(url).toBe('https://192.168.6.67' + chat)
  expect(opts).toMatchObject({ method: 'POST', redirect: 'error', credentials: 'omit' })
  expect(new Headers(opts?.headers).has('x-other')).toBe(false)
  expect(new Headers(opts?.headers).get('authorization') === 'Bearer ' + secret).toBe(true)
})

it.each(['cancel', 'switch', 'dispose'])('streams immediately and aborts pending reads on %s', async mode => {
  const s = setup()
  const a = await s.login()
  const cancel = vi.fn()
  s.upstream.mockResolvedValueOnce(new Response(new ReadableStream({
    start(c) { c.enqueue(new TextEncoder().encode(first)) }, cancel
  }), sse))
  const reader = (await send(a)).body!.getReader()
  expect(new TextDecoder().decode((await reader.read()).value)).toBe(first)
  s.advance(month * 2)
  expect(s.account.menu('en').label).toContain('Signed in')
  if (mode === 'cancel') await reader.cancel()
  else if (mode === 'dispose') s.account.dispose()
  else expect((await s.login()).grantId).not.toBe(a.grantId)
  await vi.waitFor(() => expect(cancel).toHaveBeenCalled())
  expect(s.upstream.mock.calls[0]?.[1]?.signal?.aborted).toBe(true)
})

it.each([401, 403, 429, 302, 500, 0])('sanitizes %i without retries and only invalidates on 401', async status => {
  const s = setup()
  const a = await s.login()
  if (status) s.upstream.mockResolvedValueOnce(new Response('private-marker', { status, headers: sse.headers }))
  else s.upstream.mockRejectedValueOnce(new Error('private-marker'))
  const r = await send(a)
  expect(r.status).toBe([401, 403, 429].includes(status) ? status : 502)
  expect(await r.text()).not.toMatch(/private-marker|synthetic-agent/)
  expect(r.headers.get('location') || r.headers.get('set-cookie')).toBeNull()
  expect(s.upstream).toHaveBeenCalledTimes(1)
  expect(s.account.menu('en').label).toContain(status === 401 ? 'Signed out' : 'Signed in')
})

it('handles a final DONE without a newline, rejects inline errors and malformed responses', async () => {
  const s = setup()
  const a = await s.login()
  s.upstream.mockResolvedValueOnce(new Response(first + done.trim(), sse))
  expect(await (await send(a)).text()).toBe(first + done)
  for (const response of [new Response('private-marker'), new Response('data: {"error":{"message":"private-marker"}}\n\n', sse)]) {
    s.upstream.mockResolvedValueOnce(response)
    const r = await send(a)
    expect(r.status).toBe(502)
    expect(await r.text()).not.toContain('private-marker')
  }
})

it('publishes a refreshed allowlist through the existing native catalog', async () => {
  const s = setup()
  const a = await s.login()
  s.catalog.mockResolvedValueOnce(Response.json({ data: [{ id: 'new' }] }))
  const items = s.account.menu('zh').submenu
  if (!Array.isArray(items) || !items[0]?.click) throw new Error('missing catalog')
  Reflect.apply(items[0].click, undefined, [])
  await vi.waitFor(() => expect(s.events.at(-1)?.route?.modelIds).toEqual(['new']))
  expect((await send(a)).ok).toBe(false)
  expect((await send(a, {}, { model: 'new' })).ok).toBe(true)
})
