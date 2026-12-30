import { randomUUID } from 'node:crypto'
import { lstatSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { DEFAULT_INTRANET_ORIGIN, readIntranetIdentity, type IntranetIdentity } from '../../../packages/dsh-desktop-intranet-auth/index.mjs'

type Keyring = Pick<Electron.SafeStorage, 'isEncryptionAvailable' | 'encryptString' | 'decryptString'>
  & { getSelectedStorageBackend(): string }
interface RecordData extends IntranetIdentity { key: string, lastActive: number, grantId?: string }

/** A single small encrypted record outside the Harness profile. Never start a fallback keyring. */
export function intranetStorage(userData: string, ring: Keyring) {
  const path = join(userData, 'intranet-account.agent.lan.v1')
  const available = () => ring.isEncryptionAvailable() &&
    ['gnome_libsecret', 'kwallet', 'kwallet5', 'kwallet6'].includes(ring.getSelectedStorageBackend())

  function remove() {
    try { rmSync(path, { force: true }); return true }
    catch { return false }
  }

  function read(): RecordData | undefined {
    try {
      const file = lstatSync(path)
      if (!file.isFile() || file.size > 16384 || !available()) return
      const data: unknown = JSON.parse(ring.decryptString(readFileSync(path)))
      if (data && typeof data === 'object' && 'origin' in data && data.origin === DEFAULT_INTRANET_ORIGIN &&
        'key' in data && typeof data.key === 'string' && /^[a-zA-Z0-9._~+/-]+=*$/.test(data.key) &&
        'lastActive' in data && typeof data.lastActive === 'number' && Number.isSafeInteger(data.lastActive) &&
        data.lastActive >= 0) return {
          key: data.key, lastActive: data.lastActive, ...readIntranetIdentity(data),
          grantId: 'grantId' in data && typeof data.grantId === 'string' && /^[a-f0-9]{32}$/.test(data.grantId) ? data.grantId : undefined
        }
    } catch {
      // Missing file, damaged cache or locked keyring: do not interrupt startup.
    }
  }

  function write(record: RecordData) {
    const temp = path + '.' + randomUUID()
    try {
      if (!available()) return false
      const sealed = ring.encryptString(JSON.stringify({ origin: DEFAULT_INTRANET_ORIGIN, ...record }))
      writeFileSync(temp, sealed, { mode: 0o600, flag: 'wx', flush: true })
      renameSync(temp, path)
      return true
    } catch {
      try { rmSync(temp, { force: true }) } catch { /* Only encrypted bytes may remain. */ }
      return false
    }
  }
  return { read, write, remove }
}
