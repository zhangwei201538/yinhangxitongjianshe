export type ReleaseVerdict = 'PASS' | 'WARN' | 'BLOCK'

export interface ReleaseSummary {
  assets: number
  pipelines: number
  knowledge: number
  audits: number
}

export interface ReleaseAsset {
  id: number
  category: string
  service_name: string
  release_date: string
  item_key: string
  item_value: string
  status: string
  updated_at: string | null
}

export interface ReleasePipeline {
  id: number
  commit_id: string
  branch: string
  author: string
  service_name: string
  release_date: string
  commit_msg: string
  git_diff: string
  paas_status: string
  deploy_env: string
  created_at: string | null
}

export interface ReleaseKnowledge {
  id: number
  title: string
  category: string
  content: string
  created_at: string | null
}

export interface ReleaseRagHit {
  id: number
  title: string
  category: string
  content: string
  bm25_score: number
  cosine_score: number
  rrf_score: number
}

export interface ReleaseDiff {
  category: string
  key: string
  doc_value: string
  env_value: string
  status: string
  risk_level: string
  note: string
}

export interface ReleaseTrace {
  step: number
  type: string
  title?: string
  thought?: string
  detail?: string
  tool?: string
  arguments?: Record<string, unknown>
  observation?: unknown
  error?: string
}

export interface ReleaseRun {
  id: number
  service_name: string
  release_date: string
  pipeline_id: number | null
  verdict: ReleaseVerdict
  summary: string
  diffs: ReleaseDiff[]
  traces: ReleaseTrace[]
  report_md: string
  created_by: string
  created_at: string | null
}

export interface ReleaseRunSummary {
  id: number
  service_name: string
  release_date: string
  pipeline_id: number | null
  verdict: ReleaseVerdict
  summary: string
  created_by: string
  created_at: string | null
}

export interface ReleaseSettings {
  llm_mode: 'mock' | 'openai_compatible' | string
  llm_base_url: string
  llm_api_key: string
  llm_model: string
  llm_temperature: string
  llm_timeout: string
  llm_max_steps: string
  llm_api_key_set: boolean
}

export type ReleaseEnvironment = 'mock_test' | 'production'

export interface ReleaseStageTemplate {
  key: string
  name: string
  description: string
  duration_ms: number
}

export interface ReleaseStandardPipeline {
  id: number
  name: string
  pipeline_type: ReleaseEnvironment
  description: string
  stages: ReleaseStageTemplate[]
  requires_approval: boolean
  enabled: boolean
  created_by: string
  created_at: string | null
  updated_at: string | null
}

export interface ReleaseStageState extends ReleaseStageTemplate {
  status: 'pending' | 'running' | 'success' | 'failed' | string
  started_at?: string | null
  finished_at?: string | null
  preapproved?: boolean
}

export interface ReleaseDeploymentLog {
  time: string | null
  level: string
  message: string
}

export interface ReleaseDeploymentRun {
  id: number
  pipeline_id: number | null
  pipeline_name: string
  pipeline_type: ReleaseEnvironment
  application: string
  release_date: string
  status: 'running' | 'success' | 'failed' | string
  stages: ReleaseStageState[]
  logs: ReleaseDeploymentLog[]
  current_stage: string
  progress: number
  requested_by: string
  approval_id: number | null
  note: string
  started_at: string | null
  finished_at: string | null
  created_at: string | null
}

export interface ReleaseApproval {
  id: number
  application: string
  release_date: string
  title: string
  document_content: string
  status: 'pending' | 'approved' | 'rejected' | string
  submitted_by: string
  reviewed_by: string | null
  review_comment: string
  created_at: string | null
  reviewed_at: string | null
}

export interface ReleaseBatchHostResult {
  hostname: string
  ip: string
  source: string
  status: 'pending' | 'running' | 'success' | 'failed' | string
  started_at: string | null
  finished_at: string | null
}

export interface ReleaseBatchRun {
  id: number
  application: string
  release_date: string
  environment: ReleaseEnvironment
  status: 'running' | 'success' | 'failed' | 'partial_failed' | string
  hosts: string[]
  results: ReleaseBatchHostResult[]
  total_hosts: number
  success_count: number
  failed_count: number
  progress: number
  current_host: string
  requested_by: string
  approval_id: number | null
  note: string
  started_at: string | null
  finished_at: string | null
  created_at: string | null
}
