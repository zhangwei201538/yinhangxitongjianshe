import { api } from '@/api/client'

const PAAS_BASE = '/paas'

export interface PaasConfigPublic {
  gitea_url: string
  gitea_token: string
  gitea_token_configured: boolean
  coolify_url: string
  coolify_token: string
  coolify_token_configured: boolean
  traefik_api_url: string
  enabled: boolean
  last_check_status: string
  last_check_at: string | null
  updated_by: string
  updated_at: string | null
}

export interface GiteaActionRunItem {
  id: number | string
  run_number?: number
  name: string
  status: string
  conclusion: string
  head_branch: string
  head_sha: string
  html_url: string
  created_at: string
  updated_at: string
}

export interface PaasManagedAppItem {
  app_id: number
  code: string
  name: string
  gitea_repo: string
  coolify_app_uuid: string
  coolify_status: string
  traefik_domain: string
  health: {
    domain: string
    ok: boolean
    status_code?: number
    url?: string
    probe_path?: string
    error?: string
  }
  recent_actions: GiteaActionRunItem[]
}

export interface PaasOverviewResponse {
  enabled: boolean
  urls: {
    gitea: string
    coolify: string
    traefik_api: string
  }
  gitea: { ok: boolean; configured: boolean; error: string }
  coolify: { ok: boolean; configured: boolean; error: string }
  gitea_repos: Array<{
    full_name: string
    default_branch: string
    html_url: string
    updated_at: string
    has_actions: boolean
  }>
  coolify_apps: Array<{
    uuid: string
    name: string
    status: string
    fqdn: string
    git_repository: string
    git_branch: string
    bound_app_id: number | null
    bound_app_code: string | null
  }>
  apps: PaasManagedAppItem[]
}

export interface CoolifyDeploymentItem {
  deployment_uuid: string
  status: string
  commit: string
  created_at: string
  updated_at: string
  is_webhook: boolean
}

export function getPaasConfig(): Promise<PaasConfigPublic> {
  return api.get(`${PAAS_BASE}/config`)
}

export function updatePaasConfig(body: {
  gitea_url?: string
  gitea_token?: string
  coolify_url?: string
  coolify_token?: string
  traefik_api_url?: string
  enabled?: boolean
}): Promise<PaasConfigPublic> {
  return api.put(`${PAAS_BASE}/config`, body)
}

export function testPaasConnectivity(): Promise<{
  gitea: { ok: boolean; configured: boolean; detail: string }
  coolify: { ok: boolean; configured: boolean; detail: string }
  traefik: { ok: boolean; configured: boolean; detail: string }
}> {
  return api.post(`${PAAS_BASE}/test`, {})
}

export function getPaasOverview(): Promise<PaasOverviewResponse> {
  return api.get(`${PAAS_BASE}/overview`)
}

export function listGiteaActions(owner: string, repo: string, limit = 10): Promise<{ items: GiteaActionRunItem[] }> {
  return api.get(
    `${PAAS_BASE}/gitea/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/actions?limit=${limit}`,
  )
}

export function dispatchGiteaAction(
  owner: string,
  repo: string,
  workflow = 'deploy.yml',
  ref = 'main',
): Promise<{ ok: boolean; repo: string; workflow: string; ref: string }> {
  return api.post(
    `${PAAS_BASE}/gitea/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/actions/dispatch`,
    { workflow, ref },
  )
}

export function listCoolifyDeployments(appUuid: string, limit = 10): Promise<{ items: CoolifyDeploymentItem[] }> {
  return api.get(`${PAAS_BASE}/coolify/apps/${encodeURIComponent(appUuid)}/deployments?limit=${limit}`)
}

export function triggerCoolifyDeploy(
  appUuid: string,
  forceRebuild = false,
): Promise<{ ok: boolean; app_uuid: string; deployment_uuid: string; message: string }> {
  return api.post(`${PAAS_BASE}/coolify/apps/${encodeURIComponent(appUuid)}/deploy`, {
    force_rebuild: forceRebuild,
  })
}

export function restartCoolifyApp(appUuid: string): Promise<{ ok: boolean; app_uuid: string; message: string }> {
  return api.post(`${PAAS_BASE}/coolify/apps/${encodeURIComponent(appUuid)}/restart`, {})
}
