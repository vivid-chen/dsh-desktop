import { lstat, readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { BUNDLED_SKILL_RANK } from '@deepseek-ai/dsh-skill'

const provider = 'dsh-desktop-office-enterprise'
const consolidate = {
  name: 'enterprise-consolidate', displayName: '企业多文档汇总',
  description: '按月份合并部门材料，标记重复、冲突金额与待确认项，保留文件和段落或表格出处。',
  script: 'consolidate.py'
}
const report = {
  name: 'enterprise-monthly-report', displayName: '企业月报生成',
  description: '从多部门材料生成可编辑的 Word 月报和 Excel 待办表，逐项关联来源并列出冲突。',
  script: 'monthly.py'
}

// Only the fixed installation payload is executable. Never discover skills from workspace entries.
async function available(root, definition) {
  const base = join(root, definition.name)
  const scripts = join(base, 'scripts')
  try {
    for (const dir of [root, base, scripts]) {
      if (!(await lstat(dir)).isDirectory()) return false
    }
    for (const file of [join(base, 'SKILL.md'), join(scripts, definition.script)]) {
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
      // Reports require a checked consolidation, but consolidation can run independently.
      if (!await available(root, consolidate)) return []
      const entries = [candidate(consolidate)]
      if (await available(root, report)) entries.push(candidate(report))
      return entries
    },
    async get({ name }, { signal } = {}) {
      signal?.throwIfAborted()
      if (name !== consolidate.name && name !== report.name) return undefined
      // Catalog entries can be cached. Recheck the dependency before loading a stale entry.
      if (!await available(root, consolidate) || (name === report.name && !await available(root, report))) {
        control.invalidate()
        return undefined
      }
      const entry = candidate(name === report.name ? report : consolidate)
      try {
        const body = await readFile(entry.locator, { encoding: 'utf8', signal })
        const content = body.replace(/^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/u, '').trim()
        if (content) return { ...entry, content }
      } catch {
        signal?.throwIfAborted()
      }
      control.invalidate()
      return undefined
    }
  }))
}
