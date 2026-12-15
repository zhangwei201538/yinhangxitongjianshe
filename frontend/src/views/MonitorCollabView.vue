<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Activity,
  AtSign,
  BellRing,
  BookOpenCheck,
  CheckCircle2,
  ExternalLink,
  MessageSquare,
  Plus,
  RefreshCw,
  Send,
  Siren,
} from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import AlertsView from '@/views/AlertsView.vue'
import ObservabilityView from '@/views/ObservabilityView.vue'
import {
  addCollaborationComment,
  createCollaboration,
  getCollaboration,
  listCollaborations,
  promoteCollaborationToWiki,
  updateCollaborationStatus,
  type AlertCollaborationItem,
} from '@/api/bankPlatform'
import { api } from '@/api/client'
import type { AlertEvent, Paged } from '@/api/types'
import { useLatestRequest } from '@/composables/usePolling'
import { useAppContextStore } from '@/stores/appContext'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

type MonitorTab = 'collab' | 'observability' | 'alerts'
type CollabStatus = 'open' | 'investigating' | 'resolved'

const route = useRoute()
const router = useRouter()
const appContext = useAppContextStore()
const ui = useUiStore()

const initialTab = ((): MonitorTab => {
  const qTab = typeof route.query.tab === 'string' ? route.query.tab : ''
  if (qTab === 'observability' || qTab === 'alerts') return qTab
  return 'collab'
})()

const activeTab = ref<MonitorTab>(initialTab)

// Collaborations & Firing Alerts state
const collaborations = ref<AlertCollaborationItem[]>([])
const firingAlerts = ref<AlertEvent[]>([])
const selectedCollabId = ref<number | null>(null)
const selectedCollab = ref<AlertCollaborationItem | null>(null)
const loadingList = ref(false)
const loadingDetail = ref(false)
const listError = ref('')

const statusFilter = ref<'all' | CollabStatus>('all')
const severityFilter = ref<'all' | 'critical' | 'warning' | 'info'>('all')

const commentDraft = ref('')
const sendingComment = ref(false)
const updatingStatus = ref(false)
const promoteNotes = ref('')
const promotingWiki = ref(false)

// Create collaboration modal
const createModalOpen = ref(false)
const creatingCollab = ref(false)
const createError = ref('')
const createForm = reactive({
  app_id: '' as number | '',
  alert_event_id: null as number | null,
  title: '',
  severity: 'warning' as 'critical' | 'warning' | 'info',
  summary: '',
})

const collabLatest = useLatestRequest()
const detailLatest = useLatestRequest()
const alertsLatest = useLatestRequest()

const selectedAppId = computed(() => appContext.selectedAppId)

function severityMeta(severity: string): { label: string; tone: 'danger' | 'warning' | 'info' } {
  const norm = (severity || '').toLowerCase()
  if (norm === 'critical') return { label: '严重 P1', tone: 'danger' }
  if (norm === 'warning') return { label: '告警 P2', tone: 'warning' }
  return { label: '提示 P3', tone: 'info' }
}

function statusMeta(status: string): { label: string; tone: 'danger' | 'warning' | 'success' } {
  const norm = (status || '').toLowerCase()
  if (norm === 'resolved') return { label: '已解决', tone: 'success' }
  if (norm === 'investigating') return { label: '排查中', tone: 'warning' }
  return { label: '待排查', tone: 'danger' }
}

/** Tokenize comment text to highlight @mentions safely without v-html. */
function splitMentions(content: string): Array<{ text: string; isMention: boolean }> {
  const regex = /(@[A-Za-z0-9_.-]{2,64})/g
  const parts: Array<{ text: string; isMention: boolean }> = []
  let lastIndex = 0
  for (const match of content.matchAll(regex)) {
    const idx = match.index ?? 0
    if (idx > lastIndex) {
      parts.push({ text: content.slice(lastIndex, idx), isMention: false })
    }
    parts.push({ text: match[0], isMention: true })
    lastIndex = idx + match[0].length
  }
  if (lastIndex < content.length) {
    parts.push({ text: content.slice(lastIndex), isMention: false })
  }
  return parts
}

