import type { WikiPage } from './intranet-wiki'
import { checkedSpaceIds, type KnowledgeClient, type KnowledgeHit } from './intranet-knowledge'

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

type Key = Pick<KnowledgeHit, 'spaceId' | 'documentId' | 'versionId' | 'ordinal'>

/** Do not replay previously returned text, even within a matching tool chain. */
export async function recheckSource(client: KnowledgeClient, key: Key, signal: AbortSignal) {
  const h = await client.readSection(key.spaceId, key.versionId, key.ordinal, signal)
  check(!signal.aborted && !client.signal.aborted && h.spaceId === key.spaceId && h.documentId === key.documentId
    && h.versionId === key.versionId && h.ordinal === key.ordinal)
  return h
}
type View =
  | { kind: 'search' | 'article', keys: Key[] }
  | { kind: 'directory', spaceId: string, pages: WikiPage[], page: number, total: number }
  | { kind: 'relations', spaceId: string, pages: WikiPage[], origin: Key }

function card({ title, revisionNo, pageType }: WikiPage) {
  return { title, revisionNo, pageType }
}

export function createReader(client: KnowledgeClient, scope?: CitationScope) {
  const shown = new Set<string>()
  let chosen: string[] = []
  let revision = 0
  let closed = false
  let pending: AbortController | undefined
  let view: View | undefined
  function reset() {
    pending?.abort()
    view = undefined
    revision++
  }
  async function invoke(...[action, ...args]: unknown[]) {
    check(!closed && !client.signal.aborted && !scope?.signal.aborted)
    if (action === 'selection' && !args.length) return { ids: scope?.get() ?? null }
    const [first, second] = args
    if (action === 'apply') {
      check(scope && args.length === 1 && Array.isArray(first))
      const previous = new Set(scope.get())
      const ids = checkedSpaceIds(first)
      check(ids.every(id => shown.has(id) || previous.has(id)))
      scope.set(ids)
      return
    }
    if (action === 'reset' && !args.length) {
      chosen = []
      return reset()
    }
    if (action === 'choose') {
      reset()
      chosen = []
      check(!scope && args.length === 1 && Array.isArray(first))
      const ids = checkedSpaceIds(first)
      check(ids.every(id => shown.has(id)))
      chosen = ids
      return
    }
    const current = view
    const indexed = args.length === 2 && first === revision
    if (action === 'readSection' || action === 'compare') pending?.abort()
    else reset()
    const operation = pending = new AbortController()
    const signal = AbortSignal.any([operation.signal, client.signal])
    try {
      if (action === 'listSpaces') {
        chosen = []
        check(args.length === 1 && typeof first === 'number' && Number.isInteger(first) && first > 0 && first <= 2147483647)
        const page = await client.listSpaces(first, 20, signal)
        check(!signal.aborted && !scope?.signal.aborted)
        if (!page.total) shown.clear()
        for (const item of page.spaces) shown.add(item.spaceId)
        return page
      }
      check(!scope && chosen.length)
      if (action === 'search') {
        check(args.length === 2 && typeof first === 'string' && first.trim() && first.length <= 512
          && Array.isArray(second) && second.length === chosen.length && chosen.every((id, i) => second[i] === id))
        const result = await client.search(first, chosen, 10, signal)
        check(!signal.aborted)
        const keys = result.hits.map(({ spaceId, documentId, versionId, ordinal }) => ({ spaceId, documentId, versionId, ordinal }))
        view = { kind: 'search', keys }
        return { revision, degraded: result.degraded, hits: result.hits.map(h =>
          ({ ...display(h), spaceId: h.spaceId, preview: Array.from(h.text).slice(0, 180).join('') })) }
      }
      if (action === 'browseWiki' || action === 'turnWiki') {
        const [spaceId] = chosen
        check(spaceId && chosen.length === 1 && client.wikiList)
        let page = 1
        if (action === 'browseWiki') check(!args.length)
        else {
          check(indexed && current?.kind === 'directory' && (second === 1 || second === -1))
          page = current.page + second
          check(page > 0 && (page - 1) * 20 < current.total)
        }
        const data = await client.wikiList(spaceId, page, signal)
        check(!signal.aborted)
        view = { kind: 'directory', spaceId, ...data }
        return { revision, page, total: data.total, pages: data.pages.map(card) }
      }
      if (action === 'compare') {
        check(indexed && current?.kind === 'search' && Array.isArray(second)
          && second.length >= 2 && second.length <= 4 && new Set(second).size === second.length)
        const keys = Array.from(second, index => {
          check(Number.isInteger(index) && index >= 0)
          const key = current.keys[index]
          check(key && chosen.includes(key.spaceId))
          return key
        })
        const hits = await Promise.all(keys.map(key => recheckSource(client, key, signal)))
        check(!signal.aborted)
        return { sections: hits.map(h => ({ ...display(h), text: h.text })) }
      }
      check(indexed && current && typeof second === 'number' && Number.isInteger(second) && second >= 0)
      if (action === 'openWiki') {
        check(current.kind === 'directory' || current.kind === 'relations')
        const { spaceId } = current
        const page = current.pages[second]
        check(page && chosen.includes(spaceId) && client.wikiDetail)
        const { markdown, sources } = await client.wikiDetail(spaceId, page, signal)
        check(!signal.aborted && (current.kind !== 'relations' || sources.some(s =>
          s.documentId === current.origin.documentId && s.versionId === current.origin.versionId)))
        view = { kind: 'article', keys: sources.map(source => ({ ...source, spaceId })) }
        return { revision, page: card(page), markdown, sourceCount: sources.length }
      }
      check(current.kind === 'search' || current.kind === 'article')
      const key = current.keys[second]
      check(key && chosen.includes(key.spaceId))
      if (action === 'relations') {
        check(current.kind === 'search' && client.relations)
        const { relations, pages } = await client.relations(key.spaceId, key.documentId, key.versionId, signal)
        check(!signal.aborted)
        view = { kind: 'relations', spaceId: key.spaceId, pages, origin: key }
        return { revision, relations: relations.map(({ type, title }) => ({ type, title })), pages: pages.map(card) }
      }
      check(action === 'readSection')
      const h = await recheckSource(client, key, signal)
      check(!signal.aborted)
      return { ...display(h), text: h.text }
    } catch {
      if (pending === operation) {
        reset()
        if (action === 'listSpaces') shown.clear()
      }
      throw new Error('Knowledge unavailable')
    }
  }
  return { invoke, close() { closed = true; reset(); chosen = []; shown.clear() } }
}
