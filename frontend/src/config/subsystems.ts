export type SubsystemKey = 'aam' | 'dev-release' | 'release-audit' | 'infra' | 'obs' | 'itsm'

export interface SubsystemDefinition {
  key: SubsystemKey
  clientId: string
  name: string
  shortName: string
  code: string
  envVar: keyof SubsystemEnvMap
  defaultUrl: string
}

export interface SubsystemEnvMap {
  VITE_AAM_URL?: string
  VITE_DEV_RELEASE_URL?: string
  VITE_AUDIT_URL?: string
  VITE_INFRA_URL?: string
  VITE_OBS_URL?: string
  VITE_ITSM_URL?: string
}

export interface SubsystemEntry extends SubsystemDefinition {
  url: string
}

export const SUBSYSTEM_DEFINITIONS: readonly SubsystemDefinition[] = [
  {
    key: 'aam',
    clientId: 'bank-aam-portal',
    name: 'AAM 统一身份与认证中心',
    shortName: 'AAM 身份认证',
    code: 'AAM',
    envVar: 'VITE_AAM_URL',
    defaultUrl: 'http://aam.localhost:8181',
  },
  {
    key: 'dev-release',
    clientId: 'bank-dev-release-hub',
    name: '应用与研发交付中心',
    shortName: '研发交付中心',
    code: 'DEV-HUB',
    envVar: 'VITE_DEV_RELEASE_URL',
    defaultUrl: 'http://dev.localhost:8182',
  },
  {
    key: 'release-audit',
    clientId: 'bank-release-audit',
    name: '发布审核与合规中心',
    shortName: '发布审核中心',
    code: 'REL-AUDIT',
    envVar: 'VITE_AUDIT_URL',
    defaultUrl: 'http://audit.localhost:8183',
  },
  {
    key: 'infra',
    clientId: 'bank-infra-ops',
    name: '基础设施与运维中心',
    shortName: '基础设施运维',
    code: 'INFRA-OPS',
    envVar: 'VITE_INFRA_URL',
    defaultUrl: 'http://infra.localhost:8184',
  },
  {
    key: 'obs',
    clientId: 'bank-observability-collab',
    name: '可观测性与协同中心',
    shortName: '可观测与协同',
    code: 'OBS-COLLAB',
    envVar: 'VITE_OBS_URL',
    defaultUrl: 'http://obs.localhost:8185',
  },
  {
    key: 'itsm',
    clientId: 'bank-itsm-service-hub',
    name: 'ITSM 服务管理中心',
    shortName: 'ITSM 服务管理',
    code: 'ITSM-HUB',
    envVar: 'VITE_ITSM_URL',
    defaultUrl: 'http://itsm.localhost:8186',
  },
] as const

const CODE_TO_KEY: Record<string, SubsystemKey> = {
  AAM: 'aam',
  'AAM-IDP': 'aam',
  'DEV-HUB': 'dev-release',
  'DEV-RELEASE': 'dev-release',
  'REL-AUDIT': 'release-audit',
  'RELEASE-AUDIT': 'release-audit',
  'INFRA-OPS': 'infra',
  INFRA: 'infra',
  'OBS-COLLAB': 'obs',
  OBS: 'obs',
  'ITSM-HUB': 'itsm',
  ITSM: 'itsm',
}

export function resolveSubsystemKey(systemCode?: string, explicit?: SubsystemKey): SubsystemKey | undefined {
  if (explicit) return explicit
  if (!systemCode) return undefined
  return CODE_TO_KEY[systemCode.trim().toUpperCase()]
}

export function getSubsystemList(
  env: SubsystemEnvMap = import.meta.env as unknown as SubsystemEnvMap,
): SubsystemEntry[] {
  return SUBSYSTEM_DEFINITIONS.map((def) => {
    const raw = (env[def.envVar] || '').trim()
    const url = (raw || def.defaultUrl).replace(/\/+$/, '')
    return { ...def, url }
  })
}

