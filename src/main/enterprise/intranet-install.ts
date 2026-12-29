import { spawn, type SpawnOptions } from 'node:child_process'
import { mkdtemp, realpath, rm, stat, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join, sep } from 'node:path'
import { list } from 'tar'
import { createGenerationPackageBackend } from 'dsh-desktop-market-installer/generations/package-backend'
import { resolveEnabledGenerations } from 'dsh-desktop-market-installer/generations/registry'
import { installedPluginVersion } from '../shell/plugin-maintenance'

export interface MarketRuntime {
  dshHome: string
  nodeExecutablePath: string
  pnpmEntryPath: string
  dshEntryPath?: string
}

const profile = 'desktop'

function backend(runtime: MarketRuntime, home?: string) {
  return createGenerationPackageBackend({
    ...runtime, profile,
    environment: {
      PATH: dirname(runtime.nodeExecutablePath), SystemRoot: process.env.SystemRoot,
      HOME: home, USERPROFILE: home, APPDATA: home, LOCALAPPDATA: home, XDG_CONFIG_HOME: home,
      TEMP: home, TMP: home, TMPDIR: home, GIT_ALLOW_PROTOCOL: '',
      npm_config_userconfig: home && join(home, 'empty.npmrc'), npm_config_offline: 'true',
      npm_config_ignore_scripts: 'true', npm_config_registry: 'http://127.0.0.1:1/'
    },
    fetchImpl: async () => { throw new Error('Offline installation only') },
    spawnProcess(executable: string, args: string[], options: SpawnOptions) {
      // Only the generation backend's private copy or its second peer pass is accepted.
      const i = args.indexOf(runtime.pnpmEntryPath)
      if (!home || executable !== runtime.nodeExecutablePath || i < 0 ||
          !(args[i + 1] === 'add' && /^file:source\/[a-f0-9]{64}\.tgz$/.test(args[i + 2] ?? '') ||
            args[i + 1] === 'install' && args[i + 2] === '--no-frozen-lockfile')) throw new Error()
      return spawn(executable, [...args, '--offline', '--ignore-scripts', '--ignore-pnpmfile',
        '--config.manage-package-manager-versions=false', '--config.update-notifier=false'], { ...options, shell: false })
    }
  })
}

function publicVersion(version?: string) {
  return version && /^[a-zA-Z0-9][\w.+-]{0,127}$/.test(version) ? version : undefined
}

export async function readInstalled(runtime: MarketRuntime, names: string[]) {
  const { packages } = await backend(runtime).readRestartStatus()
  const desired = await resolveEnabledGenerations(runtime.dshHome)
  const status = new Map<string, { installedVersion?: string, pendingVersion?: string, restartRequired: boolean }>()
  for (const name of new Set(names)) {
    const installedVersion = publicVersion(await installedPluginVersion(runtime.dshHome, profile, name))
    const restartRequired = packages.includes(name)
    const pendingVersion = restartRequired ? publicVersion(desired.get(name)?.version) : undefined
    status.set(name, { installedVersion, pendingVersion, restartRequired })
  }
  return status
}

// Never give pnpm a remotely addressed, local path or git dependency, even in offline mode.
async function inspect(file: string, name: string, version: string) {
  const paths = new Set<string>()
  const chunks: Buffer[] = []
  let size = 0
  let invalid = false
  await list({ file, strict: true, onReadEntry(entry) {
    const path = entry.path.replace(/\/$/, '')
    size += entry.size
    if (paths.has(path) || paths.size >= 2048 || size > 128 * 1024 * 1024 || entry.size > 32 * 1024 * 1024 ||
        !['Directory', 'File', 'OldFile'].includes(entry.type) || /[\\:]/.test(path) ||
        !/^package(?:\/|$)/.test(path) || path.split('/').some(part => !part || part === '..' || part === '.')) invalid = true
    paths.add(path)
    if (path === 'package/package.json' && entry.size <= 1024 * 1024) {
      entry.on('data', chunk => chunks.push(chunk))
    }
  } })
  if (invalid) throw new Error()
  const pkg = JSON.parse(Buffer.concat(chunks).toString('utf8'))
  const patch = pkg.dsh?.bundle?.patch
  if (pkg.name !== name || pkg.version !== version || typeof patch !== 'string' ||
      !paths.has('package/' + patch.replace(/^\.\//, ''))) throw new Error()
  for (const [constraints, target] of [[pkg.os, 'linux'], [pkg.cpu, 'x64']] as const) {
    if (constraints && (!Array.isArray(constraints) || constraints.includes('!' + target) ||
        (constraints.some(value => !value.startsWith('!')) && !constraints.includes(target)))) throw new Error()
  }
  for (const group of [pkg.dependencies, pkg.optionalDependencies, pkg.peerDependencies]) {
    for (const spec of Object.values(group ?? {})) {
      if (typeof spec !== 'string' || /[\\/:]/.test(spec) || spec.startsWith('.')) throw new Error()
    }
  }
  return patch
}

export async function installArchive(runtime: MarketRuntime, name: string, version: string, bytes: Uint8Array,
  signal: AbortSignal, confirm: () => Promise<void>) {
  signal.throwIfAborted()
  const home = await mkdtemp(join(tmpdir(), 'intranet-package-'))
  try {
    const path = join(home, 'plugin.tgz')
    await writeFile(path, bytes, { mode: 0o600, flag: 'wx', signal })
    const patch = await inspect(path, name, version)
    signal.throwIfAborted()
    const result = await backend(runtime, home).install({
      kind: 'tarball', path, spec: path, expectedName: name, expectedVersion: version, autoInstallPeers: false, signal
    })
    try {
      signal.throwIfAborted()
      if (result?.packageResult.exitCode !== 0 || result.bundle !== name || !result.bundleDirectory ||
          !result.rollback || !result.commit) throw new Error()
      const root = await realpath(result.bundleDirectory)
      const target = await realpath(join(root, patch))
      if (!target.startsWith(root + sep) || !(await stat(target)).isFile()) throw new Error()
      await confirm()
      signal.throwIfAborted()
      result.commit()
      return { name, version, restartRequired: !!result.restartRequired }
    } catch (error) {
      await result?.rollback?.()
      throw error
    }
  } finally {
    await rm(home, { recursive: true, force: true, maxRetries: 3 })
  }
}
