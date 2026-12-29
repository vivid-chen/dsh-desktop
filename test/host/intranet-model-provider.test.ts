import { Context } from '@deepseek-ai/cordis'
import Llm from '@deepseek-ai/dsh-llm'
import * as PiAi from '@deepseek-ai/dsh-llm-pi-ai'
import DefaultModel from '@deepseek-ai/dsh-agent-default-model'
import { expect, it, vi } from 'vitest'
import { startRelay } from '../../src/main/enterprise/intranet-relay'
import { createCitations } from '../../src/main/enterprise/intranet-citations'
import { createIntranetRoutes } from '../../src/host/intranet-model-route'
import { installEnterpriseModels } from '../../src/host/upstream-api'

const grant = 'a'.repeat(32)
const provider = 'cssrc-enterprise-' + grant
const patched = Reflect.get(DefaultModel.prototype, 'desktopSessionOnlyVersion') === 1

it(patched ? 'patch keeps the personal default' : 'stock dependency would overwrite the personal default', async () => {
  const edit = vi.fn()
  const ctx = { ownerContext: { fiber: { entry: {} } }, ctx: { get: () => ({ edit }) }, saves: Promise.resolve() }
  for (const id of [provider, 'personal', provider + 'extra']) {
    await DefaultModel.prototype.saveSelection.call(ctx, { provider: id, model: 'chat' })
  }
  expect(edit).toHaveBeenCalledTimes(patched ? 2 : 3)
})

it(patched ? 'real Cordis catalog and pi-ai relay stream with 503 not retried' : 'stock host does not publish enterprise models', async () => {
  const ctx = new Context()
  let denied = false
  const upstream = vi.fn(async (url: RequestInfo | URL, options?: RequestInit) => {
    expect(String(url)).toBe('https://192.168.6.67/v1/chat/completions')
    expect(new Headers(options?.headers).get('authorization') === 'Bearer synthetic-user').toBe(true)
    expect(options?.redirect).toBe('error')
    if (denied) return new Response('private-upstream-marker', { status: 503 })
    const event = { id: 'event', model: 'chat', choices: [{ index: 0, delta: { role: 'assistant', content: 'stream-ok' }, finish_reason: null }] }
    return new Response('data: ' + JSON.stringify(event) + '\n\ndata: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
      { headers: { 'Content-Type': 'text/event-stream' } })
  })
  const search = vi.fn(async (_q: string) => ({ degraded: false, hits: [{ spaceId: '3', versionId: '6', documentId: '7',
    title: 'Office guide', text: 'evidence for this turn only', heading: '', ordinal: 0, page: 1, lineStart: 1, lineEnd: 2 }] }))
  const citations = createCitations(() => ({ signal: new AbortController().signal, search, listSpaces: vi.fn(), readSection: vi.fn() }))
  const relay = await startRelay(grant, use => use('synthetic-user', new AbortController().signal, () => {}), upstream, citations)
  const route = relay.update(['chat'])
  const routes = createIntranetRoutes('linux', 'desktop')
  const original = globalThis.fetch
  vi.stubGlobal('fetch', (url: RequestInfo | URL, opts: RequestInit) => {
    if (String(url) !== 'http://127.0.0.1:' + route.port + '/v1/chat/completions') throw new Error('off-route request')
    return original(url, opts)
  })
  try {
    await ctx.plugin(Llm)
    await ctx.plugin(PiAi, { providers: {} })
    await ctx.plugin(DefaultModel, { provider: 'personal', model: 'own' })
    routes.receive({ type: 'enterprise-model-route', revision: 1, route })
    await installEnterpriseModels(ctx, routes)
    const visible = () => ctx.llm.listProviders().some(p => p.id === provider)
    if (!patched) {
      expect(visible()).toBe(false)
      return
    }
    expect(visible()).toBe(true)
    expect(ctx.llm.providerRetryPolicy(provider)).toMatchObject({ mode: 'normal', maxRetries: 0 })
    const list = await ctx.llm.listModels(provider)
    expect(list.map(m => m.id)).toEqual(['chat'])
    const info = await ctx.llm.resolveModelInfo(provider, 'chat')
    expect(JSON.stringify([list, info])).not.toContain(route.ticket)
    async function invoke(dispatch: Pick<typeof ctx.llm, 'stream'> = ctx.llm, context = {}) {
      const chunks = []
      const input = { provider, model: 'chat', messages: [{ role: 'user', content: [{ type: 'text', text: 'test' }] }], maxTokens: 8, ...context }
      for await (const chunk of dispatch.stream(input as Parameters<typeof ctx.llm.stream>[0])) chunks.push(chunk)
      return JSON.stringify(chunks)
    }
    const output = await invoke()
    expect(output.includes('stream-ok')).toBe(true)
    expect(output.includes(route.ticket)).toBe(false)
    expect(upstream).toHaveBeenCalledOnce()
    denied = true
    const failure = await invoke().catch((reason: unknown) => {
      const messages: string[] = []
      const seen = new Set<unknown>()
      while (reason instanceof Error && !seen.has(reason)) {
        seen.add(reason)
        messages.push(reason.name, reason.message)
        reason = reason.cause
      }
      return messages.join(' ') + String(reason ?? '')
    })
    expect(failure.length > 2 && !failure.includes('stream-ok')).toBe(true)
    expect(['private-upstream-marker', 'synthetic-user', route.ticket].some(x => failure.includes(x))).toBe(false)
    expect(upstream).toHaveBeenCalledTimes(2)
    const prepared = await ctx.llm.prepareCall({ provider, model: 'chat', maxTokens: 8 })
    routes.receive({ type: 'enterprise-model-route', revision: 2, route: relay.update(['chat-v2']) })
    expect((await ctx.llm.listModels(provider)).map(m => m.id)).toEqual(['chat-v2'])
    routes.receive({ type: 'enterprise-model-route', revision: 3, route: null })
    expect(visible()).toBe(false)
    await expect(ctx.llm.resolveCallConfig({ provider, model: 'chat' })).rejects.toThrow()
    denied = false
    for (const output of [await invoke(), await invoke(prepared)]) {
      expect(output.includes('error') && !output.includes('stream-ok') && !output.includes(route.ticket)).toBe(true)
    }
    expect(ctx.agentDefaultModel.currentSelection()).toEqual({ provider: 'personal', model: 'own' })
    expect(upstream).toHaveBeenCalledTimes(2)
    routes.receive({ type: 'enterprise-model-route', revision: 4, route: relay.update(['chat']) })
    const sessionId = 'citation-session'
    citations.set(sessionId, ['3'])
    expect(await invoke(ctx.llm, { sessionId, purpose: 'title' })).not.toContain('Office guide')
    expect(search).not.toHaveBeenCalled()
    const result = await invoke(ctx.llm, { sessionId })
    expect(search.mock.calls[0]?.[0]).toBe('test')
    expect(result).toContain('Office guide')
    expect(result).not.toContain('evidence for this turn only')
    const options = upstream.mock.calls.at(-1)?.[1]
    expect(String(options?.body)).toContain('evidence for this turn only')
    expect(String(options?.body)).not.toContain(sessionId)
    expect(new Headers(options?.headers).has('x-dsh-chat-session')).toBe(false)
  } finally {
    vi.unstubAllGlobals()
    relay.close()
    await ctx.fiber.dispose()
  }
})