function appendMentionToken(handle: string): void {
  const token = handle.startsWith('@') ? handle : `@${handle}`
  const current = commentDraft.value.trimEnd()
  commentDraft.value = current ? `${current} ${token} ` : `${token} `
}

async function loadFiringAlerts(): Promise<void> {
  const token = alertsLatest.begin()
  try {
    const res = await api.get<Paged<AlertEvent> | AlertEvent[]>('/alerts/events?status=firing&limit=10')
    if (!alertsLatest.isCurrent(token)) return
    firingAlerts.value = Array.isArray(res) ? res : (res.items ?? [])
  } catch {
    if (alertsLatest.isCurrent(token)) {
      firingAlerts.value = []
    }
  }
}

async function openCollaboration(collabId: number): Promise<void> {
  selectedCollabId.value = collabId
  const token = detailLatest.begin()
  loadingDetail.value = true
  try {
    const detail = await getCollaboration(collabId)
    if (!detailLatest.isCurrent(token)) return
    selectedCollab.value = detail
  } catch (err) {
    if (detailLatest.isCurrent(token)) {
      ui.notify((err as Error).message || '加载协同单详情失败', 'error')
    }
  } finally {
    if (detailLatest.isCurrent(token)) {
      loadingDetail.value = false
    }
  }
}

async function loadCollaborations(): Promise<void> {
  const token = collabLatest.begin()
  loadingList.value = true
  listError.value = ''
  try {
    const list = await listCollaborations({
      app_id: selectedAppId.value ?? undefined,
      status: statusFilter.value === 'all' ? undefined : statusFilter.value,
      severity: severityFilter.value === 'all' ? undefined : severityFilter.value,
    })
    if (!collabLatest.isCurrent(token)) return
    collaborations.value = list

    if (list.length === 0) {
      selectedCollabId.value = null
      selectedCollab.value = null
      return
    }

    const keepId =
      selectedCollabId.value && list.some((item) => item.id === selectedCollabId.value)
        ? selectedCollabId.value
        : list[0].id
    await openCollaboration(keepId)
  } catch (err) {
    if (collabLatest.isCurrent(token)) {
      listError.value = (err as Error).message || '加载告警协同列表失败'
    }
  } finally {
    if (collabLatest.isCurrent(token)) {
      loadingList.value = false
    }
  }
}

async function refreshAllCollab(): Promise<void> {
  await Promise.all([loadCollaborations(), loadFiringAlerts()])
}

function openCreateModal(alertEvent?: AlertEvent): void {
  createError.value = ''
  createForm.app_id = selectedAppId.value ?? appContext.authorizedApps[0]?.id ?? ''
  if (alertEvent) {
    createForm.alert_event_id = alertEvent.id
    createForm.title = `[${alertEvent.hostname}] ${alertEvent.rule_name}`.slice(0, 200)
    const sev = alertEvent.severity.toLowerCase()
    createForm.severity = sev === 'critical' || sev === 'info' ? sev : 'warning'
    createForm.summary = `${alertEvent.message}（当前值 ${alertEvent.current_value} / 阈值 ${alertEvent.threshold}）`
  } else {
    createForm.alert_event_id = null
    createForm.title = ''
    createForm.severity = 'warning'
    createForm.summary = ''
  }
  createModalOpen.value = true
}

async function submitCreateCollab(): Promise<void> {
  if (creatingCollab.value) return
  createError.value = ''
  if (!createForm.app_id) {
    createError.value = '请选择协同单所属业务系统'
    return
  }
  if (!createForm.title.trim()) {
    createError.value = '请输入告警协同标题'
    return
  }

  creatingCollab.value = true
  try {
    const created = await createCollaboration({
      app_id: Number(createForm.app_id),
      alert_event_id: createForm.alert_event_id ?? undefined,
      title: createForm.title.trim(),
      severity: createForm.severity,
      summary: createForm.summary.trim(),
    })
    createModalOpen.value = false
    ui.notify('告警协同处理贴已创建', 'success')
    await loadCollaborations()
    await openCollaboration(created.id)
    void appContext.refreshNotifications()
  } catch (err) {
    createError.value = (err as Error).message || '发起告警协同失败'
  } finally {
    creatingCollab.value = false
  }
}

