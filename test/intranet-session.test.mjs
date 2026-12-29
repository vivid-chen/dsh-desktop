import { expect, it, vi } from 'vitest'
import { deviceAuth, exchangeCode, loopbackAuth } from '../packages/dsh-desktop-intranet-auth/index.mjs'

const callback = (url) => {
  const q = new URL(url).searchParams
  return q.get('redirect_uri') + '?code=abc&state=' + q.get('state')
}

it('acknowledges receipt only, validates state once, prevents redirects and redacts exchange failures', async () => {
  const fetchImpl = vi.fn(async () => new Response('private-marker', { status: 403 }))
  const openBrowser = async url => {
    const target = callback(url)
    expect((await fetch(target + '&code=two')).status).toBe(400)
    const response = await fetch(target)
    expect(await response.text()).not.toContain('登录成功')
  }
  await expect(loopbackAuth({ openBrowser, fetchImpl })).rejects.toThrow('HTTP 403')
  expect(fetchImpl.mock.calls[0][1].redirect).toBe('error')
  await expect(exchangeCode({ code: 'x', redirectUri: 'http://127.0.0.1:3000/callback',
    fetchImpl: async () => { throw new Error('private-marker') } })).rejects.not.toThrow('private-marker')
})

it.each(['abort', 'timeout', 'browser failure'])('releases callback on %s', async mode => {
  const ctrl = new AbortController()
  let target
  const openBrowser = async url => {
    target = callback(url)
    if (mode === 'abort') ctrl.abort()
    if (mode === 'browser failure') throw new Error('private-marker')
    return new Promise(() => {})
  }
  await expect(loopbackAuth({ openBrowser, signal: ctrl.signal, timeoutMs: 150 })).rejects.not.toThrow('private-marker')
  expect(target).toBeTruthy()
  await expect(fetch(target)).rejects.toThrow()
})

it('shows only the user code and page before polling and cancels the wait', async () => {
  const ctrl = new AbortController()
  const events = []
  const result = deviceAuth({ signal: ctrl.signal, onCode: (...args) => events.push(args),
    fetchImpl: async (url, opts) => {
      expect(opts.redirect).toBe('error')
      if (url.endsWith('start')) return Response.json({ userCode: 'AB12CD34', deviceCode: 'hidden' })
      events.push('poll')
      setTimeout(() => ctrl.abort(), 5)
      return Response.json({ error: 'authorization_pending' }, { status: 409 })
    } })
  await expect(result).rejects.toThrow()
  expect(events).toEqual([['AB12CD34', 'https://192.168.6.233:8443/ai/oauth/authorize?mode=device'], 'poll'])
})

it('keeps custom 127.0.0.1 callback paths and rejects credential-bearing URLs', async () => {
  const fetchImpl = async () => Response.json({ accessToken: 'fake' })
  const exchange = redirectUri => exchangeCode({ fetchImpl, code: 'x', redirectUri })
  await expect(exchange('http://127.0.0.1:3100/custom')).resolves.toBe('fake')
  await expect(exchange('http://127.0.0.1:3100@example.invalid/')).rejects.toThrow()
})
