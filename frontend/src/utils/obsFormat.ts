export type ObsTabId =
  | 'dashboard'
  | 'executive'
  | 'logs'
  | 'alerts'
  | 'incident'
  | 'handover'
  | 'topology'
  | 'portal'
  | 'wiki'
  | 'ops-overview'
  | 'monitor-collab'

export const OBS_TABS: ReadonlyArray<ObsTabId> = [
  'dashboard',
  'executive',
  'logs',
  'alerts',
  'incident',
  'handover',
  'topology',
  'portal',
  'wiki',
  'ops-overview',
  'monitor-collab',
]

export function obsTabFromQuery(fullPath: string): ObsTabId | null {
  const query = fullPath.includes('?') ? fullPath.split('?', 2)[1] : ''
  const params = new URLSearchParams(query)
  const requested = params.get('tab')
  // Deep-links targeting a specific AlertEvent (e.g. ?alert=77 or ?tab=alerts&alert=77)
  // belong to the Monitor/AlertEvent claim workbench rather than static rule settings.
  if (params.get('alert') && (!requested || requested === 'alerts' || requested === 'monitor-collab')) {
    return 'monitor-collab'
  }
  if (requested && (OBS_TABS as ReadonlyArray<string>).includes(requested)) return requested as ObsTabId
  return null
}

export function resolveObsTab(fullPath: string): ObsTabId {
  const requested = obsTabFromQuery(fullPath)
  if (requested) return requested
  const path = fullPath.split('?')[0]
  if (path === '/dashboard') return 'ops-overview'
  if (path === '/monitor-collab' || path === '/observability' || path === '/alerts') return 'monitor-collab'
  if (path === '/wiki') return 'wiki'
  return 'dashboard'
}

export const OBS_PAGE_META: Record<ObsTabId, { title: string; desc: string }> = {
  dashboard: { title: '指标监控大盘', desc: '系统运行状态、告警规则健康度、生效路由与当日值班' },
  executive: {
    title: '管理层度量与合规大盘',
    desc: 'DORA 指标趋势、分级 SLA 错误预算、合规基线与发布全景',
  },
  logs: { title: '实时日志与链路追踪', desc: '按服务、级别与关键字检索日志并关联 Trace 调用链' },
  alerts: { title: '告警阈值与路由规则', desc: '阈值条件、持续窗口、级别、通知渠道与去重路由配置' },
  incident: {
    title: '应急协同与值班排班',
    desc: '事件处置、响应确认、时间线记录、关闭及复盘文档沉淀',
  },
  handover: { title: '一线值班交接班', desc: '汇总未闭环告警、进行中变更与交接备注，由指定接班人签收' },
  topology: { title: '业务-应用-主机依赖拓扑', desc: '应用、中间件、主机与集群依赖影响面分析' },
  portal: { title: '业务服务门户与状态页', desc: '按产品线展示健康状态、SLA、维护窗口与自助服务申请' },
  wiki: { title: '复盘知识库', desc: '应急手册、处置预案与故障复盘文档检索' },
  'ops-overview': { title: '运营总览与待办看板', desc: '业务健康度、发布审批待办、拓扑与热力图下钻' },
  'monitor-collab': { title: '监控与协同工作台', desc: '可观测指标、告警事件认领与应急协同联动' },
}

export function obsTargetName(code: string): string {
  const names: Record<string, string> = {
    CBS: '核心账务系统',
    PCC: '支付清算平台',
    RISK: '反欺诈引擎',
    DW: '数据仓库',
    MQ: '消息中台',
    MB: '手机银行',
    IAM: '统一认证',
    ECIF: '客户主数据',
    TELLER: '柜面系统',
    EB: '网上银行',
    LOS: '信贷审批',
    OPENAPI: '开放银行网关',
    GLOBAL: '全局聚合视角',
  }
  return names[code] || code
}

export function fmtObsTime(value: string | null | undefined, withSeconds = false): string {
  if (!value) return '—'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return '—'
  const p = (n: number) => String(n).padStart(2, '0')
  const base = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
  return withSeconds ? `${base}:${p(d.getSeconds())}` : base
}

export function fmtObsDuration(seconds: number): string {
  if (seconds % 60 === 0 && seconds >= 60) return `${seconds / 60} 分钟`
  return `${seconds} 秒`
}

export function fmtObsMs(ms: number): string {
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`
}

export function obsErrorMessage(err: unknown): string {
  return err instanceof Error ? err.message : '操作失败，请稍后重试'
}

export const SEVERITY_TONE: Record<string, string> = { P1: 'bad', P2: 'warn', P3: 'info', P4: 'neutral' }
export const INCIDENT_STATUS: Record<string, { label: string; tone: string }> = {
  open: { label: '待认领', tone: 'bad' },
  investigating: { label: '处置中', tone: 'warn' },
  resolved: { label: '已恢复', tone: 'ok' },
}
export const LEVEL_TONE: Record<string, string> = {
  ERROR: 'bad',
  CRITICAL: 'bad',
  WARN: 'warn',
  INFO: 'info',
  DEBUG: 'neutral',
}
export const TIMELINE_KIND: Record<string, string> = { system: '系统', notify: '通知', human: '人工', comms: '协同' }
export const CHANNEL_OPTIONS = ['钉钉', '企微', '短信', '邮件', 'Webhook']
