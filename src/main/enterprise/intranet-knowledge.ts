import { fields, type KnowledgeOperation } from './intranet-mcp'

export interface KnowledgeSpace { spaceId: string, name: string, secretLevel: number }
export interface KnowledgePage { page: number, pageSize: number, total: number, spaces: KnowledgeSpace[] }
export interface KnowledgeHit {
  spaceId: string, versionId: string, documentId: string, title: string, heading: string, text: string
  ordinal: number, page: number, lineStart: number, lineEnd: number
}
export interface KnowledgeResult { degraded: boolean, hits: KnowledgeHit[] }
export interface KnowledgeClient {
  readonly signal: AbortSignal
  listSpaces(page: number, pageSize: number, signal?: AbortSignal): Promise<KnowledgePage>
  search(query: string, spaceIds: readonly string[], limit: number, signal?: AbortSignal): Promise<KnowledgeResult>
  readSection(spaceId: string, versionId: string, ordinal: number, signal?: AbortSignal): Promise<KnowledgeHit>
}

function check(ok: unknown): asserts ok {
  if (!ok) throw new Error('Enterprise knowledge unavailable')
}

function id(value: unknown) {
  check(typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n)
  return value
}

export function checkedSpaceIds(selected: readonly string[]) {
  check(Array.isArray(selected) && selected.length <= 200)
  const ids = Array.from(selected, id)
  check(new Set(ids).size === ids.length)
  return ids
}

function integer(value: unknown, min = 1, max = 2147483647) {
  check(typeof value === 'number' && Number.isInteger(value) && value >= min && value <= max)
  return value
}

function text(value: unknown) {
  check(typeof value === 'string' && value.trim() && !/[\ud800-\udfff]/u.test(value))
  return value
}

function hit(value: unknown): KnowledgeHit {
  const row = fields(value)
  const lineStart = integer(row.lineStart)
  check(typeof row.heading === 'string')
  return {
    spaceId: id(row.spaceId), versionId: id(row.versionId), documentId: id(row.documentId),
    title: text(row.title), heading: row.heading, text: text(row.text), page: integer(row.page),
    ordinal: integer(row.ordinal, 0, 2047), lineStart, lineEnd: integer(row.lineEnd, lineStart)
  }
}

/** Only the three typed methods cross the account boundary. Never spread untrusted response fields. */
export function createKnowledgeClient(signal: AbortSignal,
  invoke: (operation: KnowledgeOperation, signal: AbortSignal) => Promise<unknown>): KnowledgeClient {
  async function call(operation: KnowledgeOperation, parent?: AbortSignal) {
    const active = parent ? AbortSignal.any([signal, parent]) : signal
    check(!active.aborted)
    const value = await invoke(operation, active)
    check(!active.aborted)
    return fields(value)
  }

  return Object.freeze<KnowledgeClient>({
    signal,
    async listSpaces(page, pageSize, parent) {
      integer(page)
      integer(pageSize, 1, 50)
      const value = await call({ name: 'kb_list_spaces', arguments: { page, pageSize } }, parent)
      const total = integer(value.total, 0)
      check(page === value.page && pageSize === value.pageSize && Array.isArray(value.spaces))
      check(value.spaces.length === Math.min(pageSize, Math.max(0, total - (page - 1) * pageSize)))
      const spaces = value.spaces.map(item => {
        const row = fields(item)
        return { spaceId: id(row.spaceId), name: text(row.name), secretLevel: integer(row.secretLevel, 0) }
      })
      check(new Set(spaces.map(space => space.spaceId)).size === spaces.length)
      check(!signal.aborted && !parent?.aborted)
      return { page, pageSize, total, spaces }
    },
    async search(query, selected, limit, parent) {
      check(text(query).length <= 512)
      integer(limit, 1, 10)
      const spaceIds = checkedSpaceIds(selected)
      const scope = new Set(spaceIds)
      check(scope.size > 0)
      const value = await call({ name: 'kb_search', arguments: { query, spaceIds, limit } }, parent)
      check(typeof value.degraded === 'boolean' && Array.isArray(value.hits) && value.hits.length <= limit)
      const hits = value.hits.map(hit)
      check(hits.every(item => scope.has(item.spaceId)))
      check(!signal.aborted && !parent?.aborted)
      return { degraded: value.degraded, hits }
    },
    async readSection(spaceId, versionId, ordinal, parent) {
      const args = { spaceId: id(spaceId), versionId: id(versionId), ordinal: integer(ordinal, 0, 2047) }
      const section = hit(await call({ name: 'kb_read_section', arguments: args }, parent))
      check(section.spaceId === spaceId && section.versionId === versionId && section.ordinal === ordinal)
      check(!signal.aborted && !parent?.aborted)
      return section
    }
  })
}
