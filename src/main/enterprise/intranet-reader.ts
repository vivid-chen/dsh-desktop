import type { KnowledgeClient, KnowledgeHit } from './intranet-knowledge'

interface Frame { url: string }
export function ownsReader(owner: { mainFrame: Frame, getURL(): string },
  event: { sender: unknown, senderFrame: Frame | null }, url: string) {
  return owner === event.sender && event.senderFrame === owner.mainFrame
    && event.senderFrame.url === url && owner.getURL() === url
}

function check(ok: unknown): asserts ok {
  if (!ok) throw new Error('Knowledge request rejected')
}

function display({ title, heading, page, lineStart, lineEnd }: KnowledgeHit) {
  return { title, heading, page, lineStart, lineEnd }
}

/** One result set per window. The renderer never provides arbitrary source identifiers. */
export interface CitationScope {
  readonly signal: AbortSignal
  get(): string[]
  set(ids: string[]): void
}

export function createReader(client: KnowledgeClient, scope?: CitationScope) {
  const shown = new Set<string>()
  let revision = 0
  let closed = false
  let pending: AbortController | undefined
  let keys: Pick<KnowledgeHit, 'spaceId' | 'documentId' | 'versionId' | 'ordinal'>[] = []
  function reset() {
    pending?.abort()
    keys = []
    revision++
  }
  async function invoke(...[action, ...args]: unknown[]) {
    check(!closed && !client.signal.aborted && !scope?.signal.aborted)
    if (action === 'selection' && !args.length) return { ids: scope?.get() ?? null }
    if (action === 'apply') {
      const ids = args[0]
      check(scope && args.length === 1 && Array.isArray(ids) && ids.length <= 200 && new Set(ids).size === ids.length)
      const previous = new Set(scope.get())
      check(ids.every(id => typeof id === 'string' && (shown.has(id) || previous.has(id))))
      scope.set([...ids])
      return
    }
    if (action === 'reset' && !args.length) return reset()
    const [first, second] = args
    if (action === 'readSection') pending?.abort()
    else reset()
    const operation = pending = new AbortController()
    const signal = AbortSignal.any([operation.signal, client.signal])
    try {
      if (action === 'listSpaces') {
        check(args.length === 1 && typeof first === 'number' && Number.isInteger(first) && first > 0 && first <= 2147483647)
        const page = await client.listSpaces(first, 20, signal)
        check(!signal.aborted)
        if (scope) for (const item of page.spaces) shown.add(item.spaceId)
        return page
      }
      if (action === 'search') {
        check(args.length === 2 && typeof first === 'string' && first.trim() && first.length <= 512
          && Array.isArray(second) && second.length > 0 && second.length <= 200 && new Set(second).size === second.length
          && second.every(id => typeof id === 'string' && /^[1-9]\d{0,18}$/.test(id) && BigInt(id) <= 9223372036854775807n))
        const result = await client.search(first, second, 10, signal)
        check(!signal.aborted)
        keys = result.hits.map(({ spaceId, documentId, versionId, ordinal }) => ({ spaceId, documentId, versionId, ordinal }))
        return { revision, degraded: result.degraded, hits: result.hits.map(h =>
          ({ ...display(h), spaceId: h.spaceId, preview: Array.from(h.text).slice(0, 180).join('') })) }
      }
      check(action === 'readSection' && args.length === 2 && first === revision && typeof second === 'number' && Number.isInteger(second))
      const key = keys[second]
      check(key)
      const h = await client.readSection(key.spaceId, key.versionId, key.ordinal, signal)
      check(!signal.aborted && h.documentId === key.documentId)
      return { ...display(h), text: h.text }
    } catch {
      if (pending === operation) reset()
      throw new Error('Knowledge unavailable')
    }
  }
  return { invoke, close() { closed = true; reset() } }
}
