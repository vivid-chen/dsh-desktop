// @vitest-environment jsdom
import { readFileSync } from 'node:fs'
import { expect, it, vi } from 'vitest'

const first = { spaceId: '1', heading: '', title: '<img src=x>', page: 2, lineStart: 4, lineEnd: 8, text: '位移增大。' }
const second = { ...first, title: '复测', text: '未观察到位移增大。' }
const single = vi.fn(async () => first)
const compare = vi.fn(async () => ({ sections: [first, second] }))
const api = {
  selection: async () => ({ ids: null }),
  listSpaces: async () => ({ spaces: [{ spaceId: '1', name: '试验' }], page: 1, total: 1, pageSize: 20 }),
  choose: async () => {},
  search: async () => ({ hits: [first, second].map(h => ({ ...h, preview: h.text })), revision: 9 }),
  readSection: single, compare
}

it('matches locally, verifies again on every submit and clears the entire view on lost access', async () => {
  const source = readFileSync('build/knowledge.html','utf8')
  document.documentElement.innerHTML = source
  const el = (selector: string) => document.querySelector<HTMLElement>(selector)!
  const dialog = document.querySelector('dialog')!
  dialog.close = () => {}
  Object.assign(window, { dshKnowledge: api })
  try {
    new Function(el('script').textContent!)()
    await vi.waitFor(() => expect(el('#spaces input')).toBeTruthy())
    el('#spaces input').click()
    const query = document.querySelector<HTMLInputElement>('input#query')!
    query.value = '工况'
    query.dispatchEvent(new Event('input'))
    el('#submit').click()
    await vi.waitFor(() => expect(el('.actions input')).toBeTruthy())
    expect(el('#results img')).toBeNull()
    el('.actions input').click()
    el('.review-bar button').click()
    await vi.waitFor(() => expect(el('.quote')).toBeTruthy())
    expect(single).toHaveBeenCalledWith(9,0)
    el('.quote button[type=button]').click()
    await vi.waitFor(() => expect(el('.actions input')).toBeTruthy())
    document.querySelectorAll<HTMLInputElement>('.actions input').forEach(box => box.click())
    el('.review-bar button').click()
    await vi.waitFor(() => expect(el('.quote')).toBeTruthy())
    const field = document.querySelector('textarea')!
    field.value = '位移增大'
    field.dispatchEvent(new Event('input'))
    expect(el('article')).toBeNull()
    el('.quote button').click()
    await vi.waitFor(() => expect(document.querySelectorAll('mark')).toHaveLength(2))
    expect(el('.caution').textContent).toContain('否定词')
    expect(compare.mock.calls).toEqual([[9,[0,1]],[9,[0,1]]])
    compare.mockRejectedValueOnce(Error('restricted detail'))
    el('.quote button').click()
    await vi.waitFor(() => expect(el('#notice.warn')).toBeTruthy())
    expect(el('#results').textContent).toBe('')
    expect(el('#notice').textContent).not.toContain('restricted detail')
    expect(el('.quote')).toBeNull()
  } finally {
    Reflect.deleteProperty(window, 'dshKnowledge')
    document.documentElement.replaceChildren()
  }
})
