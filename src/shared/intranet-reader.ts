export const READER_CHANNEL = 'dsh-desktop:knowledge'
export type ReaderRequest = ['listSpaces', number] | ['search', string, string[]] | ['readSection', number, number] | ['reset']
  | ['selection'] | ['apply', string[]]
  | ['compare', number, number[]]
  | ['choose', string[]] | ['browseWiki'] | ['turnWiki', number, number]
  | ['openWiki', number, number] | ['relations', number, number]
