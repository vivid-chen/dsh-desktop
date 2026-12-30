import { check, fields, id, integer, text, type KnowledgeOperation } from './intranet-mcp'

function exact(data: unknown, keys: string) {
  const row = fields(data)
  const expected = keys.split(' ')
  check(Object.keys(row).length === expected.length && expected.every(key => Object.hasOwn(row, key)))
  return row
}

function label(value: unknown, max = 512) {
  const result = text(value)
  check(result.length <= max && !/\p{Cc}/u.test(result))
  return result
}

function summary(data: unknown) {
  const row = exact(data, 'pageId slug title pageType revisionNo status')
  const { pageType } = row
  check(row.status === 'CURRENT' && typeof pageType === 'string'
    && ['INDEX', 'TOPIC', 'DOC_GUIDE', 'GLOSSARY'].includes(pageType))
  return { pageId: id(row.pageId), slug: label(row.slug, 128), title: label(row.title),
    pageType, revisionNo: integer(row.revisionNo) }
}
export type WikiPage = ReturnType<typeof summary>

function pages(items: unknown, max: number) {
  check(Array.isArray(items) && items.length <= max)
  const result = items.map(summary)
  check(new Set(result.map(p => p.pageId)).size === result.length && new Set(result.map(p => p.slug)).size === result.length)
  return result
}

function reference(data: unknown) {
  const row = exact(data, 'documentId versionId ordinal')
  return { documentId: id(row.documentId), versionId: id(row.versionId), ordinal: integer(row.ordinal, 0, 2047) }
}

function relation(data: unknown) {
  const row = exact(data, 'type documentId versionId title')
  const { type } = row
  check(typeof type === 'string' && ['REPLACES', 'REPLACED_BY', 'CITES', 'RELATED_TO'].includes(type))
  return { type, documentId: id(row.documentId), versionId: id(row.versionId), title: label(row.title) }
}

/** Only the current search hit and a previously verified directory entry can supply these identifiers. */
export function wikiTools(call: (operation: KnowledgeOperation, parent?: AbortSignal) => Promise<unknown>) {
  return {
    async wikiList(spaceId: string, page: number, signal?: AbortSignal) {
      const args = { spaceId: id(spaceId), page: integer(page) }
      const data = exact(await call({ name: 'kb_browse_wiki', arguments: args }, signal), 'spaceId pages page total')
      const total = integer(data.total, 0)
      const entries = pages(data.pages, 20)
      check(data.spaceId === spaceId && data.page === page && (page === 1 || (page - 1) * 20 < total)
        && entries.length === Math.min(20, total - (page - 1) * 20))
      return { pages: entries, page, total }
    },
    async wikiDetail(spaceId: string, expected: WikiPage, signal?: AbortSignal) {
      const args = { spaceId: id(spaceId), slug: label(expected.slug, 128) }
      const data = exact(await call({ name: 'kb_browse_wiki', arguments: args }, signal), 'spaceId page markdown sources')
      const page = summary(data.page)
      check(data.spaceId === spaceId && expected.pageId === page.pageId && expected.slug === page.slug
        && expected.revisionNo === page.revisionNo && expected.pageType === page.pageType && expected.title === page.title)
      check(Array.isArray(data.sources) && data.sources.length > 0 && data.sources.length <= 100)
      const sources = data.sources.map(reference)
      check(new Set(sources.map(s => [s.documentId, s.versionId, s.ordinal].join(':'))).size === sources.length)
      return { markdown: text(data.markdown), sources }
    },
    async relations(spaceId: string, documentId: string, versionId: string, signal?: AbortSignal) {
      const args = { spaceId: id(spaceId), documentId: id(documentId), versionId: id(versionId) }
      const data = exact(await call({ name: 'kb_get_doc_relations', arguments: args }, signal),
        'spaceId documentId versionId relations pages')
      check(data.spaceId === spaceId && data.documentId === documentId && data.versionId === versionId
        && Array.isArray(data.relations) && data.relations.length <= 50)
      return { relations: data.relations.map(relation), pages: pages(data.pages, 50) }
    }
  }
}