async function submitComment(): Promise<void> {
  const collab = selectedCollab.value
  const content = commentDraft.value.trim()
  if (!collab || !content || sendingComment.value) return

  sendingComment.value = true
  try {
    const added = await addCollaborationComment(collab.id, content)
    const nextComments = [...(collab.comments ?? []), added]
    selectedCollab.value = {
      ...collab,
      comments: nextComments,
      comment_count: nextComments.length,
    }
    collaborations.value = collaborations.value.map((item) =>
      item.id === collab.id ? { ...item, comment_count: nextComments.length } : item,
    )
    commentDraft.value = ''
    ui.notify(
      added.mentions.length > 0
        ? `评论已发送，已 @ 通知：${added.mentions.join(', ')}`
        : '排查评论已发送',
      'success',
    )
    void appContext.refreshNotifications()
  } catch (err) {
    ui.notify((err as Error).message || '发送协同评论失败', 'error')
  } finally {
    sendingComment.value = false
  }
}

async function changeStatus(nextStatus: CollabStatus): Promise<void> {
  const collab = selectedCollab.value
  if (!collab || updatingStatus.value || collab.status === nextStatus) return
  updatingStatus.value = true
  try {
    const updated = await updateCollaborationStatus(collab.id, { status: nextStatus })
    selectedCollab.value = {
      ...collab,
      status: updated.status,
      updated_at: updated.updated_at,
    }
    collaborations.value = collaborations.value.map((item) =>
      item.id === collab.id ? { ...item, status: updated.status, updated_at: updated.updated_at } : item,
    )
    ui.notify(`协同状态已更新为「${statusMeta(updated.status).label}」`, 'success')
  } catch (err) {
    ui.notify((err as Error).message || '更新协同状态失败', 'error')
  } finally {
    updatingStatus.value = false
  }
}

async function handlePromoteToWiki(): Promise<void> {
  const collab = selectedCollab.value
  if (!collab || promotingWiki.value) return
  promotingWiki.value = true
  try {
    const res = await promoteCollaborationToWiki(collab.id, {
      extra_notes: promoteNotes.value.trim() || undefined,
    })
    selectedCollab.value = {
      ...collab,
      status: res.status,
      promoted_wiki_id: res.promoted_wiki_id,
    }
    collaborations.value = collaborations.value.map((item) =>
      item.id === collab.id
        ? { ...item, status: res.status, promoted_wiki_id: res.promoted_wiki_id }
        : item,
    )
    promoteNotes.value = ''
    ui.notify(`已一键沉淀至业务 Wiki #${res.promoted_wiki_id} 并标记协同解决`, 'success')
  } catch (err) {
    ui.notify((err as Error).message || '沉淀至业务 Wiki 失败', 'error')
  } finally {
    promotingWiki.value = false
  }
}

function jumpToPromotedWiki(collab: AlertCollaborationItem): void {
  if (!collab.promoted_wiki_id) return
  appContext.selectApp(collab.app_id)
  void router.push({ path: '/wiki', query: { page_id: String(collab.promoted_wiki_id) } })
}

watch(
  selectedAppId,
  () => {
    selectedCollabId.value = null
    selectedCollab.value = null
    commentDraft.value = ''
    promoteNotes.value = ''
    detailLatest.begin()
    void refreshAllCollab()
  },
  { immediate: true },
)

watch([statusFilter, severityFilter], () => {
  void loadCollaborations()
})
</script>

