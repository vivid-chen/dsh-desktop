import { mkdtemp, mkdir, rename, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Context } from '@deepseek-ai/cordis'
import SkillRegistry, { renderSkillContent } from '@deepseek-ai/dsh-skill'
import * as desktopOffice from '../packages/dsh-desktop-office/index.js'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { registerBusinessSkills } from '../packages/dsh-desktop-office/lib/business-skills.js'
import { registerEnterpriseSkills } from '../packages/dsh-desktop-office/lib/enterprise-skills.js'

const consolidate = 'enterprise-consolidate'
const monthly = 'enterprise-monthly-report'
let ctx, root
async function fixture(name, script) {
  await mkdir(join(root, name, 'scripts'), { recursive: true })
  await writeFile(join(root, name, 'scripts', script), '# synthetic script')
  await writeFile(join(root, name, 'SKILL.md'), '---\nname: ' + name + '\n---\nInitial')
}
beforeEach(async () => {
  root = await mkdtemp(join(tmpdir(), 'dsh-employee-'))
  ctx = new Context()
  await ctx.plugin(SkillRegistry, {})
  registerBusinessSkills(ctx)
  await fixture(consolidate, 'consolidate.py')
  await fixture(monthly, 'monthly.py')
})
afterEach(async () => {
  await ctx.fiber.dispose()
  await rm(root, { recursive: true, force: true })
})

it('L01 exposes two labeled user and model entries alongside all seven builtins and loads bodies on demand', async () => {
  await fixture('unlisted', 'unknown.py')
  const dispose = registerEnterpriseSkills(ctx, root)
  const rows = await ctx.skills.list()
  expect(rows).toHaveLength(9)
  expect(new Set(rows.map(row => row.name)).size).toBe(9)
  for (const [name, displayName] of [[consolidate, '企业多文档汇总'], [monthly, '企业月报生成']]) {
    const row = rows.find(item => item.name === name)
    expect(row).toMatchObject({ name, displayName, invocation: { modelInvocable: true, userInvocable: true } })
    expect(row).not.toHaveProperty('content')
    await writeFile(join(root, name, 'SKILL.md'), '---\r\nname: ' + name + '\r\n---\r\nUpdated')
    const loaded = await ctx.skills.get(name)
    expect(loaded.content).toBe('Updated')
    expect(renderSkillContent(loaded)).toContain(join(root, name))
  }
  expect(await ctx.skills.get('unlisted')).toBeUndefined()
  await dispose()
  expect(await ctx.skills.list()).toHaveLength(7)
})

it('S31 lists template and finance workflows with ledger and retains OCR independently', async () => {
  for (const file of ['sources.py', 'evidence.py']) await fixture('enterprise-literature', file)
  for (const file of ['secretary.py', 'ledger.py']) await fixture('enterprise-secretary', file)
  for (const name of ['templates', 'finance']) await fixture('enterprise-' + name, name + '.py')
  await fixture('enterprise-ocr', 'scan.py')
  registerEnterpriseSkills(ctx, root)
  expect((await ctx.skills.get('enterprise-templates')).description).toContain('单位模板')
  expect((await ctx.skills.get('enterprise-finance')).description).toContain('报销')
  await rm(join(root, 'enterprise-secretary/scripts/ledger.py'))
  for (const name of ['enterprise-templates', 'enterprise-finance']) expect(await ctx.skills.get(name)).toBeUndefined()
  expect((await ctx.skills.get('enterprise-ocr')).description).toContain('风险清单')
})

it('S28 keeps office drafting and filing independently available with their required readers', async () => {
  for (const file of ['sources.py', 'evidence.py']) await fixture('enterprise-literature', file)
  for (const file of ['secretary.py', 'ledger.py']) await fixture('enterprise-secretary', file)
  await fixture('enterprise-archive', 'archive.py')
  await fixture('enterprise-official', 'official.py')
  registerEnterpriseSkills(ctx, root)
  expect((await ctx.skills.get('enterprise-archive')).description).toContain('跨文档')
  expect((await ctx.skills.get('enterprise-official')).description).toContain('公文')
  await rm(join(root, 'enterprise-secretary/scripts/ledger.py'))
  expect(await ctx.skills.get('enterprise-archive')).toBeUndefined()
  expect(await ctx.skills.get('enterprise-official')).toBeTruthy()
})

