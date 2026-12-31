import { readFile } from 'node:fs/promises'
import { expect, it } from 'vitest'
import { registerBusinessSkills } from '../packages/dsh-desktop-office/lib/business-skills.js'

it('loads all seven offline skills including each template binding from actual resources', async () => {
  const providers = []
  registerBusinessSkills({ skills: { registerProvider(factory) { providers.push(factory()) } } })
  expect(providers).toHaveLength(1)
  const [provider] = providers
  const entries = await provider.list()
  const names = entries.map(item => item.name).sort()
  expect(names).toEqual(['data-viz-gen', 'dataset-health-audit', 'gov-doc-writing', 'meeting-recap',
    'research-writer', 'saas-metrics-coach', 'work-report-writer'])
  for (const candidate of entries) {
    const loaded = await provider.get(candidate)
    expect(candidate.description).toMatch(/可以说“.+”/)
    expect(loaded.content).toMatch(/只问用法.*最少材料.*不执行/)
    if (candidate.name === 'research-writer') expect(loaded.content).toContain('仅检索已授权的本地材料')
    expect(loaded.content.split('## Desktop 文件交付')[0].trim().length, candidate.name).toBeGreaterThan(100)
    expect(loaded.content).toContain('skill(name="office")')
  }
  const catalog = JSON.parse(await readFile(new URL('../packages/dsh-desktop-office/sources/catalog.json', import.meta.url), 'utf8'))
  const linked = catalog.flatMap(item => item.businessSkills ?? [item.businessSkill]).filter(Boolean)
  expect(new Set(linked)).toEqual(new Set(names.filter(name => name !== 'work-report-writer')))
  expect(await provider.get({ name: 'unknown' })).toBeUndefined()
})
