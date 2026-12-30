import { expect, it, vi } from 'vitest'
import { createKnowledgeClient } from '../../src/main/enterprise/intranet-knowledge'
import { createReader } from '../../src/main/enterprise/intranet-reader'

const spaceId = '9223372036854775807'
const page = { pageId: '1', title: '<img>', slug: 'alpha', revisionNo: 2, status: 'CURRENT', pageType: 'INDEX' }
const list = { spaceId, pages: [page], page: 1, total: 1 }
const source = { documentId: '3', versionId: '4', ordinal: 0 }
const detail = { spaceId, page, markdown: '<script>', sources: [source] }
const hit = { spaceId, ...source, title: 'doc', heading: '', page: 1, text: 'body', lineStart: 1, lineEnd: 1 }
const target = { documentId: '5', versionId: '6', type: 'CITES', title: 'reference' }
const links = { spaceId, documentId: '3', versionId: '4', relations: [target], pages: [page] }
function fixture() {
  const account = new AbortController()
  const invoke = vi.fn(async (): Promise<unknown> => undefined)
  const client = createKnowledgeClient(account.signal, invoke)
  const reader = createReader(client)
  const run = reader.invoke
  async function select() {
    invoke.mockResolvedValueOnce({ page: 1, pageSize: 20, total: 2, spaces: [spaceId, '2'].map(id =>
      ({ spaceId: id, name: 'A', secretLevel: 1 })) })
    await run('listSpaces', 1)
    await run('choose', [spaceId])
    invoke.mockClear()
  }
  async function step(value: unknown, ...args: unknown[]) {
    invoke.mockResolvedValueOnce(value)
    const result = await run(...args)
    if (!result || !('revision' in result)) throw new Error('missing revision')
    expect(JSON.stringify(result)).not.toMatch(/versionId|ordinal|documentId|slug|pageId/)
    return result.revision
  }
  return { invoke, client, run, account, select, step }
}

it('turns only adjacent pages and uses exact main-owned slugs and source locations', async () => {
  const { run, step, select, invoke } = fixture()
  await select()
  const pages = Array.from({ length: 20 }, (_, i) => ({ ...page, pageId: String(i + 3), slug: 'p' + i }))
  const first = await step({ ...list, pages, total: 21 }, 'browseWiki')
  const second = await step({ ...list, page: 2, total: 21 }, 'turnWiki', first, 1)
  const rev = await step(detail, 'openWiki', second, 0)
  invoke.mockResolvedValueOnce(hit)
  expect(await run('readSection', rev, 0)).toMatchObject({ text: hit.text })
  expect(invoke.mock.calls.map(call => Array.from<unknown>(call)[0])).toEqual([
    { name: 'kb_browse_wiki', arguments: { spaceId, page: 1 } },
    { name: 'kb_browse_wiki', arguments: { spaceId, page: 2 } },
    { name: 'kb_browse_wiki', arguments: { spaceId, slug: page.slug } },
    { name: 'kb_read_section', arguments: { spaceId, versionId: '4', ordinal: 0 } }
  ])
  invoke.mockResolvedValueOnce({ ...hit, documentId: '8' })
  await expect(run('readSection', rev, 0)).rejects.toThrow()
})

it('accepts relations only for the live hit and verifies the referring page actually cites the hit version', async () => {
  const { run, step, select, invoke } = fixture()
  await select()
  const search = await step({ degraded: false, hits: [hit] }, 'search', 'q', [spaceId])
  const rev = await step(links, 'relations', search, 0)
  expect(invoke).toHaveBeenLastCalledWith({ name: 'kb_get_doc_relations', arguments: {
    spaceId, documentId: '3', versionId: '4' } }, expect.any(AbortSignal))
  invoke.mockResolvedValueOnce({ ...detail, sources: [{ ...source, versionId: '9' }] })
  await expect(run('openWiki', rev, 0)).rejects.toThrow()
  await expect(run('relations', search, 0)).rejects.toThrow()
  expect(invoke).toHaveBeenCalledTimes(3)
})

