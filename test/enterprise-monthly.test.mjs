import { execFile } from 'node:child_process'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { promisify } from 'node:util'
import { Context } from '@deepseek-ai/cordis'
import SkillRegistry from '@deepseek-ai/dsh-skill'
import { expect, it } from 'vitest'
import * as office from '../packages/dsh-desktop-office/index.js'

const resources = resolve('.build/office-runtime')
const python = join(resources, 'primary-runtime/dependencies/python',
  process.platform === 'win32' ? 'python.exe' : 'bin/python3')

it('L01 M01b D01 E02 loads prepared enterprise skills, checks source parity and reopens the resulting files', async () => {
  const host = new Context()
  const cwd = await mkdtemp(join(tmpdir(), 'monthly-'))
  const run = (...args) => promisify(execFile)(python, ['-I', '-B', ...args], { cwd, timeout: 45000 })
  try {
    await host.plugin(SkillRegistry, {})
    const plugin = await host.plugin(office, { resources })
    await plugin.await()
    const entries = await host.skills.list()
    const enterprise = entries.filter(row => row.name.startsWith('enterprise-'))
    expect(enterprise).toHaveLength(16)
    for (const { name, description } of enterprise) {
      expect(description).toMatch(/可以说“.+”/)
      expect((await host.skills.get(name)).content).toMatch(/只问用法.*最少材料.*不执行/)
    }
    expect(new Set(entries.map(row => row.name)).size).toBe(entries.length)
    for (const name of ['gov-doc-writing', 'meeting-recap', 'work-report-writer', 'research-writer',
      'saas-metrics-coach', 'dataset-health-audit', 'data-viz-gen', 'enterprise-consolidate', 'enterprise-monthly-report',
      'enterprise-code-review', 'enterprise-experiment', 'enterprise-literature', 'enterprise-paper',
      'enterprise-ocr', 'enterprise-audit', 'enterprise-project', 'enterprise-secretary', 'enterprise-tech-report', 'enterprise-ip',
      'enterprise-archive', 'enterprise-official', 'enterprise-templates', 'enterprise-finance']) {
      expect(entries.some(row => row.name === name)).toBe(true)
    }
    for (const item of entries) expect((await host.skills.get(item.name)).content.trim()).toBeTruthy()
    const scripts = []
    for (const [name, file] of [['enterprise-consolidate', 'consolidate.py'], ['enterprise-monthly-report', 'monthly.py'],
      ['enterprise-code-review', 'review.py'], ['enterprise-experiment', 'analyze.py'], ['enterprise-experiment', 'report.py'],
      ['enterprise-literature', 'sources.py'], ['enterprise-literature', 'evidence.py'], ['enterprise-paper', 'paper.py'],
      ['enterprise-ocr', 'scan.py'], ['enterprise-audit', 'audit.py'],
      ['enterprise-project', 'project.py'], ['enterprise-project', 'slides.py'],
      ['enterprise-tech-report', 'tech.py'], ['enterprise-ip', 'ip.py'],
      ['enterprise-archive', 'archive.py'], ['enterprise-official', 'official.py'],
      ['enterprise-templates', 'templates.py'], ['enterprise-finance', 'finance.py'],
      ['enterprise-secretary', 'secretary.py'], ['enterprise-secretary', 'ledger.py']]) {
      const skill = await host.skills.get(name)
      const root = join(resources, 'business-skills', name)
      expect(skill.resourceBase.path).toBe(root)
      expect(skill.provider).toBe('dsh-desktop-office-enterprise')
      for (const part of ['SKILL.md', join('scripts', file)]) {
        expect(await readFile(join(root, part))).toEqual(await readFile(resolve('packages/dsh-desktop-office/business-skills', name, part)))
      }
      scripts.push(join(root, 'scripts', file))
      if (file === 'monthly.py') {
        expect(skill.content).toContain('skill(name="enterprise-consolidate")')
        expect(skill.content).toContain('office_template_write')
      }
    }
    await run('-c', 'import runpy,sys,pathlib; runpy.run_path(sys.argv[1])["sample"](pathlib.Path.cwd())',
      resolve('test/enterprise_consolidate_test.py'))
    await run(scripts[0], '--month', '2026-11', '--output', '汇总.json', '--', '试验室.docx', '计划处.xlsx', '保障部.md')
    await run(scripts[1], '汇总.json', '--out-dir', '交付')
    await run('-c', [
      'from docx import Document', 'from openpyxl import load_workbook',
      'doc = Document("交付/2026-11月报.docx")',
      'text = "\\n".join(p.text for p in doc.paragraphs)',
      'assert all(s in text for s in ["12万元","13万元","表1第3行","月度汇总!3","已排除"])',
      'assert "25万元" not in text and "往期任务" not in text and len(doc.tables[0].rows) == 4',
      'book = load_workbook("交付/2026-11待办.xlsx")',
      'assert [s.max_row for s in book] == [4,3,6,2]',
      'assert sum(c.value == "待定" for row in book.active for c in row) == 2', 'book.close()'
    ].join('\n'))
  } finally {
    await host.fiber.dispose()
    await rm(cwd, { recursive: true, force: true })
  }
}, 60000)
