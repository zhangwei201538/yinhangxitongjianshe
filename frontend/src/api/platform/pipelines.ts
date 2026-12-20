import { api } from '@/api/client'
import { toQueryString } from '@/api/platform/common'
import type { ReleaseBundleItem } from '@/api/platform/registries'

export interface PipelineStageConfig {
  id?: string
  name: string
  env?: string
  steps: Array<Record<string, unknown>>
}

export interface VisualPipelineItem {
  id: number
  app_id: number
  app_code?: string
  app_name?: string
  name: string
  description: string
  template_key: string
  stages: PipelineStageConfig[]
  execution_mode: 'simulation' | 'live' | string
  created_by: string
  created_at: string | null
  updated_at: string | null
}

export interface PipelineRunItem {
  id: number
  pipeline_id: number
  app_id: number
  version_ref: string
  status: string
  execution_mode: string
  submitted_by?: number | null
  submitted_by_username?: string
  triggered_by?: string
  qa_signed_by: string
  ops_approved_by: string
  dev_image_id: number | null
  preprod_image_id: number | null
  prod_image_id: number | null
  bundle_id: number | null
  announcement_id: number | null
  change_summary: string
  started_at: string | null
  finished_at: string | null
  allowed_actions?: string[]
  steps?: Array<Record<string, unknown>>
  bundle?: ReleaseBundleItem | null
}

export function getPipelineTemplates(): Promise<{
  templates: Array<Record<string, unknown>>
  step_catalog?: Array<Record<string, unknown>>
}> {
  return api.get('/pipelines/templates')
}

export function listPipelines(appId?: number): Promise<VisualPipelineItem[]> {
  return api.get<VisualPipelineItem[]>(`/pipelines${toQueryString({ app_id: appId })}`)
}

export function createPipeline(payload: {
  app_id: number
  name: string
  description?: string
  template_key?: string
  stages?: PipelineStageConfig[]
  execution_mode?: 'simulation' | 'live'
}): Promise<VisualPipelineItem> {
  return api.post<VisualPipelineItem>('/pipelines', payload)
}

export function getPipeline(pipelineId: number): Promise<VisualPipelineItem> {
  return api.get<VisualPipelineItem>(`/pipelines/${pipelineId}`)
}

export function updatePipeline(
  pipelineId: number,
  payload: {
    name?: string
    description?: string
    template_key?: string
    stages?: PipelineStageConfig[]
    execution_mode?: 'simulation' | 'live'
  },
): Promise<VisualPipelineItem> {
  return api.put<VisualPipelineItem>(`/pipelines/${pipelineId}`, payload)
}

export function deletePipeline(pipelineId: number): Promise<{ deleted: boolean; id: number }> {
  return api.del(`/pipelines/${pipelineId}`)
}

export function triggerPipelineRun(
  pipelineId: number,
  payload: {
    version_ref: string
    change_summary?: string
    change_doc?: string
    image_tag?: string
    git_commit?: string
    image_digest?: string
    package_media?: Array<Record<string, unknown>>
  },
): Promise<PipelineRunItem> {
  return api.post<PipelineRunItem>(`/pipelines/${pipelineId}/runs`, payload)
}

export function listPipelineRuns(params?: {
  app_id?: number
  pipeline_id?: number
  status?: string
  limit?: number
}): Promise<PipelineRunItem[]> {
  return api.get<PipelineRunItem[]>(`/pipelines/runs${toQueryString(params ?? {})}`)
}

export function getPipelineRunDetail(runId: number): Promise<PipelineRunItem> {
  return api.get<PipelineRunItem>(`/pipelines/runs/${runId}`)
}

export function getPipelineRunSteps(runId: number): Promise<Array<Record<string, unknown>>> {
  return api.get<Array<Record<string, unknown>>>(`/pipelines/runs/${runId}/steps`)
}

export function qaSignoffPipelineRun(
  runId: number,
  payload: { comment?: string; change_doc?: string; package_media?: Array<Record<string, unknown>> },
): Promise<PipelineRunItem> {
  return api.post<PipelineRunItem>(`/pipelines/runs/${runId}/qa-signoff`, payload)
}

export function opsApprovePipelineRun(runId: number, payload: { comment?: string }): Promise<PipelineRunItem> {
  return api.post<PipelineRunItem>(`/pipelines/runs/${runId}/ops-approve`, payload)
}

export function rollbackPipelineRun(runId: number, payload: { reason?: string }): Promise<PipelineRunItem> {
  return api.post<PipelineRunItem>(`/pipelines/runs/${runId}/rollback`, payload)
}

export function cancelPipelineRun(runId: number, payload?: { reason?: string }): Promise<PipelineRunItem> {
  return api.post<PipelineRunItem>(`/pipelines/runs/${runId}/cancel`, payload ?? {})
}