export function getSubsystemUrl(
  key: SubsystemKey,
  pathWithQuery = '',
  env: SubsystemEnvMap = import.meta.env as unknown as SubsystemEnvMap,
): string {
  const entry = getSubsystemList(env).find((item) => item.key === key)
  const base = entry ? entry.url : ''
  if (!pathWithQuery) return base
  const suffix = pathWithQuery.startsWith('/') ? pathWithQuery : `/${pathWithQuery}`
  return `${base}${suffix}`
}

export function getSubsystemUrlByClientId(
  clientId: string,
  env: SubsystemEnvMap = import.meta.env as unknown as SubsystemEnvMap,
): string | undefined {
  const entry = getSubsystemList(env).find((item) => item.clientId === clientId)
  return entry?.url
}

export function navigateToSubsystem(
  key: SubsystemKey,
  pathWithQuery = '',
  env: SubsystemEnvMap = import.meta.env as unknown as SubsystemEnvMap,
): void {
  window.location.assign(getSubsystemUrl(key, pathWithQuery, env))
}

const SAFE_APP_CODE_RE = /^[A-Za-z0-9_.-]{1,64}$/
const SAFE_ENV_VALUES = new Set(['dev', 'preprod', 'prod'])
const RESTORABLE_ENV_VALUES = new Set(['all', 'dev', 'preprod', 'prod'])

export interface SubsystemNavigationContext {
  app?: string | null
  env?: string | null
  path?: string
}

export function sanitizeContextAppCode(raw: unknown): string | undefined {
  if (typeof raw !== 'string') return undefined
  const trimmed = raw.trim()
  return SAFE_APP_CODE_RE.test(trimmed) ? trimmed : undefined
}

export function sanitizeContextEnv(raw: unknown): 'dev' | 'preprod' | 'prod' | undefined {
  if (typeof raw !== 'string') return undefined
  const trimmed = raw.trim().toLowerCase()
  return SAFE_ENV_VALUES.has(trimmed) ? (trimmed as 'dev' | 'preprod' | 'prod') : undefined
}

export function buildSubsystemUrlWithContext(
  key: SubsystemKey,
  context: SubsystemNavigationContext = {},
  envMap: SubsystemEnvMap = import.meta.env as unknown as SubsystemEnvMap,
): string {
  const base = getSubsystemUrl(key, '', envMap)
  const rawPath = (context.path || '').trim()
  // Only allow safe relative paths (prevent open redirects).
  const safePath = rawPath.startsWith('/') && !rawPath.startsWith('//') ? rawPath : ''
  const [pathname, existingQuery] = safePath.split('?', 2)
  const params = new URLSearchParams(existingQuery || '')
  const appCode = sanitizeContextAppCode(context.app)
  const envScope = sanitizeContextEnv(context.env)
  if (appCode && !params.has('app')) params.set('app', appCode)
  if (envScope && !params.has('env')) params.set('env', envScope)
  const qs = params.toString()
  const pathPart = pathname || ''
  if (!pathPart && !qs) return base
  return `${base}${pathPart}${qs ? `?${qs}` : ''}`
}

export function parseContextFromQuery(query: Record<string, unknown> | undefined | null): {
  appCode?: string
  env?: 'all' | 'dev' | 'preprod' | 'prod'
} {
  if (!query) return {}
  const rawApp = Array.isArray(query.app) ? query.app[0] : query.app
  const rawEnv = Array.isArray(query.env) ? query.env[0] : query.env
  const appCode = sanitizeContextAppCode(rawApp)
  const envStr = typeof rawEnv === 'string' ? rawEnv.trim().toLowerCase() : ''
  const env = RESTORABLE_ENV_VALUES.has(envStr) ? (envStr as 'all' | 'dev' | 'preprod' | 'prod') : undefined
  return { appCode, env }
}
