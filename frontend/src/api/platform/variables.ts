import { api } from '@/api/client'
import {
  type BankEnv,
  type VariableLevel,
  type VariableScopeType,
  type VariableType,
  toQueryString,
} from '@/api/platform/common'

export interface AppVariableItem {
  id: number
  app_id: number
  var_type: VariableType
  level: VariableLevel
  target_node_id: number | null
  paas_group: string
  scope_type: VariableScopeType
  scope_ref: string
  key: string
  value: string
  is_secret: boolean
  description: string
  updated_by: string
  created_at: string | null
  updated_at: string | null
}

export interface EffectiveVariableEntry {
  key: string
  value: string
  var_type: string
  level: string
  source_layer: string
  is_secret: boolean
  paas_group?: string
  description?: string
}

export interface EffectiveVariablesResponse {
  app_id: number
  env: string
  version_ref: string | null
  node_id: number | null
  variables: Record<string, EffectiveVariableEntry>
  items?: EffectiveVariableEntry[]
}

export interface ExcelPreviewRow {
  row_number: number
  action: 'add' | 'update' | 'skip' | 'error' | string
  key: string
  var_type?: string
  level?: string
  old_value?: string | null
  new_value?: string | null
  message?: string
}

export interface ExcelImportPreviewResponse {
  preview_token: string
  app_id: number
  scope_type: string
  scope_ref: string
  filename: string
  summary: {
    total: number
    add: number
    update: number
    skip: number
    error: number
  }
  rows: ExcelPreviewRow[]
}

export function listVariables(params: {
  app_id: number
  scope_type?: VariableScopeType
  scope_ref?: string
  var_type?: VariableType
  level?: VariableLevel
  target_node_id?: number
}): Promise<AppVariableItem[]> {
  return api.get<AppVariableItem[]>(`/variables${toQueryString(params)}`)
}

export function getEffectiveVariables(params: {
  app_id: number
  env: BankEnv
  version_ref?: string
  node_id?: number
}): Promise<EffectiveVariablesResponse> {
  return api.get<EffectiveVariablesResponse>(`/variables/effective${toQueryString(params)}`)
}

export function createVariable(payload: {
  app_id: number
  var_type?: VariableType
  level?: VariableLevel
  target_node_id?: number | null
  paas_group?: string
  scope_type?: VariableScopeType
  scope_ref: string
  key: string
  value: string
  is_secret?: boolean
  description?: string
  change_reason?: string
}): Promise<AppVariableItem> {
  return api.post<AppVariableItem>('/variables', payload)
}

export function updateVariable(
  varId: number,
  payload: {
    var_type?: VariableType
    paas_group?: string
    value?: string
    is_secret?: boolean
    description?: string
    change_reason?: string
  },
): Promise<AppVariableItem> {
  return api.put<AppVariableItem>(`/variables/${varId}`, payload)
}

export function deleteVariable(varId: number, changeReason = ''): Promise<{ deleted: boolean; id: number }> {
  return api.del(`/variables/${varId}${toQueryString({ change_reason: changeReason })}`)
}

export function downloadVariableExcelTemplate(): Promise<void> {
  return api.download('/variables/excel/template', 'variables_template.xlsx')
}

export function exportVariablesExcel(params: {
  app_id: number
  scope_type: VariableScopeType
  scope_ref: string
  filename?: string
}): Promise<void> {
  const name = params.filename ?? `variables_${params.app_id}_${params.scope_type}_${params.scope_ref}.xlsx`
  return api.download(
    `/variables/excel/export${toQueryString({
      app_id: params.app_id,
      scope_type: params.scope_type,
      scope_ref: params.scope_ref,
    })}`,
    name,
  )
}

export function previewVariablesExcelImport(
  file: File,
  params: { app_id: number; scope_type: VariableScopeType; scope_ref: string },
): Promise<ExcelImportPreviewResponse> {
  const form = new FormData()
  form.append('file', file)
  form.append('app_id', String(params.app_id))
  form.append('scope_type', params.scope_type)
  form.append('scope_ref', params.scope_ref)
  return api.postFormData<ExcelImportPreviewResponse>('/variables/excel/import/preview', form)
}

export function commitVariablesExcelImport(payload: {
  preview_token: string
  change_reason?: string
  ignore_errors?: boolean
}): Promise<{ import_log_id: number; added_count: number; updated_count: number; skipped_count: number }> {
  return api.post('/variables/excel/import/commit', payload)
}
