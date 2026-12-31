import { contextBridge, ipcRenderer } from 'electron'
import { MARKET_CHANNEL, type MarketRequest } from '../shared/market-actions'

async function request(...args: MarketRequest) {
  const result: unknown = await ipcRenderer.invoke(MARKET_CHANNEL, ...args)
  if (result === null) throw new Error('Market unavailable')
  return result
}

if (process.isMainFrame && /^dsh-desktop:\/\/desktop\/market\.html\?locale=(zh|en)$/.test(location.href)) {
  contextBridge.exposeInMainWorld('dshMarket', {
    list: () => request('list'),
    skills: () => request('skills'),
    checkKnowledge: () => request('checkKnowledge'),
    openKnowledge: () => request('openKnowledge'),
    install: (name: string, version: string) => request('install', name, version)
  })
}
