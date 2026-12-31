import { createHash } from 'node:crypto'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createServer, request, type ClientRequest, type IncomingMessage, type RequestOptions } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, it, vi } from 'vitest'
import { HttpExecutor, type DownloadOptions } from 'builder-util-runtime'
import { DebUpdater } from 'electron-updater/out/DebUpdater'

// Keep the real DebUpdater, feed parser, cache and digest checks. Only route the
// test host to loopback, replacing Chromium transport and OS installation.
it('U10 checks an older installation, persists opt-out, downloads only on request and gates the system installer', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'uos-feed-'))
  const appUpdateConfigPath = join(dir, 'app-update.yml')
  writeFileSync(appUpdateConfigPath, 'updaterCacheDirName: client-cache\n')
  writeFileSync(join(dir, 'package.json'), JSON.stringify({
    dshDesktopUpdates: { strategy: 'feed', updatesBaseUrl: 'https://updates.invalid/linux/' }
  }))
  const bytes = Buffer.from('local fixture package')
  const sha512 = createHash('sha512').update(bytes).digest('base64')
  let corrupt = true
  const requests: string[] = []
  const server = createServer((req, res) => {
    const path = req.url?.split('?')[0] ?? ''
    requests.push(path)
    if (path === '/linux/latest/latest-linux.yml') {
      res.end(JSON.stringify({ version: '0.16.0', files: [{ url: 'desktop.deb', sha512, size: bytes.length }] }))
    } else if (path === '/linux/latest/desktop.deb') res.end(corrupt ? Buffer.alloc(bytes.length) : bytes)
    else res.writeHead(404).end()
  })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('missing loopback port')
  const port = address.port
  class Loopback extends HttpExecutor<ClientRequest> {
    createRequest(options: RequestOptions, callback: (response: IncomingMessage) => void) {
      return request({ hostname: '127.0.0.1', port, path: options.path, headers: options.headers }, callback)
    }
    download(url: URL, destination: string, options: DownloadOptions) {
      return new Promise<void>((resolve, reject) => {
        this.doDownload({ path: url.pathname }, {
          options, destination, responseHandler: null, onCancel: () => {},
          callback: error => error ? reject(error) : resolve()
        }, 0)
      })
    }
  }
  const quit = vi.fn()
  const autoUpdater = new DebUpdater(null, {
    name: 'DSH', version: '0.12.1', isPackaged: true, userDataPath: dir, baseCachePath: dir,
    appUpdateConfigPath, whenReady: async () => {}, relaunch: quit, quit, onQuit: () => {}
  })
  const handlers = new Map<string, (...args: unknown[]) => unknown>()
  const sender = { isDestroyed: () => false, once: vi.fn() } as unknown as Electron.WebContents
  const invoke = (key: string, ...args: unknown[]) => handlers.get('updates:' + key)?.({ sender }, ...args)
  const openPath = vi.fn().mockResolvedValue('')
  const showItemInFolder = vi.fn()
  vi.doMock('electron-updater', () => ({ default: { autoUpdater } }))
  vi.doMock('../../src/main/update/http-executor', () => ({ UpdateHttpExecutor: Loopback }))
  vi.doMock('../../src/main/desktop-service', () => ({ checkDesktopUpdate: vi.fn() }))
  vi.doMock('electron', () => ({
    app: { isPackaged: true, isReady: () => true, getAppPath: () => dir, getPath: () => dir, getVersion: () => '0.12.1' },
    BrowserWindow: { getAllWindows: () => [] }, powerMonitor: { on: vi.fn(), removeListener: vi.fn() },
    shell: { openPath, showItemInFolder }, ipcMain: { handle: (name: string, fn: (...args: unknown[]) => unknown) => handlers.set(name, fn) }
  }))
  const platform = process.platform
  let stop: (() => void) | undefined
  try {
    Object.defineProperty(process, 'platform', { value: 'linux' })
    const manager = await import('../../src/main/update/update-manager')
    stop = manager.stopUpdateManager
    const idle = vi.fn().mockResolvedValue(true)
    manager.registerUpdateHandlers({ assertMain: event => { if (event.sender !== sender) throw new Error('untrusted') } })
    manager.trustUpdateContents(sender)
    for (const key of ['status', 'downloaded-path', 'open-folder']) {
      expect(() => handlers.get('updates:' + key)?.({ sender: { ...sender } })).toThrow('unowned renderer')
    }
    manager.startUpdateManager({ prepareToInstall: quit, canOpenInstaller: idle })
    expect(await invoke('auto-check')).toBe(true)
    expect(() => handlers.get('updates:auto-check')?.('guest', false)).toThrow()
    expect(() => invoke('auto-check', 'false')).toThrow()
    expect(await invoke('auto-check', false)).toBe(false)
    await manager.checkForUpdates(false, 'startup')
    expect(requests).toEqual([])
    expect((await manager.checkForUpdates(true)).phase).toBe('available')
    expect(requests).toEqual(['/linux/latest/latest-linux.yml'])
    expect((await manager.downloadAvailableUpdate()).phase).toBe('error')
    expect(await invoke('downloaded-path')).toBeUndefined()
    expect(openPath).not.toHaveBeenCalled()
    corrupt = false
    expect((await manager.checkForUpdates(true)).phase).toBe('available')
    expect((await manager.downloadAvailableUpdate()).phase).toBe('downloaded')
    expect(requests.at(-1)).toBe('/linux/latest/desktop.deb')
    const file = String(await invoke('downloaded-path'))
    expect(readFileSync(file)).toEqual(bytes)
    expect(openPath).not.toHaveBeenCalled()
    expect(() => invoke('open-installer', file)).toThrow()
    expect(() => handlers.get('updates:open-installer')?.('guest')).toThrow()
    idle.mockRejectedValueOnce(new Error('host unavailable'))
    expect(await invoke('open-installer')).toBe('busy')
    idle.mockResolvedValueOnce(false)
    expect(await invoke('open-installer')).toBe('busy')
    expect(openPath).not.toHaveBeenCalled()
    expect(await invoke('open-installer')).toBe('opened')
    expect(openPath).toHaveBeenCalledWith(file)
    openPath.mockResolvedValueOnce('no file association')
    expect(await invoke('open-installer')).toBe('failed')
    await invoke('open-folder')
    expect(showItemInFolder).toHaveBeenCalledWith(file)
    writeFileSync(file, 'replaced')
    expect(await invoke('open-installer')).toBe('invalid')
    expect(openPath).toHaveBeenCalledTimes(2)
    expect(quit).not.toHaveBeenCalled()
    expect(readFileSync(join(dir, 'update-auto-check.json'), 'utf8')).toBe('false')
    expect(await invoke('auto-check')).toBe(false)
  } finally {
    stop?.()
    Object.defineProperty(process, 'platform', { value: platform })
    server.close()
    rmSync(dir, { recursive: true, force: true })
  }
})
