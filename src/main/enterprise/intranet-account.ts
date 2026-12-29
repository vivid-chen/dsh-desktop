import { randomBytes } from 'node:crypto'
import { isCitationSessionId, type EnterpriseModelRouteMessage } from '../../shared/intranet-model-route'
import { createCitations } from './intranet-citations'
import { startRelay } from './intranet-relay'
import type { MenuItemConstructorOptions, MessageBoxOptions } from 'electron'
import type { intranetStorage } from './intranet-storage'
import { presentCatalog, queryModels } from './intranet-models'
import { createKnowledgeClient, type KnowledgeClient } from './intranet-knowledge'
import { requestKnowledge } from './intranet-mcp'
import { desktopLocale } from '../../shared/desktop-locale'
import { loopbackAuth, deviceAuth, createAuthenticatedMarket, readIntranetIdentity } from '../../../packages/dsh-desktop-intranet-auth/index.mjs'

const messages = {
  zh: {
    name: '姓名', staff: '工号',
    market: '插件市场…', marketFailed: '插件市场暂时无法打开，请稍后重试。',
    knowledge: '知识空间…', readerFailed: '知识空间无法打开，请稍后重试。',
    models: '查看企业模型…', title: '企业账号', idle: '未登录', active: '已登录', pending: '等待授权',
    browser: '在浏览器登录…', device: '使用设备码登录…', cancel: '取消登录', hide: '后台等待',
    switch: '切换账号…', logout: '退出本机账号', done: '已登录。连续 30 天未使用企业账号时需重新登录。',
    paused: '安全存储暂不可用，解锁后下次使用时重试', removeFailed: '未能清除本机记录，请检查应用目录写权限',
    temporary: '无法安全保存，登录仅本次运行有效。', expired: '已闲置 30 天，请重新登录',
    failed: '登录未完成。请检查内网连接，或改用设备码登录。',
    enter: '请在打开的授权页输入此设备码，核对账号后确认。', ok: '知道了'
  },
  en: {
    name: 'Name', staff: 'Employee ID',
    market: 'Plugin marketplace…', marketFailed: 'Cannot open the plugin marketplace. Please try again.',
    knowledge: 'Knowledge spaces…', readerFailed: 'Cannot open knowledge spaces. Please try again.',
    models: 'View enterprise models…', title: 'Enterprise account', idle: 'Signed out', active: 'Signed in', pending: 'Waiting for approval',
    browser: 'Sign in with browser…', device: 'Sign in with device code…', cancel: 'Cancel sign-in', hide: 'Wait in background',
    switch: 'Switch account…', logout: 'Sign out locally', done: 'Signed in. Sign in again after 30 days of inactivity.',
    paused: 'Secure storage paused. Retry on next use after unlocking.', removeFailed: 'Could not clear saved login. Check app directory permissions.',
    temporary: 'Secure storage unavailable. Signed in for this session only.', expired: 'Inactive for 30 days. Sign in again',
    failed: 'Sign-in failed. Check the intranet connection or try a device code.',
    enter: 'Enter this code on the authorization page. Check the account before approving.', ok: 'OK'
  }
}

interface Host {
  accountChanged?(): void
  openMarket?(signal: AbortSignal, access: <T>(use: (client: ReturnType<typeof createAuthenticatedMarket>) => Promise<T>) => Promise<T>,
    locale: string): Promise<unknown>
  openKnowledge?(client: KnowledgeClient, locale: string): Promise<unknown>
  open(url: string): Promise<void>
  show(options: MessageBoxOptions): Promise<{ response: number }>
  fetchImpl?: typeof fetch
  storage?(): ReturnType<typeof intranetStorage>
  now?(): number
}

const copy = (locale: string) => messages[desktopLocale(locale) === 'zh' ? 'zh' : 'en']

