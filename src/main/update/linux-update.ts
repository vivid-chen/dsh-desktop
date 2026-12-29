import { createHash, randomUUID } from 'node:crypto'
import { createReadStream, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { lstat } from 'node:fs/promises'
import { basename, isAbsolute, join } from 'node:path'

export function automaticChecks(userData: string, enabled?: boolean): boolean {
  const path = join(userData, 'update-auto-check.json')
  if (enabled === undefined) {
    try { return JSON.parse(readFileSync(path, 'utf8')) !== false }
    catch { return true } // No preference in older profiles.
  }
  const temp = path + '.' + randomUUID()
  try {
    writeFileSync(temp, JSON.stringify(enabled), { flag: 'wx', mode: 0o600 })
    renameSync(temp, path)
    return enabled
  } finally {
    rmSync(temp, { force: true })
  }
}

// The user can wait days before opening the installer. Recheck the exact file
// accepted by electron-updater, without loading a full deb into memory.
export async function validDeb(path: string, files: ReadonlyArray<{ url: string; sha512: string }>): Promise<boolean> {
  if (!isAbsolute(path) || !path.endsWith('.deb')) return false
  const expected = files.find(file => file.url === basename(path))?.sha512
  if (!expected) return false
  try {
    const before = await lstat(path)
    if (!before.isFile()) return false
    const hash = createHash('sha512')
    for await (const chunk of createReadStream(path)) hash.update(chunk)
    const after = await lstat(path)
    return after.isFile() && after.ino === before.ino && after.ctimeMs === before.ctimeMs &&
      hash.digest('base64') === expected
  } catch {
    return false
  }
}
