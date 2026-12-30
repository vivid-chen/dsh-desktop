import { expect, it, vi } from 'vitest'
import { requestKnowledge, type KnowledgeOperation } from '../../src/main/enterprise/intranet-mcp'

const key = 'fixture-key'
const version = '2025-06-18'
const init = { protocolVersion: version, capabilities: { tools: { listChanged: false } },
  serverInfo: { name: 'ai-mcp', version: '1.0' } }
const rpc = (id: number, result: unknown) => Response.json({ jsonrpc: '2.0', id, result })
const accepted = () => new Response(null, { status: 202 })
const reply = (text = '{}') => rpc(2, { isError: false, content: [{ type: 'text', text }] })
const list: KnowledgeOperation = { name: 'kb_list_spaces', arguments: { page: 1, pageSize: 20 } }
const signal = new AbortController().signal

it('negotiates every call on the platform HTTPS endpoint with only the requested scope', async () => {
  const operations: KnowledgeOperation[] = [list,
    { name: 'kb_search', arguments: { query: 'q', spaceIds: ['2', '9223372036854775807'], limit: 5 } },
    { name: 'kb_read_section', arguments: { spaceId: '2', versionId: '3', ordinal: 0 } },
    { name: 'kb_browse_wiki', arguments: { spaceId: '2', page: 1 } },
    { name: 'kb_browse_wiki', arguments: { spaceId: '2', slug: 'intro' } },
    { name: 'kb_get_doc_relations', arguments: { spaceId: '2', documentId: '3', versionId: '4' } }]
  for (const op of operations) {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(rpc(1, init))
      .mockResolvedValueOnce(accepted()).mockResolvedValueOnce(reply())
    await requestKnowledge(key, op, signal, fetchImpl)
    expect(fetchImpl).toHaveBeenCalledTimes(3)
    const scope = op.name === 'kb_search' ? '2,9223372036854775807' : op.name === 'kb_list_spaces' ? null : '2'
    fetchImpl.mock.calls.forEach(([url, options], index) => {
      expect(url).toBe('https://agent.lan/mcp')
      expect(options).toMatchObject({ method: 'POST', redirect: 'error', credentials: 'omit', cache: 'no-store' })
      const headers = new Headers(options?.headers)
      expect(headers.get('Authorization')).toBe('Bearer ' + key)
      expect(headers.get('X-AI-KB-Spaces')).toBe(scope)
      expect(headers.get('Accept')).toBe('application/json, text/event-stream')
      expect(headers.get('MCP-Protocol-Version')).toBe(index ? version : null)
      const body = JSON.parse(String(options?.body))
      expect(body.method).toBe(['initialize', 'notifications/initialized', 'tools/call'][index])
      if (index === 1) expect(body).not.toHaveProperty('id')
      if (index === 2) expect(body.params).toEqual(op)
    })
  }
})

it('denies malformed handshakes, oversized streams, errors and escaped credential echoes', async () => {
  for (const responses of [
    [rpc(1, { ...init, protocolVersion: 'old' })], [rpc(1, init), rpc(2, {})],
    [new Response(null, { status: 302 })], [rpc(1, init), accepted(), rpc(3, {})],
    [rpc(1, init), accepted(), reply('{"name":"fixture-\\u006bey"}')],
    [rpc(1, init), accepted(), rpc(2, { isError: true, content: [{ type: 'text', text: key }] })],
    [rpc(1, init), accepted(), reply(JSON.stringify('x'.repeat(1024 * 1024)))]
  ]) {
    const fetchImpl = vi.fn<typeof fetch>()
    for (const res of responses) fetchImpl.mockResolvedValueOnce(res)
    await expect(requestKnowledge(key, list, signal, fetchImpl)).rejects.toThrow(/^Enterprise knowledge unavailable$/)
  }
})

it('settles on timeout and cancellation even for uncooperative transports', async () => {
  vi.useFakeTimers()
  try {
    const hanging = vi.fn<typeof fetch>(() => new Promise(() => {}))
    const controller = new AbortController()
    const cancel = requestKnowledge(key, list, controller.signal, hanging)
    controller.abort(new Error(key))
    await expect(cancel).rejects.toThrow(/^Enterprise knowledge unavailable$/)
    const timeout = expect(requestKnowledge(key, list, signal, hanging)).rejects.toThrow()
    await vi.advanceTimersByTimeAsync(60001)
    await timeout
    const stopped = vi.fn()
    const stream = new ReadableStream<Uint8Array>({ cancel: stopped })
    const stalled = vi.fn<typeof fetch>().mockResolvedValue(new Response(stream, {
      headers: { 'Content-Type': 'application/json' }
    }))
    const reading = expect(requestKnowledge(key, list, signal, stalled)).rejects.toThrow()
    await vi.advanceTimersByTimeAsync(60001)
    await reading
    expect(stopped).toHaveBeenCalledTimes(1)
    expect(vi.getTimerCount()).toBe(0)
  } finally { vi.useRealTimers() }
})
