// @vitest-environment jsdom
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { BOOT_COVER_ID, mountBootCover } from '../src/preload/boot-cover'

it('keeps the supplied icon bytes in a static standalone SVG', () => {
  const svg = new DOMParser().parseFromString(readFileSync('build/cssrc-logo.svg', 'utf8'), 'image/svg+xml')
  expect(svg.documentElement.getAttribute('viewBox')).toBe('0 0 64 64')
  expect(Array.from(svg.querySelectorAll('*'), node => node.localName)).toEqual(['svg', 'image'])
  const href = svg.querySelector('image')!.getAttribute('href')!
  const prefix = 'data:image/x-icon;base64,'
  expect(href.startsWith(prefix)).toBe(true)
  expect(createHash('sha256').update(Buffer.from(href.slice(prefix.length), 'base64')).digest('hex'))
    .toBe('8bd763f4e8893db983515640d009fdc3daa35bafaa1dfb99ab061c83b9650d5f')
})

it('keeps one animation and the same accessible bottom signature through shell handoff', () => {
  const splash = new DOMParser().parseFromString(readFileSync('build/splash.html', 'utf8'), 'text/html')
  const signature = splash.querySelector('.brand')!
  expect(signature?.getAttribute('role')).toBe('img')
  expect(signature.getAttribute('aria-label')).toBe('DSH × CSSRC')
  expect(Array.from(signature.querySelectorAll('img'), image => image.getAttribute('src')))
    .toEqual(['logo-light.png', 'cssrc-logo.svg'])
  expect(splash.querySelectorAll('img[src="startup-whale.gif"]')).toHaveLength(1)
  const cover = mountBootCover('dsh-desktop://harness/', { document, locale: 'zh' })!
  try {
    const shadow = document.getElementById(BOOT_COVER_ID)!.shadowRoot!
    const sizes = (root: Element) => Array.from(root.querySelectorAll('img'), image => [image.width, image.height])
    expect(sizes(shadow.querySelector('.brand')!)).toEqual(sizes(signature))
    const styles = (root: Document | ShadowRoot) => root.querySelector('style')!.textContent!
      .split('\n').map(line => line.trim()).filter(line => line.startsWith('.brand') || line.startsWith('@media'))
    expect(styles(splash)).toEqual(styles(shadow))
    expect(styles(splash).join(' ')).toMatch(/max-height: \d+px.*\.brand \{ display: none;/)
    expect(styles(splash).join(' ')).toContain('max-width:')
  } finally {
    cover.dispose()
  }
})
