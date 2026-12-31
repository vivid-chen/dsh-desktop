import { expect, it } from 'vitest'
import { docxWorkerEnvironment } from '../packages/dsh-desktop-office/lib/docx-workflow.js'

const worker = (env, platform = 'win32') => docxWorkerEnvironment({ env, platform, versions: { electron: '39' } }, 'pass')
const forwarded = env => Object.fromEntries(Object.entries(env).filter(([, value]) => value !== undefined))

it('exposes only the Windows ACL lock directory and fixed worker data', () => {
  const env = worker({
    sYsTEmROOt: 'C:\\Windows', tMP: 'D:\\科研 用户\\Temp\\', TEMP: 'C:\\other',
    USERPROFILE: 'C:\\private', PATH: 'bin', NODE_OPTIONS: '--inspect', APP_TOKEN: 'secret'
  })
  expect(forwarded(env)).toEqual({
    SystemRoot: 'C:\\Windows', TMP: 'D:\\科研 用户\\Temp',
    ELECTRON_RUN_AS_NODE: '1', DSH_DOCX_LAYOUT_SOURCE: 'pass'
  })
  expect(forwarded(worker({ Temp: 'D:/Scratch' })).TMP).toBe('D:\\Scratch')
  expect(forwarded(worker({ undefined: 'secret' })).TMP).toBeUndefined()
  expect(forwarded(worker({ TMP: '/tmp', TEMP: 'C:\\Temp' }, 'linux')).TMP).toBeUndefined()
})

it('rejects untrusted lock roots before launching the ACL runner', () => {
  for (const TMP of ['\\\\host\\dir', '\\\\?\\C:\\Temp', 'C:relative', 'C:\\', 'C:\\Windows',
    'C:\\foo\\..\\bar', 'C:\\x:stream', 'C:\\evil\0x', 'C:\\foo.\\bar', 'C:\\CON', 'C:\\' + 'x'.repeat(260)]) {
    expect(() => worker({ TMP, SystemRoot: 'C:\\Windows' })).toThrow('temporary directory')
  }
})

it('keeps the full Windows environment within the launch limit', () => {
  expect(() => worker({ TMP: 'C:\\Temp', SystemRoot: 'C:\\' + 'x'.repeat(32760) })).toThrow('environment limit')
})
