import { expect, it, vi } from 'vitest'
import { createIntranetAccount } from '../../src/main/enterprise/intranet-account'
import { windowsMenuTemplate } from '../../src/main/windows-menu'

const setup = () => {
  const show = vi.fn(async () => ({ response: 1 }))
  const open = vi.fn(async (_url: string) => {})
  const fetchImpl = vi.fn(async () => Response.json({ userCode: 'AB12CD34', deviceCode: 'internal', accessToken: 'test-key' }))
  const host = { show, open, fetchImpl }
  const account = createIntranetAccount('linux', false, host)
  if (!account) throw new Error('Linux menu missing')
  return { account, host }
}

it('is idle on startup and limited to normal Linux application menu', () => {
  const { host, account } = setup()
  expect(createIntranetAccount('linux', true, host)).toBeUndefined()
  expect(createIntranetAccount('win32', false, host)).toBeUndefined()
  const actions = { run: vi.fn(), sendEditingKey: vi.fn(), account: account.menu('zh-CN') }
  const menu = (name: 'edit' | 'application') => windowsMenuTemplate(name, 'zh', 1, actions, 'DSH').map(x => x.label)
  expect(menu('application')).toContain('企业账号 · 未登录')
  expect(menu('edit')).not.toContain('企业账号 · 未登录')
  expect(host.open).not.toHaveBeenCalled()
  expect(host.fetchImpl).not.toHaveBeenCalled()
})

it('signs in once, clears on switch, cancels and cannot resurrect a late login', async () => {
  const { host, account } = setup()
  await Promise.all([account.login('device','zh'), account.login('device','zh')])
  expect(host.open).toHaveBeenCalledTimes(1)
  expect(JSON.stringify(host.show.mock.calls)).toContain('AB12CD34')
  expect(JSON.stringify(host.show.mock.calls)).not.toMatch(/test-key|internal/)
  expect(await account.withAgent(async key => key === 'test-key')).toBe(true)
  host.open.mockImplementationOnce(() => new Promise(() => {}))
  const pending = account.login('browser','en')
  await vi.waitFor(() => expect(host.open).toHaveBeenCalledTimes(2))
  await expect(account.withAgent(async () => true)).rejects.toThrow()
  account.clear()
  await pending
  expect(account.menu('en').label).toContain('Signed out')
  await account.login('device','en')
  account.dispose()
  await expect(account.withAgent(async () => true)).rejects.toThrow()
})

it('prevents stale work, redacts consumer errors and stops market calls on logout', async () => {
  const { account } = setup()
  await account.login('device', 'en')
  await expect(account.withAgent(async key => { throw new Error(key) })).rejects.not.toThrow('test-key')
  const market = await account.withMarket(async client => client)
  const stale = account.withAgent(async () => { account.clear(); return 'stale' })
  await expect(stale).rejects.toThrow()
  await expect(market.listPlugins()).rejects.toThrow()
})

it('the native menu opens the trusted browser page, exchanges once, and logs out locally', async () => {
  const { account, host } = setup()
  host.open.mockImplementationOnce(async url => {
    const auth = new URL(url)
    const callback = new URL(auth.searchParams.get('redirect_uri') ?? '')
    callback.searchParams.set('state', auth.searchParams.get('state') ?? '')
    callback.searchParams.set('code', 'synthetic')
    await fetch(callback)
  })
  const click = (label: string) => {
    const items = account.menu('en').submenu
    const action = Array.isArray(items) && items.find(item => item.label === label)?.click
    if (!action) throw new Error('Missing account menu action')
    Reflect.apply(action, undefined, [])
  }
  click('Sign in with browser…')
  await vi.waitFor(() => expect(account.menu('en').label).toContain('Signed in'))
  expect(host.open.mock.calls[0]?.[0]).toMatch(/^https:\/\/192\.168\.6\.233:8443\/ai\/oauth\/authorize\?/)
  expect(host.fetchImpl).toHaveBeenCalledTimes(1)
  click('Sign out locally')
  await expect(account.withAgent(async () => true)).rejects.toThrow()
})
