// @vitest-environment jsdom
import { readFileSync } from 'node:fs'
import { act, createElement as h } from 'react'
import * as React from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const source = readFileSync('packages/dsh-desktop-client-ui/client.js', 'utf8')
const sample = {
  available: true, weeklySessions: 2, years: [{ year: 2024, sessions: 2 }, { year: 2023, sessions: 1 }],
  days: [{ key: '2024-02-28', sessions: 2, tokens: 160 }, { key: '2024-02-29', sessions: 1, tokens: null, incomplete: true },
    { key: '2023-12-31', sessions: 1, tokens: 0 }]
}
const response = (data = sample) => ({ ok: true, json: async () => data })
const find = selector => document.querySelector(selector)
const click = selector => act(async () => find(selector).click())
let root, Frame, change, request, off, labels
const show = (hero = true) => act(async () => root.render(h(Frame, { hero, t: labels }, h('textarea'))))

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date(2024, 1, 29, 12))
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  localStorage.clear()
  request = vi.fn(async () => response())
  vi.stubGlobal('fetch', request)
  off = vi.fn()
  const messages = {}
  window.dshDesktop = { onIntranetChange: fn => { change = fn; return off }, getIntranetLabel: async () => 'demo' }
  window.__ModuleLoader__ = { load: ({ factory }) => factory(id => id === 'react' ? React : {}).apply({
    effect: fn => fn(), theme: { overrideTokens() {} }, get() {},
    locale: { register: (ns, dict) => { messages[ns] = dict }, bind: ns => (key, params) =>
      messages[ns].zh[key].replace(/\{(\w+)\}/g, (_, name) => params[name]) },
    slots: { inject: (_, fn) => fn(), register: (config, component) => {
      if (config.name === 'conversation.hero.frame') { Frame = component; labels = config.inject().t }
    } }
  }) }
  Frame = undefined
  new Function('window', source)(window)
  expect(Frame).toBeTypeOf('function')
  root = createRoot(document.body.appendChild(document.createElement('div')))
})
afterEach(async () => {
  if (root) await act(async () => root.unmount())
  document.body.replaceChildren()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  delete window.dshDesktop
  delete window.__ModuleLoader__
})

it('renders only on the standalone hero without replacing the composer, remembers expansion and supports keyboard navigation', async () => {
  await show(false)
  const input = find('textarea')
  expect(request).not.toHaveBeenCalled()
  await show()
  expect(request).toHaveBeenCalledWith('/api/desktop/activity', expect.objectContaining({ cache: 'no-store' }))
  expect(document.body.textContent).toContain('2 个会话')
  expect(find('[data-day]')).toBeNull()
  await click('[aria-expanded]')
  expect(document.querySelectorAll('[data-day]')).toHaveLength(366)
  expect(document.body.textContent).toContain('全年 2 个会话')
  expect(document.body.textContent).toContain('活跃 2 天')
  expect(document.body.textContent).toContain('周一')
  const leap = find('[data-day="2024-02-29"]')
  expect(leap.getAttribute('aria-label')).toContain('未知')
  expect(find('[data-day="2024-03-01"]').disabled).toBe(true)
  await act(async () => {
    leap.focus()
    leap.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
  })
  expect(document.activeElement.dataset.day).toBe('2024-02-28')
  expect(document.body.textContent).toContain('160')
  await click('[data-metric="tokens"]')
  expect(find('[data-day="2024-02-29"]').dataset.level).toBe('unknown')
  await act(async () => { find('select').value = '2023'; find('select').dispatchEvent(new Event('change', { bubbles: true })) })
  expect(find('[data-day="2023-12-31"]').getAttribute('aria-label')).toContain('0 Token')
  expect(document.querySelectorAll('[data-day]')).toHaveLength(365)
  await show(false)
  expect(off).toHaveBeenCalledOnce()
  await show()
  expect(find('[data-day]')).toBeTruthy()
  expect(find('textarea')).toBe(input)
})

it('drops old responses, clears on grant change and retries when the model route becomes ready', async () => {
  let finish
  request.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  await show()
  expect(find('textarea')).toBeTruthy()
  await act(async () => change())
  expect(request.mock.calls[0][1].signal.aborted).toBe(true)
  await act(async () => finish(response({ ...sample, weeklySessions: 999 })))
  expect(document.body.textContent).not.toContain('999')
  request.mockResolvedValueOnce(response({ available: false }))
  await act(async () => change())
  expect(find('[aria-expanded]')).toBeNull()
  await act(async () => vi.advanceTimersByTimeAsync(4000))
  expect(find('[aria-expanded]')).toBeTruthy()
})

it('supports explicit recovery and refreshes at local midnight', async () => {
  request.mockRejectedValueOnce(new Error('sensitive-text'))
  await show()
  expect(document.body.textContent).not.toContain('sensitive-text')
  await click('button')
  expect(find('[aria-expanded]')).toBeTruthy()
  await act(async () => vi.advanceTimersByTimeAsync(12 * 3600000 + 1000))
  expect(request).toHaveBeenCalledTimes(3)
})

it('removes visible activity when changing identity and cancels in-flight refresh on unmount', async () => {
  await show()
  expect(document.body.textContent).toContain('2 个会话')
  request.mockImplementationOnce(() => new Promise(() => {}))
  await act(async () => change())
  expect(document.body.textContent).not.toContain('2 个会话')
  await show(false)
  expect(request.mock.calls.at(-1)[1].signal.aborted).toBe(true)
  expect(off).toHaveBeenCalledOnce()
})

it('hides the token switch without reliable samples and marks partial history', async () => {
  request.mockResolvedValueOnce(response({ ...sample, partial: true, days: [sample.days[1]] }))
  await show()
  await click('[aria-expanded]')
  expect(find('[data-metric="tokens"]')).toBeNull()
  expect(document.body.textContent).toContain('仅显示可读取的记录')
})
