export interface MarketInstallResult {
  name: string
  version: string
  restartRequired: boolean
}

export interface MarketEntry extends MarketInstallResult {
  title: string
  description: string
  installedVersion?: string
  pendingVersion?: string
}
