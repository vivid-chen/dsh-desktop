import { describe, expect, it, afterEach } from 'vitest'
import { createServer } from 'node:http'
import {
  assertIntranetOrigin,
  createAuthenticatedMarket,
  deviceAuth,
  exchangeCode,
  loopbackAuth
} from '../packages/dsh-desktop-intranet-auth/index.mjs'

let server
afterEach(async () => {
  if (server) {
    await new Promise(resolve => server.close(resolve))
    server = undefined
  }
})

function startOAuth() {
  let devicePolls = 0
  const calls = []
  server = createServer((req, res) => {
    calls.push({ url: req.url, authorization: req.headers.authorization || null })
    const send = (status, body, type = 'application/json') => {
      res.writeHead(status, { 'content-type': type })
      res.end(typeof body === 'string' ? body : JSON.stringify(body))
    }
    if (req.url === '/ai/oauth/token') {
      let body = ''
      req.on('data', c => { body += c })
      req.on('end', () => {
        const parsed = JSON.parse(body)
        if (parsed.code === 'abc' && parsed.redirect_uri.startsWith('http://127.0.0.1:')) {
          send(200, { accessToken: 'sk-intranet', tokenType: 'Bearer', nickName: ' 王工 ', userName: ' 000178 ' })
        } else send(400, { error: 'invalid_code' })
      })
      return
    }
    if (req.url === '/ai/oauth/device/start') {
      send(200, { deviceCode: 'dc-1', userCode: 'AB12CD34', expiresIn: 300, interval: 1 })
      return
    }
    if (req.url === '/ai/oauth/device/token') {
      devicePolls++
      if (devicePolls === 1) { send(409, { error: 'authorization_pending' }); return }
      send(200, { accessToken: 'sk-intranet', nickName: '  ', userName: '000032' })
      return
    }
    if (req.url === '/ai/market/linux/index.json') {
      send(200, { format: 1, title: '内网市场', plugins: [
        { name: 'csv-tools', versions: [{ version: '0.1.0', publishTimestamp: 1700000000, source: { type: 'npm' } }] }
      ] })
      return
    }
    if (req.url.startsWith('/ai/market/artifacts/')) {
      if (req.headers.authorization !== 'Bearer sk-intranet') { send(401, 'unauthorized'); return }
      send(200, 'linux-plugin-tgz', 'application/octet-stream')
      return
    }
    send(404, 'not found')
  })
  return new Promise(resolve => {
    server.listen(0, '127.0.0.1', () => resolve({ origin: `http://127.0.0.1:${server.address().port}`, calls }))
  })
}

describe('dsh-desktop intranet auth (feat-064 T13)', () => {
  it('rejects public origins', () => {
    expect(() => assertIntranetOrigin('https://dshdesktop.com')).toThrow()
    expect(() => assertIntranetOrigin('https://github.com/o/r')).toThrow()
    expect(() => assertIntranetOrigin('https://agent.lan')).not.toThrow()
    for (const origin of ['https://192.168.6.233:8443', 'https://ai.lan', 'https://agent.internal',
      'https://agent.lan.example', 'http://agent.lan', 'https://agent.lan:8443', 'https://user@agent.lan']) {
      expect(() => assertIntranetOrigin(origin + '')).toThrow()
    }
  })

  it('loopbackAuth exchanges code without leaking key', async () => {
    const { origin } = await startOAuth()
    const result = await loopbackAuth({
      origin,
      openBrowser: async authorizeURL => {
        const u = new URL(authorizeURL)
        const redirect = u.searchParams.get('redirect_uri')
        const state = u.searchParams.get('state')
        expect(redirect.startsWith('http://127.0.0.1:')).toBe(true)
        void fetch(`${redirect}?code=abc&state=${encodeURIComponent(state)}`)
      }
    })
    expect(result.agentKey).toBe('sk-intranet')
    expect(result).toMatchObject({ nickName: '王工', userName: '000178' })
    await expect(exchangeCode({ origin, code: 'abc', redirectUri: 'http://127.0.0.1:3000/callback' })).resolves.toBe('sk-intranet')
    expect(result.authorizeURL).toContain('/ai/oauth/authorize')
  })

  it('deviceAuth polls pending then returns key', async () => {
    const { origin } = await startOAuth()
    const result = await deviceAuth({ origin, pollIntervalMs: 10 })
    expect(result.userCode).toBe('AB12CD34')
    expect(result.nickName).toBeUndefined()
    expect(result.userName).toBe('000032')
    expect(result.agentKey).toBe('sk-intranet')
    expect(result.authorizeURL).toContain('mode=device')
  })

  it('injects agent key into intranet market plugin', async () => {
    const { origin, calls } = await startOAuth()
    const market = createAuthenticatedMarket({ origin, agentKey: 'sk-intranet' })
    const plugins = await market.listPlugins()
    expect(plugins[0].name).toBe('csv-tools')
    const artifact = await market.downloadArtifact('csv-tools', '0.1.0')
    expect(new TextDecoder().decode(artifact.bytes)).toBe('linux-plugin-tgz')
    const indexCall = calls.find(c => c.url === '/ai/market/linux/index.json')
    const artifactCall = calls.find(c => c.url.startsWith('/ai/market/artifacts/'))
    expect(indexCall.authorization).toBeNull()
    expect(artifactCall.url).toBe('/ai/market/artifacts/csv-tools/0.1.0?platform=linux_amd64')
    expect(artifactCall.authorization).toBe('Bearer sk-intranet')
  })
})

it('requires a fresh non-redirected token response at the business site', async () => {
  const options = { code: 'abc', redirectUri: 'http://127.0.0.1:3000/callback' }
  for (const redirected of [true, false]) {
    let target, method, redirect
    const fetchImpl = async (url, request) => {
      target = url
      method = request.method
      redirect = request.redirect
      const body = Response.json({ accessToken: 'unexpected-token' })
      Object.defineProperty(body, redirected ? 'redirected' : 'url',
        { value: redirected || 'https://ai.lan/ai/oauth/token' })
      return body
    }
    await expect(exchangeCode({ ...options, fetchImpl })).rejects.toThrow()
    expect([target, method, redirect]).toEqual(['https://agent.lan/ai/oauth/token', 'POST', 'error'])
  }
})
