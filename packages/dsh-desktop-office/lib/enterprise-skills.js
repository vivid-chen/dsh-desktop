import { lstat, readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { BUNDLED_SKILL_RANK } from '@deepseek-ai/dsh-skill'
import { usageHint } from './business-skills.js'

const provider = 'dsh-desktop-office-enterprise'
const consolidate = {
  name: 'enterprise-consolidate', displayName: '企业多文档汇总',
  description: '按月份合并部门材料，标记重复、冲突金额与待确认项，保留文件和段落或表格出处。可以说“把这几份三月材料汇总，标出重复项和金额冲突。”',
  script: 'consolidate.py'
}
const report = {
  name: 'enterprise-monthly-report', displayName: '企业月报生成',
  description: '从多部门材料生成可编辑的 Word 月报和 Excel 待办表，逐项关联来源并列出冲突。可以说“用这几份三月材料生成月报和待办表。”',
  script: 'monthly.py', requires: [consolidate]
}
const experiment = {
  name: 'enterprise-experiment', displayName: '试验数据分析与绘图',
  description: '核对 CSV 或 Excel 试验读数、单位与重复编号，按组比较测量值、均值和样本标准差，生成可复算工作簿、图与简报，支持试验可复现性检查。可以说“按工况分析这张位移表，画均值对比图。”',
  script: 'report.py', extraScripts: ['analyze.py']
}
const literature = {
  name: 'enterprise-literature', displayName: '论文阅读与文献对比',
  description: '离线文献证据核查与多篇论文深度对比，回查原句、页段与版本，对照工况、方法、样本量、结论和局限。可以说“这几篇为什么结论不同？请核查原文，列出不能直接比较的条件。”',
  script: 'evidence.py', extraScripts: ['sources.py']
}
const audit = {
  name: 'enterprise-audit', displayName: '论文引用核查助手',
  description: '重读本地原件，检查 Word 稿的引句、编号、页段和证据版本，逐段列出修改建议与待核项。可以说“用这些原件和证据表核查这份论文里的引文。”',
  script: 'audit.py', requires: [literature]
}
const secretary = {
  name: 'enterprise-secretary', displayName: '科研秘书 · 任务书、里程碑验收与会议督办',
  description: '核对验收缺件、版本、签审、节点期限，或从会议纪要接续上期行动项，生成可回填 Excel。可以说“对照任务书列出还缺什么，告诉我下一步找谁。”',
  script: 'secretary.py', extraScripts: ['ledger.py'], requires: [literature]
}
const definitions = [consolidate, report, {
  name: 'enterprise-templates', displayName: '单位模板中心',
  description: '按用途查单位模板目录、所需材料与目标技能，核对适用范围、版本和发布依据。可以说“要发通知，查一下可用模板和版本冲突。”',
  script: 'templates.py', requires: [secretary]
}, {
  name: 'enterprise-finance', displayName: '报销与合同核对',
  description: '整理报销或合同台账，核对缺件、重复票号、金额、主体、期限和付款差异。可以说“帮我查这份报销表的重复票号和金额差异。”',
  script: 'finance.py', requires: [secretary]
}, {
  name: 'enterprise-archive', displayName: '档案归档材料与跨文档一致性检查',
  description: '生成归档说明与缺件清单，或跨文档核对项目、软件版本、日期及指标出处。可以说“核对这些报告与清单，列出归档前还要补的材料。”',
  script: 'archive.py', requires: [secretary]
}, {
  name: 'enterprise-official', displayName: '公文起草与核对',
  description: '起草通知、请示、报告、函并核对已确认事项与附件。可以说“把会议决定写成公文通知，建议和待定事项单列。”',
  script: 'official.py', requires: [literature]
}, {
  name: 'enterprise-tech-report', displayName: '科技报告生成助手',
  description: '按单位格式生成研究报告、自测试报告、软件需求设计文档或使用手册，列出证据、缺图和待核项。可以说“用现有测试记录写一份科技报告，缺图的位置先留着。”',
  script: 'tech.py', requires: [literature]
}, {
  name: 'enterprise-ip', displayName: '软件著作权材料与专利技术交底',
  description: '整理软著说明书、核对软件版本，或起草专利技术交底书，分辨设想与已验证效果。可以说“核对这个版本的软著材料，列出还缺哪些证据。”',
  script: 'ip.py', requires: [literature]
}, secretary, {
  name: 'enterprise-code-review', displayName: '代码审查助手',
  description: '只读审查当前 Git 改动、暂存内容或相对指定基线的变更，定位跨仓字段和空值回归，给出行号及验证建议。可以说“检查当前仓库未提交的改动，列出风险和对应行号。”',
  script: 'review.py'
}, experiment, literature, {
  name: 'enterprise-paper', displayName: '科研论文写作助手',
  description: '从本地全文核验引文，按研究问题撰写 Word 综述或试验论文，关联原始测量数据、分组图和计算表。可以说“用刚才核过的文献和试验表写一篇论文初稿。”',
  script: 'paper.py', requires: [literature, experiment]
}, {
  name: 'enterprise-ocr', displayName: '离线 OCR 校对',
  description: '离线识别扫描 PDF 或图片，出逐页风险清单，核对金额、日期、编号和否定词，确认后用于文献、财务或归档。可以说“识别这份扫描件的第 2 页，留给我逐行校对。”',
  script: 'scan.py', requires: [literature]
}, audit, {
  name: 'enterprise-project', displayName: '科研项目工作台 · 参考文献与汇报 PPT',
  description: '回查本地证据、试验原表和论文，整理项目待办、期刊题录、Word 参考文献与科研汇报 PPT。可以说“用已有证据整理项目，生成参考文献和汇报 PPT。”',
  script: 'project.py', extraScripts: ['slides.py'], requires: [audit, experiment]
}]

// Only the fixed installation payload is executable. Never discover skills from workspace entries.
async function available(root, definition) {
  for (const dependency of definition.requires ?? []) {
    if (!await available(root, dependency)) return false
  }
  const base = join(root, definition.name)
  const scripts = join(base, 'scripts')
  try {
    for (const dir of [root, base, scripts]) {
      if (!(await lstat(dir)).isDirectory()) return false
    }
    const required = [join(base, 'SKILL.md'), ...[definition.script, ...(definition.extraScripts ?? [])].map(s => join(scripts, s))]
    for (const file of required) {
      const info = await lstat(file)
      if (!info.isFile() || info.size === 0) return false
    }
    return true
  } catch {
    // An incomplete optional resource must not hide unrelated skills.
    return false
  }
}

/** Register installation-owned workflows on the caller's Cordis scope, preserving the builtin provider. */
export function registerEnterpriseSkills(ctx, root) {
  function candidate({ name, displayName, description }) {
    const path = join(root, name)
    return { name, displayName, description, provider, source: 'bundled', rank: BUNDLED_SKILL_RANK,
      invocation: { modelInvocable: true, userInvocable: true },
      resourceBase: { kind: 'directory', path }, locator: join(path, 'SKILL.md') }
  }
  return ctx.skills.registerProvider(control => ({
    name: provider,
    async list() {
      const entries = []
      for (const item of definitions) if (await available(root, item)) entries.push(candidate(item))
      return entries
    },
    async get({ name }, { signal } = {}) {
      signal?.throwIfAborted()
      const definition = definitions.find(item => item.name === name)
      if (!definition) return undefined
      // Catalog entries can be cached. Recheck the dependency before loading a stale entry.
      if (!await available(root, definition)) {
        control.invalidate()
        return undefined
      }
      const entry = candidate(definition)
      try {
        const body = await readFile(entry.locator, { encoding: 'utf8', signal })
        const content = body.replace(/^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/u, '').trim()
        // Insert guidance at the Markdown title; opaque plain text is returned verbatim.
        if (content) return { ...entry, content: content.replace(/^# .+/, title => title + '\n\n' + usageHint + entry.description) }
      } catch {
        signal?.throwIfAborted()
      }
      control.invalidate()
      return undefined
    }
  }))
}
