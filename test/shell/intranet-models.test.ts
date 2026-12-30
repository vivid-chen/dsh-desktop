import type { MessageBoxOptions } from 'electron'
import { expect, it, vi } from 'vitest'
import { createIntranetAccount } from '../../src/main/enterprise/intranet-account'
import { queryModels } from '../../src/main/enterprise/intranet-models'

const endpoint = 'https://ai.lan/v1/models'
const key = 'synthetic-agent'
const result = (...ids: unknown[]) => Response.json({ data: ids.map(id => ({ id, comment: 'untrusted-text' })) })
const setup = async (login = true) => {
  const show = vi.fn(async (_opts: MessageBoxOptions) => ({ response: 0 }))
  const request = vi.fn(async (_url: RequestInfo | URL, _opts?: RequestInit) => result('demo'))
  const account = createIntranetAccount('linux', false, {
    show, open: async () => {},
    fetchImpl: async (url, options) => String(url).includes('/ai/oauth/')
      ? Response.json({ accessToken: key, userCode: 'TEST1234', deviceCode: 'hidden' })
      : request(url, options)
  })
  if (!account) throw new Error('missing account')
  if (login) { show.mockResolvedValueOnce({ response: 1 }); await account.login('device', 'zh') }
  show.mockClear()
  const item = () => {
    const rows = account.menu('zh').submenu
    return Array.isArray(rows) ? rows.find(row => row.label === '查看企业模型…') : undefined
  }
  const click = () => {
    const run = item()?.click
    if (!run) throw new Error('menu missing')
    Reflect.apply(run, undefined, [])
  }
  return { account, show, request, click, item }
}

it('never fetches until the signed-in user requests the fixed enterprise directory', async () => {
  expect((await setup(false)).item()).toBeUndefined()
  const { request, click, show } = await setup()
  expect(request).not.toHaveBeenCalled()
  request.mockResolvedValueOnce(result('team/q-2:latest', 'team/q-2:latest', key, 'sk-other', 'bad\nvalue', '<b>t</b>', 'x'.repeat(129)))
  click()
  click()
  await vi.waitFor(() => expect(show).toHaveBeenCalledTimes(1))
  expect(request).toHaveBeenCalledTimes(1)
  const [url, opts] = request.mock.calls[0] ?? []
  expect(url).toBe(endpoint)
  expect(opts).toMatchObject({ method: 'GET', redirect: 'error', credentials: 'omit' })
  expect(new Headers(opts?.headers).get('Authorization') === 'Bearer ' + key).toBe(true)
  const text = JSON.stringify(show.mock.calls)
  expect(text).not.toMatch(/synthetic-agent|sk-other|bad|<b>|untrusted-text/)
  expect(text.split('team/q-2:latest')).toHaveLength(2)
})

it('refresh is explicit and does not change model preferences', async () => {
  const { show, request, click } = await setup()
  request.mockResolvedValueOnce(result())
  show.mockResolvedValueOnce({ response: 1 })
  click()
  await vi.waitFor(() => expect(show).toHaveBeenCalledTimes(2))
  expect(show.mock.calls[0]?.[0].message).toContain('暂无')
  expect(show.mock.calls[0]?.[0].buttons).toContain('刷新')
  expect(request).toHaveBeenCalledTimes(2)
})

it.each([401, 403, 429, 503, 302, 0])('redacts failures and only signs out on 401 (%i)', async status => {
  const { request, show, click, item } = await setup()
  if (status) request.mockResolvedValueOnce(new Response('private-marker', { status }))
  else request.mockRejectedValueOnce(new Error('private-marker'))
  click()
  await vi.waitFor(() => expect(show).toHaveBeenCalledOnce())
  expect(JSON.stringify(show.mock.calls)).not.toMatch(/private-marker|synthetic-agent/)
  expect(Boolean(item())).toBe(status !== 401)
})

it.each(['switch', 'logout', 'exit'])('cancels and ignores late requests on %s', async mode => {
  const { account, request, click, show } = await setup()
  let done!: (value: Response) => void
  request.mockImplementationOnce(() => new Promise(resolve => { done = resolve }))
  click()
  await vi.waitFor(() => expect(request).toHaveBeenCalledOnce())
  if (mode === 'switch') { show.mockResolvedValueOnce({ response: 1 }); await account.login('device', 'zh') }
  else if (mode === 'exit') account.dispose()
  else account.clear()
  show.mockClear()
  done(new Response(null, { status: 401 }))
  await new Promise(resolve => setImmediate(resolve))
  expect(request.mock.calls[0]?.[1]?.signal?.aborted).toBe(true)
  expect(show).not.toHaveBeenCalled()
  if (mode === 'switch') expect(account.menu('en').label).toContain('Signed in')
})

