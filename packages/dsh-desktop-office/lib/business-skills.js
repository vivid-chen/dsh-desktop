import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { BUNDLED_SKILL_RANK } from '@deepseek-ai/dsh-skill'

const provider = 'dsh-desktop-office-business'
export const usageHint = '用户只问用法或未给任务时，只说明用途、最少材料、预期成果和保存位置，并给出可直接说的例句。已有材料不重复询问，不读取业务文件，不执行下文任务。\n\n'
const definitions = [
  { name: 'gov-doc-writing', description: '公文写作：按单位、文种、角色和当前材料生成通知、报告、请示等文稿，配合 office 制作可编辑 Word。可以说“把这份会议安排写成一份正式通知。”' },
  { name: 'meeting-recap', description: '会议纪要：整理议题、讨论、决议、行动项、负责人和截止日期，配合 office 及会议纪要案例交付。可以说“把这份会议记录整理成纪要，列出负责人和期限。”' },
  { name: 'work-report-writer', description: '工作汇报：按当前记录整理日报、周报、月报与阶段总结，核对交付、数字、风险和下期计划，配合 office 制作可编辑 Word。可以说“根据本周工作记录，生成一份周报。”' },
  { name: 'research-writer', description: '研究报告：整理研究问题、证据、来源、判断与风险，配合 office 制作可编辑报告。可以说“用这些调研材料写报告，把证据和判断分开。”' },
  { name: 'saas-metrics-coach', description: '经营指标：核对收入、MRR、客户留存、增长假设与计算口径，配合 office 制作经营分析。可以说“根据这张月度经营表分析客户留存率，说明口径。”' },
  { name: 'dataset-health-audit', description: '数据质量：检查缺失、异常、单位、口径、重复与可复现计算，配合 office 分析业务数据。可以说“检查这张表的数据质量，列出缺失值和重复行。”' },
  { name: 'data-viz-gen', description: '数据图表：按数据类型和业务问题选择图表与标注，配合 office 保留原生公式和图表。可以说“把这张月度统计表做成可编辑的趋势图。”' }
]

/** Business methods share the official file-authoring skills and runtime. */
export function registerBusinessSkills(ctx, root = fileURLToPath(new URL('../business-skills/', import.meta.url))) {
  const candidates = definitions.map(item => ({ ...item, provider, source: 'bundled', rank: BUNDLED_SKILL_RANK,
    invocation: { modelInvocable: true, userInvocable: true },
    resourceBase: { kind: 'directory', path: join(root, item.name) },
    locator: join(root, item.name, 'SKILL.md') }))
  ctx.skills.registerProvider(() => ({ name: provider, list: async () => candidates,
    async get(candidate, options = {}) {
      const item = candidates.find(value => value.name === candidate.name)
      if (!item) return undefined
      const body = await readFile(item.locator, { encoding: 'utf8', signal: options.signal })
      const local = item.name === 'research-writer'
        ? '## 内网引用规则（优先于下文）\n\n所有搜索仅检索已授权的本地材料，不联网，不补造链接或题录。论文优先用 enterprise-literature 复查原句和页段，交 enterprise-paper 写作，缺少原件时标待补。\n\n' : ''
      return { ...item, content: usageHint + item.description + '\n\n' + local + body.replace(/^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/u, '').trim()
        + '\n\n## Desktop 文件交付\n\n当前用户材料提供事实，所选案例提供结构和版式。先调用 skill(name="office") 加载官方文件指南，使用 load_workspace_dependencies 返回的安装级 Python。Word 用 python-docx，Excel 用 openpyxl 或 XlsxWriter；选中 Word 模板时用 office_template_write 保留版式。根据已有材料直接完成可确定的内容，未知字段标为待确认。Excel 修改后用官方 Kit 重算并核对关键数值。用 present 交付最终文件。' }
    }
  }))
}
