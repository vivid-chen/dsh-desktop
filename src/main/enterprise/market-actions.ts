import type { MarketEntry } from '../../shared/intranet-market'
import type { createIntranetMarket } from './intranet-market'

type Service = Pick<ReturnType<typeof createIntranetMarket>, 'list' | 'install' | 'signal'>

// A reload can keep the same URL and WebContents. Only a fresh list grants new selections.
export function createMarketActions(service: Service) {
  let displayed: MarketEntry[] = []
  let operation: AbortController | undefined
  function reset() {
    operation?.abort()
    displayed = []
  }
  async function invoke(...args: unknown[]) {
    const [action, name, version] = args
    const listing = action === 'list' && args.length === 1
    const selected = action === 'install' && args.length === 3
      ? displayed.find(row => row.name === name && row.version === version) : undefined
    if (service.signal.aborted || (!listing && !selected)) throw new Error('Invalid selection')
    reset()
    operation = new AbortController()
    const signal = AbortSignal.any([service.signal, operation.signal])
    try {
      if (!selected) {
        const rows = await service.list(signal)
        signal.throwIfAborted()
        displayed = rows
        return rows
      }
      const result = await service.install(selected.name, selected.version, signal)
      signal.throwIfAborted()
      return result
    } catch { throw new Error('Market unavailable') }
  }
  return { invoke, reset }
}
