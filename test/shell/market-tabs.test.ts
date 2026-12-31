// @vitest-environment jsdom
import { readFileSync } from 'node:fs'
import { expect, it, vi } from 'vitest'

it('keeps skills usable during plugin loading and only checks the intranet on request', async () => {
  const page = readFileSync('build/market.html','utf8')
  document.documentElement.innerHTML = page
  const el = (selector: string) => {
    const node = document.querySelector<HTMLElement>(selector)
    if (!node) throw Error(selector)
    return node
  }
  const checkKnowledge = vi.fn(async () => { throw Error('private') })
  let finish = () => {}
  const list = () => new Promise(resolve => {
    finish = () => resolve([{name:'p',title:'one',version:'1',description:'<img>',installedVersion:'1'},
      {name:'q',title:'two',version:'2',description:'ok'}])
  })
  const skills = async () => [{ name:'enterprise-secretary', title:'Secretary', description:'Help', example:'核对任务书' }]
  vi.stubGlobal('dshMarket', { list, skills, checkKnowledge })
  vi.stubGlobal('scrollTo', vi.fn())
  try {
    new Function(el('script').textContent || '')()
    el('#tab2').click()
    finish()
    await vi.waitFor(() => expect(el('article .example').textContent).toBe('核对任务书'))
    const input = el('input')
    Object.assign(input, {value:'督办'})
    input.dispatchEvent(new Event('input'))
    expect(el('.example').textContent).toContain('会议纪要')
    el('#tab2').dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowRight'}))
    expect(el('#tab3').getAttribute('aria-selected')).toBe('true')
    expect(checkKnowledge).not.toHaveBeenCalled()
    el('.mcp button').click()
    await vi.waitFor(() => expect(el('.mcp .warn').textContent).not.toContain('private'))
    el('#tab1').click()
    expect(document.querySelectorAll('article')).toHaveLength(1)
    expect(el('#notice').textContent).toBe('')
    expect(document.querySelector('img')).toBeNull()
    el('#tab0').click()
    expect(document.querySelectorAll('article')).toHaveLength(2)
    el('#tab2').click()
    await vi.waitFor(() => expect(el('.example').textContent).toContain('会议纪要'))
  } finally {
    vi.unstubAllGlobals()
    document.body.replaceChildren()
  }
})
