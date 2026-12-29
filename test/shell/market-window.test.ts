import { readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { expect, it, vi } from 'vitest'
import { createMarketActions } from '../../src/main/enterprise/market-actions'

const row = { name: 'tool', title: 'Tool', description: 'Export', version: '1.0.0', restartRequired: false }
function setup() {
  const owner = new AbortController()
  const service = {
    signal: owner.signal, list: vi.fn(async () => [row]),
    install: vi.fn(async (name: string, version: string, _signal?: AbortSignal) => ({ name, version, restartRequired: false }))
  }
  return { owner, service, actions: createMarketActions(service) }
}

it('only installs a selection displayed in this document, once, and requires a refresh after failure', async () => {
  const { actions, service } = setup()
  await expect(actions.invoke('install', row.name, row.version)).rejects.toThrow()
  await expect(actions.invoke('list', 'url')).rejects.toThrow()
  expect(await actions.invoke('list')).toEqual([row])
  for (const args of [['install', '../other', row.version], ['install', row.name, 1],
    ['install', row.name, row.version, 'source'], ['install', row.name, '2.0.0'], ['execute']]) {
    await expect(actions.invoke(...args)).rejects.toThrow()
  }
  expect(service.install).not.toHaveBeenCalled()
  service.install.mockRejectedValueOnce(new Error('sensitive'))
  await expect(actions.invoke('install', row.name, row.version)).rejects.not.toThrow('sensitive')
  await expect(actions.invoke('install', row.name, row.version)).rejects.toThrow()
  await actions.invoke('list')
  expect(await actions.invoke('install', row.name, row.version)).toMatchObject({ name: row.name, version: row.version })
  expect(service.install).toHaveBeenCalledTimes(2)
})

it.each(['reload', 'close', 'sign-out'])('cancels an in-flight install on %s and discards late results', async reason => {
  const { owner, actions, service } = setup()
  await actions.invoke('list')
  let done = () => {}
  service.install.mockImplementationOnce(() => new Promise(resolve => { done = () => resolve(row) }))
  const work = actions.invoke('install', row.name, row.version)
  await expect(actions.invoke('install', row.name, row.version)).rejects.toThrow()
  if (reason === 'sign-out') owner.abort()
  else actions.reset()
  expect(service.install.mock.calls[0]?.[2]?.aborted).toBe(true)
  done()
  await expect(work).rejects.toThrow()
  await expect(actions.invoke('install', row.name, row.version)).rejects.toThrow()
})

it('ships the scoped two-action preload, resource and pinned script', () => {
  const source = (path: string) => readFileSync(path, 'utf8').replaceAll('\r\n', '\n')
  expect(JSON.parse(source('package.json')).build.extraResources).toContainEqual({ from: 'build/market.html', to: 'market.html' })
  expect(source('electron.vite.config.ts')).toContain("market: resolve('src/preload/market.ts')")
  const html = source('build/market.html')
  const script = html.split('<script>')[1]?.split('</script>')[0]
  if (!script) throw new Error('missing market script')
  expect(html).toContain("script-src 'sha256-" + createHash('sha256').update(script).digest('base64') + "'")
  expect(html).not.toMatch(/innerHTML|localStorage|sessionStorage|\bfetch\(/)
  expect(source('src/main/shell/market-window.ts')).toContain('ownsReader(contents, event, url)')
  expect(source('src/preload/market.ts')).toContain("exposeInMainWorld('dshMarket'")
})