it('S25 offers both writing skills only with trusted readers', async () => {
  for (const file of ['sources.py', 'evidence.py']) await fixture('enterprise-literature', file)
  const cases = [['enterprise-tech-report', 'tech.py'], ['enterprise-ip', 'ip.py']]
  for (const [name, script] of cases) await fixture(name, script)
  registerEnterpriseSkills(ctx, root)
  for (const [name] of cases) expect((await ctx.skills.get(name)).description).toContain('可以说')
  await rm(join(root, 'enterprise-literature/scripts/sources.py'))
  for (const [name] of cases) expect(await ctx.skills.get(name)).toBeUndefined()
})

it('S20R only offers project acceptance checks with the trusted ledger and source reader', async () => {
  const name = 'enterprise-secretary'
  for (const file of ['sources.py', 'evidence.py']) await fixture('enterprise-literature', file)
  for (const file of ['secretary.py', 'ledger.py']) await fixture(name, file)
  registerEnterpriseSkills(ctx, root)
  expect((await ctx.skills.get(name)).displayName).toContain('科研秘书')
  await rm(join(root, name, 'scripts/ledger.py'))
  expect(await ctx.skills.get(name)).toBeUndefined()
  expect(await ctx.skills.get(consolidate)).toBeTruthy()
})

it('S17 project requires every local input reader and its slide renderer', async () => {
  for (const file of ['sources.py', 'evidence.py']) await fixture('enterprise-literature', file)
  for (const file of ['report.py', 'analyze.py']) await fixture('enterprise-experiment', file)
  for (const file of ['project.py', 'slides.py']) await fixture('enterprise-project', file)
  const dispose = registerEnterpriseSkills(ctx, root)
  expect(await ctx.skills.get('enterprise-project')).toBeUndefined()
  await dispose()
  await fixture('enterprise-audit', 'audit.py')
  registerEnterpriseSkills(ctx, root)
  expect(await ctx.skills.get('enterprise-project')).toMatchObject({ displayName: '科研项目工作台 · 参考文献与汇报 PPT' })
  await rm(join(root, 'enterprise-project/scripts/slides.py'))
  expect(await ctx.skills.get('enterprise-project')).toBeUndefined()
  expect(await ctx.skills.get('enterprise-audit')).toBeTruthy()
})

it('R05 requires installed evidence resources and leaves ordinary reading available without OCR', async () => {
  for (const file of ['sources.py', 'evidence.py']) await fixture('enterprise-literature', file)
  await fixture('enterprise-ocr', 'scan.py')
  await fixture('enterprise-audit', 'audit.py')
  registerEnterpriseSkills(ctx, root)
  expect(await ctx.skills.get('enterprise-audit')).toMatchObject({ displayName: '论文引用核查助手' })
  expect(await ctx.skills.get('enterprise-ocr')).toMatchObject({ displayName: '离线 OCR 校对' })
  await rm(join(root, 'enterprise-ocr/scripts/scan.py'))
  expect(await ctx.skills.get('enterprise-ocr')).toBeUndefined()
  expect(await ctx.skills.get('enterprise-audit')).toBeTruthy()
  await rm(join(root, 'enterprise-literature/scripts/sources.py'))
  expect(await ctx.skills.get('enterprise-audit')).toBeUndefined()
})

it('R03 removes paper when an evidence dependency goes missing, retaining independent skills', async () => {
  for (const name of ['report', 'analyze']) await fixture('enterprise-experiment', name + '.py')
  for (const name of ['sources', 'evidence']) await fixture('enterprise-literature', name + '.py')
  await fixture('enterprise-paper', 'paper.py')
  registerEnterpriseSkills(ctx, root)
  expect(await ctx.skills.get('enterprise-literature')).toMatchObject({ displayName: '论文阅读与文献对比' })
  expect(await ctx.skills.get('enterprise-paper')).toMatchObject({ displayName: '科研论文写作助手' })
  await rm(join(root, 'enterprise-literature/scripts/sources.py'))
  expect(await ctx.skills.get('enterprise-paper')).toBeUndefined()
  expect(await ctx.skills.get('enterprise-literature')).toBeUndefined()
  expect(await ctx.skills.list()).toHaveLength(10)
})

