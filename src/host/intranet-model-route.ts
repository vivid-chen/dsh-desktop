import { citationSessionHeader, isCitationSessionId, parseEnterpriseModelRoute, type EnterpriseModelRoute } from '../shared/intranet-model-route'

type Register = (provider: string, baseURL: string, models: readonly string[]) => () => void
const prefix = 'cssrc-enterprise-'
const reserved = /^cssrc-enterprise-[0-9a-f]{32}$/
const endpoint = (port: number) => 'http://127.0.0.1:' + port + '/v1'

/** Only the private Host IPC can supply a route. The ticket never enters the provider profile. */
export function createIntranetRoutes(platform: string, profile: string) {
  const enabled = platform === 'linux' && profile === 'desktop'
  let revision = 0
  let closed = false
  let latest: EnterpriseModelRoute | null = null
  let register: Register | undefined
  let remove: (() => void) | undefined

  function apply() {
    const dispose = remove
    remove = undefined
    try {
      dispose?.()
      if (register && latest) remove = register(prefix + latest.grantId, endpoint(latest.port), latest.modelIds)
    } catch {
      // Conflict, plugin reload or unusable provider. Do not fall back to a personal credential.
      latest = null
    }
  }

  function receive(value: unknown) {
    if (!enabled || closed) return
    const message = parseEnterpriseModelRoute(value)
    if (!message || message.revision <= revision) return
    revision = message.revision
    latest = message.route
    apply()
  }

  function connect(publish: Register) {
    register = publish
    apply()
    return () => {
      if (register !== publish) return
      register = undefined
      apply()
    }
  }

  function authorize(request: { provider: string, model: string, baseURL: string, sessionId?: unknown, purpose?: unknown }, headers: Headers) {
    if (!reserved.test(request.provider)) return
    if (!remove || !latest || request.provider !== prefix + latest.grantId ||
        request.baseURL !== endpoint(latest.port) || !latest.modelIds.includes(request.model)) {
      throw new Error('Enterprise model unavailable')
    }
    headers.set('Authorization', 'Bearer ' + latest.ticket)
    headers.delete(citationSessionHeader)
    if (request.purpose === undefined && isCitationSessionId(request.sessionId)) {
      headers.set(citationSessionHeader, request.sessionId)
    }
  }
  function close() {
    closed = true
    latest = null
    apply()
  }
  // Only a route installed by this Host is evidence of an active grant.
  function activityProvider() {
    return remove && latest && !closed ? prefix + latest.grantId : undefined
  }
  return { enabled, receive, connect, authorize, close, activityProvider }
}
