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
  expect(host.open.mock.calls[0]?.[0]).toMatch(/^https:\/\/agent\.lan\/ai\/oauth\/authorize\?/)
  expect(host.fetchImpl).toHaveBeenCalledTimes(1)
  click('Sign out locally')
  await expect(account.withAgent(async () => true)).rejects.toThrow()
})

it.each(['clear', 'dispose'] as const)('binds knowledge to one login and aborts pending calls even when the transport ignores %s', async end => {
  const { account, host } = setup()
  expect(account.knowledge()).toBeUndefined()
  await account.login('device', 'zh')
  const first = account.knowledge()
  if (!first) throw new Error('missing client')
  expect(Object.keys(first).sort()).toEqual(['listSpaces', 'readSection', 'relations', 'search', 'signal', 'wikiDetail', 'wikiList'])
  let release: (response: Response) => void = () => { throw new Error('missing request') }
  host.fetchImpl.mockImplementationOnce(() => new Promise<Response>(resolve => { release = resolve }))
  const pending = first.listSpaces(1, 5)
  await account.login('device', 'zh')
  expect(first.signal.aborted).toBe(true)
  await expect(pending).rejects.toThrow()
  const calls = host.fetchImpl.mock.calls.length
  release(Response.json({}))
  await expect(first.search('example', ['5'], 1)).rejects.toThrow()
  const page = { pageId: '1', title: 'Guide', slug: 'guide', revisionNo: 1, pageType: 'INDEX', status: 'CURRENT' }
  await expect(first.wikiList('5', 1)).rejects.toThrow()
  await expect(first.wikiDetail('5', page)).rejects.toThrow()
  await expect(first.relations('5', '4', '6')).rejects.toThrow()
  expect(host.fetchImpl).toHaveBeenCalledTimes(calls)
  const second = account.knowledge()
  if (!second) throw new Error('missing client')
  host.fetchImpl.mockResolvedValueOnce(new Response('', { status: 401 }))
  await expect(second.readSection('5', '6', 0)).rejects.toThrow()
  expect(account.menu('en').label).toContain('Signed in')
  host.fetchImpl.mockImplementationOnce(() => new Promise(() => {}))
  const work = second.listSpaces(1, 5)
  account[end]()
  await expect(work).rejects.toThrow()
  expect(second.signal.aborted).toBe(true)
  const atLogout = host.fetchImpl.mock.calls.length
  await expect(second.wikiList('5', 1)).rejects.toThrow()
  await expect(second.wikiDetail('5', page)).rejects.toThrow()
  await expect(second.relations('5', '4', '6')).rejects.toThrow()
  expect(host.fetchImpl).toHaveBeenCalledTimes(atLogout)
})

it('expires an idle knowledge client without a model host and never persists the query', async () => {
  vi.useFakeTimers()
  try {
    const write = vi.fn(() => true)
    const account = createIntranetAccount('linux', false, {
      ...setup().host, storage: () => ({ write, remove: () => true,
        read: () => ({ key: 'token', lastActive: Date.now(), grantId: 'f'.repeat(32) }) })
    })
    const client = account?.knowledge()
    if (!client) throw new Error('missing client')
    expect(write).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(86400000)
    await expect(client.search('private-query', ['2'], 1)).rejects.toThrow()
    expect(write).toHaveBeenCalledTimes(2)
    expect(JSON.stringify(write.mock.calls)).not.toContain('private-query')
    await vi.advanceTimersByTimeAsync(30 * 86400000)
    expect(client.signal.aborted).toBe(true)
    expect(account?.knowledge()).toBeUndefined()
  } finally { vi.useRealTimers() }
})

