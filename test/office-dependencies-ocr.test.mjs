import { readFile } from 'node:fs/promises'
import { expect, it } from 'vitest'

it('locks the offline ONNX dependency closure for every bundled Python target', async () => {
  const lock = JSON.parse(await readFile(new URL('../scripts/office-runtime/lock.json', import.meta.url), 'utf8'))
  // humanfriendly also requires pyreadline3 on Windows, and sympy needs mpmath.
  for (const name of ['coloredlogs', 'flatbuffers', 'packaging', 'protobuf', 'sympy', 'humanfriendly', 'pyreadline3', 'mpmath']) {
    const version = lock.pythonPackages[name]
    expect(version, name).toMatch(/^\d+(\.\d+)+$/)
    const matching = lock.wheels.filter(({ url }) => new URL(url).pathname.split('/').pop().startsWith(name + '-'))
    expect(matching, name).toHaveLength(1)
    const [{ url, sha256 }] = matching
    const wheel = new URL(url)
    expect(wheel.origin).toBe('https://files.pythonhosted.org')
    const tag = ['coloredlogs', 'humanfriendly'].includes(name) ? 'py2.py3' : 'py3'
    expect(wheel.pathname.split('/').pop()).toBe(name + '-' + version + '-' + tag + '-none-any.whl')
    expect(sha256).toMatch(/^[a-f0-9]{64}$/)
  }
})
