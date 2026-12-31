import { lstat } from 'node:fs/promises'
import { join } from 'node:path'
import { registerBusinessSkills } from '../../../packages/dsh-desktop-office/lib/business-skills.js'
import { registerEnterpriseSkills } from '../../../packages/dsh-desktop-office/lib/enterprise-skills.js'

export async function listMarketSkills(root: string) {
  const providers: MarketMetadataProvider[] = []
  const ctx: MarketMetadataHost = { skills: { registerProvider: create => { providers.push(create()) } } }
  if (!(await lstat(root)).isDirectory()) throw new Error('Missing installation')
  registerBusinessSkills(ctx, root)
  registerEnterpriseSkills(ctx, root)
  const rows = []
  for (const provider of providers) {
    for (const item of await provider.list()) {
      const { name, displayName } = item
      if (!/^[a-z0-9-]+$/.test(name)) continue
      try {
        const dir = join(root, name)
        if (!(await lstat(dir)).isDirectory()) continue
        const file = await lstat(join(dir, 'SKILL.md'))
        if (!file.isFile() || !file.size) continue
      } catch { continue } // A missing optional package must not hide other installed skills.
      const [summary, example] = item.description.split('可以说“')
      const [title, detail] = summary?.split('：') ?? []
      rows.push({ name, title: displayName || title || name, description: (displayName ? summary : detail) || '',
        example: example?.replace(/”$/, '') || '' })
    }
  }
  return rows
}

export async function knowledgeAction(
  client: { listSpaces(page: number, size: number, signal: AbortSignal): Promise<unknown> },
  open: () => Promise<boolean>, show: boolean, signal: AbortSignal
) {
  signal.throwIfAborted()
  if (show) {
    if (!await open()) throw new Error('Knowledge unavailable')
  } else await client.listSpaces(1, 1, signal)
  signal.throwIfAborted()
  return true
}
