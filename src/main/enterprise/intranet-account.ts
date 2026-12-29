import type { MenuItemConstructorOptions, MessageBoxOptions } from 'electron'
import { desktopLocale } from '../../shared/desktop-locale'
import { loopbackAuth, deviceAuth, createAuthenticatedMarket } from '../../../packages/dsh-desktop-intranet-auth/index.mjs'

const messages = {
  zh: {
    title: '企业账号', idle: '未登录', active: '已登录', pending: '等待授权',
    browser: '在浏览器登录…', device: '使用设备码登录…', cancel: '取消登录', hide: '后台等待',
    switch: '切换账号…', logout: '退出本机账号', done: '企业账号已登录，本次应用退出后需重新登录。',
    failed: '登录未完成。请检查内网连接，或改用设备码登录。',
    enter: '请在打开的授权页输入此设备码，核对账号后确认。', ok: '知道了'
  },
  en: {
    title: 'Enterprise account', idle: 'Signed out', active: 'Signed in', pending: 'Waiting for approval',
    browser: 'Sign in with browser…', device: 'Sign in with device code…', cancel: 'Cancel sign-in', hide: 'Wait in background',
    switch: 'Switch account…', logout: 'Sign out locally', done: 'Signed in for this app session.',
    failed: 'Sign-in failed. Check the intranet connection or try a device code.',
    enter: 'Enter this code on the authorization page. Check the account before approving.', ok: 'OK'
  }
}

interface Host {
  open(url: string): Promise<void>
  show(options: MessageBoxOptions): Promise<{ response: number }>
  fetchImpl?: typeof fetch
}

const copy = (locale: string) => messages[desktopLocale(locale) === 'zh' ? 'zh' : 'en']

/** One main-process lifetime. No renderer or profile ever receives this session. */
export function createIntranetAccount(platform: string, safeMode: boolean, host: Host) {
  if (platform !== 'linux' || safeMode) return undefined
  let current: AbortController | undefined
  let key: string | undefined
  let pending = false
  let disposed = false
  let code: string | undefined

  function clear() {
    const previous = current
    current = key = code = undefined
    pending = false
    previous?.abort()
  }

  async function login(mode: 'browser' | 'device', locale: string) {
    if (disposed || pending) return
    clear()
    const text = copy(locale)
    const session = current = new AbortController()
    const dialog = new AbortController()
    session.signal.addEventListener('abort', () => dialog.abort(), { once: true })
    pending = true
    const options = { signal: session.signal, fetchImpl: host.fetchImpl }
    const onCode = async (userCode: string, url: string) => {
      if (current !== session) return
      code = userCode
      void host.show({ title: text.title, message: userCode, detail: text.enter, signal: dialog.signal,
        buttons: [text.cancel, text.hide], defaultId: 1, cancelId: 0 }).then(({ response }) => {
        if (response === 0 && !dialog.signal.aborted) clear()
      }, () => { if (!dialog.signal.aborted) clear() })
      await host.open(url)
    }
    try {
      const result = mode === 'browser'
        ? await loopbackAuth({ ...options, openBrowser: url => host.open(url) })
        : await deviceAuth({ ...options, onCode })
      if (current === session) key = result.agentKey
    } catch {
      // All failures use the same localized message. Do not forward native errors.
      if (current !== session) return
    } finally {
      dialog.abort()
    }
    if (current !== session) return
    pending = false
    code = undefined
    void host.show({ title: text.title, message: key ? text.done : text.failed,
      signal: session.signal, buttons: [text.ok] }).catch(() => { /* Window may be shutting down. */ })
  }

  function menu(locale: string): MenuItemConstructorOptions {
    const text = copy(locale)
    const state = key ? text.active : pending ? text.pending : text.idle
    const submenu: MenuItemConstructorOptions[] = pending
      ? [{ label: text.cancel, click: clear }]
      : [
          { label: key ? text.switch : text.browser, click: () => { void login('browser', locale) } },
          { label: text.device, click: () => { void login('device', locale) } }
        ]
    if (key) submenu.push({ label: text.logout, click: clear })
    return { label: [text.title, state, code].filter(Boolean).join(' · '), submenu }
  }

  async function withAgent<T>(use: (credential: string, signal: AbortSignal) => Promise<T>) {
    const session = current
    if (!key || !session) throw new Error('Enterprise sign-in required')
    let result: T
    try { result = await use(key, session.signal) }
    catch { throw new Error('Enterprise request failed') }
    if (current !== session) throw new Error('Enterprise session changed')
    return result
  }
  function withMarket<T>(use: (client: ReturnType<typeof createAuthenticatedMarket>) => Promise<T>) {
    return withAgent((agentKey, signal) => use(createAuthenticatedMarket({
      agentKey,
      fetchImpl: (url, options) => {
        signal.throwIfAborted()
        const signals = options?.signal ? [signal, options.signal] : [signal]
        return (host.fetchImpl ?? fetch)(url, { ...options, signal: AbortSignal.any(signals), redirect: 'error' })
      }
    })))
  }
  return { menu, login, clear, withAgent, withMarket, dispose() { disposed = true; clear() } }
}