it('denies made-up pages, revisions, indices, mixed or absent selections before contacting the platform', async () => {
  const { run, step, select, invoke } = fixture()
  await expect(run('browseWiki')).rejects.toThrow()
  await select()
  await run('choose', [spaceId, '2'])
  await expect(run('browseWiki')).rejects.toThrow()
  await run('choose', [spaceId])
  await expect(run('browseWiki', spaceId)).rejects.toThrow()
  expect(invoke).not.toHaveBeenCalled()
  for (const args of [['openWiki', -1], ['openWiki', 1], ['openWiki', '0'], ['openWiki', 0, page.slug],
    ['turnWiki', -1], ['turnWiki', 1], ['turnWiki', 2], ['relations', 0], ['readSection', 0]]) {
    const revision = await step(list, 'browseWiki')
    await expect(run(args[0], revision, ...args.slice(1))).rejects.toThrow()
    expect(invoke).toHaveBeenCalledTimes(1)
    invoke.mockClear()
  }
  const rev = await step(list, 'browseWiki')
  await run('choose', ['2'])
  await expect(run('openWiki', rev, 0)).rejects.toThrow()
  expect(invoke).toHaveBeenCalledTimes(1)
})

it.each(['choose', 'reset', 'account'])('drops a late wiki response after %s', async event => {
  const { run, select, invoke, account } = fixture()
  await select()
  let finish = () => {}
  invoke.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(list) }))
  const late = run('browseWiki')
  if (event === 'account') account.abort()
  else if (event === 'reset') await run('reset')
  else await run('choose', ['2'])
  finish()
  await expect(late).rejects.toThrow()
})

it('rejects stale, mismatched, malformed, extra, oversized and partial data', async () => {
  const { client, invoke } = fixture()
  for (const patch of [{ page: 2 }, { total: 2 }, { spaceId: '4' }, { url: 'x' },
    { total: 2, pages: [page, page] }, ...[{ pageType: 'A' }, { status: 'OLD' }, { slug: 'x'.repeat(129) }, { title: 'a\u0000b' },
      { pageId: '0' }, { title: 'a'.repeat(513) }, { revisionNo: 0 }].map(fields => ({ pages: [{ ...page, ...fields }] }))]) {
    invoke.mockResolvedValueOnce({ ...list, ...patch })
    await expect(client.wikiList(spaceId, 1)).rejects.toThrow()
  }
  for (const patch of [{ spaceId: '1' }, { markdown: ' ' }, { sources: [] }, { sources: [{ ...source, ordinal: 2048 }] },
    { sources: [source, source] }, { sources: Array(101).fill(source) }, ...[{ pageId: '2' }, { title: 'other' }, { slug: 'b' }, { revisionNo: 3 },
      { status: 'STALE' }].map(fields => ({ page: { ...page, ...fields } }))]) {
    invoke.mockResolvedValueOnce({ ...detail, ...patch })
    await expect(client.wikiDetail(spaceId, page)).rejects.toThrow()
  }
  for (const patch of [{ spaceId: '1' }, { versionId: '5' }, { documentId: '6' }, { pages: Array(51).fill(page) },
    { relations: Array(51).fill(target) }, { relations: [{ ...target, type: 'url' }] }, { relations: [{ ...target, title: '' }] }]) {
    invoke.mockResolvedValueOnce({ ...links, ...patch })
    await expect(client.relations(spaceId, '3', '4')).rejects.toThrow()
  }
  invoke.mockResolvedValueOnce({ ...links, pages: [], relations: [] })
  expect(await client.relations(spaceId, '3', '4')).toMatchObject({ pages: [], relations: [] })
})

it('forgets choices and pages on reset, with no background wiki requests', async () => {
  const { run, select, invoke } = fixture()
  await select()
  await run('reset')
  await expect(run('browseWiki')).rejects.toThrow()
  expect(invoke).not.toHaveBeenCalled()
})