/** One main-process lifetime. No renderer or profile ever receives this session. */
export function createIntranetAccount(platform: string, safeMode: boolean, host: Host) {
  if (platform !== 'linux' || safeMode) return undefined
  const store = host.storage?.()
  const now = host.now ?? Date.now
  const restored = store?.read()
  let directory: AbortController | undefined
  let current = restored ? new AbortController() : undefined
  let windowSession: AbortController | undefined
  let lastActive = restored?.lastActive ?? 0
  let operations = 0
  let expired = false
  let temporary = false
  let syncPaused = false
  let removeFailed = false
  let key = restored?.key
  let identity = readIntranetIdentity(restored)
  let pending = false
  let disposed = false
  let code: string | undefined

  type Publish = (event: EnterpriseModelRouteMessage) => void
  let binding: { publish: Publish } | undefined
  let relay: Awaited<ReturnType<typeof startRelay>> | undefined
  let discovery: AbortController | undefined
  let revision = 0
  let version = 0
  let grantId = restored?.grantId
  let deadline: NodeJS.Timeout | undefined
  const citations = createCitations(knowledge)

  function notify(route: EnterpriseModelRouteMessage['route']) {
    try { binding?.publish({ type: 'enterprise-model-route', revision: ++revision, route }) }
    catch { relay?.close(); relay = undefined }
  }

  function revoke() {
    version++
    discovery?.abort()
    discovery = undefined
    clearTimeout(deadline)
    if (windowSession || host.accountChanged) scheduleIdle()
    relay?.close()
    relay = undefined
    notify(null)
  }

  function scheduleIdle() {
    clearTimeout(deadline)
    if ((!binding && !windowSession && !host.accountChanged) || !key || operations || disposed) return
    deadline = setTimeout(() => {
      checkIdle()
      scheduleIdle()
    }, Math.min(2147483647, Math.max(1, lastActive + 30 * 86400000 - now())))
    deadline.unref()
  }

  async function applyCatalog(result: Awaited<ReturnType<typeof queryModels>>, serial: number) {
    checkIdle()
    if (!binding || serial !== version || !key || !grantId || disposed) return
    if (result.kind === 'expired') return clear()
    if (result.kind === 'empty' || result.kind === 'denied') return revoke()
    if (result.kind !== 'ready') return
    try {
      const service = relay ?? await startRelay(grantId, withAgent, host.fetchImpl, citations)
      checkIdle()
      if (serial !== version) return service.close()
      relay = service
      scheduleIdle()
      notify(service.update(result.ids))
    } catch { /* Local transport unavailable. The native catalog still works. */ }
  }

  function discover() {
    checkIdle()
    if (!binding || !key || disposed) return
    scheduleIdle()
    const request = discovery = new AbortController()
    const serial = ++version
    void queryModels(key, request.signal, host.fetchImpl).then(result => applyCatalog(result, serial))
      .catch(() => { /* Retry only through the native menu. */ })
  }

  function attachHost(publish: Publish) {
    if (disposed) return () => {}
    if (binding) revoke()
    const owner = binding = { publish }
    notify(null)
    discover()
    return () => {
      if (binding !== owner) return
      revoke()
      binding = undefined
    }
  }

  function clear() {
    if (disposed) return
    citations.clear()
    directory?.abort()
    directory = undefined
    const previous = current
    current = key = code = undefined
    identity = {}
    pending = false
    operations = 0
    expired = temporary = syncPaused = false
    removeFailed = store?.remove() === false
    grantId = undefined
    windowSession?.abort()
    windowSession = undefined
    previous?.abort()
    revoke()
    if (previous) host.accountChanged?.()
  }

  function checkIdle() {
    if (!key || operations > 0 || disposed) return
    const elapsed = now() - lastActive
    if (elapsed < 0 || elapsed >= 30 * 24 * 60 * 60 * 1000) {
      clear()
      expired = true
    }
  }
  checkIdle()
  if (key && !grantId) {
    grantId = randomBytes(16).toString('hex')
    syncPaused = !store?.write({ key, lastActive, grantId, ...identity })
  }
  scheduleIdle()

  function displayLabel(): string {
    checkIdle()
    return !disposed && key ? identity.nickName || identity.userName || '' : ''
  }

  function touch(initial = false) {
    if (!key || disposed) return
    lastActive = now()
    scheduleIdle()
    if (temporary) return
    // An unavailable keyring while locked must not delete a valid saved login.
    // A new login has already removed the previous account before exchange.
    if (store?.write({ key, lastActive, grantId, ...identity })) {
      removeFailed = syncPaused = false
    } else if (initial) temporary = true
    else syncPaused = true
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
      if (current === session) {
        key = result.agentKey
        identity = readIntranetIdentity(result)
        grantId = randomBytes(16).toString('hex')
        touch(true)
        discover()
      }
    } catch {
      // All failures use the same localized message. Do not forward native errors.
      if (current !== session) return
    } finally {
      dialog.abort()
    }
    if (current !== session) return
    pending = false
    code = undefined
    host.accountChanged?.()
    void host.show({ title: text.title, message: !key ? text.failed : temporary ? text.temporary : text.done,
      signal: session.signal, buttons: [text.ok] }).catch(() => { /* Window may be shutting down. */ })
  }

  async function viewModels(locale: string, owner: AbortController) {
    checkIdle()
    if (disposed || !key || current !== owner || directory) return
    const request = directory = new AbortController()
    try {
      while (!request.signal.aborted && current === owner) {
        discovery?.abort()
        const serial = ++version
        const result = await withAgent((token, session) =>
          queryModels(token, AbortSignal.any([request.signal, session]), host.fetchImpl))
        if (disposed || request.signal.aborted || current !== owner) return
        if (result.kind === 'expired') {
          directory = undefined
          clear()
          directory = request
        } else void applyCatalog(result, serial)
        if (!await presentCatalog(locale, result, request.signal, options => host.show(options))) return
      }
    } catch {
      // A session switch or a closed native dialog must not surface old data.
    } finally {
      if (directory === request) directory = undefined
    }
  }

  function menu(locale: string): MenuItemConstructorOptions {
    const text = copy(locale)
    checkIdle()
    const state = key ? text.active : pending ? text.pending : expired ? text.idle + ' · ' + text.expired : text.idle
    const submenu: MenuItemConstructorOptions[] = pending
      ? [{ label: text.cancel, click: clear }]
      : [
          { label: key ? text.switch : text.browser, click: () => { void login('browser', locale) } },
          { label: text.device, click: () => { void login('device', locale) } }
        ]
    const owner = current
    if (key && owner) {
      const market = host.openMarket
      if (market && process.arch === 'x64' && !disposed) submenu.unshift({ label: text.market, click: () => {
        checkIdle()
        if (disposed || current !== owner || !key) return
        const signal = windowSignal()
        void market(signal, withMarket, locale).catch(() => {
          if (!signal.aborted) void host.show({ message: text.marketFailed, signal }).catch(() => {})
        })
      } })
      const open = host.openKnowledge
      if (open) submenu.unshift({ label: text.knowledge, click: () => {
        if (current !== owner) return
        const client = knowledge()
        if (!client) return
        void open(client, locale).catch(() => {
          if (!client.signal.aborted) void host.show({ message: text.readerFailed, signal: client.signal })
            .catch(() => { /* The parent may already be closing. */ })
        })
      } })
      submenu.unshift({ label: text.models, enabled: !directory, click: () => { void viewModels(locale, owner) } })
      const { nickName, userName } = identity
      if (nickName || userName) submenu.unshift({ type: 'separator' })
      if (userName) submenu.unshift({ label: text.staff + '  ' + userName.replaceAll('&', '&&'), enabled: false })
      if (nickName) submenu.unshift({ label: text.name + '  ' + nickName.replaceAll('&', '&&'), enabled: false })
      submenu.push({ label: text.logout, click: clear })
    }
    const warning = removeFailed ? text.removeFailed : temporary ? text.temporary : syncPaused ? text.paused : undefined
    return { label: [text.title, state, code, warning].filter(Boolean).join(' · '), submenu }
  }

  // Only explicit operations count as activity. A consumer may flag a verified
  // credential rejection; do not infer one from an arbitrary thrown error.
  async function withAgent<T>(use: (credential: string, signal: AbortSignal, invalidate: () => void) => Promise<T>) {
    checkIdle()
    const session = current
    if (disposed || !key || !session) throw new Error('Enterprise sign-in required')
    if (++operations === 1) touch()
    try {
      const result = await use(key, session.signal, () => { if (current === session) clear() })
      if (current !== session) throw new Error('Enterprise session changed')
      return result
    } catch {
      throw new Error('Enterprise request failed')
    } finally {
      if (current === session && --operations === 0) {
        if (disposed) key = undefined
        else touch()
      }
    }
  }

  async function withMarket<T>(use: (client: ReturnType<typeof createAuthenticatedMarket>) => Promise<T>) {
    checkIdle()
    const session = current
    if (disposed || !key || !session) throw new Error('Enterprise sign-in required')
    const market = createAuthenticatedMarket({
      agentKey: key,
      fetchImpl: async (url, options) => {
        const { signal } = session
        signal.throwIfAborted()
        const signals = options?.signal ? [signal, options.signal] : [signal]
        const response = await (host.fetchImpl ?? fetch)(url, { ...options, signal: AbortSignal.any(signals), redirect: 'error' })
        if (response.status === 401 && current === session && new Headers(options?.headers).has('Authorization')) clear()
        return response
      }
    })
    function validate() {
      checkIdle()
      if (disposed || current !== session) throw new Error('Enterprise session changed')
    }
    try {
      const result = await use({
        baseUrl: market.baseUrl,
        listPlugins: async () => { validate(); return market.listPlugins() },
        downloadArtifact: async (name, version) => {
          validate()
          return withAgent(() => market.downloadArtifact(name, version))
        }
      })
      if (current !== session) throw new Error('Enterprise session changed')
      return result
    } catch { throw new Error('Enterprise request failed') }
  }

  function windowSignal() {
    if (!windowSession) {
      windowSession = new AbortController()
      scheduleIdle()
    }
    return windowSession.signal
  }

  function citationScope(sessionId: string) {
    checkIdle()
    const owner = current
    if (!isCitationSessionId(sessionId) || disposed || !key || !owner) return
    const signal = windowSignal()
    function validate() {
      checkIdle()
      if (disposed || current !== owner || signal.aborted) throw new Error('Enterprise session changed')
    }
    return {
      signal,
      get() { validate(); return citations.get(sessionId) },
      set(ids: string[]) {
        validate()
        if (citations.set(sessionId, ids)) host.accountChanged?.()
      }
    }
  }

  function knowledge() {
    checkIdle()
    const owner = current
    if (disposed || !key || !owner) return
    return createKnowledgeClient(windowSignal(), (operation, signal) => {
      checkIdle()
      if (owner !== current || disposed || signal.aborted) throw new Error('Enterprise session changed')
      // 401 can also mean the tool is disabled. Never invalidate the entire login here.
      return withAgent(token => requestKnowledge(token, operation, signal, host.fetchImpl))
    })
  }

  function dispose() {
    disposed = true
    citations.clear()
    identity = {}
    windowSession?.abort()
    windowSession = undefined
    revoke()
    binding = undefined
    directory?.abort()
    if (pending) current?.abort()
    if (!operations) key = undefined
    if (pending || !operations) current = undefined
  }
  return { attachHost, menu, displayLabel, login, clear, withAgent, withMarket, knowledge, citationScope, dispose }
}
