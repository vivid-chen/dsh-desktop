/** Main to trusted host only. Never include this in renderer state or diagnostics. */
export interface EnterpriseModelRoute {
  port: number
  ticket: string
  modelIds: string[]
  grantId: string
}
export interface EnterpriseModelRouteMessage {
  type: 'enterprise-model-route'
  revision: number
  route: EnterpriseModelRoute | null
}

export const isEnterpriseModelId = (id: unknown): id is string =>
  typeof id === 'string' && /^[a-zA-Z0-9][a-zA-Z0-9_./:+-]{0,127}$/.test(id) && !/^sk-/i.test(id)

export const citationSessionHeader = 'x-dsh-chat-session'
export const isCitationSessionId = (value: unknown): value is string =>
  typeof value === 'string' && /^[a-zA-Z0-9_-][a-zA-Z0-9_.:-]{0,255}$/.test(value)

export function parseEnterpriseModelRoute(value: unknown): EnterpriseModelRouteMessage | undefined {
  if (!value || typeof value !== 'object' || Object.keys(value).length !== 3 ||
      !('type' in value) || value.type !== 'enterprise-model-route' ||
      !('revision' in value) || typeof value.revision !== 'number' ||
      !Number.isSafeInteger(value.revision) || value.revision < 1 || !('route' in value)) return
  const { type, revision, route } = value
  if (route === null) return { type, revision, route }
  if (!route || typeof route !== 'object' || Object.keys(route).length !== 4 ||
      !('port' in route) || typeof route.port !== 'number' || !Number.isInteger(route.port) || route.port < 1 || route.port > 65535 ||
      !('ticket' in route) || typeof route.ticket !== 'string' || !/^[\w-]{43}$/.test(route.ticket) ||
      !('grantId' in route) || typeof route.grantId !== 'string' || !/^[a-f0-9]{32}$/.test(route.grantId) ||
      !('modelIds' in route) || !Array.isArray(route.modelIds) || !route.modelIds.length || route.modelIds.length > 100 ||
      new Set(route.modelIds).size !== route.modelIds.length || !Array.from(route.modelIds).every(isEnterpriseModelId)) return
  return { type, revision, route: { port: route.port, ticket: route.ticket, grantId: route.grantId, modelIds: [...route.modelIds] } }
}