it('executes a scoped query under the original credential and rechecks revocation for source reads', async () => {
  const id = '9007199254740993'
  const hit = { spaceId: id, versionId: '2', documentId: '3', title: 'x', page: 1, ordinal: 0,
    lineStart: 1, lineEnd: 1, text: 'a', heading: '' }
  const fetchImpl = vi.fn<typeof fetch>()
  const account = createIntranetAccount('linux', false, {
    ...setup().host, fetchImpl, storage: () => ({ write: () => true, remove: () => true,
      read: () => ({ key: 'fake-token', lastActive: Date.now(), grantId: 'a'.repeat(32) }) })
  })
  const client = account?.knowledge()
  if (!client) throw new Error('missing client')
  const initialize = () => Response.json({ jsonrpc: '2.0', id: 1, result: { protocolVersion: '2025-06-18',
    capabilities: { tools: { listChanged: false } }, serverInfo: { name: 'ai-mcp', version: '1.0' } } })
  fetchImpl.mockResolvedValueOnce(initialize()).mockResolvedValueOnce(new Response(null, { status: 202 }))
    .mockResolvedValueOnce(Response.json({ jsonrpc: '2.0', id: 2, result: { isError: false,
      content: [{ type: 'text', text: JSON.stringify({ degraded: false, hits: [hit] }) }] } }))
    .mockResolvedValueOnce(initialize()).mockResolvedValueOnce(new Response(null, { status: 202 }))
    .mockResolvedValueOnce(new Response(null, { status: 401 }))
  const selected = [id]
  const query = client.search('question', selected, 2)
  selected[0] = '4'
  expect((await query).hits).toEqual([hit])
  await expect(client.readSection(id, '2', 0)).rejects.toThrow()
  expect(fetchImpl).toHaveBeenCalledTimes(6)
  for (const [, options] of fetchImpl.mock.calls) {
    const headers = new Headers(options?.headers)
    expect(headers.get('X-AI-KB-Spaces')).toBe(id)
    expect(headers.get('Authorization')).toBe('Bearer fake-token')
  }
  expect(client.signal.aborted).toBe(false)
  account?.clear()
  expect(client.signal.aborted).toBe(true)
})

it('opens the reader only from a current signed-in menu and retires stale menu actions', async () => {
  const openKnowledge = vi.fn(async () => {})
  const account = createIntranetAccount('linux', false, { ...setup().host, openKnowledge })
  if (!account) throw new Error('account unavailable')
  const action = () => {
    const menu = account.menu('en').submenu
    return Array.isArray(menu) ? menu.find(item => item.label === 'Knowledge spaces…')?.click : undefined
  }
  expect(action()).toBeUndefined()
  await account.login('device', 'en')
  const click = action()
  if (!click) throw new Error('missing menu item')
  Reflect.apply(click, undefined, [])
  expect(openKnowledge).toHaveBeenCalledWith(expect.objectContaining({ signal: account.knowledge()?.signal }), 'en')
  await account.login('device', 'en')
  Reflect.apply(click, undefined, [])
  expect(openKnowledge).toHaveBeenCalledTimes(1)
  account.clear()
  expect(action()).toBeUndefined()
})

it('limits the marketplace menu and its lifetime to the current enterprise login', async () => {
  const openMarket = vi.fn(async (_signal: AbortSignal, _access: unknown, _locale: string) => {})
  const account = createIntranetAccount('linux', false, { ...setup().host, openMarket })
  if (!account) throw new Error('account unavailable')
  const item = (lang: string) => {
    const menu = account.menu(lang).submenu
    return Array.isArray(menu) ? menu.find(row => row.label === (lang === 'zh' ? '插件市场…' : 'Plugin marketplace…')) : undefined
  }
  expect(item('zh')).toBeUndefined()
  await account.login('device', 'zh')
  const old = item('zh')?.click
  if (!old) throw new Error('market entry missing')
  Reflect.apply(old, undefined, [])
  expect(openMarket).toHaveBeenCalledWith(expect.any(AbortSignal), account.withMarket, 'zh')
  await account.login('device', 'en')
  expect(openMarket.mock.calls[0]?.[0].aborted).toBe(true)
  Reflect.apply(old, undefined, [])
  expect(openMarket).toHaveBeenCalledTimes(1)
  const active = item('en')?.click
  if (!active) throw new Error('new entry missing')
  Reflect.apply(active, undefined, [])
  account.dispose()
  expect(openMarket.mock.calls[1]?.[0].aborted).toBe(true)
})

