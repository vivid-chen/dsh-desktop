import { EventEmitter } from 'node:events'
import { Context } from '@deepseek-ai/cordis'
import type { WebRoute } from '@deepseek-ai/dsh-host-webserver'
import { expect, it, vi } from 'vitest'
import { installActivityRoutes } from '../../src/host/intranet-activity'
import { createIntranetRoutes } from '../../src/host/intranet-model-route'

const grantId = 'a'.repeat(32)
const owner = 'cssrc-enterprise-' + grantId
const monday = new Date(2024, 1, 26, 23, 59).getTime()
const tuesday = monday + 120000
const sample = { inputTokens: 100, outputTokens: 30, reasoningTokens: 8, cacheReadTokens: 20, cacheWriteTokens: 10 }
const event = (type: string, time: number, data = {}) => ({ type, time, data })
function turn(time: number, provider = owner, usage: object | null = sample, source = 'user') {
  const position = { turn: 1, step: 1 }
  return [event('turn/start', time, { turn: 1 }), event('step/start', time, position),
    event('user/message', time, { source: { kind: source }, content: 'synthetic-marker' }),
    event('request/header', time, { header: { config: { provider } } }),
    event('request/context', time, { provider }),
    event('assistant/message', time, { ...position, stream: [], usage: usage ?? undefined }),
    event('step/end', time, position), event('turn/end', time)]
}
function fixture(logs: Record<string, ReturnType<typeof turn>>, inherited = 0) {
  const routes = createIntranetRoutes('linux', 'desktop')
  routes.connect(() => () => {})
  routes.receive({ type: 'enterprise-model-route', revision: 1,
    route: { port: 35001, grantId, modelIds: ['chat'], ticket: 'a'.repeat(43) } })
  const release = vi.fn()
  const query = {
    listSessions: async () => Object.keys(logs).map(id => ({ header: { id } })),
    observeSession: vi.fn(async (id: string) => {
      const events = logs[id]!
      return { header: { id }, cursor: events.length - 1, inheritedEventCount: inherited,
        data: { readEvents: async (a: number, b: number) => events.slice(a, b) }, [Symbol.dispose]: release }
    })
  }
  let route!: WebRoute
  const scope = {
    inject: (_: unknown, cb: (scope: unknown) => void) => cb(scope),
    effect: (cb: () => unknown) => cb(),
    webServer: { register: (r: WebRoute) => { route = r; return () => {} } },
    sessionQuery: query
  }
  installActivityRoutes(scope as unknown as Context, routes.activityProvider)
  async function get(kind = 'owner', method = 'GET') {
    const response = Object.assign(new EventEmitter(), {
      statusCode: 200, setHeader: vi.fn(), body: '',
      end(data = '') { this.body = data }
    })
    const peer = { principal: { kind }, signal: new AbortController().signal }
    await route.handler(...[{ method }, response, peer] as unknown as Parameters<WebRoute['handler']>)
    return { status: response.statusCode, body: response.body ? JSON.parse(response.body) : null }
  }
  return { route, routes, query, get, release }
}

it('H01 H03 counts local human days, skips inherited history, deduplicates and refreshes deletions', async () => {
  const logs = { one: [...turn(monday), ...turn(monday), ...turn(tuesday)], two: turn(monday), empty: [] }
  const f = fixture(logs)
  expect(f.route).toMatchObject({ auth: 'required', kind: 'exact', path: '/api/desktop/activity' })
  const { body } = await f.get()
  expect(body.days).toEqual([
    { key: '2024-02-26', sessions: 2, tokens: 480, incomplete: false },
    { key: '2024-02-27', sessions: 1, tokens: 160, incomplete: false }
  ])
  expect(body.years).toEqual([{ year: 2024, sessions: 2 }])
  expect(f.release).toHaveBeenCalledTimes(3)
  Reflect.deleteProperty(logs, 'two')
  expect((await f.get()).body.days[0].sessions).toBe(1)
  expect((await fixture({ child: logs.one }, 16).get()).body.days).toEqual([body.days[1]])
})

it('H02 replaces one settlement, uses last stream sample, adds real retries, flags missing usage', async () => {
  const events = turn(monday)
  const attempt = event('assistant/attempt', monday, { turn: 1, step: 1, stream: [5, 7].map(inputTokens =>
    ({ type: 'chunk', chunk: { type: 'usage', usage: { inputTokens, outputTokens: 0 } } })) })
  events.splice(5, 0, attempt, event('llm/retry-started', monday, { turn: 1, step: 1 }), attempt)
  const f = fixture({ a: [...events, ...turn(monday, owner, null), ...turn(tuesday, owner, null)] })
  expect((await f.get()).body.days).toEqual([
    { key: '2024-02-26', sessions: 1, tokens: 167, incomplete: true },
    { key: '2024-02-27', sessions: 1, tokens: null, incomplete: true }
  ])
})

