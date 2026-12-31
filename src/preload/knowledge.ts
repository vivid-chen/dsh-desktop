import { contextBridge, ipcRenderer } from 'electron'
import { READER_CHANNEL, type ReaderRequest } from '../shared/intranet-reader'

async function request(...args: ReaderRequest) {
  const data: unknown = await ipcRenderer.invoke(READER_CHANNEL, ...args)
  if (data === null) throw new Error('Knowledge unavailable')
  return data
}

if (process.isMainFrame && /^dsh-desktop:\/\/desktop\/knowledge\.html\?locale=(zh|en)$/.test(location.href)) {
  contextBridge.exposeInMainWorld('dshKnowledge', {
    selection: () => request('selection'),
    apply: (ids: string[]) => request('apply', ids),
    choose: (ids: string[]) => request('choose', ids),
    browseWiki: () => request('browseWiki'),
    turnWiki: (revision: number, direction: number) => request('turnWiki', revision, direction),
    openWiki: (revision: number, index: number) => request('openWiki', revision, index),
    relations: (revision: number, index: number) => request('relations', revision, index),
    listSpaces: (page: number) => request('listSpaces', page),
    search: (query: string, ids: string[]) => request('search', query, ids),
    readSection: (revision: number, index: number) => request('readSection', revision, index),
    compare: (revision: number, indices: number[]) => request('compare', revision, indices),
    reset: () => request('reset')
  })
}
