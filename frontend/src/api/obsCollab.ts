import { api } from '@/api/client'

export interface ObsAlertRule {
  id: number
  code: string
  name: string
  target: string
  metric: string
  operator: string
  threshold: number
  unit: string
  duration_seconds: number
  severity: string
  enabled: boolean
  state: string
  channels: string[]
  last_fired_at: string | null
  created_by: string
  created_at: string | null
  updated_at: string | null
}

export interface ObsRoutingRule {
  id: number
  name: string
  match_severity: string
  match_target: string
  channels: string[]
  dedup_window_seconds: number
  enabled: boolean
  description: string
  updated_by: string
  created_at: string | null
  updated_at: string | null
}

export interface ObsLogEntry {
  id: number
  ts: string | null
  service: string
  level: string
  message: string
  trace_id: string
  host: string
}

export interface ObsTraceSpan {
  id: number
  trace_id: string
  span_id: string
  parent_span_id: string
  service: string
  operation: string
  status: string
  duration_ms: number
  started_at: string | null
  attributes: Record<string, unknown>
}

export interface ObsTraceSummary {
  trace_id: string
  root_service: string
  root_operation: string
  status: string
  duration_ms: number
  span_count: number
  started_at: string | null
  services: string[]
}

export interface ObsTraceDetail extends ObsTraceSummary {
  spans: ObsTraceSpan[]
}

export interface ObsOncallShift {
  id: number
  shift_date: string
  day_label: string
  primary_name: string
  secondary_name: string
  phone_masked: string
  shift_range: string
  changed: boolean
  change_note: string
  changed_by: string
  updated_at: string | null
}

export interface ObsTimelineItem {
  id: number
  kind: string
  actor: string
  text: string
  created_at: string | null
}

export interface ObsResponder {
  id: number
  name: string
  role: string
  team: string
  state: string
  acked_at: string | null
}

export interface ObsIncident {
  id: number
  code: string
  title: string
  severity: string
  status: string
  summary: string
  commander: string
  owner: string
  impact: string[]
  systems: string[]
  alert_rule_id: number | null
  created_by: string
  created_at: string | null
  updated_at: string | null
  resolved_at: string | null
  promoted_wiki_id: number | null
  timeline_count?: number
  responder_count?: number
  timeline?: ObsTimelineItem[]
  responders?: ObsResponder[]
}

export interface ObsWikiDoc {
  id: number
  title: string
  category: string
  tags: string[]
  summary: string
  content_md: string
  source_incident_id: number | null
  created_by: string
  created_at: string | null
  updated_at: string | null
}

export interface ObsOverview {
  rules_total: number
  rules_enabled: number
  rules_firing: number
  rule_health_rate: number
  firing_by_severity: Record<string, number>
  routing_rules_enabled: number
  logs_total: number
  traces_total: number
  open_incidents: number
  wiki_docs: number
  today_oncall: ObsOncallShift | null
}

export interface RuleEvaluationResult {
  rule: ObsAlertRule
  firing: boolean
  matched_routing_rules: ObsRoutingRule[]
  incident: ObsIncident | null
}

export function fetchObsOverview() {
  return api.get<ObsOverview>('/obs/overview')
}

export function fetchObsRules() {
  return api.get<ObsAlertRule[]>('/obs/rules')
}

export function createObsRule(payload: Partial<ObsAlertRule>) {
  return api.post<ObsAlertRule>('/obs/rules', payload)
}

export function updateObsRule(id: number, payload: Partial<ObsAlertRule>) {
  return api.put<ObsAlertRule>(`/obs/rules/${id}`, payload)
}

export function deleteObsRule(id: number) {
  return api.del<{ ok: boolean }>(`/obs/rules/${id}`)
}

export function evaluateObsRule(id: number, payload: { value: number; create_incident?: boolean }) {
  return api.post<RuleEvaluationResult>(`/obs/rules/${id}/evaluate`, payload)
}

export function fetchObsRoutingRules() {
  return api.get<ObsRoutingRule[]>('/obs/routing-rules')
}

