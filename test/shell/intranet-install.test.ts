import { create } from 'tar'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, it } from 'vitest'
import { createIntranetMarket } from '../../src/main/enterprise/intranet-market'
import { installedPluginVersion } from '../../src/main/shell/plugin-maintenance'
import { prepareGenerationsForLaunch } from '../../src/main/profile/generation-launch'
import { resolveEnabledGenerations } from 'dsh-desktop-market-installer/generations/registry'

it('uses real offline pnpm, publishes the desktop link, rolls back withdrawal and stages an upgrade without scripts', async () => {
  const dshHome = await realpath(await mkdtemp(join(tmpdir(), 'market-')))
  const profile = join(dshHome, 'profiles', 'desktop')
  const name = 'offline-sample'
  const root = join(profile, 'node_modules', name)
  const marker = join(dshHome, 'script-ran')
  const session = new AbortController()
  let version = '1.0.0'
  let revoke = true
  let withdrawnAfterLink = false
  const runtime = { dshHome, nodeExecutablePath: process.execPath, pnpmEntryPath: join(process.cwd(), 'node_modules/pnpm/bin/pnpm.cjs') }
  const service = createIntranetMarket(runtime, callback => callback({
    baseUrl: 'https://192.168.6.233:8443/ai/market/',
    listPlugins: async () => {
      if (revoke && existsSync(join(root, 'package.json'))) {
        withdrawnAfterLink = true
        return []
      }
      return [{ name, versions: [{ version, publishTimestamp: 1, source: { type: 'npm' } }] }]
    },
    downloadArtifact: async () => ({ bytes: await readFile(join(dshHome, 'package.tgz')) })
  }), session.signal)
  async function prepare(dependencies = {}) {
    const pkg = join(dshHome, 'package')
    await mkdir(pkg, { recursive: true })
    await writeFile(join(pkg, 'package.json'), JSON.stringify({ name, version, dsh: { bundle: { patch: 'cordis.patch.yml' } },
      dependencies, scripts: { postinstall: 'node postinstall.cjs' } }))
    await writeFile(join(pkg, 'postinstall.cjs'), 'require("node:fs").writeFileSync(' + JSON.stringify(marker) + ',"bad")')
    await writeFile(join(pkg, 'cordis.patch.yml'), '[]\n')
    await writeFile(join(pkg, 'asset.txt'), version)
    await create({ gzip: true, cwd: dshHome, file: join(dshHome, 'package.tgz') }, ['package'])
    await service.list()
  }
  try {
    await mkdir(profile, { recursive: true })
    await writeFile(join(profile, 'package.json'), JSON.stringify({ name: 'dsh-profile-desktop', private: true,
      dependencies: {}, dsh: { profile: { bundles: [] } } }))
    await prepare()
    await expect(service.install(name, version)).rejects.toThrow()
    expect(withdrawnAfterLink).toBe(true)
    expect((await resolveEnabledGenerations(dshHome)).has(name)).toBe(false)
    expect(await installedPluginVersion(dshHome, 'desktop', name)).toBeUndefined()
    revoke = false
    await service.list()
    expect(await service.install(name, version)).toMatchObject({ name, version, restartRequired: false })
    expect(await installedPluginVersion(dshHome, 'desktop', name)).toBe(version)
    expect(await readFile(join(root, 'asset.txt'), 'utf8')).toBe(version)
    const bundles = async () => JSON.parse(await readFile(join(profile, 'package.json'), 'utf8')).dsh.profile.bundles
    expect(await bundles()).not.toContain(name)
    expect(await service.list()).toMatchObject([{ name, installedVersion: version, restartRequired: false }])
    await expect(service.install(name, version)).rejects.toThrow()
    version = '1.1.0'
    await prepare({ 'missing-intranet-fixture-only': '99.0.0' })
    await expect(service.install(name, version)).rejects.toThrow()
    expect((await resolveEnabledGenerations(dshHome)).get(name)?.version).toBe('1.0.0')
    await prepare()
    expect(await service.install(name, version)).toEqual({ name, version, restartRequired: true })
    expect(await service.list()).toMatchObject([{ installedVersion: '1.0.0', pendingVersion: version, restartRequired: true }])
    expect(await readFile(join(root, 'asset.txt'), 'utf8')).toBe('1.0.0')
    await prepareGenerationsForLaunch(dshHome, () => {}, 'desktop')
    expect(await bundles()).toContain(name)
    expect(await readFile(join(root, 'asset.txt'), 'utf8')).toBe(version)
    expect(await service.list()).toMatchObject([{ installedVersion: version, restartRequired: false }])
    expect(existsSync(marker)).toBe(false)
    expect(existsSync(join(dshHome, 'profiles', 'web'))).toBe(false)
  } finally {
    service.close()
    await rm(dshHome, { recursive: true, force: true })
  }
}, 90000)
