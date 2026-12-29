import { isBuiltin } from 'node:module'
import { resolve } from 'node:path'
import { dependencies } from '../../../package.json'
import type { MarketEntry, MarketInstallResult } from '../../shared/intranet-market'
import type { createIntranetAccount } from './intranet-account'
import { installArchive, readInstalled, type MarketRuntime } from './intranet-install'

type WithMarket = NonNullable<ReturnType<typeof createIntranetAccount>>['withMarket']
type Client = Parameters<Parameters<WithMarket>[0]>[0]
type Release = Pick<MarketEntry, 'name' | 'version' | 'title' | 'description'> & { published: number }

const installing = new Set<string>()
const reserved = /^(?:dsh(?:-|$)|node_modules$|constructor$|prototype$)/
const validVersion = /^\d+\.\d+\.\d+(?:-[\w.-]+)?(?:\+[\w.-]+)?$/

function display(value: string | undefined, limit: number) {
  if (!value || /[\/\\]|(?:bearer|authorization|agent[_ -]?key|token|password)\b|sk-[\w-]+/i.test(value)) return ''
  return value.trim().slice(0, limit)
}

async function releases(client: Client, signal: AbortSignal) {
  signal.throwIfAborted()
  const rows = new Map<string, Release | null>()
  for (const plugin of await client.listPlugins()) {
    const { name } = plugin
    if (!/^[a-z0-9][a-z0-9._-]{0,63}$/.test(name) || reserved.test(name) || isBuiltin(name) || name in dependencies) continue
    for (const { version, publishTimestamp, source } of plugin.versions) {
      if (source.type !== 'npm' || !validVersion.test(version) || version.length > 128 ||
          !Number.isSafeInteger(publishTimestamp) || publishTimestamp < 0) continue
      const key = name + '@' + version
      rows.set(key, rows.has(key) ? null : {
        name, version, published: publishTimestamp,
        title: display(plugin.title, 128) || name, description: display(plugin.description, 512)
      })
    }
  }
  signal.throwIfAborted()
  return [...rows.values()].filter((row): row is Release => !!row).sort((a, b) => b.published - a.published)
}

export function createIntranetMarket(runtime: MarketRuntime, withMarket: WithMarket, ownerSignal: AbortSignal) {
  const lifetime = new AbortController()
  const signal = AbortSignal.any([ownerSignal, lifetime.signal])
  const home = resolve(runtime.dshHome)
  let approved: Release[] = []
  let revision = 0

  async function list(cancel?: AbortSignal): Promise<MarketEntry[]> {
    const active = cancel ? AbortSignal.any([signal, cancel]) : signal
    const id = ++revision
    approved = []
    try {
      active.throwIfAborted()
      if (process.arch !== 'x64' || installing.has(home)) throw new Error()
      const rows = await withMarket(client => releases(client, active))
      const status = await readInstalled(runtime, rows.map(row => row.name))
      active.throwIfAborted()
      if (id !== revision) throw new Error()
      approved = rows
      return rows.map(({ published, ...row }) => ({ ...row, restartRequired: false, ...status.get(row.name) }))
    } catch {
      throw new Error(active.aborted ? 'CANCELLED' : 'MARKET_UNAVAILABLE')
    }
  }

  async function install(name: string, version: string, cancel?: AbortSignal): Promise<MarketInstallResult> {
    const active = cancel ? AbortSignal.any([signal, cancel]) : signal
    if (active.aborted) throw new Error('CANCELLED')
    if (installing.has(home)) throw new Error('BUSY')
    const selected = approved.find(row => row.name === name && row.version === version)
    if (!selected) throw new Error('MARKET_UNAVAILABLE')
    installing.add(home)
    approved = []
    ++revision
    try {
      return await withMarket(async client => {
        async function confirm() {
          const fresh = await releases(client, active)
          if (!fresh.some(row => row.name === name && row.version === version && row.published === selected?.published)) {
            throw new Error()
          }
        }
        const state = (await readInstalled(runtime, [name])).get(name)
        if (state?.installedVersion === version || state?.restartRequired) throw new Error()
        await confirm()
        active.throwIfAborted()
        const { bytes } = await client.downloadArtifact(name, version)
        return installArchive(runtime, name, version, bytes, active, confirm)
      })
    } catch {
      throw new Error(active.aborted ? 'CANCELLED' : 'INSTALL_FAILED')
    } finally {
      installing.delete(home)
    }
  }

  return { signal, list, install, close: () => lifetime.abort() }
}
