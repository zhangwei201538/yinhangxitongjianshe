import type { BankTabItem } from '@/components/BankOpsShell.vue'

export type InfraTabId = 'cmdb' | 'inspect' | 'dr' | 'dr-bcm' | 'middleware' | 'policy' | 'finops' | 'batch' | 'ssh'

export const VALID_INFRA_TABS = new Set<InfraTabId>([
  'cmdb',
  'inspect',
  'dr',
  'dr-bcm',
  'middleware',
  'policy',
  'finops',
  'batch',
  'ssh',
])

export const INFRA_TABS: BankTabItem[] = [
  { id: 'cmdb', label: 'CMDB 资产台账' },
  { id: 'inspect', label: '主机巡检' },
  { id: 'dr', label: '灾备切换演练' },
  { id: 'dr-bcm', label: '灾备 BCM 工作台' },
  { id: 'middleware', label: '中间件参数配置' },
  { id: 'policy', label: '网络与网关策略' },
  { id: 'finops', label: 'FinOps 容量成本' },
  { id: 'batch', label: '批量运维' },
  { id: 'ssh', label: 'Web 终端' },
]

export const INFRA_PAGE_META: Record<InfraTabId, { title: string; desc: string }> = {
  cmdb: { title: 'CMDB 主机与容器资产台账', desc: '主机连接参数、SSH 密钥 TOFU 指纹校验、在线探活与批量巡检下发' },
  inspect: {
    title: 'CMDB 主机巡检中心',
    desc: '按集群批量巡检主机连通性、SSH 指纹与资源水位，所有巡检结果写入操作审计',
  },
  dr: { title: '灾备切换演练', desc: '演练计划编制、RTO / RPO 目标设定、切换执行与回切校验，完整记录演练步骤' },
  'dr-bcm': {
    title: '业务连续性与灾备 BCM 工作台',
    desc: '核心/重要系统 RTO/RPO 达标矩阵、标准化切换 Runbook 分步执行、演练计时器与合规报告下载',
  },
  middleware: {
    title: '中间件参数配置',
    desc: 'Nginx / Tomcat / Redis / Kafka / DM8 等中间件实例参数集中维护，高风险变更留痕',
  },
  policy: { title: '网络与网关策略', desc: '东西向访问控制与 Traefik 网关路由策略统一配置、启停与优先级管理' },
  finops: {
    title: 'FinOps 容量预测与成本看板',
    desc: '资源水位预测曲线、高峰扩容建议、闲置僵尸资产与业务条线成本分摊',
  },
  batch: { title: '批量运维执行中心', desc: '多主机并发命令与脚本下发、回显聚合与执行审计' },
  ssh: { title: 'Web SSH 安全终端', desc: '受控交互式终端会话、指令留痕与离线密钥校验' },
}

export function resolveInfraTab(fullPath: string): InfraTabId {
  const queryIndex = fullPath.indexOf('?')
  if (queryIndex >= 0) {
    const params = new URLSearchParams(fullPath.slice(queryIndex + 1))
    const raw = params.get('tab')?.trim() as InfraTabId | undefined
    if (raw && VALID_INFRA_TABS.has(raw)) return raw
  }
  const path = fullPath.split('?')[0]
  if (path === '/cmdb') return 'cmdb'
  if (path === '/batch') return 'batch'
  if (path === '/ssh') return 'ssh'
  return 'cmdb'
}

export function fmtInfraTime(value: string | null | undefined): string {
  if (!value) return '—'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return '—'
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

export function infraErrorMessage(err: unknown): string {
  return err instanceof Error ? err.message : '操作失败，请稍后重试'
}

export const HOST_STATUS: Record<string, { label: string; tone: string }> = {
  online: { label: '在线', tone: 'ok' },
  degraded: { label: '降级', tone: 'warn' },
  offline: { label: '离线', tone: 'bad' },
}

export const KEY_STATE: Record<string, { label: string; tone: string }> = {
  trusted: { label: '已信任', tone: 'ok' },
  pending: { label: '待确认', tone: 'warn' },
  expired: { label: '已过期', tone: 'bad' },
}

export const TOFU_LABEL: Record<string, string> = {
  record: '记录并告警',
  auto: '自动信任',
  reject: '拒绝连接',
}

export const RISK_LABEL: Record<string, { label: string; tone: string }> = {
  low: { label: '低风险', tone: 'ok' },
  medium: { label: '中风险', tone: 'warn' },
  high: { label: '高风险', tone: 'bad' },
}

export const DRILL_STATUS: Record<string, { label: string; tone: string }> = {
  planned: { label: '待执行', tone: 'info' },
  running: { label: '执行中', tone: 'warn' },
  completed: { label: '切换完成', tone: 'ok' },
  rolled_back: { label: '已回切', tone: 'neutral' },
  failed: { label: '执行失败', tone: 'bad' },
}

export const DRILL_MODE: Record<string, string> = {
  switchover: '主备切换',
  failback: '回切演练',
}

export const INSPECTION_STATUS: Record<string, { label: string; tone: string }> = {
  passed: { label: '巡检通过', tone: 'ok' },
  warning: { label: '发现告警', tone: 'warn' },
  failed: { label: '巡检失败', tone: 'bad' },
}