it('E02 loads experiment analysis only with both installation scripts', async () => {
  const name = 'enterprise-experiment'
  await fixture(name, 'report.py')
  await fixture(name, 'analyze.py')
  registerEnterpriseSkills(ctx, root)
  expect(await ctx.skills.get(name)).toMatchObject({ displayName: '试验数据分析与绘图', content: 'Initial' })
  await rm(join(root, name, 'scripts/analyze.py'))
  expect(await ctx.skills.get(name)).toBeUndefined()
  expect(await ctx.skills.list()).toHaveLength(9)
})

it('D01 keeps review independent of monthly resources and unloads missing scripts', async () => {
  const name = 'enterprise-code-review'
  await fixture(name, 'review.py')
  registerEnterpriseSkills(ctx, root)
  expect(await ctx.skills.list()).toHaveLength(10)
  expect(await ctx.skills.get(name)).toMatchObject({ displayName: '代码审查助手', content: 'Initial' })
  await rm(join(root, consolidate, 'SKILL.md'))
  expect(await ctx.skills.get(name)).toBeTruthy()
  await rm(join(root, name, 'scripts/review.py'))
  expect(await ctx.skills.get(name)).toBeUndefined()
})

it('L01 excludes a broken report without suppressing consolidation or the builtins', async () => {
  await writeFile(join(root, monthly, 'scripts/monthly.py'), '')
  registerEnterpriseSkills(ctx, root)
  expect(await ctx.skills.list()).toHaveLength(8)
  expect(await ctx.skills.get(monthly)).toBeUndefined()
  expect((await ctx.skills.get(consolidate)).content).toBe('Initial')
})

it('L01 invalidates cached discovery when the prerequisite disappears and refuses stale report loads', async () => {
  registerEnterpriseSkills(ctx, root)
  expect(await ctx.skills.list()).toHaveLength(9)
  await rm(join(root, consolidate, 'SKILL.md'))
  expect(await ctx.skills.get(monthly)).toBeUndefined()
  expect(await ctx.skills.list()).toHaveLength(7)
  expect(await ctx.skills.get('work-report-writer')).toBeTruthy()
})

it('L01 ignores untrusted locators, aborts canceled reads and rejects linked script directories', async () => {
  let provider
  registerEnterpriseSkills({ skills: { registerProvider: create => { provider = create({ invalidate: vi.fn() }) } } }, root)
  expect(await provider.get({ name: '../unlisted' })).toBeUndefined()
  expect((await provider.get({ name: monthly, locator: 'bad-path' })).content).toBe('Initial')
  await expect(provider.get({ name: monthly }, { signal: AbortSignal.abort() })).rejects.toMatchObject({ name: 'AbortError' })
  const dir = join(root, consolidate, 'scripts')
  await rename(dir, join(root, 'other'))
  await symlink(join(root, 'other'), dir, process.platform === 'win32' ? 'junction' : 'dir')
  expect(await provider.list()).toEqual([])
})

it('L01 suppresses Python-based enterprise actions when the installation runtime is unavailable', async () => {
  const host = new Context()
  try {
    await host.plugin(SkillRegistry, {})
    await mkdir(join(root, 'templates'))
    await writeFile(join(root, 'templates/catalog.json'), '[]')
    await mkdir(join(root, 'business-skills'))
    for (const name of [monthly, consolidate]) await rename(join(root, name), join(root, 'business-skills', name))
    const plugin = await host.plugin(desktopOffice, { resources: root })
    await plugin.await()
    const rows = await host.skills.list()
    expect(rows).toHaveLength(7)
    expect(rows.some(row => row.name === 'work-report-writer')).toBe(true)
    expect(await host.skills.get(monthly)).toBeUndefined()
  } finally {
    await host.fiber.dispose()
  }
})
