import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { parseDesktopUpdateConfig, stableFeedUrl, versionIndexUrl } from '../../src/main/update/update-config'
import { requireDesktopPlatform } from '../../src/shared/desktop-platform'
import { supportsAutoUpdates } from '../../src/main/update/update-policy'

const root = join(__dirname, '..', '..')
const packageJson = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'))
const FEED = 'https://192.168.6.233:8443/ai/client/linux/'

describe('feat-064 Linux feed seam (D-064-14=A / D-064-18)', () => {
  it('ships explicit internal feed root and strategy=feed', () => {
    expect(packageJson.dshDesktopUpdates).toEqual({
      updatesBaseUrl: FEED,
      strategy: 'feed'
    })
    const config = parseDesktopUpdateConfig(packageJson.dshDesktopUpdates)
    expect(config.strategy).toBe('feed')
    expect(stableFeedUrl(config)).toBe(FEED + 'latest/')
    expect(versionIndexUrl(config)).toBe(FEED + 'versions.json')
    expect(packageJson.build.publish).toEqual([
      { provider: 'generic', url: FEED + 'latest/' }
    ])
  })

  it('does not fall back to public feed in afterPack', () => {
    const afterPack = readFileSync(join(root, 'scripts', 'release', 'after-pack.cjs'), 'utf8')
    expect(afterPack).toContain(FEED + 'latest/')
    expect(afterPack).not.toContain('dshdesktop.com/updates/latest/')
  })

  it('enables Linux update check while keeping diagnostics off', () => {
    const linux = requireDesktopPlatform('linux')
    expect(linux.officialUpdates).toBe(true)
    expect(linux.officialDiagnostics).toBe(false)
    expect(supportsAutoUpdates(true, linux.platform)).toBe(true)
  })

  it('downloaded Linux state does not call quitAndInstall', () => {
    const manager = readFileSync(join(root, 'src', 'main', 'update', 'update-manager.ts'), 'utf8')
    const installBody = manager.slice(manager.indexOf('async function installDownloadedUpdateOwned'))
    expect(installBody).toMatch(/process\.platform === 'linux'\) return false/)
    expect(manager).toContain("ipcMain.handle('updates:downloaded-path'")
    expect(manager).toContain("ipcMain.handle('updates:open-folder'")
    const ui = readFileSync(join(root, 'src', 'preload', 'desktop-update-ui.ts'), 'utf8')
    const start = ui.indexOf("status.phase === 'downloaded' && process.platform === 'linux'")
    const end = ui.indexOf("} else if (status.phase === 'downloaded')")
    expect(start).toBeGreaterThan(-1)
    expect(end).toBeGreaterThan(start)
    const linuxBranch = ui.slice(start, end)
    expect(linuxBranch).not.toContain("updates:install")
    expect(linuxBranch).toContain("updates:open-folder")
  })
})
