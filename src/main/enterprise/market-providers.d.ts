// The shell only queries installation-owned provider metadata. No invocation or body loading.
interface MarketMetadataProvider {
  list(): Promise<{ name:string, displayName?:string, description:string }[]>
}
interface MarketMetadataHost {
  skills: { registerProvider(create: () => MarketMetadataProvider): void }
}
declare module '*/dsh-desktop-office/lib/business-skills.js' {
  export function registerBusinessSkills(ctx: MarketMetadataHost, root: string): void
}
declare module '*/dsh-desktop-office/lib/enterprise-skills.js' {
  export function registerEnterpriseSkills(ctx: MarketMetadataHost, root: string): void
}
