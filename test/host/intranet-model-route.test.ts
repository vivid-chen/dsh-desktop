import { expect, it, vi } from 'vitest'
import { createIntranetRoutes } from '../../src/host/intranet-model-route'

const route = { port: 35001, grantId: 'a'.repeat(32), modelIds: ['chat'], ticket: 'a'.repeat(43) }
const provider = 'cssrc-enterprise-' + route.grantId
const request = { provider, model: 'chat', baseURL: 'http://127.0.0.1:35001/v1' }
const update = (revision: number, value: unknown = route) => ({ type: 'enterprise-model-route', revision, route: value })

it('keeps the latest route during boot, rotates and rejects stale or edited routes', () => {
  const routes = createIntranetRoutes('linux', 'desktop')
  const drop = vi.fn()
  const publish = vi.fn(() => drop)
  routes.receive(update(1))
  routes.receive(update(3, null))
  routes.receive(update(2))
  routes.connect(publish)
  expect(publish).not.toHaveBeenCalled()
  routes.receive(update(4))
  expect(publish).toHaveBeenCalledOnce()
  expect(JSON.stringify(publish.mock.calls)).not.toContain(route.ticket)
  const headers = new Headers()
  routes.authorize(request, headers)
  expect(headers.get('Authorization') === 'Bearer ' + route.ticket).toBe(true)
  for (const bad of [{ baseURL: 'http://localhost:35001/v1' }, { model: 'unlisted' }, { provider: 'cssrc-enterprise-' + 'b'.repeat(32) }]) {
    expect(() => routes.authorize({ ...request, ...bad }, new Headers())).toThrow()
  }
  const personal = new Headers({ Authorization: 'own' })
  routes.authorize({ ...request, provider: 'own' }, personal)
  expect(personal.get('Authorization')).toBe('own')
  routes.receive(update(5, { ...route, grantId: 'b'.repeat(32) }))
  expect(drop).toHaveBeenCalledOnce()
  expect(() => routes.authorize(request, new Headers())).toThrow()
  routes.receive(update(6, null))
  expect(drop).toHaveBeenCalledTimes(2)
  routes.receive(update(7, { ...route, port: 0 }))
  expect(publish).toHaveBeenCalledTimes(2)
  routes.receive(update(8))
  routes.close()
  routes.receive(update(9))
  expect(drop).toHaveBeenCalledTimes(3)
  expect(publish).toHaveBeenCalledTimes(3)
  expect(() => routes.authorize(request, new Headers())).toThrow()
})

it('denies collisions and does nothing on Windows or in safe mode', () => {
  for (const [platform, profile] of [['linux', 'desktop-safe-mode'], ['win32', 'desktop']] as const) {
    const routes = createIntranetRoutes(platform, profile)
    const publish = vi.fn()
    routes.connect(publish)
    routes.receive(update(1))
    expect(publish).not.toHaveBeenCalled()
  }
  const routes = createIntranetRoutes('linux', 'desktop')
  routes.connect(() => { throw new Error('conflict') })
  routes.receive(update(1))
  expect(() => routes.authorize(request, new Headers())).toThrow()
})
