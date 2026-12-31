import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { expect, it, vi } from 'vitest'
import { createMarketActions } from '../../src/main/enterprise/market-actions'
import { listMarketSkills, knowledgeAction } from '../../src/main/enterprise/market-catalog'

it('lists only complete built-in packages with fixed examples, never file content or user-installed skills', async () => {
  const root = await mkdtemp(join(tmpdir(), 'market-catalog-'))
  try {
    for (const name of ['meeting-recap', 'unknown', 'enterprise-audit']) {
      await mkdir(join(root, name))
      await writeFile(join(root, name, 'SKILL.md'), 'private')
    }
    const rows = await listMarketSkills(root)
    expect(rows.map(row => row.name)).toEqual(['meeting-recap'])
    expect(Object.keys(rows[0] ?? {}).sort()).toEqual(['description','example','name','title'])
    expect(JSON.stringify(rows)).not.toMatch(/private|unknown|SKILL\.md/)
    const full = await listMarketSkills(resolve('packages/dsh-desktop-office/business-skills'))
    expect(full.some(row => row.name === 'enterprise-project' && row.example.includes('汇报'))).toBe(true)
    expect(full.every(row => row.title && row.description && row.example)).toBe(true)
  } finally { await rm(root, { recursive: true, force: true }) }
})

it('only probes one page of the current knowledge client and returns no identifiers', async () => {
  const signal = new AbortController().signal
  const listSpaces = vi.fn(async () => ({ total: 1, spaces: [{ id:'private' }] }))
  const open = vi.fn(async () => true)
  await expect(knowledgeAction({ listSpaces }, open, false, signal)).resolves.toBe(true)
  expect(listSpaces).toHaveBeenCalledWith(1, 1, signal)
  expect(open).not.toHaveBeenCalled()
  await expect(knowledgeAction({ listSpaces }, open, true, signal)).resolves.toBe(true)
  expect(open).toHaveBeenCalledTimes(1)
  expect(listSpaces).toHaveBeenCalledTimes(1)
})

it('separates read operations from plugin selections, rejects extra parameters and ignores late results', async () => {
  const owner = new AbortController()
  const service = { signal: owner.signal, install: vi.fn(), list: vi.fn(async () => [{ name:'p', version:'1', title:'P', description:'', restartRequired:false }]) }
  const extra = vi.fn(async () => true)
  const actions = createMarketActions(service, extra)
  for (const name of ['skills','checkKnowledge','openKnowledge']) {
    await expect(actions.invoke(name, 'url')).rejects.toThrow()
  }
  expect(extra).not.toHaveBeenCalled()
  await actions.invoke('list')
  await expect(actions.invoke('skills')).resolves.toBe(true)
  await actions.invoke('install','p','1')
  expect(service.install).toHaveBeenCalledTimes(1)
  const work = actions.invoke('checkKnowledge')
  actions.reset()
  await expect(work).rejects.toThrow()
  owner.abort()
  await expect(actions.invoke('openKnowledge')).rejects.toThrow()
})
