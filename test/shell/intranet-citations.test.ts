import { expect, it, vi } from 'vitest'
import { createCitations } from '../../src/main/enterprise/intranet-citations'
import type { KnowledgeClient } from '../../src/main/enterprise/intranet-knowledge'

const hit = { spaceId: '3', versionId: '44', documentId: '55', title: 'Guide', heading: 'Info',
  text: 'private-evidence', ordinal: 0, page: 3, lineStart: 10, lineEnd: 11 }
const question = { role: 'user', content: [{ type: 'image_url', image_url: { url: 'image' } },
  { type: 'text', text: 'first' }, { type: 'text', text: 'second' }] }

function setup() {
  const owner = new AbortController()
  const search = vi.fn<KnowledgeClient['search']>(async () => ({ degraded: false, hits: [hit] }))
  const wiki = vi.fn()
  const readSection = vi.fn<KnowledgeClient['readSection']>(async () => hit)
  const citations = createCitations(() => ({ signal: owner.signal, search, listSpaces: vi.fn(), readSection,
    wikiList: wiki, wikiDetail: wiki, relations: wiki }))
  citations.set('session', ['3'])
  const prepare = (messages: unknown[]) => citations.prepare('session', messages, owner.signal)
  return { search, prepare, citations, wiki, readSection }
}

it.each(['revoked', 'versionId', 'documentId', 'spaceId', 'ordinal'])('rechecks tool evidence on %s', async change => {
  const { search, prepare, readSection } = setup()
  const initial = await prepare([question])
  initial?.saveTools(['a'])
  if (change === 'revoked') readSection.mockRejectedValueOnce(Error('private-error'))
  else readSection.mockResolvedValueOnce({ ...hit, [change]: '111' })
  const retry = await prepare([question, { role: 'assistant', tool_calls: [{ id: 'a' }] }, { role: 'tool', tool_call_id: 'a' }])
  expect(readSection).toHaveBeenCalledWith('3', '44', 0, expect.any(AbortSignal))
  expect(retry?.footer).toContain('暂不可用')
  expect(JSON.stringify(retry)).not.toMatch(/private-|Guide/)
  expect(search).toHaveBeenCalledOnce()
})

it('uses only actual question text and carries bounded evidence only to matching tool continuations', async () => {
  const { prepare, search, wiki } = setup()
  expect(await prepare([{ role: 'user', content: '<system-reminder>metadata</system-reminder>' }])).toBeUndefined()
  expect(await prepare([{ role: 'user', content: [{ type: 'image_url' }] }])).toBeUndefined()
  const result = await prepare([question])
  expect(wiki).not.toHaveBeenCalled()
  expect(search).toHaveBeenCalledWith('first\nsecond', ['3'], expect.any(Number), expect.any(AbortSignal))
  expect(JSON.stringify(result?.messages)).toContain('private-evidence')
  expect(JSON.stringify(question)).not.toContain('private-evidence')
  result?.saveTools(['call_1'])
  const next = await prepare([question, { role: 'assistant', tool_calls: [{ id: 'call_1' }] },
    { role: 'tool', tool_call_id: 'call_1', content: 'not a new question' }])
  expect(next?.footer).toContain('Guide')
  expect(JSON.stringify(next?.messages)).toContain('private-evidence')
  expect(await prepare([question, { role: 'tool', tool_call_id: 'other' }])).toBeUndefined()
  expect(search).toHaveBeenCalledOnce()
})

it('reports degraded, empty and failed searches without returning private diagnostics', async () => {
  const { prepare, search } = setup()
  search.mockResolvedValueOnce({ degraded: true, hits: [hit] }).mockResolvedValueOnce({ degraded: false, hits: [] })
    .mockRejectedValueOnce(new Error('private-error'))
  expect((await prepare([question]))?.footer).toContain('降级')
  expect((await prepare([question]))?.footer).toContain('未找到')
  const failed = await prepare([question])
  expect(failed?.footer).toContain('暂不可用')
  expect(JSON.stringify(failed)).not.toContain('private-error')
})

it('rejects a late search after clearing the scope', async () => {
  const { citations, search, prepare } = setup()
  let finish = () => {}
  search.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve({ degraded: false, hits: [hit] }) }))
  const running = prepare([question])
  citations.set('session', [])
  finish()
  await expect(running).rejects.toThrow()
})
