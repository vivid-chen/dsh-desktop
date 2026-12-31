export const MARKET_CHANNEL = 'desktop:intranet-market'
export type MarketPanelAction = 'skills' | 'checkKnowledge' | 'openKnowledge'
export type MarketRequest = ['list'] | ['install', string, string] | [MarketPanelAction]
