import { readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { expect, it, vi } from 'vitest'
import { createReader, ownsReader } from '../../src/main/enterprise/intranet-reader'
import type { KnowledgeClient, KnowledgeResult } from '../../src/main/enterprise/intranet-knowledge'

const hit = { spaceId: '2', documentId: '3', versionId: '4', ordinal: 0, title: '测试', heading: '',
  text: 'a'.repeat(240), page: 1, lineStart: 2, lineEnd: 3 }
function setup() {
  const session = new AbortController()
  const client: KnowledgeClient = { signal: session.signal, listSpaces: vi.fn(async () => ({
    page: 1, pageSize: 20, total: 1, spaces: [{ spaceId: '2', name: 'A', secretLevel: 0 }]
  })), wikiList: vi.fn(), wikiDetail: vi.fn(), relations: vi.fn(),
    search: vi.fn(async () => ({ degraded: true, hits: [hit] })), readSection: vi.fn(async () => hit) }
  return { client, session, reader: createReader(client) }
}

it('only applies explicitly chosen visible spaces to a live conversation, including clear', async () => {
  const { client, session, reader: manual } = setup()
  const scope = { signal: session.signal, get: () => ['7'], set: vi.fn() }
  const reader = createReader(client, scope)
  await expect(manual.invoke('selection')).resolves.toEqual({ ids: null })
  await expect(manual.invoke('apply', ['7'])).rejects.toThrow()
  await expect(reader.invoke('selection')).resolves.toEqual({ ids: ['7'] })
  expect(client.listSpaces).not.toHaveBeenCalled()
  await expect(reader.invoke('apply', ['9'])).rejects.toThrow()
  vi.mocked(client.listSpaces).mockResolvedValue({ page: 1, pageSize: 20, total: 1,
    spaces: [{ spaceId: '9', name: 'Team', secretLevel: 0 }] })
  await reader.invoke('listSpaces', 1)
  await expect(reader.invoke('apply', ['9', '9'])).rejects.toThrow()
  expect(scope.set).not.toHaveBeenCalled()
  await reader.invoke('apply', ['9', '7'])
  expect(scope.set).toHaveBeenCalledWith(['9', '7'])
  await reader.invoke('apply', [])
  expect(scope.set).toHaveBeenLastCalledWith([])
  expect(client.search).not.toHaveBeenCalled()
  session.abort()
  await expect(reader.invoke('apply', ['9'])).rejects.toThrow()
  expect(scope.set).toHaveBeenCalledTimes(2)
})

it('only permits the exact owned top-level frame and URL', () => {
  const url = 'dsh-desktop://desktop/knowledge.html?locale=zh'
  const frame = { url }
  const owner = { mainFrame: frame, getURL: () => url }
  expect(ownsReader(owner, { sender: owner, senderFrame: frame }, url)).toBe(true)
  expect(ownsReader(owner, { sender: { ...owner }, senderFrame: frame }, url)).toBe(false)
  expect(ownsReader(owner, { sender: owner, senderFrame: { url } }, url)).toBe(false)
  expect(ownsReader(owner, { sender: owner, senderFrame: null }, url)).toBe(false)
  frame.url += '#other'
  expect(ownsReader(owner, { sender: owner, senderFrame: frame }, url)).toBe(false)
})

it('never accepts arbitrary origin keys and re-reads only the current result', async () => {
  const { reader, client } = setup()
  for (const args of [['search', 'q', []], ['search', ' ', ['2']], ['listSpaces', -1], ['other'],
    ['readSection', 1, 0], ['readSection', '2', '4', 0]]) await expect(reader.invoke(...args)).rejects.toThrow()
  expect(client.search).not.toHaveBeenCalled()
  expect(client.readSection).not.toHaveBeenCalled()
  await select(reader)
  const result = await reader.invoke('search', 'q', ['2'])
  expect(result).toMatchObject({ degraded: true, hits: [{ preview: 'a'.repeat(180) }] })
  expect(JSON.stringify(result)).not.toMatch(/versionId|ordinal|documentId/)
  if (!result || !('revision' in result)) throw new Error('missing revision')
  const args = ['readSection', result.revision, 0]
  expect(await reader.invoke(...args)).toMatchObject({ text: hit.text, page: 1, lineStart: 2 })
  expect(client.readSection).toHaveBeenCalledWith('2', '4', 0, expect.any(AbortSignal))
  vi.mocked(client.readSection).mockRejectedValueOnce(new Error('access revoked'))
  await expect(reader.invoke(...args)).rejects.toThrow()
  await expect(reader.invoke(...args)).rejects.toThrow()
  expect(client.readSection).toHaveBeenCalledTimes(2)
})

it.each(['scope', 'close', 'sign-out'])('drops ignored cancellation after %s', async event => {
  const { reader, client, session } = setup()
  let release: (result: KnowledgeResult) => void = () => { throw new Error('not called') }
  vi.mocked(client.search).mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
  await select(reader)
  const task = reader.invoke('search', 'q', ['2'])
  if (event === 'close') reader.close()
  else if (event === 'scope') await reader.invoke('reset')
  else session.abort()
  expect(vi.mocked(client.search).mock.calls[0]?.[3]?.aborted).toBe(true)
  release({ degraded: false, hits: [hit] })
  await expect(task).rejects.toThrow()
})

it('invalidates an in-flight section and its citation index when a new query replaces it', async () => {
  const { client, reader } = setup()
  await select(reader)
  const previous = await reader.invoke('search', 'old', ['2'])
  if (!previous || !('revision' in previous)) throw new Error('missing result')
  let finish: () => void = () => { throw new Error('not started') }
  vi.mocked(client.readSection).mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(hit) }))
  const late = reader.invoke('readSection', previous.revision, 0)
  const next = await reader.invoke('search', 'new', ['2'])
  finish()
  await expect(late).rejects.toThrow()
  if (!next || !('revision' in next)) throw new Error('missing result')
  expect(await reader.invoke('readSection', next.revision, 0)).toMatchObject({ text: hit.text })
  await expect(reader.invoke('readSection', previous.revision, 0)).rejects.toThrow()
  expect(client.readSection).toHaveBeenCalledTimes(2)
})

