import { afterEach, expect, it, vi } from 'vitest'
import { mkdtempSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { createIntranetMarket } from '../../src/main/enterprise/intranet-market'
import { createIntranetAccount } from '../../src/main/enterprise/intranet-account'

const entry = { name: 'approved-demo', title: '组件', description: '说明', versions: [
  { version: '1.2.3', publishTimestamp: 10, source: { type: 'npm' } }
] }

function fixture() {
  const owner = new AbortController()
  const download = vi.fn(async () => new Response('invalid'))
  const index = vi.fn(async () => Response.json({ format: 1, plugins: [entry] }))
  const host = { open: async () => {}, show: async () => ({ response: 1 }),
    storage: () => ({ read: () => ({ key: 'fixture-token', lastActive: Date.now(), grantId: 'a'.repeat(32) }),
      write: () => true, remove: () => true }),
    fetchImpl: vi.fn<typeof fetch>(async url => String(url).endsWith('index.json') ? index() : download()) }
  const account = createIntranetAccount('linux', false, host)
  if (!account) throw new Error('missing account')
  const dshHome = mkdtempSync(join(tmpdir(), 'dsh-enterprise-'))
  cleanup.push(dshHome)
  const runtime = { dshHome, nodeExecutablePath: process.execPath, pnpmEntryPath: '' }
  return { service: createIntranetMarket(runtime, account.withMarket, owner.signal), owner, index, account, download, host }
}

const cleanup: string[] = []
afterEach(() => { for (const dir of cleanup.splice(0)) rmSync(dir, { recursive: true, force: true }) })

it('requires an unambiguous fresh listing and refuses private names and changed approvals', async () => {
  const { service, index, download } = fixture()
  await expect(service.install(entry.name, '1.2.3')).rejects.toThrow()
  index.mockResolvedValueOnce(Response.json({ format: 1, plugins: [entry, entry,
    { ...entry, name: '../x' }, { ...entry, name: 'dsh-desktop-market-installer' }, { ...entry, name: 'react' }] }))
  expect(await service.list()).toEqual([])
  expect(await service.list()).toMatchObject([{ name: entry.name, title: '组件', description: '说明', version: '1.2.3' }])
  await expect(service.install(entry.name, '1.2.4')).rejects.toThrow()
  index.mockResolvedValueOnce(Response.json({ format: 1, plugins: [] }))
  await expect(service.install(entry.name, '1.2.3')).rejects.toThrow()
  expect(download).not.toHaveBeenCalled()
})

it('prevents duplicate installation, revokes stale downloads and sends the token only for the artifact', async () => {
  const { service, owner, download, host } = fixture()
  await service.list()
  let release: () => void = () => { throw new Error('not started') }
  download.mockImplementationOnce(() => new Promise(resolve => { release = () => resolve(new Response('late')) }))
  const first = service.install(entry.name, '1.2.3')
  await vi.waitFor(() => expect(download).toHaveBeenCalledOnce())
  await expect(service.install(entry.name, '1.2.3')).rejects.toThrow()
  owner.abort()
  release()
  await expect(first).rejects.toThrow()
  expect(service.signal.aborted).toBe(true)
  for (const [url, options] of host.fetchImpl.mock.calls) {
    expect(new Headers(options?.headers).get('authorization')).toBe(String(url).endsWith('index.json') ? null : 'Bearer fixture-token')
  }
})

it('denies cancelled work and account rejection without exposing the native error', async () => {
  const { service, account, download } = fixture()
  await service.list()
  await expect(service.install(entry.name, '1.2.3', AbortSignal.abort())).rejects.toThrow()
  expect(download).not.toHaveBeenCalled()
  download.mockResolvedValueOnce(new Response('fixture-token', { status: 401 }))
  await expect(service.install(entry.name, '1.2.3')).rejects.not.toThrow('fixture-token')
  expect(account.menu('en').label).toContain('Signed out')
  service.close()
  await expect(service.list()).rejects.toThrow()
})
