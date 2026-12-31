import { EventEmitter } from 'node:events'
import { Context } from '@deepseek-ai/cordis'
import { expect, it, vi } from 'vitest'
import { createIntranetRoutes } from '../src/host/intranet-model-route'
import { installEnterpriseModels } from '../src/host/upstream-api'

it('mounts the local activity route from the enterprise model plugin and follows grant revocation', async () => {
  const ctx = new Context()
  const routes = createIntranetRoutes('linux', 'desktop')
  const register = vi.fn(() => () => {})
  const listSessions = vi.fn(async () => [])
  ctx.provide('agentDefaultModel', { desktopSessionOnlyVersion: 1 })
  ctx.provide('llm', { listProviders: () => [] })
  ctx.provide('piAiProviders', { register: () => () => {} })
  ctx.provide('webServer', { register })
  ctx.provide('sessionQuery', { listSessions })
  try {
    await installEnterpriseModels(ctx, routes)
    await vi.waitFor(() => expect(register).toHaveBeenCalledOnce())
    const [entry] = register.mock.calls[0]
    expect(entry).toMatchObject({ path: '/api/desktop/activity', auth: 'required' })
    async function read(kind) {
      const response = Object.assign(new EventEmitter(), { statusCode: 200, setHeader() {}, end: vi.fn() })
      await entry.handler({ method: 'GET' }, response, { principal: { kind }, signal: new AbortController().signal })
      return response.statusCode === 200 ? JSON.parse(response.end.mock.calls[0][0]).available : response.statusCode
    }
    expect(await read('owner')).toBe(false)
    routes.receive({ type: 'enterprise-model-route', revision: 1,
      route: { port: 35001, grantId: 'f'.repeat(32), modelIds: ['chat'], ticket: 'a'.repeat(43) } })
    expect(await read('guest')).toBe(403)
    expect(await read('owner')).toBe(true)
    routes.close()
    expect(await read('owner')).toBe(false)
    expect(listSessions).toHaveBeenCalledOnce()
  } finally {
    await ctx.fiber.dispose()
  }
})