it('H05 rejects non-owner, mixed providers, synthetic prompts and late grant responses', async () => {
  const f = fixture({ a: [...turn(monday), ...turn(tuesday, 'personal'), ...turn(monday, owner, sample, 'inject')] })
  expect((await f.get('guest')).status).toBe(403)
  expect((await f.get('owner', 'POST')).status).toBe(405)
  expect(f.query.observeSession).not.toHaveBeenCalled()
  const { body } = await f.get()
  expect(body.days).toEqual([{ key: '2024-02-26', sessions: 1, tokens: 320, incomplete: false }])
  expect(JSON.stringify(body)).not.toMatch(/synthetic-marker|cssrc|personal/)
  const delayed = f.get()
  f.routes.close()
  expect((await delayed).body.available).toBe(false)
  expect((await f.get()).body.days).toEqual([])
})

it('H06 reads in bounded chunks and yields between chunks', async () => {
  const now = Date.now()
  const f = fixture({ a: Array.from({ length: 1250 }, () => turn(now)).flat() })
  let yielded = false
  setImmediate(() => { yielded = true })
  const start = performance.now()
  const result = await f.get()
  expect(yielded).toBe(true)
  expect(result.body.weeklySessions).toBe(1)
  expect(result.body.days[0].tokens).toBe(200000)
  console.info('Synthetic 10000 events, ms:', Math.round(performance.now() - start))
})

it('H05 reuses unchanged routing only within a lifecycle, rejecting partial switches and cancelled steps', async () => {
  const omit = (key: string) => turn(tuesday, 'personal').filter(e => e.type !== key)
  const unchanged = turn(tuesday).filter(e => !e.type.startsWith('request/'))
  const f = fixture({
    valid: [...turn(monday), ...unchanged],
    badHeader: [...turn(monday), ...omit('request/context')],
    badContext: [...turn(monday), ...omit('request/header')],
    resumed: [...turn(monday), event('session/end-seed', monday), ...unchanged],
    cancelled: [...turn(monday), ...turn(tuesday).filter(e => !e.type.startsWith('assistant/'))]
  })
  expect((await f.get()).body.days[1]).toEqual({ key: '2024-02-27', sessions: 1, tokens: 160, incomplete: false })
})

it('H03 H05 preserves explicit zero and leap day, reports unavailable sessions without leaking errors', async () => {
  const f = fixture({ one: [], two: turn(new Date(2024, 1, 29).getTime(), owner, { inputTokens: 0, outputTokens: 0 }) })
  f.query.observeSession.mockRejectedValueOnce(new Error('synthetic-marker'))
  const { body } = await f.get()
  expect(body.partial).toBe(true)
  expect(body.days).toEqual([{ key: '2024-02-29', sessions: 1, tokens: 0, incomplete: false }])
  expect(JSON.stringify(body)).not.toContain('synthetic-marker')
})

it('H01 H03 attributes prompt and settlement to their own dates across New Year and skips inherited turns', async () => {
  const before = new Date(2024, 11, 31, 23, 59).getTime()
  const after = before + 120000
  const resumed = turn(before).filter(e => e.type !== 'request/context')
  for (const e of resumed) {
    if (e.type === 'request/header') Object.assign(e.data, { reason: 'resume' })
    if (e.type === 'assistant/message') e.time = after
  }
  const f = fixture({ child: [...turn(monday), ...resumed] }, 8)
  const { body } = await f.get()
  expect(body.days).toEqual([
    { key: '2024-12-31', sessions: 1, tokens: null, incomplete: false },
    { key: '2025-01-01', sessions: 0, tokens: 160, incomplete: false }
  ])
  expect(body.years).toEqual([{ year: 2025, sessions: 0 }, { year: 2024, sessions: 1 }])
})

it('mounts and unmounts the authenticated host route with the real Cordis scope', async () => {
  const ctx = new Context()
  const dispose = vi.fn()
  const register = vi.fn(() => dispose)
  ctx.provide('webServer', { register } as unknown as Context['webServer'])
  ctx.provide('sessionQuery', fixture({}).query as unknown as Context['sessionQuery'])
  const plugin = await ctx.plugin({
    name: 'activity-fixture',
    apply(scope: Context) { installActivityRoutes(scope, () => owner) }
  })
  try {
    await vi.waitFor(() => expect(register).toHaveBeenCalledOnce())
  } finally {
    await plugin.dispose()
  }
  expect(dispose).toHaveBeenCalledOnce()
})
