import { BrowserWindow, nativeTheme, session } from 'electron'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { legacyLocale } from '../../shared/desktop-locale'
import { READER_CHANNEL } from '../../shared/intranet-reader'
import { DESKTOP_SCHEME, desktopResourceUrl } from '../desktop-protocol'
import type { KnowledgeClient } from '../enterprise/intranet-knowledge'
import { createReader, ownsReader } from '../enterprise/intranet-reader'

const windows = new WeakMap<AbortSignal, BrowserWindow>()

export async function presentKnowledge(client: KnowledgeClient, locale: string, pagePath: string, parent?: BrowserWindow) {
  if (client.signal.aborted || parent?.isDestroyed()) return
  const current = windows.get(client.signal)
  if (current && !current.isDestroyed()) {
    if (current.isMinimized()) current.restore()
    current.show()
    current.focus()
    return current
  }
  const lang = legacyLocale(locale)
  const url = desktopResourceUrl('knowledge.html', { locale: lang })
  const isolated = session.fromPartition('knowledge-' + randomUUID(), { cache: false })
  const window = new BrowserWindow({
    parent, width: 980, height: 700, minWidth: 380, minHeight: 490, show: false,
    title: lang === 'zh' ? '知识空间' : 'Knowledge spaces',
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#191b20' : '#ffffff',
    webPreferences: { session: isolated, sandbox: true, contextIsolation: true, webSecurity: true,
      nodeIntegration: false, devTools: false, spellcheck: false,
      preload: fileURLToPath(new URL('../preload/knowledge.cjs', import.meta.url)) }
  })
  windows.set(client.signal, window)
  const contents = window.webContents
  const reader = createReader(client)
  const destroy = () => { if (!window.isDestroyed()) window.destroy() }
  window.once('closed', () => {
    reader.close()
    client.signal.removeEventListener('abort', destroy)
    if (windows.get(client.signal) === window) windows.delete(client.signal)
    isolated.protocol.unhandle(DESKTOP_SCHEME)
    isolated.webRequest.onBeforeRequest(null)
  })
  client.signal.addEventListener('abort', destroy, { once: true })
  try {
    window.setMenu(null)
    isolated.setPermissionCheckHandler(() => false)
    isolated.setPermissionRequestHandler((_sender, _permission, reply) => reply(false))
    isolated.webRequest.onBeforeRequest((request, done) => done({ cancel: request.url !== url || request.resourceType !== 'mainFrame' }))
    isolated.protocol.handle(DESKTOP_SCHEME, async request => request.url === url && request.method === 'GET'
      ? new Response(await readFile(pagePath), { headers: { 'Content-Type': 'text/html; charset=utf-8',
        'Cache-Control': 'no-store', 'Content-Security-Policy': "frame-ancestors 'none'" } })
      : new Response(null, { status: 403 }))
    contents.setWindowOpenHandler(() => ({ action: 'deny' }))
    contents.on('will-navigate', event => event.preventDefault())
    contents.on('will-frame-navigate', event => event.preventDefault())
    contents.on('will-attach-webview', event => event.preventDefault())
    contents.once('render-process-gone', destroy)
    contents.ipc.handle(READER_CHANNEL, async (event, ...args: unknown[]) => {
      const allowed = () => !client.signal.aborted && !window.isDestroyed() && ownsReader(contents, event, url)
      try {
        if (!allowed()) return null
        const result = await reader.invoke(...args)
        return allowed() ? result ?? true : null
      } catch { return null }
    })
    await window.loadURL(url)
    if (window.isDestroyed() || client.signal.aborted) return
    window.show()
    window.focus()
    return window
  } catch {
    destroy()
    throw new Error('Unable to open knowledge reader')
  }
}
