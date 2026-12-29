import { expect, it, vi } from 'vitest'
import { DesktopHostProcess } from '../../src/main/shell/backend/host-process'
import type { EnterpriseModelRouteMessage } from '../../src/shared/intranet-model-route'

it('only attaches on live authenticated Linux hosts and drops old senders on failure', () => {
  const notify = { type: 'enterprise-model-route', revision: 1, route: null } as const
  let publish: (message: EnterpriseModelRouteMessage) => void = () => {}
  const release = vi.fn()
  const attach = vi.fn((callback: typeof publish) => {
    publish = callback
    callback(notify)
    return release
  })
  const host = new DesktopHostProcess({ profile: 'desktop' } as ConstructorParameters<typeof DesktopHostProcess>[0])
  const child = { connected: true, send: vi.fn() }
  Object.assign(host, { child })
  host.attachEnterprise('linux', attach)
  expect(attach).not.toHaveBeenCalled()
  Object.assign(host, { ready: true })
  host.attachEnterprise('win32', attach)
  expect(attach).not.toHaveBeenCalled()
  host.attachEnterprise('linux', attach)
  host.attachEnterprise('linux', attach)
  expect(child.send).toHaveBeenCalledOnce()
  Object.assign(host, { stopping: true })
  publish(notify)
  expect(child.send).toHaveBeenCalledOnce()
  host.detachEnterprise()
  host.detachEnterprise()
  expect(release).toHaveBeenCalledOnce()
  Object.assign(host, { stopping: false })
  publish(notify)
  expect(child.send).toHaveBeenCalledOnce()
})

it('handles late IPC errors after restart and releases the failed host even before exit', () => {
  type Send = (error: Error | null) => void
  function open() {
    let onError: Send = () => {}
    const child = { connected: true, send: (_route: unknown, callback: Send) => { onError = callback } }
    const host = new DesktopHostProcess({ profile: 'desktop' } as ConstructorParameters<typeof DesktopHostProcess>[0])
    const release = vi.fn()
    Object.assign(host, { ready: true, readyReject: () => {}, child })
    host.attachEnterprise('linux', publish => {
      publish({ type: 'enterprise-model-route', revision: 1, route: null })
      return release
    })
    return { host, release, fail: () => onError(new Error('channel closed')) }
  }
  const old = open()
  old.host.detachEnterprise()
  const next = open()
  old.fail()
  expect(old.release).toHaveBeenCalledOnce()
  expect(next.release).not.toHaveBeenCalled()
  Reflect.get(next.host, 'fail').call(next.host, new Error('disconnect'))
  next.fail()
  expect(next.release).toHaveBeenCalledOnce()
})