export function createObsRoutingRule(payload: Partial<ObsRoutingRule>) {
  return api.post<ObsRoutingRule>('/obs/routing-rules', payload)
}

export function updateObsRoutingRule(id: number, payload: Partial<ObsRoutingRule>) {
  return api.put<ObsRoutingRule>(`/obs/routing-rules/${id}`, payload)
}

export function deleteObsRoutingRule(id: number) {
  return api.del<{ ok: boolean }>(`/obs/routing-rules/${id}`)
}

export function searchObsLogs(params: Record<string, string>) {
  const qs = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value && value !== 'all' && value !== 'ALL') qs.set(key, value)
  }
  const query = qs.toString()
  return api.get<ObsLogEntry[]>(`/obs/logs${query ? `?${query}` : ''}`)
}

export function fetchObsTraces(params: Record<string, string> = {}) {
  const qs = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value && value !== 'all') qs.set(key, value)
  }
  const query = qs.toString()
  return api.get<ObsTraceSummary[]>(`/obs/traces${query ? `?${query}` : ''}`)
}

export function fetchObsTrace(traceId: string) {
  return api.get<ObsTraceDetail>(`/obs/traces/${encodeURIComponent(traceId)}`)
}

export function fetchObsOncall() {
  return api.get<ObsOncallShift[]>('/obs/oncall')
}

export function updateObsOncall(
  shiftDate: string,
  payload: {
    primary_name: string
    secondary_name?: string
    phone_masked?: string
    change_note?: string
  },
) {
  return api.put<ObsOncallShift>(`/obs/oncall/${encodeURIComponent(shiftDate)}`, payload)
}

export function fetchObsIncidents() {
  return api.get<ObsIncident[]>('/obs/incidents')
}

export function fetchObsIncident(id: number) {
  return api.get<ObsIncident>(`/obs/incidents/${id}`)
}

export function createObsIncident(payload: {
  title: string
  severity: string
  summary?: string
  commander?: string
  owner?: string
  impact?: string[]
  systems?: string[]
  alert_rule_id?: number | null
}) {
  return api.post<ObsIncident>('/obs/incidents', payload)
}

export function updateObsIncidentStatus(id: number, payload: { status: string; summary?: string }) {
  return api.post<ObsIncident>(`/obs/incidents/${id}/status`, payload)
}

export function addObsIncidentTimeline(id: number, payload: { kind?: string; text: string }) {
  return api.post<ObsTimelineItem>(`/obs/incidents/${id}/timeline`, payload)
}

export function addObsIncidentResponder(id: number, payload: { name: string; role?: string; team?: string }) {
  return api.post<ObsResponder>(`/obs/incidents/${id}/responders`, payload)
}

export function ackObsIncidentResponder(incidentId: number, responderId: number) {
  return api.post<ObsResponder>(`/obs/incidents/${incidentId}/responders/${responderId}/ack`, {})
}

export function promoteObsIncidentToWiki(id: number, payload: { title?: string; extra_notes?: string } = {}) {
  return api.post<{ incident: ObsIncident; wiki_doc: ObsWikiDoc; created: boolean }>(
    `/obs/incidents/${id}/promote-to-wiki`,
    payload,
  )
}

export function fetchObsWiki(params: Record<string, string> = {}) {
  const qs = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value) qs.set(key, value)
  }
  const query = qs.toString()
  return api.get<ObsWikiDoc[]>(`/obs/wiki${query ? `?${query}` : ''}`)
}

export function createObsWiki(payload: Partial<ObsWikiDoc>) {
  return api.post<ObsWikiDoc>('/obs/wiki', payload)
}

export function updateObsWiki(id: number, payload: Partial<ObsWikiDoc>) {
  return api.put<ObsWikiDoc>(`/obs/wiki/${id}`, payload)
}

export function deleteObsWiki(id: number) {
  return api.del<{ ok: boolean }>(`/obs/wiki/${id}`)
}
