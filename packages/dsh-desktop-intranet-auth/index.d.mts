interface Options {
  origin?: string
  fetchImpl?: typeof fetch
  timeoutMs?: number
  signal?: AbortSignal
}
export interface IntranetIdentity { nickName?: string, userName?: string }
export function readIntranetIdentity(data: unknown): IntranetIdentity
type Result = IntranetIdentity & { agentKey: string, authorizeURL: string }
export const DEFAULT_INTRANET_ORIGIN: string
export function assertIntranetOrigin(raw: string): string
export function exchangeCode(options: Options & { code: string, redirectUri: string }): Promise<string>
export function loopbackAuth(options?: Options & { openBrowser?: (url: string) => Promise<void> }): Promise<Result>
export function deviceAuth(options?: Options & {
  pollIntervalMs?: number
  onCode?: (userCode: string, url: string) => Promise<void>
}): Promise<Result & { userCode: string }>
export function createAuthenticatedMarket(options: Pick<Options, 'origin' | 'fetchImpl'> & { agentKey: string }): {
  baseUrl: string
  listPlugins(): Promise<{
    name: string
    title?: string
    description?: string
    versions: { version: string, publishTimestamp: number, source: { type: 'npm' } }[]
  }[]>
  downloadArtifact(name: string, version: string): Promise<{ bytes: Uint8Array }>
}
