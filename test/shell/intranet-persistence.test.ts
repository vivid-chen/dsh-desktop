import { mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, expect, it, vi } from 'vitest'
import { createIntranetAccount } from '../../src/main/enterprise/intranet-account'
import { intranetStorage } from '../../src/main/enterprise/intranet-storage'

const month = 30 * 24 * 3600 * 1000
const dirs: string[] = []
afterEach(() => { for (const path of dirs.splice(0)) rmSync(path, { recursive: true, force: true }) })

function setup(backend = 'gnome_libsecret') {
  const dir = mkdtempSync(join(tmpdir(), 't18-test-'))
  dirs.push(dir)
  let time = Date.UTC(2026, 1, 1)
  const keyring = {
    isEncryptionAvailable: vi.fn(() => true),
    getSelectedStorageBackend: () => backend,
    encryptString: vi.fn((data: string) => Buffer.from(Buffer.from(data).toString('base64'))),
    decryptString: vi.fn((data: Buffer) => Buffer.from(data.toString(), 'base64').toString())
  }
  const show = vi.fn(async () => ({ response: 1 }))
  const fetchImpl = vi.fn(async (input: RequestInfo | URL) => {
    if (String(input).endsWith('index.json')) return Response.json({ format: 1, plugins: [] })
    if (String(input).includes('artifacts/')) return new Response('data')
    return Response.json({ userCode: 'AB12CD34', deviceCode: 'synthetic', accessToken: 'mock-agent',
      nickName: '李工', userName: '000081' })
  })
  const storage = vi.fn(() => intranetStorage(dir, keyring))
  const host = { storage, show, fetchImpl, open: async () => {}, now: () => time }
  function start() {
    const account = createIntranetAccount('linux', false, host)
    if (!account) throw new Error('Missing Linux integration')
    return account
  }
  return { start, host, keyring, dir, advance(ms: number) { time += ms } }
}

it('preserves sealed state across a restart; startup, menu and polling never extend the deadline', async () => {
  const { start, dir, advance, host } = setup()
  const first = start()
  await first.login('device', 'zh')
  first.dispose()
  const files = readdirSync(dir)
  expect(files).toHaveLength(1)
  const file = join(dir, String(files[0]))
  const stored = readFileSync(file)
  expect(stored.toString()).not.toMatch(/mock-agent|lastActive|李工|000081/)
  if (process.platform !== 'win32') expect(statSync(file).mode & 0o777).toBe(0o600)
  advance(month - 1)
  const next = start()
  expect(next.displayLabel()).toBe('李工')
  expect(JSON.stringify(next.menu('zh').submenu)).toContain('000081')
  expect(next.menu('zh').label).toContain('已登录')
  await next.withMarket(client => client.listPlugins())
  expect(readFileSync(file)).toEqual(stored)
  advance(1)
  expect(next.menu('zh').label).toContain('未登录')
  expect(next.displayLabel()).toBe('')
  expect(readdirSync(dir)).toEqual([])
  expect(host.show).toHaveBeenCalledTimes(2)
})

it('keeps legacy records signed in without inventing a display name or touching lastActive', () => {
  const { start, host, advance } = setup()
  const lastActive = host.now()
  expect(host.storage().write({ key: 'existing', lastActive, grantId: 'a'.repeat(32) })).toBe(true)
  const account = start()
  advance(500)
  expect(account.displayLabel()).toBe('')
  expect(account.menu('en').label).toContain('Signed in')
  expect(host.storage().read()?.lastActive).toBe(lastActive)
})

it('protects long parallel tasks across lock/background time and resets the interval when all finish', async () => {
  const { start, advance, host } = setup()
  const account = start()
  await account.login('device', 'en')
  let release!: () => void
  const running = account.withAgent(async (_, signal) => {
    await new Promise<void>(resolve => { release = resolve })
    return signal.aborted
  })
  advance(month * 2)
  await account.withAgent(async () => true)
  advance(month)
  expect(account.menu('en').label).toContain('Signed in')
  release()
  expect(await running).toBe(false)
  advance(month - 1)
  expect(account.menu('en').label).toContain('Signed in')
  advance(1)
  await expect(account.withAgent(async () => true)).rejects.toThrow()
  expect(host.show).toHaveBeenCalledTimes(2)
})

it('normal disposal retains local login and does not abort already issued work', async () => {
  const { start } = setup()
  const account = start()
  await account.login('device', 'en')
  await expect(account.withAgent(async (_, signal) => {
    account.dispose()
    return signal.aborted
  })).resolves.toBe(false)
  await expect(account.withAgent(async () => true)).rejects.toThrow()
  expect(start().menu('en').label).toContain('Signed in')
})

it.each(['basic_text', 'unknown', 'unavailable'])('does not write plaintext or prompt repeatedly with %s', async backend => {
  const { start, host, keyring, dir } = setup(backend === 'unavailable' ? 'kwallet5' : backend)
  if (backend === 'unavailable') keyring.isEncryptionAvailable.mockReturnValue(false)
  const account = start()
  await account.login('device', 'zh')
  await account.withAgent(async () => true)
  expect(account.menu('zh').label).toContain('已登录')
  expect(readdirSync(dir)).toEqual([])
  expect(keyring.encryptString).not.toHaveBeenCalled()
  expect(JSON.stringify(host.show.mock.calls)).toContain('仅本次')
  expect(host.show).toHaveBeenCalledTimes(2)
})