<template>
  <section class="page-shell">
    <PageHeader
      title="监控与协同"
      description="围绕告警事件发起 @ 跨团队排障协同、查看主机指标与实时 syslog 日志、管理告警规则与通知渠道，并将排障成果一键沉淀至业务 Wiki。"
    >
      <template #actions>
        <div class="result-tabs" role="tablist" aria-label="监控与协同子页签">
          <button
            type="button"
            role="tab"
            data-testid="monitor-tab-collab"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'collab' }"
            :aria-selected="activeTab === 'collab'"
            @click="activeTab = 'collab'"
          >
            <AtSign class="h-3.5 w-3.5" />
            <span>告警 @ 协同处理</span>
          </button>
          <button
            type="button"
            role="tab"
            data-testid="monitor-tab-observability"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'observability' }"
            :aria-selected="activeTab === 'observability'"
            @click="activeTab = 'observability'"
          >
            <Activity class="h-3.5 w-3.5" />
            <span>指标与实时日志</span>
          </button>
          <button
            type="button"
            role="tab"
            data-testid="monitor-tab-alerts"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'alerts' }"
            :aria-selected="activeTab === 'alerts'"
            @click="activeTab = 'alerts'"
          >
            <BellRing class="h-3.5 w-3.5" />
            <span>告警规则中心</span>
          </button>
        </div>
      </template>
    </PageHeader>

    <!-- Tab 1: Alert @Collaboration Workbench -->
    <div v-if="activeTab === 'collab'" class="space-y-4">
      <!-- Firing Alerts Quick Launch Bar -->
      <div class="surface-card space-y-2.5 p-4">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <Siren class="h-4 w-4 text-status-danger" />
            <h3 class="text-xs font-semibold text-ink-strong">
              当前触发中告警 ({{ firingAlerts.length }})
            </h3>
            <span class="text-[11px] text-ink-subtle">支持从活跃告警一键发起 @ 跨部门排障协同</span>
          </div>
          <div class="flex items-center gap-2">
            <button type="button" class="btn btn-secondary btn-sm" :disabled="loadingList" @click="refreshAllCollab">
              <RefreshCw class="h-3.5 w-3.5" />
              <span>刷新</span>
            </button>
            <button
              type="button"
              data-testid="new-collab-btn"
              class="btn btn-primary btn-sm"
              @click="openCreateModal()"
            >
              <Plus class="h-3.5 w-3.5" />
              <span>发起 @ 协同</span>
            </button>
          </div>
        </div>

        <div v-if="firingAlerts.length === 0" class="rounded-control border border-dashed border-line py-3 text-center text-xs text-ink-subtle">
          当前集群无触发中 (firing) 告警，您仍可通过右上角「发起 @ 协同」创建专题排障协同单。
        </div>
        <div v-else class="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
          <div
            v-for="ev in firingAlerts"
            :key="ev.id"
            class="flex items-center justify-between gap-2 rounded-control border border-line bg-surface-raised px-3 py-2"
          >
            <div class="min-w-0">
              <div class="flex items-center gap-1.5">
                <StatusBadge :tone="severityMeta(ev.severity).tone" :label="severityMeta(ev.severity).label" />
                <span class="truncate text-xs font-semibold text-ink-strong">{{ ev.rule_name }}</span>
              </div>
              <div class="tabular-mono mt-0.5 truncate text-[11px] text-ink-muted">
                {{ ev.hostname }} · {{ ev.metric }}={{ ev.current_value }} (阈值 {{ ev.threshold }})
              </div>
            </div>
            <button
              type="button"
              :data-testid="`alert-start-collab-${ev.id}`"
              class="btn btn-secondary btn-sm shrink-0"
              @click="openCreateModal(ev)"
            >
              发起 @ 协同
            </button>
          </div>
        </div>
      </div>

      <!-- Filter Strip -->
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex flex-wrap items-center gap-2">
          <select v-model="statusFilter" aria-label="按协同状态筛选" class="cyber-input px-3 py-1.5 text-xs">
            <option value="all">全部协同状态</option>
            <option value="open">待排查 (open)</option>
            <option value="investigating">排查中 (investigating)</option>
            <option value="resolved">已解决 (resolved)</option>
          </select>
          <select v-model="severityFilter" aria-label="按严重级别筛选" class="cyber-input px-3 py-1.5 text-xs">
            <option value="all">全部级别</option>
            <option value="critical">严重 (critical)</option>
            <option value="warning">警告 (warning)</option>
            <option value="info">信息 (info)</option>
          </select>
        </div>
        <span class="tabular-mono text-xs text-ink-subtle">共 {{ collaborations.length }} 条协同记录</span>
      </div>

      <div v-if="listError" role="alert" class="rounded-control border border-rose-500/30 bg-rose-500/10 px-4 py-2 text-xs text-status-danger">
        {{ listError }}
      </div>

      <!-- Two-Pane Collaboration List + Thread Detail -->
      <div class="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <!-- Left List -->
        <div class="surface-card flex flex-col gap-2 p-3 xl:col-span-5">
          <div v-if="loadingList && collaborations.length === 0" class="py-10 text-center text-xs text-ink-subtle">
            正在加载协同处理列表...
          </div>
          <div v-else-if="collaborations.length === 0" class="py-10 text-center text-xs text-ink-subtle">
            暂无告警协同单，点击上方「发起 @ 协同」启动跨团队排障。
          </div>
          <button
            v-for="item in collaborations"
            :key="item.id"
            type="button"
            :data-testid="`collab-list-item-${item.id}`"
            class="flex w-full flex-col gap-1.5 rounded-card border p-3 text-left transition-colors"
            :class="
              selectedCollabId === item.id
                ? 'border-brand-600 bg-brand-50/50 dark:bg-brand-950/30'
                : 'border-line bg-surface-raised hover:bg-surface-hover'
            "
            @click="openCollaboration(item.id)"
          >
            <div class="flex flex-wrap items-center justify-between gap-1.5">
              <div class="flex items-center gap-1.5">
                <StatusBadge :tone="severityMeta(item.severity).tone" :label="severityMeta(item.severity).label" />
                <StatusBadge :tone="statusMeta(item.status).tone" :label="statusMeta(item.status).label" />
              </div>
              <span class="tabular-mono text-[10px] text-ink-subtle">#{{ item.id }} · {{ item.app_code }}</span>
            </div>
            <div class="text-xs font-semibold text-ink-strong">{{ item.title }}</div>
            <div class="flex flex-wrap items-center justify-between gap-2 text-[11px] text-ink-muted">
              <span>发起人: {{ item.created_by || 'system' }}</span>
              <div class="flex items-center gap-2">
                <span v-if="item.promoted_wiki_id" class="status-badge status-badge-info">
                  Wiki #{{ item.promoted_wiki_id }}
                </span>
                <span class="flex items-center gap-1 tabular-mono">
                  <MessageSquare class="h-3 w-3" />
                  {{ item.comment_count }}
                </span>
              </div>
            </div>
          </button>
        </div>

        <!-- Right Thread Detail -->
        <div class="surface-card flex flex-col gap-4 p-4 xl:col-span-7">
          <div v-if="loadingDetail && !selectedCollab" class="py-16 text-center text-xs text-ink-subtle">
            加载协同详情中...
          </div>
          <div v-else-if="!selectedCollab" class="py-16 text-center text-xs text-ink-subtle">
            请从左侧选择一条协同处理单查看详情并发送 `@` 排障评论。
          </div>
          <template v-else>
            <!-- Detail Header -->
            <div class="flex flex-wrap items-start justify-between gap-3 border-b border-line pb-3">
              <div>
                <div class="flex flex-wrap items-center gap-2">
                  <StatusBadge :tone="severityMeta(selectedCollab.severity).tone" :label="severityMeta(selectedCollab.severity).label" />
                  <StatusBadge :tone="statusMeta(selectedCollab.status).tone" :label="statusMeta(selectedCollab.status).label" />
                  <span class="tabular-mono rounded bg-surface-raised px-1.5 py-0.5 text-[11px] text-ink-muted">
                    {{ selectedCollab.app_name || selectedCollab.app_code }}
                  </span>
                </div>
                <h3 class="mt-2 text-base font-bold text-ink-strong">{{ selectedCollab.title }}</h3>
                <p class="mt-1 text-xs text-ink-muted">
                  发起人: {{ selectedCollab.created_by }} · 创建于 {{ fmtTime(selectedCollab.created_at) }}
                </p>
              </div>

              <!-- Status Controls -->
              <div class="flex flex-wrap items-center gap-1.5">
                <button
                  v-for="st in (['open', 'investigating', 'resolved'] as CollabStatus[])"
                  :key="st"
                  type="button"
                  :data-testid="`collab-status-${st}`"
                  class="btn btn-sm"
                  :class="selectedCollab.status === st ? 'btn-primary' : 'btn-secondary'"
                  :disabled="updatingStatus"
                  @click="changeStatus(st)"
                >
                  {{ statusMeta(st).label }}
                </button>
              </div>
            </div>

            <!-- Summary & Alert Snapshot -->
            <div class="rounded-card border border-line bg-surface-raised p-3 text-xs">
              <div class="font-semibold text-ink-strong">故障摘要与告警上下文</div>
              <p class="mt-1 whitespace-pre-wrap text-ink-muted">{{ selectedCollab.summary || '暂无摘要说明' }}</p>
              <div
                v-if="selectedCollab.alert_event"
                class="mt-2 grid grid-cols-2 gap-2 border-t border-line pt-2 text-[11px] sm:grid-cols-4"
              >
                <div>主机: <span class="tabular-mono text-ink-strong">{{ selectedCollab.alert_event.hostname }}</span></div>
                <div>规则: <span class="text-ink-strong">{{ selectedCollab.alert_event.rule_name }}</span></div>
                <div>
                  当前值:
                  <span class="tabular-mono font-semibold text-status-danger">
                    {{ selectedCollab.alert_event.current_value }}
                  </span>
                </div>
                <div>阈值: <span class="tabular-mono">{{ selectedCollab.alert_event.threshold }}</span></div>
              </div>
            </div>

            <!-- Promote to Business Wiki Bar -->
            <div class="rounded-card border border-line bg-surface-raised p-3">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="flex items-center gap-2">
                  <BookOpenCheck class="h-4 w-4 text-ink-brand" />
                  <span class="text-xs font-semibold text-ink-strong">故障复盘沉淀至业务 Wiki</span>
                </div>
                <div v-if="selectedCollab.promoted_wiki_id" class="flex items-center gap-2">
                  <StatusBadge tone="success" :label="`已沉淀 Wiki #${selectedCollab.promoted_wiki_id}`" />
                  <button
                    type="button"
                    class="btn btn-secondary btn-sm"
                    @click="jumpToPromotedWiki(selectedCollab)"
                  >
                    <span>打开复盘文档</span>
                    <ExternalLink class="h-3 w-3" />
                  </button>
                </div>
              </div>
              <div class="mt-2 flex flex-wrap items-center gap-2">
                <input
                  v-model="promoteNotes"
                  type="text"
                  data-testid="promote-notes-input"
                  placeholder="可选：补充根因结论或改进措施（沉淀后自动生成 Postmortem 文档并标记解决）"
                  class="cyber-input min-w-[220px] flex-1 px-3 py-1.5 text-xs"
                />
                <button
                  type="button"
                  data-testid="promote-to-wiki-btn"
                  class="btn btn-primary btn-sm shrink-0"
                  :disabled="promotingWiki"
                  @click="handlePromoteToWiki"
                >
                  <CheckCircle2 class="h-3.5 w-3.5" />
                  <span>{{ promotingWiki ? '沉淀中...' : '一键沉淀到业务 Wiki' }}</span>
                </button>
              </div>
            </div>

            <!-- Comment Stream -->
            <div class="space-y-2.5">
              <div class="flex items-center justify-between">
                <h4 class="text-xs font-semibold text-ink-strong">
                  排障协同记录 ({{ selectedCollab.comments?.length ?? 0 }})
                </h4>
                <div class="flex items-center gap-1 text-[11px]">
                  <span class="text-ink-subtle">快捷 @:</span>
                  <button
                    v-for="handle in ['ops_bob', 'dev_alice', 'admin']"
                    :key="handle"
                    type="button"
                    class="rounded border border-line bg-surface-raised px-1.5 py-0.5 font-mono text-[10px] text-ink-brand hover:bg-surface-hover"
                    @click="appendMentionToken(handle)"
                  >
                    @{{ handle }}
                  </button>
                </div>
              </div>

              <div class="max-h-64 space-y-2 overflow-y-auto rounded-card border border-line bg-surface-raised p-3">
                <div
                  v-if="!selectedCollab.comments || selectedCollab.comments.length === 0"
                  class="py-6 text-center text-xs text-ink-subtle"
                >
                  暂无排障评论，发送首条评论并 `@用户名` 可立即触发站内消息提醒。
                </div>
                <div
                  v-for="c in selectedCollab.comments ?? []"
                  :key="c.id"
                  class="rounded-control border border-line bg-surface p-2.5 text-xs"
                >
                  <div class="flex items-center justify-between gap-2 text-[11px] text-ink-subtle">
                    <span class="font-semibold text-ink-strong">{{ c.author_username || 'system' }}</span>
                    <span class="tabular-mono">{{ fmtTime(c.created_at) }}</span>
                  </div>
                  <p class="mt-1 whitespace-pre-wrap text-ink">
                    <template v-for="(seg, sIdx) in splitMentions(c.content)" :key="sIdx">
                      <span
                        v-if="seg.isMention"
                        class="rounded bg-brand-600/15 px-1 font-mono font-semibold text-ink-brand"
                      >
                        {{ seg.text }}
                      </span>
                      <template v-else>{{ seg.text }}</template>
                    </template>
                  </p>
                </div>
              </div>

              <!-- Comment Composer -->
              <div class="flex gap-2">
                <input
                  v-model="commentDraft"
                  type="text"
                  data-testid="collab-comment-input"
                  placeholder="输入排查进展，使用 @用户名 提醒相关开发/运维人员..."
                  class="cyber-input flex-1 px-3 py-2 text-xs"
                  @keyup.enter="submitComment"
                />
                <button
                  type="button"
                  data-testid="collab-comment-submit"
                  class="btn btn-primary btn-sm shrink-0"
                  :disabled="sendingComment || !commentDraft.trim()"
                  @click="submitComment"
                >
                  <Send class="h-3.5 w-3.5" />
                  <span>{{ sendingComment ? '发送中...' : '发送评论' }}</span>
                </button>
              </div>
            </div>
          </template>
        </div>
      </div>
    </div>

    <!-- Tab 2: Observability (Reused Existing View) -->
    <div v-else-if="activeTab === 'observability'" class="-mx-4 -my-4">
      <ObservabilityView />
    </div>

    <!-- Tab 3: Alert Rules & Channels (Reused Existing View) -->
    <div v-else class="-mx-4 -my-4">
      <AlertsView />
    </div>

    <!-- Create Collaboration Modal -->
    <BaseModal
      v-if="createModalOpen"
      title="发起告警 @ 协同处理"
      width-class="max-w-lg"
      :close-on-overlay="false"
      @close="createModalOpen = false"
    >
      <form
        id="create-collab-form"
        data-testid="create-collab-modal"
        class="space-y-3 text-ink"
        @submit.prevent="submitCreateCollab"
      >
        <div
          v-if="createError"
          role="alert"
          class="rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
        >
          {{ createError }}
        </div>

        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">所属业务系统 *</label>
          <select v-model="createForm.app_id" data-testid="create-collab-app" class="cyber-input w-full px-3 py-1.5 text-xs">
            <option value="">请选择已授权应用</option>
            <option v-for="app in appContext.authorizedApps" :key="app.id" :value="app.id">
              {{ app.name }} ({{ app.code }})
            </option>
          </select>
        </div>

        <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div class="sm:col-span-2">
            <label class="mb-1 block text-xs font-medium text-ink-muted">协同主题 *</label>
            <input
              v-model="createForm.title"
              type="text"
              data-testid="create-collab-title"
              placeholder="简述故障现象"
              class="cyber-input w-full px-3 py-1.5 text-xs"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">级别</label>
            <select v-model="createForm.severity" class="cyber-input w-full px-3 py-1.5 text-xs">
              <option value="critical">严重 (critical)</option>
              <option value="warning">警告 (warning)</option>
              <option value="info">信息 (info)</option>
            </select>
          </div>
        </div>

        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">排查上下文与 @ 提及人员</label>
          <textarea
            v-model="createForm.summary"
            rows="3"
            data-testid="create-collab-summary"
            placeholder="补充报错现象，可使用 @ops_bob 等触发站内通知"
            class="cyber-input w-full px-3 py-2 text-xs"
          ></textarea>
        </div>
      </form>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="createModalOpen = false">取消</button>
        <button
          type="submit"
          form="create-collab-form"
          data-testid="create-collab-submit"
          class="btn btn-primary btn-sm"
          :disabled="creatingCollab"
        >
          {{ creatingCollab ? '创建中...' : '发起协同' }}
        </button>
      </template>
    </BaseModal>
  </section>
</template>