it('publishes only the preferred display label and keeps the staff number in a native menu row', async () => {
  const { host } = setup()
  const accountChanged = vi.fn()
  const account = createIntranetAccount('linux', false, { ...host, accountChanged })
  if (!account) throw new Error('missing account')
  const signIn = async (nickName: unknown, userName: unknown) => {
    host.fetchImpl.mockResolvedValueOnce(Response.json({ userCode: 'AB12CD34', deviceCode: 'internal' }))
      .mockResolvedValueOnce(Response.json({ accessToken: 'test-key', nickName, userName }))
    await account.login('device', 'zh')
  }
  expect(account.displayLabel()).toBe('')
  await signIn(' 李工 ', '00001')
  expect(account.displayLabel()).toBe('李工')
  expect(accountChanged).toHaveBeenCalledWith()
  const labels = JSON.stringify(account.menu('zh').submenu)
  expect(labels).toContain('李工')
  expect(labels).toContain('00001')
  expect(labels).not.toMatch(/test-key|AB12CD34|internal/)
  await signIn('  ', ' 00002 ')
  expect(account.displayLabel()).toBe('00002')
  await signIn({}, 33)
  expect(account.displayLabel()).toBe('')
  expect(account.menu('en').label).toContain('Signed in')
  await signIn('林工', '00003')
  accountChanged.mockClear()
  account.clear()
  expect(account.displayLabel()).toBe('')
  expect(accountChanged).toHaveBeenCalledTimes(1)
})

it('expires the restored sidebar label without polling or extending the grant on read', async () => {
  vi.useFakeTimers()
  try {
    const accountChanged = vi.fn()
    const write = vi.fn(() => true)
    const account = createIntranetAccount('linux', false, {
      ...setup().host, accountChanged, storage: () => ({ write, remove: () => true,
        read: () => ({ key: 'sample', lastActive: Date.now(), grantId: 'b'.repeat(32), nickName: '王工' }) })
    })
    await vi.advanceTimersByTimeAsync(30 * 86400000 - 1)
    expect(account?.displayLabel()).toBe('王工')
    expect(accountChanged).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(accountChanged).toHaveBeenCalledTimes(1)
    expect(account?.displayLabel()).toBe('')
    expect(write).not.toHaveBeenCalled()
  } finally { vi.useRealTimers() }
})

it('keeps selected spaces in one session and one login and invalidates stale handles', async () => {
  const accountChanged = vi.fn()
  const account = createIntranetAccount('linux', false, { ...setup().host, accountChanged })!
  expect(account.citationScope('room')).toBeUndefined()
  await account.login('device', 'zh')
  for (const bad of ['', '../a', 'a b', 'x\ny', 'x'.repeat(257)]) expect(account.citationScope(bad)).toBeUndefined()
  const scope = account.citationScope('room')!
  const ids = ['9223372036854775807']
  accountChanged.mockClear()
  scope.set(ids)
  ids.pop()
  scope.get().pop()
  expect(scope.get()).toEqual(['9223372036854775807'])
  expect(accountChanged).toHaveBeenCalledOnce()
  expect(account.citationScope('other')?.get()).toEqual([])
  for (const bad of [['0'], ['9223372036854775808'], ['1', '1'], ['01']]) expect(() => scope.set(bad)).toThrow()
  scope.set([])
  expect(scope.get()).toEqual([])
  scope.set(['1'])
  await account.login('device', 'zh')
  expect(scope.signal.aborted).toBe(true)
  expect(() => scope.set(['2'])).toThrow()
  expect(account.citationScope('room')?.get()).toEqual([])
  account.dispose()
})