it('ships a dedicated sandbox preload and a self-contained read-only resource', () => {
  const source = (path: string) => readFileSync(path, 'utf8')
  expect(JSON.parse(source('package.json')).build.extraResources).toContainEqual({ from: 'build/knowledge.html', to: 'knowledge.html' })
  expect(source('electron.vite.config.ts')).toContain("knowledge: resolve('src/preload/knowledge.ts')")
  const html = source('build/knowledge.html').replaceAll('\r\n', '\n')
  expect(html).not.toMatch(/innerHTML|localStorage|sessionStorage|\bfetch\(/)
  const script = html.split('<script>')[1]?.split('</script>')[0]
  if (!script) throw new Error('missing reader script')
  expect(html).toContain("script-src 'sha256-" + createHash('sha256').update(script).digest('base64') + "'")
  expect(source('src/main/shell/knowledge-window.ts')).toContain('sandbox: true')
})

async function select(reader: ReturnType<typeof createReader>) {
  await reader.invoke('listSpaces', 1)
  await reader.invoke('choose', ['2'])
}

async function compareFixture() {
  const { reader, client, session } = setup()
  const other = { ...hit, ordinal: 1, text: 'other' }
  vi.mocked(client.search).mockResolvedValue({ hits: [hit, other], degraded: false })
  vi.mocked(client.readSection).mockImplementation(async (_s, _v, index) => index ? other : hit)
  await select(reader)
  const data = await reader.invoke('search', 'q', ['2'])
  if (!data || !('revision' in data)) throw new Error('missing revision')
  const run = () => reader.invoke('compare', data.revision, [1, 0])
  return { reader, client, session, revision: data.revision, run }
}

it('compares in user order without identifiers and reauthorizes the whole batch on retry', async () => {
  const { client, run } = await compareFixture()
  const result = await run()
  expect(result).toMatchObject({ sections: [{ text: 'other' }, { text: hit.text }] })
  expect(JSON.stringify(result)).not.toMatch(/spaceId|versionId|ordinal|documentId/)
  vi.mocked(client.readSection).mockResolvedValueOnce({ ...hit, ordinal: 1 }).mockRejectedValueOnce(Error('revoked'))
  await expect(run()).rejects.toThrow('Knowledge unavailable')
  await expect(run()).rejects.toThrow()
  expect(client.readSection).toHaveBeenCalledTimes(4)
})

it('rejects malformed, duplicate, unlisted, obsolete and over-limit batches before reading', async () => {
  for (const indices of [[1], [1, 1], [0, 2], [0, '1'], [0, 1.5], [-1, 0], [1, 0, 2, 3, 4], ['2', '4'], Array(2)]) {
    const { reader, client, revision } = await compareFixture()
    await expect(reader.invoke('compare', revision, indices)).rejects.toThrow()
    expect(client.readSection).not.toHaveBeenCalled()
  }
  const { reader, client, run } = await compareFixture()
  await reader.invoke('search', 'new', ['2'])
  await expect(run()).rejects.toThrow()
  expect(client.readSection).not.toHaveBeenCalled()
})

it.each(['spaceId', 'documentId', 'versionId', 'ordinal'])('rejects a switched %s in a batch', async key => {
  const { client, run } = await compareFixture()
  vi.mocked(client.readSection).mockResolvedValueOnce({ ...hit, ordinal: 1, [key]: '99' })
  await expect(run()).rejects.toThrow()
  expect(client.readSection).toHaveBeenCalled()
})

it.each(['choose', 'close', 'sign-out', 'retry', 'search'])('rejects late comparison after %s', async event => {
  const { client, reader, session, run } = await compareFixture()
  let release = () => {}
  vi.mocked(client.readSection).mockImplementationOnce(() => new Promise(resolve => {
    release = () => resolve({ ...hit, ordinal: 1 })
  }))
  const late = run()
  if (event === 'close') reader.close()
  if (event === 'sign-out') session.abort()
  if (event === 'choose') await reader.invoke('choose', [])
  if (event === 'search') await reader.invoke('search', 'next', ['2'])
  if (event === 'retry') await expect(run()).resolves.toHaveProperty('sections')
  expect(vi.mocked(client.readSection).mock.calls[0]?.[3]?.aborted).toBe(true)
  release()
  await expect(late).rejects.toThrow()
  if (event === 'retry') await expect(run()).resolves.toHaveProperty('sections')
})

it('accepts only visible, explicitly checked spaces and keeps chat picking separate', async () => {
  const { client, reader, session } = setup()
  await expect(reader.invoke('choose', ['2'])).rejects.toThrow()
  await reader.invoke('listSpaces', 1)
  await expect(reader.invoke('choose', ['3'])).rejects.toThrow()
  await expect(reader.invoke('search', 'q', ['2'])).rejects.toThrow()
  const picker = createReader(client, { signal: session.signal, get: () => ['2'], set: vi.fn() })
  await picker.invoke('listSpaces', 1)
  await expect(picker.invoke('choose', ['2'])).rejects.toThrow()
  await expect(picker.invoke('browseWiki')).rejects.toThrow()
  expect(client.wikiList).not.toHaveBeenCalled()
  expect(client.search).not.toHaveBeenCalled()
})
