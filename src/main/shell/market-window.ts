import { BrowserWindow, nativeTheme, session } from 'electron'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { legacyLocale } from '../../shared/desktop-locale'
import { MARKET_CHANNEL } from '../../shared/market-actions'
import { DESKTOP_SCHEME, desktopResourceUrl } from '../desktop-protocol'
import { ownsReader } from '../enterprise/intranet-reader'
import { createIntranetMarket } from '../enterprise/intranet-market'
import { createMarketActions, type MarketPanel } from '../enterprise/market-actions'

const windows = new WeakMap<AbortSignal, BrowserWindow>()
type Market = Parameters<typeof createIntranetMarket>

export async function presentMarket(owner: AbortSignal, access: Market[1], runtime: Market[0],
  locale: string, pagePath: string, parent?: BrowserWindow, panel?: MarketPanel) {
  if (owner.aborted || parent?.isDestroyed()) return
  const current = windows.get(owner)
  if (current && !current.isDestroyed()) {
    if (current.isMinimized()) current.restore()
    current.show()
    current.focus()
    return current
  }
  const lang = legacyLocale(locale)
  const url = desktopResourceUrl('market.html', { locale: lang })
  const isolated = session.fromPartition('market-' + randomUUID(), { cache: false })
  const window = new BrowserWindow({
    parent, width: 850, height: 660, minWidth: 370, minHeight: 440, show: false,
    title: lang === 'zh' ? '扩展与插件' : 'Extensions',
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#191b20' : '#ffffff',
    webPreferences: { session: isolated, sandbox: true, contextIsolation: true, webSecurity: true,
      nodeIntegration: false, devTools: false, spellcheck: false,
      preload: fileURLToPath(new URL('../preload/market.cjs', import.meta.url)) }
  })
  windows.set(owner, window)
  const market = createIntranetMarket(runtime, access, owner)
  const actions = createMarketActions(market, panel)
  const contents = window.webContents
  const destroy = () => { if (!window.isDestroyed()) window.destroy() }
  window.once('closed', () => {
    market.signal.removeEventListener('abort', destroy)
    market.close()
    if (windows.get(owner) === window) windows.delete(owner)
    isolated.protocol.unhandle(DESKTOP_SCHEME)
    isolated.webRequest.onBeforeRequest(null)
  })
  market.signal.addEventListener('abort', destroy, { once: true })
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
    contents.on('did-start-navigation', actions.reset)
    contents.once('render-process-gone', destroy)
    contents.ipc.handle(MARKET_CHANNEL, async (event, ...args: unknown[]) => {
      const allowed = () => !market.signal.aborted && !window.isDestroyed() && ownsReader(contents, event, url)
      try {
        if (!allowed()) return null
        const result = await actions.invoke(...args)
        return allowed() ? result : null
      } catch { return null }
    })
    await window.loadURL(url)
    if (window.isDestroyed() || market.signal.aborted) return
    window.show()
    window.focus()
    return window
  } catch {
    destroy()
    throw new Error('Unable to open marketplace')
  }
}
