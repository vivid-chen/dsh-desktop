import { describe, expect, it, afterEach } from 'vitest'
import { createServer } from 'node:http'
import {
  assertIntranetBaseUrl,
  downloadArtifact,
  listPlugins,
  resolveArtifactUrl
} from '../packages/dsh-desktop-intranet-market/index.mjs'

let server
afterEach(async () => {
  if (server) {
    await new Promise(resolve => server.close(resolve))
    server = undefined
  }
})

function startMarket({ index, artifact = 'linux-plugin-package', requireKey = true }) {
  const calls = []
  server = createServer((req, res) => {
    calls.push({ url: req.url, authorization: req.headers.authorization || null })
    if (req.url.endsWith('/linux/index.json')) {
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify(index))
      return
    }
    if (req.url.startsWith('/ai/market/artifacts/')) {
      if (requireKey && req.headers.authorization !== 'Bearer sk-intranet') {
        res.writeHead(401)
        res.end('unauthorized')
        return
      }
      res.writeHead(200, { 'content-type': 'application/octet-stream' })
      res.end(artifact)
      return
    }
    res.writeHead(404)
    res.end()
  })
  return new Promise(resolve => {
    server.listen(0, '127.0.0.1', () => {
      resolve({ baseUrl: `http://127.0.0.1:${server.address().port}/ai/market/`, calls })
    })
  })
}

const format1 = {
  format: 1,
  title: 'AI 能力市场',
  plugins: [
    {
      name: 'csv-tools',
      title: 'CSV 工具',
      versions: [
        { version: '0.1.0', publishTimestamp: 1700000000, source: { type: 'npm' } }
      ]
    },
    { name: 'bad/key', versions: [{ version: '1.0.0', publishTimestamp: 1, source: { type: 'npm' } }] }
  ]
}

describe('intranet dsh-market plugin (feat-064 T09)', () => {
  it('rejects public catalog sources', () => {
    expect(() => assertIntranetBaseUrl('https://market.dshdesktop.com/index.json')).toThrow()
    expect(() => assertIntranetBaseUrl('https://github.com/o/r/index.json')).toThrow()
    expect(() => assertIntranetBaseUrl('https://agent.lan/ai/market/')).not.toThrow()
    for (const origin of ['https://192.168.6.233:8443', 'https://ai.lan', 'https://agent.internal',
      'https://agent.lan.example', 'http://agent.lan', 'https://agent.lan:8443', 'https://user@agent.lan']) {
      expect(() => assertIntranetBaseUrl(origin + '/ai/market/')).toThrow()
    }
  })

  it('lists Format-1 plugins anonymously and skips invalid names', async () => {
    const { baseUrl, calls } = await startMarket({ index: format1 })
    const plugins = await listPlugins({ baseUrl })
    expect(plugins).toHaveLength(1)
    expect(plugins[0].name).toBe('csv-tools')
    expect(plugins[0].versions[0].publishTimestamp).toBe(1700000000)
    expect(calls).toHaveLength(1)
    expect(calls[0].url).toBe('/ai/market/linux/index.json')
    expect(calls[0].authorization).toBeNull()
  })

  it('downloads linux_amd64 artifact with AGENT Key Bearer', async () => {
    const { baseUrl, calls } = await startMarket({ index: format1, artifact: 'linux-tgz-bytes' })
    const result = await downloadArtifact({ baseUrl, name: 'csv-tools', version: '0.1.0', agentKey: ' sk-intranet ' })
    expect(new TextDecoder().decode(result.bytes)).toBe('linux-tgz-bytes')
    expect(calls[0].url).toBe('/ai/market/artifacts/csv-tools/0.1.0?platform=linux_amd64')
    expect(calls[0].authorization).toBe('Bearer sk-intranet')
  })

  it('refuses download without key or on 401', async () => {
    const { baseUrl } = await startMarket({ index: format1 })
    await expect(downloadArtifact({ baseUrl, name: 'csv-tools', version: '0.1.0', agentKey: '' }))
      .rejects.toMatchObject({ code: 'E_NO_KEY' })
    await expect(downloadArtifact({ baseUrl, name: 'csv-tools', version: '0.1.0', agentKey: 'sk-wrong' }))
      .rejects.toMatchObject({ code: 'E_UNAUTHORIZED' })
  })

  it('builds artifact URL with platform=linux_amd64 and rejects bad names', () => {
    expect(resolveArtifactUrl({ name: 'csv-tools', version: '0.1.0' }))
      .toBe('https://agent.lan/ai/market/artifacts/csv-tools/0.1.0?platform=linux_amd64')
    expect(() => resolveArtifactUrl({ name: 'foo/bar', version: '0.1.0' })).toThrow()
  })

  it('limits streamed bodies, rejects redirects and CWD/traversal versions', async () => {
    const options = { name: 'demo', version: '1.0.0', agentKey: 'synthetic' }
    for (const version of ['..', 'a/b', 'a?b', '1\\a']) {
      expect(() => resolveArtifactUrl({ ...options, version })).toThrow()
    }
    await expect(downloadArtifact({ ...options, maxBytes: 1, fetchImpl: async () => new Response('large') }))
      .rejects.toMatchObject({ code: 'E_TOO_LARGE' })
    const stalled = async () => new Response(new ReadableStream({ start() {} }))
    await expect(downloadArtifact({ ...options, timeoutMs: 10, fetchImpl: stalled })).rejects.toThrow()
    await expect(listPlugins({ timeoutMs: 10, fetchImpl: stalled })).rejects.toThrow()
    await expect(downloadArtifact({ ...options, fetchImpl: async (_, init) => {
      expect(init.redirect).toBe('error')
      return new Response('x')
    } })).resolves.toMatchObject({ bytes: expect.any(Uint8Array) })
    await expect(downloadArtifact({ ...options, fetchImpl: async () => new Response(null, { status: 302 }) })).rejects.toThrow()
    await expect(downloadArtifact({ ...options, baseUrl: 'https://192.168.6.233:9090/ai/market/' })).rejects.toThrow()
    await expect(listPlugins({ fetchImpl: async () => new Response(null, { status: 302 }) })).rejects.toThrow()
  })
})
