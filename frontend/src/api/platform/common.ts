import { api } from '@/api/client'
export { toQueryString } from '@/api/platform/query'

export type BankEnv = 'dev' | 'preprod' | 'prod'
export type AppRole = 'dev' | 'qa' | 'ops' | 'viewer' | 'admin'
export type VariableType = 'dynamic' | 'paas' | 'non_paas'
export type VariableLevel = 'common' | 'node'
export type VariableScopeType = 'env' | 'version'
export type WikiCategory = 'overview' | 'api' | 'deploy' | 'runbook' | 'postmortem'
export type PackageCategory = 'runtime' | 'dev_tool' | 'database' | 'middleware_patch' | 'os_patch'

export interface SystemCapabilities {
  registry_mode: 'simulation' | 'harbor' | string
  pipeline_live_enabled: boolean
  ai_audit?: Record<string, unknown>
  executors?: Record<string, unknown>
}

export interface MentionCandidateItem {
  id: number
  username: string
  full_name: string
  role: string
  app_roles: string[]
}

export function getCapabilities(): Promise<SystemCapabilities> {
  return api.get<SystemCapabilities>('/system/capabilities')
}
