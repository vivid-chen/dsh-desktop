import { setImmediate as yieldToHost } from 'node:timers/promises'
import type { Context } from '@deepseek-ai/cordis'
import type {} from '@deepseek-ai/dsh-host-webserver'
import type {} from '@deepseek-ai/dsh-llm-retry/types'
import type { SessionObservation } from '@deepseek-ai/dsh-session-query'
import { SessionLogOffset, type SessionEvent } from '@deepseek-ai/dsh-session/types'

interface Day {
  key: string
  sessions: number
  tokens: number | null
  incomplete: boolean
}

const unavailable = { available: false, partial: false, weeklySessions: 0, years: [], days: [] }

function dateKey(date: Date) {
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, '0'),
    String(date.getDate()).padStart(2, '0')].join('-')
}

function tokenCount(event: SessionEvent<'assistant/message' | 'assistant/attempt'>) {
  let sample = event.type === 'assistant/message' ? event.data.usage : undefined
  const stream = event.data.stream
  for (let i = stream.length - 1; !sample && i >= 0; i--) {
    const record = stream[i]
    if (record?.type === 'chunk' && record.chunk.type === 'usage') sample = record.chunk.usage
  }
  if (!sample) return null
  // Reasoning is already part of output. Cache reads and writes are disjoint from input.
  const values = [sample.inputTokens, sample.outputTokens, sample.cacheReadTokens ?? 0, sample.cacheWriteTokens ?? 0]
  if (!values.every(n => Number.isSafeInteger(n) && n >= 0)) return null
  const total = values.reduce((sum, n) => sum + n, 0)
  return Number.isSafeInteger(total) ? total : null
}

function addTokens(day: Day, amount: number | null) {
  if (amount === null) day.incomplete = true
  else day.tokens = (day.tokens ?? 0) + amount
}

/** Fold one immutable observation. Keep only a per-day contribution, never the message payload. */
async function foldSession(view: SessionObservation, provider: string, signal: AbortSignal) {
  const days = new Map<string, Day>()
  function bucket(time: number) {
    const key = dateKey(new Date(time))
    const day = days.get(key) ?? { key, sessions: 0, tokens: null, incomplete: false }
    days.set(key, day)
    return day
  }

  let route: string | undefined
  let header: string | undefined
  const prompts = new Set<number>()
  let pending: { time: number, tokens: number | null } | undefined
  function settle() {
    if (pending) addTokens(bucket(pending.time), pending.tokens)
    pending = undefined
  }
  const end = view.cursor + 1
  for (let offset = view.inheritedEventCount; offset < end;) {
    signal.throwIfAborted()
    const limit = SessionLogOffset(Math.min(offset + 512, end))
    const events = await view.data.readEvents(offset, limit)
    for (const event of events) {
      switch (event.type) {
        case 'session/end-seed':
          // The resumed loop must write a fresh header. An unchanged context
          // can span a restore but may never establish ownership on its own.
          settle()
          prompts.clear()
          header = undefined
          break
        case 'step/start':
        case 'step/end':
        case 'turn/end':
          settle()
          prompts.clear()
          break
        case 'user/message':
          if (event.data.source.kind === 'user') prompts.add(event.time)
          break
        case 'request/header':
          header = event.data.header.config.provider
          // A fork skips inherited history. Its first resume header is fresh
          // even when a matching parent context did not need to be repeated.
          if (view.inheritedEventCount > 0 && !route && event.data.reason === 'resume') route = header
          break
        case 'request/context':
          route = event.data.provider
          break
        case 'llm/retry-started':
          settle()
          break
        case 'assistant/message':
        case 'assistant/attempt': {
          // User events precede route selection. An unsettled/cancelled prompt alone
          // cannot establish ownership, especially when a Session changes accounts.
          if (route === provider && header === provider) {
            for (const time of prompts) bucket(time).sessions = 1
            const tokens = tokenCount(event)
            // A final message replaces its provisional sample within the same attempt.
            if (!pending || tokens !== null) pending = { time: event.time, tokens }
          }
          prompts.clear()
          break
        }
      }
    }
    offset = limit
    if (offset < end) await yieldToHost()
  }
  settle()
  return days
}

async function readActivity(ctx: Context, current: () => string | undefined, signal: AbortSignal) {
  const provider = current()
  if (!provider) return unavailable
  const monday = new Date()
  const today = dateKey(monday)
  monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7))
  const start = dateKey(monday)
  const days = new Map<string, Day>()
  const years = new Map<number, number>()
  let weeklySessions = 0
  let partial = false
  let count = 0
  for (const { header } of await ctx.sessionQuery.listSessions(signal)) {
    if (++count % 32 === 0) await yieldToHost()
    signal.throwIfAborted()
    if (current() !== provider) return unavailable
    if (header.origin === 'subagent') continue
    try {
      using view = await ctx.sessionQuery.observeSession(header.id, { signal, projectionMode: 'none' })
      const contribution = await foldSession(view, provider, signal)
      let weekly = false
      const activeYears = new Set<number>()
      for (const [key, row] of contribution) {
        const day = days.get(key) ?? { key, sessions: 0, tokens: null, incomplete: false }
        day.sessions += row.sessions
        day.incomplete ||= row.incomplete
        if (row.tokens !== null) addTokens(day, row.tokens)
        days.set(key, day)
        const year = Number(key.slice(0, 4))
        if (!years.has(year)) years.set(year, 0)
        if (row.sessions) {
          activeYears.add(year)
          if (key >= start && key <= today) weekly = true
        }
      }
      for (const year of activeYears) years.set(year, (years.get(year) ?? 0) + 1)
      if (weekly) weeklySessions++
    } catch {
      signal.throwIfAborted()
      // Deletion or an unreadable cold Session should not discard other completed observations.
      partial = true
    }
  }
  if (current() !== provider) return unavailable
  return {
    available: true, weeklySessions, partial,
    days: [...days.values()].sort((a, b) => a.key.localeCompare(b.key)),
    years: Array.from(years, ([year, sessions]) => ({ year, sessions })).sort((a, b) => b.year - a.year)
  }
}

/** Mount only on the enterprise model Host. The caller never selects a grant or a Session. */
export function installActivityRoutes(ctx: Context, current: () => string | undefined) {
  ctx.inject(['webServer', 'sessionQuery'], scope => {
    scope.effect(() => {
      const lifetime = new AbortController()
      const dispose = scope.webServer.register({
        kind: 'exact', auth: 'required', path: '/api/desktop/activity',
        async handler(req, res, peer) {
          res.setHeader('cache-control', 'no-store')
          if (req.method !== 'GET' || peer?.principal.kind !== 'owner') {
            res.statusCode = req.method === 'GET' ? 403 : 405
            res.end()
            return
          }
          const close = new AbortController()
          const cancel = () => close.abort()
          res.once('close', cancel)
          const signal = AbortSignal.any([close.signal, peer.signal, lifetime.signal, AbortSignal.timeout(25000)])
          try {
            const provider = current()
            const result = await readActivity(scope, current, signal)
            signal.throwIfAborted()
            res.setHeader('content-type', 'application/json; charset=utf-8')
            res.end(JSON.stringify(provider === current() ? result : unavailable))
          } catch {
            if (!res.destroyed) {
              res.statusCode = 503
              res.end()
            }
          } finally {
            res.off('close', cancel)
          }
        }
      })
      return () => {
        lifetime.abort()
        dispose()
      }
    })
  })
}
