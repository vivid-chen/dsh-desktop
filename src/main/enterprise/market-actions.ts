import type { MarketEntry } from '../../shared/intranet-market'
import type { MarketPanelAction } from '../../shared/market-actions'
import type { createIntranetMarket } from './intranet-market'

type Service = Pick<ReturnType<typeof createIntranetMarket>, 'list' | 'install' | 'signal'>

// A reload can keep the same URL and WebContents. Only a fresh list grants new selections.
export type MarketPanel = (action: MarketPanelAction, signal: AbortSignal) => Promise<unknown>
export function createMarketActions(service: Service, panel?: MarketPanel) {
  let displayed: MarketEntry[] = []
  let reader: AbortController | undefined
  let operation: AbortController | undefined
  function reset() {
    reader?.abort()
    operation?.abort()
    displayed = []
  }
  async function invoke(...args: unknown[]) {
    const [action, name, version] = args
    if (panel && args.length === 1 && (action === 'skills' || action === 'checkKnowledge' || action === 'openKnowledge')) {
      service.signal.throwIfAborted()
      reader?.abort()
      reader = new AbortController()
      const signal = AbortSignal.any([service.signal, reader.signal])
      try {
        const result = await panel(action, signal)
        signal.throwIfAborted()
        return result
      } catch { throw new Error('Panel unavailable') }
    }
    const listing = action === 'list' && args.length === 1
    const selected = action === 'install' && args.length === 3
      ? displayed.find(row => row.name === name && row.version === version) : undefined
    if (service.signal.aborted || (!listing && !selected)) throw new Error('Invalid selection')
    operation?.abort()
    displayed = []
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