it('rejects malformed responses and bounds directory entries and bytes', async () => {
  const query = (r: Response) => queryModels(key, new AbortController().signal, async () => r)
  for (const response of [new Response('private-marker'), Response.json({}), result(null), new Response('x'.repeat(524289))]) {
    expect(await query(response)).toEqual({ kind: 'invalid' })
  }
  const data = await query(result(...Array.from({ length: 160 }, (_, i) => 'model-' + i)))
  expect(data.kind === 'ready' && data.ids.length).toBe(100)
})

it('times out even when a test transport ignores abort', async () => {
  vi.useFakeTimers()
  try {
    const pending = queryModels(key, new AbortController().signal, () => new Promise(() => {}))
    await vi.advanceTimersByTimeAsync(15000)
    expect(await pending).toEqual({ kind: 'timeout' })
  } finally { vi.useRealTimers() }
})

it('paginates in memory and never refreshes after dismissal', async () => {
  const { show, request, click } = await setup()
  request.mockResolvedValueOnce(result(...Array.from({ length: 11 }, (_, i) => 'enterprise-' + i)))
  show.mockResolvedValueOnce({ response: 2 })
  click()
  await vi.waitFor(() => expect(show).toHaveBeenCalledTimes(2))
  expect(show.mock.calls[1]?.[0].detail).toBe('enterprise-10')
  expect(request).toHaveBeenCalledTimes(1)
})

it('closes the current directory dialog on logout and rejects obsolete menu clicks', async () => {
  const { account, show, request, click, item } = await setup()
  const old = item()?.click
  if (!old) throw new Error('missing menu')
  let close!: (result: { response: number }) => void
  show.mockImplementationOnce(() => new Promise(resolve => { close = resolve }))
  click()
  await vi.waitFor(() => expect(show).toHaveBeenCalledOnce())
  account.clear()
  expect(show.mock.calls[0]?.[0].signal?.aborted).toBe(true)
  close({ response: 1 })
  show.mockResolvedValueOnce({ response: 1 })
  await account.login('device', 'zh')
  Reflect.apply(old, undefined, [])
  expect(request).toHaveBeenCalledTimes(1)
})

it('discovers the signed-in catalog via the fixed business site, including a delayed host', async () => {
  for (const delayed of [false, true]) {
    const { account, request, show } = await setup(false)
    const publish = vi.fn()
    try {
      if (!delayed) account.attachHost(publish)
      expect(request).not.toHaveBeenCalled()
      show.mockResolvedValueOnce({ response: 1 })
      await account.login('device', 'zh')
      if (delayed) account.attachHost(publish)
      await vi.waitFor(() => expect(publish.mock.lastCall?.[0].route?.modelIds).toEqual(['demo']))
      expect(request).toHaveBeenCalledTimes(1)
      const [url, options] = request.mock.calls[0]!
      expect(url).toBe(endpoint)
      expect(options).toMatchObject({ method: 'GET', redirect: 'error', credentials: 'omit', cache: 'no-store' })
      expect(new Headers(options?.headers).get('Authorization') === 'Bearer ' + key).toBe(true)
      expect(JSON.stringify(publish.mock.calls)).not.toContain(key)
    } finally { account.dispose() }
  }
})

it('does not publish an old automatic response after account replacement', async () => {
  const { account, request, show } = await setup(false)
  const publish = vi.fn()
  try {
    account.attachHost(publish)
    let release!: (value: Response) => void
    request.mockImplementationOnce(() => new Promise<Response>(resolve => { release = resolve }))
    show.mockResolvedValueOnce({ response: 1 })
    await account.login('device', 'zh')
    const old = request.mock.calls[0]![1]?.signal
    show.mockResolvedValueOnce({ response: 1 })
    await account.login('device', 'zh')
    expect(old?.aborted).toBe(true)
    release(result('former-account'))
    await vi.waitFor(() => expect(publish.mock.lastCall?.[0].route?.modelIds).toEqual(['demo']))
    expect(JSON.stringify(publish.mock.calls)).not.toContain('former-account')
    expect(request).toHaveBeenCalledTimes(2)
  } finally { account.dispose() }
})

it('rejects a catalog response from the business host even when the transport claims no redirect', async () => {
  const body = result('unsafe')
  Object.defineProperty(body, 'url', { value: 'https://agent.lan/v1/models' })
  await expect(queryModels(key, new AbortController().signal, async () => body)).resolves.toEqual({ kind: 'unavailable' })
})
