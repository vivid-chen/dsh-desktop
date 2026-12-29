import { expect, it, vi } from 'vitest'
import { createKnowledgeClient } from '../../src/main/enterprise/intranet-knowledge'

const spaceId = '9223372036854775807'
const hit = { spaceId, versionId: '9007199254740993', documentId: '1', title: 'a.md', heading: '',
  text: 'paragraph', page: 1, lineStart: 2, lineEnd: 3, ordinal: 0 }
const space = { spaceId, name: 'Research', secretLevel: 5 }

function fixture() {
  const invoke = vi.fn(async (): Promise<unknown> => undefined)
  const client = createKnowledgeClient(new AbortController().signal, invoke)
  return { client, invoke }
}

it('returns only typed fields and accepts zero ordinals, empty headings and exact long identifiers', async () => {
  const { client, invoke } = fixture()
  const page = { page: 2, pageSize: 1, total: 2, spaces: [space] }
  invoke.mockResolvedValueOnce(page).mockResolvedValueOnce({ degraded: true, hits: [hit] })
    .mockResolvedValueOnce({ ...hit, raw: 'unexpected' })
  expect(await client.listSpaces(2, 1)).toEqual(page)
  expect(await client.search('😀'.repeat(256), [spaceId, '1'], 1)).toEqual({ degraded: true, hits: [hit] })
  expect(await client.readSection(spaceId, hit.versionId, 0)).toEqual(hit)
})

it('refuses invalid, empty, duplicate, oversized or cancelled requests before acquiring credentials', async () => {
  const { client, invoke } = fixture()
  for (const ids of [[], ['1', '1'], ['01'], ['0'], ['9223372036854775808'], Array.from({ length: 201 }, (_, i) => String(i + 1))]) {
    await expect(client.search('q', ids, 2)).rejects.toThrow()
  }
  await expect(client.search('😀'.repeat(257), ['1'], 1)).rejects.toThrow()
  await expect(client.search(' ', ['1'], 1)).rejects.toThrow()
  await expect(client.search('q', ['1'], 11)).rejects.toThrow()
  await expect(client.readSection('1', '1', 2048)).rejects.toThrow()
  await expect(client.listSpaces(1, 51)).rejects.toThrow()
  await expect(client.listSpaces(1, 1, AbortSignal.abort())).rejects.toThrow()
  expect(invoke).not.toHaveBeenCalled()
})

it('rejects incomplete evidence, out-of-scope candidates and mismatched source locations', async () => {
  const { client, invoke } = fixture()
  for (const patch of [{ spaceId: '2' }, { page: 0 }, { lineEnd: 1 }, { versionId: 2 }, { ordinal: undefined },
    { documentId: '0' }, { heading: null }, { text: ' ' }, { title: '' }]) {
    invoke.mockResolvedValueOnce({ degraded: false, hits: [{ ...hit, ...patch }] })
    await expect(client.search('q', [spaceId], 1)).rejects.toThrow()
  }
  for (const patch of [{ spaceId: '2' }, { versionId: '3' }, { ordinal: 1 }]) {
    invoke.mockResolvedValueOnce({ ...hit, ...patch })
    await expect(client.readSection(spaceId, hit.versionId, 0)).rejects.toThrow()
  }
  for (const result of [{ hits: [] }, { degraded: false, hits: [hit, hit] }]) {
    invoke.mockResolvedValueOnce(result)
    await expect(client.search('q', [spaceId], 1)).rejects.toThrow()
  }
  for (const spaces of [[space, space], [{ ...space, secretLevel: -1 }]]) {
    invoke.mockResolvedValueOnce({ page: 1, pageSize: 2, total: 2, spaces })
    await expect(client.listSpaces(1, 2)).rejects.toThrow()
  }
})