it('rejects broken state and never opens storage in Safe Mode', async () => {
  const { host, start, dir } = setup()
  expect(createIntranetAccount('linux', true, host)).toBeUndefined()
  expect(host.storage).not.toHaveBeenCalled()
  const account = start()
  await account.login('device', 'en')
  account.dispose()
  writeFileSync(join(dir, String(readdirSync(dir)[0])), 'invalid')
  expect(start().menu('en').label).toContain('Signed out')
})

it('renews downloads and distinguishes real 401 from network failure or business denial', async () => {
  const { host, start, advance } = setup()
  const account = start()
  await account.login('device', 'en')
  const download = () => account.withMarket(client => client.downloadArtifact('demo', '1.0'))
  advance(month - 1)
  await download()
  advance(1)
  expect(start().menu('en').label).toContain('Signed in')
  host.fetchImpl.mockRejectedValueOnce(new Error('transport'))
  await expect(download()).rejects.toThrow()
  for (const status of [403, 401]) {
    host.fetchImpl.mockResolvedValueOnce(new Response(null, { status }))
    await expect(download()).rejects.toThrow()
    expect(start().menu('en').label).toContain(status === 401 ? 'Signed out' : 'Signed in')
  }
})

it('switch and logout remove the old file, late failures cannot clear another account', async () => {
  const { host, start, dir, keyring } = setup()
  const account = start()
  await account.login('device', 'en')
  let resolve!: (r: Response) => void
  host.fetchImpl.mockImplementationOnce(() => new Promise<Response>(r => { resolve = r }))
  const stale = account.withMarket(client => client.downloadArtifact('demo', '1'))
  await account.login('device', 'en')
  resolve(new Response(null, { status: 401 }))
  await expect(stale).rejects.toThrow()
  expect(start().menu('en').label).toContain('Signed in')
  keyring.encryptString.mockImplementationOnce(() => { throw new Error('keyring unavailable') })
  await account.login('device', 'en')
  expect(readdirSync(dir)).toEqual([])
  expect(start().menu('en').label).toContain('Signed out')
  await account.login('device', 'en')
  account.clear()
  expect(start().menu('en').label).toContain('Signed out')
})

it('does not erase a prior sealed login on temporary keyring lock and resumes renewal on unlock', async () => {
  const { start, keyring, advance, dir, host } = setup()
  const account = start()
  await account.login('device', 'zh')
  advance(month - 5)
  keyring.isEncryptionAvailable.mockReturnValue(false)
  await account.withAgent(async () => true)
  expect(readdirSync(dir)).toHaveLength(1)
  keyring.isEncryptionAvailable.mockReturnValue(true)
  await account.withAgent(async () => true)
  advance(6)
  account.dispose()
  expect(start().menu('en').label).toContain('Signed in')
  expect(host.show).toHaveBeenCalledTimes(2)
})

it('a completed app lifetime cannot erase a newer login via delayed invalidation', async () => {
  const { start } = setup()
  const previous = start()
  await previous.login('device', 'en')
  let invalidate!: () => void
  await previous.withAgent(async (_, _signal, rejectKey) => { invalidate = rejectKey })
  previous.dispose()
  const active = start()
  await active.login('device', 'en')
  invalidate()
  expect(start().menu('en').label).toContain('Signed in')
  await expect(active.withAgent(async (_, _signal, rejectKey) => { rejectKey() })).rejects.toThrow()
  expect(start().menu('en').label).toContain('Signed out')
})


it('requires fresh sign-in and keeps the old IP profile isolated even on sign-out', async () => {
  const { dir, start, host, keyring } = setup()
  const legacy = join(dir, 'intranet-account.v1')
  const old = keyring.encryptString(JSON.stringify({ origin: 'https://192.168.6.233:8443',
    key: 'legacy-agent', lastActive: host.now(), grantId: 'a'.repeat(32) }))
  writeFileSync(legacy, old)
  const account = start()
  const publish = vi.fn()
  account.attachHost(publish)
  expect(account.menu('en').label).toContain('Signed out')
  expect(keyring.decryptString).not.toHaveBeenCalled()
  expect(host.fetchImpl).not.toHaveBeenCalled()
  await account.login('device', 'zh')
  expect(account.menu('en').label).toContain('Signed in')
  expect(host.fetchImpl.mock.calls.map(([url]) => String(url))).toContain('https://ai.lan/v1/models')
  expect(readFileSync(legacy)).toEqual(old)
  account.clear()
  expect(readdirSync(dir)).toEqual(['intranet-account.v1'])
  account.dispose()
  const current = join(dir, 'intranet-account.agent.lan.v1')
  writeFileSync(current, old)
  const bad = start()
  expect(bad.menu('en').label).toContain('Signed out')
  bad.dispose()
})
