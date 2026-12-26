<script setup lang="ts">
import { computed, getCurrentInstance, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ChannelModal from '@/components/modals/ChannelModal.vue'
import RuleModal from '@/components/modals/RuleModal.vue'
import PaginationBar from '@/components/PaginationBar.vue'
import ErrorBanner from '@/components/shared/ErrorBanner.vue'
import { api } from '@/api/client'
import { useListQuery } from '@/composables/useListQuery'
import { useLatestRequest } from '@/composables/usePolling'
import { useAuthStore } from '@/stores/auth'
import { useCmdbStore } from '@/stores/cmdb'
import { useSystemStore } from '@/stores/system'
import { useUiStore } from '@/stores/ui'
import { statusBadgeClass, statusLabel } from '@/utils/display'
import { fmtTime } from '@/utils/time'
import type { AlertEvent, AlertRule, EvaluateResult, NotificationChannel, Paged } from '@/api/types'

const auth = useAuthStore()
const cmdb = useCmdbStore()
const system = useSystemStore()
const ui = useUiStore()
const router = useRouter()
const hasRoute = Boolean(getCurrentInstance()?.appContext.config.globalProperties.$route)
const route = hasRoute ? useRoute() : null

const subTab = ref<'events' | 'rules' | 'channels'>('events')
const events = ref<AlertEvent[]>([])
const eventTotal = ref(0)
const eventsLoading = ref(false)
const eventsError = ref('')
const eventsLoaded = ref(false)
const focusedAlertId = ref<number | null>(null)
const alertDeepLinkError = ref('')
const rules = ref<AlertRule[]>([])
const channels = ref<NotificationChannel[]>([])
const listsLoading = ref(false)
// 事件 / 规则 / 渠道三类实体的 id 可能重复，用 "类型:id" 复合键互不干扰。
const busyKeys = ref(new Set<string>())
const evaluating = ref(false)

function isBusy(kind: 'event' | 'rule' | 'channel', id: number): boolean {
  return busyKeys.value.has(`${kind}:${id}`)
}

function setBusy(kind: 'event' | 'rule' | 'channel', id: number, busy: boolean): void {
  const key = `${kind}:${id}`
  if (busy) busyKeys.value.add(key)
  else busyKeys.value.delete(key)
}

const SILENCE_CHOICES: Array<{ label: string; minutes: number }> = [
  { label: '15 分钟', minutes: 15 },
  { label: '30 分钟', minutes: 30 },
  { label: '1 小时', minutes: 60 },
  { label: '2 小时', minutes: 120 },
  { label: '4 小时', minutes: 240 },
  { label: '24 小时', minutes: 1440 },
]
const DEFAULT_SILENCE_MINUTES = 30
// Per-rule silence duration: changing one card's selector must not change others.
const silenceMinutesByRule = reactive<Record<number, number>>({})
function silenceMinutesFor(ruleId: number): number {
  return silenceMinutesByRule[ruleId] ?? DEFAULT_SILENCE_MINUTES
}
function silenceMinutesLabelFor(ruleId: number): string {
  const minutes = silenceMinutesFor(ruleId)
  return SILENCE_CHOICES.find((choice) => choice.minutes === minutes)?.label ?? `${minutes} 分`
}
function setSilenceMinutes(ruleId: number, minutes: number): void {
  silenceMinutesByRule[ruleId] = minutes
}

const eventFilter = reactive({ status: 'ALL', severity: 'ALL' })
const ruleModalOpen = ref(false)
const editingRule = ref<AlertRule | null>(null)
const channelModalOpen = ref(false)
const editingChannel = ref<NotificationChannel | null>(null)

const eventsLatest = useLatestRequest()
const listsLatest = useLatestRequest()

const groups = computed(() => cmdb.meta.groups)

// 事件 / 规则 / 渠道共用 display.ts 的状态样式与中文标签。
const DISPATCH_STATUS_LABELS: Record<string, string> = {
  sent: '已发送',
  success: '已发送',
  failed: '发送失败',
  pending: '待发送',
  none: '未分发',
}

/** 通知分发状态统一为中文；兼容后端 `渠道(OK/FAIL)` 的英文标记。 */
function dispatchStatusLabel(status: string): string {
  const raw = (status || '').trim()
  if (!raw) return '未分发'
  const exact = DISPATCH_STATUS_LABELS[raw.toLowerCase()]
  if (exact) return exact
  return raw.replace(/\bOK\b/g, '已发送').replace(/\bFAIL\b/g, '发送失败')
}

const { page, pageSize, toggleSort, sortIndicator, buildBaseParams } = useListQuery({
  initialSortBy: 'fired_at',
  initialSortOrder: 'desc',
  defaultNewSortOrder: 'desc',
  onLoad: loadEvents,
  watchSources: () => [eventFilter.status, eventFilter.severity],
})

function getRequestedAlertParam(): string {
  if (route) {
    const raw = Array.isArray(route.query.alert) ? route.query.alert[0] : route.query.alert
    return typeof raw === 'string' ? raw.trim() : ''
  }
  if (typeof window !== 'undefined') {
    return (new URLSearchParams(window.location.search).get('alert') || '').trim()
  }
  return ''
}

function syncFocusedAlert(): void {
  const raw = getRequestedAlertParam()
  if (!raw) {
    focusedAlertId.value = null
    alertDeepLinkError.value = ''
    return
  }
  subTab.value = 'events'
  const numId = Number(raw)
  if (!Number.isInteger(numId) || numId < 1) {
    focusedAlertId.value = null
    alertDeepLinkError.value = `告警事件编号无效（alert=${raw}）。`
    return
  }
  if (!eventsLoaded.value) return
  const matched = events.value.find((ev) => ev.id === numId)
  if (matched) {
    focusedAlertId.value = matched.id
    alertDeepLinkError.value = ''
  } else {
    focusedAlertId.value = null
    alertDeepLinkError.value = `未找到目标告警事件（alert=${raw}），可能已关闭或编号无效。`
  }
}

async function loadEvents(): Promise<void> {
  const token = eventsLatest.begin()
  eventsLoading.value = true
  eventsError.value = ''
  try {
    const params = buildBaseParams(true)
    if (eventFilter.status !== 'ALL') params.set('status', eventFilter.status)
    if (eventFilter.severity !== 'ALL') params.set('severity', eventFilter.severity)
    const response = await api.get<Paged<AlertEvent> | AlertEvent[]>(`/alerts/events?${params.toString()}`)
    if (!eventsLatest.isCurrent(token)) return
    const data: Paged<AlertEvent> = Array.isArray(response)
      ? { items: response, page: 1, page_size: response.length || pageSize.value, total: response.length }
      : response
    events.value = data.items
    eventTotal.value = data.total
    eventsLoaded.value = true
    syncFocusedAlert()
  } catch (error) {
    if (eventsLatest.isCurrent(token)) eventsError.value = (error as Error).message
  } finally {
    if (eventsLatest.isCurrent(token)) eventsLoading.value = false
  }
}

if (route) {
  watch(
    () => route.query.alert,
    () => {
      syncFocusedAlert()
    },
  )
}

async function loadLists(): Promise<void> {
  const token = listsLatest.begin()
  listsLoading.value = true
  try {
    const [ruleRows, channelRows] = await Promise.all([
      api.get<AlertRule[]>('/alerts/rules'),
      api.get<NotificationChannel[]>('/alerts/channels'),
    ])
    if (!listsLatest.isCurrent(token)) return
    rules.value = ruleRows
    channels.value = channelRows
  } catch (error) {
    if (listsLatest.isCurrent(token)) ui.notify((error as Error).message, 'error')
  } finally {
    if (listsLatest.isCurrent(token)) listsLoading.value = false
  }
}

async function loadAll(): Promise<void> {
  await Promise.all([loadEvents(), loadLists(), cmdb.loadMeta()])
}

async function act(event: AlertEvent, action: 'ack' | 'resolve'): Promise<void> {
  if (isBusy('event', event.id)) return
  setBusy('event', event.id, true)
  try {
    if (action === 'ack') {
      await api.post(`/alerts/events/${event.id}/ack`, {})
    } else {
      await api.post(`/alerts/events/${event.id}/resolve`, {})
    }
    ui.notify(action === 'ack' ? `告警 #${event.id} 已确认` : `告警 #${event.id} 已标记解决`, 'success')
    await loadEvents()
    // 确认/解决会改变 firing_alerts_count 与 KPI 分布，同步刷新仪表盘缓存。
    void system.loadOverview(true)
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    setBusy('event', event.id, false)
  }
}

const evaluateResult = ref<EvaluateResult | null>(null)

async function evaluateNow(): Promise<void> {
  if (evaluating.value) return
  evaluating.value = true
  evaluateResult.value = null
  try {
    const result = await api.post<EvaluateResult>('/alerts/evaluate', {})
    evaluateResult.value = result
    const skipped = result.skipped_rules?.length ?? 0
    ui.notify(
      skipped > 0
        ? `规则引擎评估完成：新触发 ${result.triggered_count} 条告警，${skipped} 条规则跳过（见下方详情）`
        : `规则引擎评估完成，新触发 ${result.triggered_count} 条告警`,
      skipped > 0 ? 'warning' : 'info',
    )
    await loadEvents()
    void system.loadOverview(true)
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    evaluating.value = false
  }
}

function startCollaborationFromAlert(event: AlertEvent): void {
  void router.push({
    path: '/monitor-collab',
    query: {
      tab: 'collab',
      create_from_alert: String(event.id),
      title: `[${event.hostname}] ${event.rule_name}`,
      severity: event.severity,
      summary: event.message,
    },
  })
}

function openCreateRule(): void {
  editingRule.value = null
  ruleModalOpen.value = true
}

function openEditRule(rule: AlertRule): void {
  editingRule.value = rule
  ruleModalOpen.value = true
}

async function onRuleSaved(): Promise<void> {
  ruleModalOpen.value = false
  ui.notify(editingRule.value ? '告警规则更新成功' : '告警规则创建成功', 'success')
  await loadLists()
}

async function toggleRule(rule: AlertRule): Promise<void> {
  if (isBusy('rule', rule.id)) return
  setBusy('rule', rule.id, true)
  try {
    await api.put(`/alerts/rules/${rule.id}`, { enabled: !rule.enabled })
    await loadLists()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    setBusy('rule', rule.id, false)
  }
}

async function silenceRule(rule: AlertRule, minutes: number): Promise<void> {
  if (isBusy('rule', rule.id)) return
  setBusy('rule', rule.id, true)
  try {
    await api.post(`/alerts/rules/${rule.id}/silence`, { minutes })
    ui.notify(minutes > 0 ? `规则「${rule.name}」已静默 ${minutes} 分钟` : '已解除规则静默', 'success')
    await loadLists()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    setBusy('rule', rule.id, false)
  }
}

async function deleteRule(rule: AlertRule): Promise<void> {
  // 删除请求在途时禁止重复发起（双击防护）。
  if (isBusy('rule', rule.id)) return
  const ok = await ui.confirmDialog({
    title: '删除告警规则',
    message: `确认永久删除告警规则「${rule.name}」？`,
    confirmText: '确认删除',
    danger: true,
  })
  if (!ok) return
  setBusy('rule', rule.id, true)
  try {
    await api.del(`/alerts/rules/${rule.id}`)
    ui.notify(`已删除规则「${rule.name}」`, 'success')
    await loadLists()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    setBusy('rule', rule.id, false)
  }
}

function openCreateChannel(): void {
  editingChannel.value = null
  channelModalOpen.value = true
}

function openEditChannel(channel: NotificationChannel): void {
  editingChannel.value = channel
  channelModalOpen.value = true
}

async function onChannelSaved(): Promise<void> {
  channelModalOpen.value = false
  ui.notify(editingChannel.value ? '通知渠道已更新' : '告警通知渠道已添加', 'success')
  await loadLists()
}

async function testChannel(channel: NotificationChannel): Promise<void> {
  if (isBusy('channel', channel.id)) return
  setBusy('channel', channel.id, true)
  try {
    const result = await api.post<{ ok: boolean; detail: string }>(`/alerts/channels/${channel.id}/test`, {})
    ui.notify(`${channel.name}: ${result.detail}`, result.ok ? 'success' : 'error')
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    setBusy('channel', channel.id, false)
  }
}

async function deleteChannel(channel: NotificationChannel): Promise<void> {
  if (isBusy('channel', channel.id)) return
  const ok = await ui.confirmDialog({
    title: '删除通知渠道',
    message: `确认删除告警通知渠道「${channel.name}」？`,
    confirmText: '确认删除',
    danger: true,
  })
  if (!ok) return
  setBusy('channel', channel.id, true)
  try {
    await api.del(`/alerts/channels/${channel.id}`)
    ui.notify(`已删除渠道「${channel.name}」`, 'success')
    await loadLists()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    setBusy('channel', channel.id, false)
  }
}

void loadAll()
</script>

<template>
  <section class="space-y-5 p-4 sm:p-6">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="result-tabs" role="tablist" aria-label="告警子视图切换">
        <button
          type="button"
          role="tab"
          class="result-tab"
          :class="{ 'result-tab-active': subTab === 'events' }"
          :aria-selected="subTab === 'events'"
          @click="subTab = 'events'"
        >
          告警事件 ({{ eventTotal }})
        </button>
        <button
          type="button"
          role="tab"
          class="result-tab"
          :class="{ 'result-tab-active': subTab === 'rules' }"
          :aria-selected="subTab === 'rules'"
          @click="subTab = 'rules'"
        >
          规则引擎 ({{ rules.length }})
        </button>
        <button
          type="button"
          role="tab"
          class="result-tab"
          :class="{ 'result-tab-active': subTab === 'channels' }"
          :aria-selected="subTab === 'channels'"
          @click="subTab = 'channels'"
        >
          多渠道通知 ({{ channels.length }})
        </button>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <template v-if="subTab === 'events'">
          <select
            v-model="eventFilter.status"
            class="cyber-input rounded-control px-2.5 py-1.5 text-xs"
            aria-label="按告警状态筛选"
          >
            <option value="ALL">全部状态</option>
            <option value="firing">触发中 (firing)</option>
            <option value="acknowledged">已确认 (acknowledged)</option>
            <option value="resolved">已解决 (resolved)</option>
          </select>
          <select
            v-model="eventFilter.severity"
            class="cyber-input rounded-control px-2.5 py-1.5 text-xs"
            aria-label="按告警级别筛选"
          >
            <option value="ALL">全部级别</option>
            <option value="critical">严重 (critical)</option>
            <option value="warning">警告 (warning)</option>
            <option value="info">信息 (info)</option>
          </select>
        </template>
        <button
          v-if="auth.isOperator"
          type="button"
          class="btn btn-secondary btn-sm disabled:opacity-50"
          :disabled="evaluating"
          @click="evaluateNow"
        >
          {{ evaluating ? '评估中...' : '立即评估规则' }}
        </button>
        <button
          v-if="auth.isOperator && subTab === 'rules'"
          type="button"
          class="btn btn-primary btn-sm"
          @click="openCreateRule"
        >
          + 新增规则
        </button>
        <button
          v-if="auth.isOperator && subTab === 'channels'"
          type="button"
          class="btn btn-primary btn-sm"
          @click="openCreateChannel"
        >
          + 新增渠道
        </button>
      </div>
    </div>

    <ErrorBanner :message="eventsError" />

    <div
      v-if="alertDeepLinkError"
      class="rounded-control border border-rose-500/40 bg-rose-50 px-4 py-3 text-xs text-rose-800"
      role="alert"
      data-testid="alert-deeplink-error"
    >
      {{ alertDeepLinkError }}
    </div>

    <div
      v-if="evaluateResult && evaluateResult.skipped_rules.length > 0"
      class="rounded-control border border-status-warning/40 bg-amber-500/10 px-4 py-2 text-xs text-status-warning"
    >
      <div class="mb-1 font-medium">本轮评估跳过了 {{ evaluateResult.skipped_rules.length }} 条规则：</div>
      <ul class="space-y-0.5">
        <li v-for="skipped in evaluateResult.skipped_rules" :key="skipped.rule_id">
          「{{ skipped.rule_name }}」(#{{ skipped.rule_id }})：{{ skipped.error }}
        </li>
      </ul>
    </div>

    <div v-if="subTab === 'events'" class="table-shell">
      <div class="overflow-x-auto">
        <table class="w-full text-left text-xs">
          <thead class="border-b border-line bg-surface-raised text-ink-muted">
            <tr>
              <th scope="col" class="px-4 py-3">
                <button type="button" class="hover:text-ink-brand" @click="toggleSort('severity')">
                  级别 / 状态 {{ sortIndicator('severity') }}
                </button>
              </th>
              <th scope="col" class="px-4 py-3">
                <button type="button" class="hover:text-ink-brand" @click="toggleSort('hostname')">
                  节点 / 规则 {{ sortIndicator('hostname') }}
                </button>
              </th>
              <th scope="col" class="px-4 py-3">告警详情</th>
              <th scope="col" class="px-4 py-3">通知分发</th>
              <th scope="col" class="px-4 py-3">
                <button type="button" class="hover:text-ink-brand" @click="toggleSort('fired_at')">
                  触发时间 {{ sortIndicator('fired_at') }}
                </button>
              </th>
              <th scope="col" class="px-4 py-3 text-right">处置</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-line-subtle">
            <template v-if="eventsLoading && events.length === 0">
              <tr v-for="index in 5" :key="`skeleton-${index}`" class="animate-pulse">
                <td colspan="6" class="px-4 py-6"><div class="h-4 w-full rounded bg-surface-sunken"></div></td>
              </tr>
            </template>
            <tr v-else-if="events.length === 0">
              <td colspan="6" class="px-4 py-10 text-center text-ink-muted">当前筛选条件下无告警事件</td>
            </tr>
            <tr
              v-for="event in events"
              :key="event.id"
              class="hover:bg-surface-hover"
              :class="{ 'bg-rose-50/70 ring-1 ring-inset ring-rose-500': focusedAlertId === event.id }"
              :data-testid="focusedAlertId === event.id ? 'alert-deeplink-target' : undefined"
            >
              <td class="space-x-1 whitespace-nowrap px-4 py-3">
                <span :class="statusBadgeClass(event.severity)">
                  {{ statusLabel(event.severity) }}
                </span>
                <span :class="statusBadgeClass(event.status)">
                  {{ statusLabel(event.status) }}
                </span>
              </td>
              <td class="px-4 py-3">
                <div class="font-medium text-ink-strong">{{ event.hostname }}</div>
                <div class="text-ink-muted">{{ event.rule_name }}</div>
              </td>
              <td class="max-w-md px-4 py-3 text-ink">{{ event.message }}</td>
              <td class="whitespace-nowrap px-4 py-3 text-ink-muted">
                {{ dispatchStatusLabel(event.dispatch_status) }}
              </td>
              <td class="whitespace-nowrap px-4 py-3 font-mono text-ink-subtle">{{ fmtTime(event.fired_at) }}</td>
              <td class="space-x-1.5 whitespace-nowrap px-4 py-3 text-right">
                <button
                  v-if="event.status !== 'resolved'"
                  type="button"
                  :data-testid="`alert-collab-btn-${event.id}`"
                  class="btn btn-secondary btn-sm"
                  @click="startCollaborationFromAlert(event)"
                >
                  发起协同
                </button>
                <template v-if="auth.isOperator">
                  <button
                    v-if="event.status === 'firing'"
                    type="button"
                    class="btn btn-secondary btn-sm disabled:opacity-50"
                    :disabled="isBusy('event', event.id)"
                    @click="act(event, 'ack')"
                  >
                    确认
                  </button>
                  <button
                    v-if="event.status !== 'resolved'"
                    type="button"
                    class="btn btn-primary btn-sm disabled:opacity-50"
                    :disabled="isBusy('event', event.id)"
                    @click="act(event, 'resolve')"
                  >
                    解决
                  </button>
                </template>
                <span v-if="event.status === 'resolved'" class="text-ink-subtle">已关闭</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <PaginationBar v-model:page="page" v-model:page-size="pageSize" :total="eventTotal" />
    </div>

    <div v-else-if="subTab === 'rules'" class="grid grid-cols-1 gap-4 md:grid-cols-2">
      <template v-if="listsLoading && rules.length === 0">
        <div v-for="index in 4" :key="`rule-skeleton-${index}`" class="surface-card animate-pulse rounded-card p-4">
          <div class="h-4 w-40 rounded bg-surface-sunken"></div>
          <div class="mt-3 h-8 w-full rounded bg-surface-raised"></div>
          <div class="mt-3 h-4 w-2/3 rounded bg-surface-raised"></div>
        </div>
      </template>
      <div
        v-else-if="rules.length === 0"
        class="surface-card rounded-card p-8 text-center text-xs text-ink-muted md:col-span-2"
      >
        尚未配置告警规则
      </div>
      <div v-for="rule in rules" :key="rule.id" class="surface-card space-y-2.5 rounded-card p-4">
        <div class="flex items-center justify-between gap-2">
          <div class="text-sm font-semibold text-ink-strong">{{ rule.name }}</div>
          <span :class="statusBadgeClass(rule.severity)">
            {{ statusLabel(rule.severity) }}
          </span>
        </div>
        <div class="rounded-control border border-line bg-surface-raised px-3 py-2 font-mono text-xs text-ink">
          条件: {{ rule.metric }} {{ rule.operator }} {{ rule.threshold }} · 范围: {{ rule.target_group }} · 持续:
          {{ rule.for_seconds ?? 0 }}s · 降噪: {{ rule.denoise_window_seconds }}s · 绑定渠道:
          {{ (rule.channel_ids || []).length }} 个
        </div>
        <div class="flex flex-wrap items-center justify-between gap-2 pt-1 text-xs">
          <div class="flex items-center gap-2">
            <span class="status-badge" :class="rule.enabled ? 'status-badge-success' : 'status-badge-neutral'">
              {{ rule.enabled ? '已启用' : '已停用' }}
            </span>
            <span v-if="rule.is_silenced" class="status-badge status-badge-warning">
              静默至 {{ fmtTime(rule.silenced_until) }}
            </span>
          </div>
          <div v-if="auth.isOperator" class="flex flex-wrap items-center gap-1.5">
            <button type="button" class="btn btn-secondary btn-sm" @click="openEditRule(rule)">编辑</button>
            <button
              type="button"
              class="btn btn-secondary btn-sm disabled:opacity-50"
              :disabled="isBusy('rule', rule.id)"
              @click="toggleRule(rule)"
            >
              {{ rule.enabled ? '停用' : '启用' }}
            </button>
            <button
              type="button"
              class="btn btn-secondary btn-sm disabled:opacity-50"
              :disabled="isBusy('rule', rule.id)"
              @click="silenceRule(rule, rule.is_silenced ? 0 : silenceMinutesFor(rule.id))"
            >
              {{ rule.is_silenced ? '解除静默' : `静默${silenceMinutesLabelFor(rule.id)}` }}
            </button>
            <select
              v-if="!rule.is_silenced"
              :value="silenceMinutesFor(rule.id)"
              class="cyber-input rounded-control px-1.5 py-1 text-[11px]"
              :aria-label="`选择规则「${rule.name}」的静默时长`"
              @change="setSilenceMinutes(rule.id, Number(($event.target as HTMLSelectElement).value))"
            >
              <option v-for="choice in SILENCE_CHOICES" :key="choice.minutes" :value="choice.minutes">
                {{ choice.label }}
              </option>
            </select>
            <button
              v-if="auth.isAdmin"
              type="button"
              class="btn btn-danger btn-sm disabled:opacity-50"
              :disabled="isBusy('rule', rule.id)"
              @click="deleteRule(rule)"
            >
              删除
            </button>
          </div>
        </div>
      </div>
    </div>

    <div v-else class="grid grid-cols-1 gap-4 md:grid-cols-2">
      <template v-if="listsLoading && channels.length === 0">
        <div
          v-for="index in 4"
          :key="`channel-skeleton-${index}`"
          class="surface-card flex animate-pulse items-center justify-between rounded-card p-4"
        >
          <div class="h-8 w-40 rounded bg-surface-sunken"></div>
          <div class="h-6 w-16 rounded bg-surface-raised"></div>
        </div>
      </template>
      <div
        v-else-if="channels.length === 0"
        class="surface-card rounded-card p-8 text-center text-xs text-ink-muted md:col-span-2"
      >
        尚未配置告警通知渠道
      </div>
      <div
        v-for="channel in channels"
        :key="channel.id"
        class="surface-card flex items-center justify-between gap-3 rounded-card p-4"
      >
        <div class="min-w-0">
          <div class="flex items-center gap-2">
            <span class="truncate text-sm font-semibold text-ink-strong">{{ channel.name }}</span>
            <span class="status-badge" :class="channel.enabled ? 'status-badge-success' : 'status-badge-neutral'">
              {{ channel.enabled ? '已启用' : '已停用' }}
            </span>
          </div>
          <div class="mt-1 truncate text-xs text-ink-muted">
            类型: <span class="uppercase">{{ channel.channel_type }}</span> ·
            {{ channel.config.webhook_url || channel.config.url || channel.config.smtp_host || '已配置' }}
          </div>
        </div>
        <div v-if="auth.isOperator" class="flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="isBusy('channel', channel.id)"
            @click="testChannel(channel)"
          >
            测试
          </button>
          <button type="button" class="btn btn-secondary btn-sm" @click="openEditChannel(channel)">编辑</button>
          <button
            v-if="auth.isAdmin"
            type="button"
            class="btn btn-danger btn-sm disabled:opacity-50"
            :disabled="isBusy('channel', channel.id)"
            @click="deleteChannel(channel)"
          >
            删除
          </button>
        </div>
      </div>
    </div>

    <RuleModal
      v-if="ruleModalOpen"
      :rule="editingRule"
      :channels="channels"
      :groups="groups"
      @close="ruleModalOpen = false"
      @saved="onRuleSaved"
    />
    <ChannelModal
      v-if="channelModalOpen"
      :channel="editingChannel"
      @close="channelModalOpen = false"
      @saved="onChannelSaved"
    />
  </section>
</template>
