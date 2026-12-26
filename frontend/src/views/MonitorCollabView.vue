<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Activity, AtSign, BellRing, MessageSquare, Plus, RefreshCw, Siren } from '@lucide/vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import CollabDetailPanel from '@/components/collab/CollabDetailPanel.vue'
import CreateCollabModal from '@/components/collab/CreateCollabModal.vue'
import { severityMeta, statusMeta, type CollabStatus } from '@/components/collab/collabHelpers'
import ErrorBanner from '@/components/shared/ErrorBanner.vue'
import SubTabs from '@/components/shared/SubTabs.vue'
import AlertsView from '@/views/AlertsView.vue'
import ObservabilityView from '@/views/ObservabilityView.vue'
import {
  addCollaborationComment,
  getCollaboration,
  listAppMembers,
  listCollaborations,
  promoteCollaborationToWiki,
  updateCollaborationStatus,
  type AlertCollaborationItem,
  type MentionCandidateItem,
} from '@/api/bankPlatform'
import { api } from '@/api/client'
import type { AlertEvent, Paged } from '@/api/types'
import { useLatestRequest } from '@/composables/usePolling'
import { useAppContextStore } from '@/stores/appContext'
import { useUiStore } from '@/stores/ui'

type MonitorTab = 'collab' | 'observability' | 'alerts'

const monitorTabs = [
  { key: 'collab', label: '告警协同处理', icon: AtSign, testid: 'monitor-tab-collab' },
  { key: 'observability', label: '指标与实时日志', icon: Activity, testid: 'monitor-tab-observability' },
  { key: 'alerts', label: '告警规则中心', icon: BellRing, testid: 'monitor-tab-alerts' },
]

const route = useRoute()
const router = useRouter()
const appContext = useAppContextStore()
const ui = useUiStore()

function resolveMonitorTab(): MonitorTab {
  const qTab = typeof route.query.tab === 'string' ? route.query.tab : ''
  const qView = typeof route.query.view === 'string' ? route.query.view : ''
  const hasAlert = typeof route.query.alert === 'string' && route.query.alert.trim().length > 0
  if (hasAlert || qView === 'alerts' || qTab === 'alerts') return 'alerts'
  if (qView === 'observability' || qTab === 'observability') return 'observability'
  return 'collab'
}

const activeTab = ref<MonitorTab>(resolveMonitorTab())

watch(
  () => [route.query.tab, route.query.view, route.query.alert],
  () => {
    activeTab.value = resolveMonitorTab()
  },
)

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
const mentionCandidates = ref<MentionCandidateItem[]>([])

// Create collaboration modal
const createModalOpen = ref(false)
const createModalSeed = reactive({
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

async function loadMentionCandidates(appId: number): Promise<void> {
  try {
    const members = await listAppMembers(appId)
    mentionCandidates.value = Array.isArray(members) ? members : []
  } catch {
    mentionCandidates.value = []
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
    if (detail.app_id) {
      void loadMentionCandidates(detail.app_id)
    }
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

    const qCollabId = Number(route.query.collab ?? route.query.collab_id)
    const keepId =
      Number.isFinite(qCollabId) && qCollabId > 0 && list.some((item) => item.id === qCollabId)
        ? qCollabId
        : selectedCollabId.value && list.some((item) => item.id === selectedCollabId.value)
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
  createModalSeed.app_id = selectedAppId.value ?? appContext.authorizedApps[0]?.id ?? ''
  if (alertEvent) {
    createModalSeed.alert_event_id = alertEvent.id
    createModalSeed.title = `[${alertEvent.hostname}] ${alertEvent.rule_name}`.slice(0, 200)
    const sev = alertEvent.severity.toLowerCase()
    createModalSeed.severity = sev === 'critical' || sev === 'info' ? sev : 'warning'
    createModalSeed.summary = `${alertEvent.message}（当前值 ${alertEvent.current_value} / 阈值 ${alertEvent.threshold}）`
  } else {
    createModalSeed.alert_event_id = null
    createModalSeed.title = ''
    createModalSeed.severity = 'warning'
    createModalSeed.summary = ''
  }
  createModalOpen.value = true
}

async function handleCollabCreated(created: AlertCollaborationItem): Promise<void> {
  createModalOpen.value = false
  await loadCollaborations()
  await openCollaboration(created.id)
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
      added.mentions.length > 0 ? `评论已发送，已 @ 通知：${added.mentions.join(', ')}` : '排查评论已发送',
      'success',
    )
    void appContext.refreshNotifications()
  } catch (err) {
    ui.notify((err as Error).message || '发送协同评论失败', 'error')
  } finally {
    sendingComment.value = false
  }
}

async function changeStatus(nextStatus: 'open' | 'investigating' | 'resolved'): Promise<void> {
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
      item.id === collab.id ? { ...item, status: res.status, promoted_wiki_id: res.promoted_wiki_id } : item,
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
    collaborations.value = []
    selectedCollabId.value = null
    selectedCollab.value = null
    mentionCandidates.value = []
    commentDraft.value = ''
    promoteNotes.value = ''
    createModalOpen.value = false
    detailLatest.begin()
    void refreshAllCollab()
  },
  { immediate: true },
)

watch([statusFilter, severityFilter], () => {
  void loadCollaborations()
})

function applyRouteDeepLink(): void {
  const qTab = typeof route.query.tab === 'string' ? route.query.tab : ''
  if (qTab === 'collab' || qTab === 'observability' || qTab === 'alerts') {
    activeTab.value = qTab
  }
  const qCollabId = Number(route.query.collab ?? route.query.collab_id)
  if (Number.isFinite(qCollabId) && qCollabId > 0) {
    activeTab.value = 'collab'
    void openCollaboration(qCollabId)
  }
  const qAlertId = Number(route.query.create_from_alert)
  if (Number.isFinite(qAlertId) && qAlertId > 0) {
    activeTab.value = 'collab'
    const sevRaw = typeof route.query.severity === 'string' ? route.query.severity.toLowerCase() : 'warning'
    createModalSeed.app_id = selectedAppId.value ?? appContext.authorizedApps[0]?.id ?? ''
    createModalSeed.alert_event_id = qAlertId
    createModalSeed.title = (
      typeof route.query.title === 'string' ? route.query.title : `告警事件 #${qAlertId} 协同排查`
    ).slice(0, 200)
    createModalSeed.severity = sevRaw === 'critical' || sevRaw === 'info' ? sevRaw : 'warning'
    createModalSeed.summary = typeof route.query.summary === 'string' ? route.query.summary : ''
    createModalOpen.value = true
  }
}

watch(
  () => [route.query.tab, route.query.collab_id, route.query.create_from_alert],
  () => {
    applyRouteDeepLink()
  },
  { immediate: true },
)
</script>

<template>
  <section class="page-shell">
    <PageHeader
      title="监控与协同"
      description="围绕告警事件发起跨团队排障协同（评论中支持 @用户名 提醒）、查看主机指标与实时 syslog 日志、管理告警规则与通知渠道，并将排障成果一键沉淀至业务 Wiki。"
    >
      <template #actions>
        <SubTabs v-model="activeTab" :tabs="monitorTabs" aria-label="监控与协同子页签" />
      </template>
    </PageHeader>

    <!-- Tab 1: Alert @Collaboration Workbench -->
    <div v-if="activeTab === 'collab'" class="space-y-4">
      <!-- Firing Alerts Quick Launch Bar -->
      <div class="surface-card space-y-2.5 p-4">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <Siren class="h-4 w-4 text-status-danger" />
            <h3 class="text-xs font-semibold text-ink-strong">当前触发中告警 ({{ firingAlerts.length }})</h3>
            <span class="text-[11px] text-ink-subtle">支持从活跃告警一键发起跨部门排障协同</span>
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
              <span>发起协同</span>
            </button>
          </div>
        </div>

        <div
          v-if="firingAlerts.length === 0"
          class="rounded-control border border-dashed border-line py-3 text-center text-xs text-ink-subtle"
        >
          当前集群无触发中 (firing) 告警，您仍可通过右上角「发起协同」创建专题排障协同单。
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
              发起协同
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

      <ErrorBanner :message="listError" show-retry @retry="loadCollaborations" />

      <!-- Two-Pane Collaboration List + Thread Detail -->
      <div class="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <!-- Left List -->
        <div class="surface-card flex flex-col gap-2 p-3 xl:col-span-5">
          <div v-if="loadingList && collaborations.length === 0" class="py-10 text-center text-xs text-ink-subtle">
            正在加载协同处理列表...
          </div>
          <div v-else-if="collaborations.length === 0" class="py-10 text-center text-xs text-ink-subtle">
            暂无告警协同单，点击上方「发起协同」启动跨团队排障。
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
        <CollabDetailPanel
          v-model:comment-draft="commentDraft"
          v-model:promote-notes="promoteNotes"
          :collab="selectedCollab"
          :loading="loadingDetail"
          :mention-candidates="mentionCandidates"
          :updating-status="updatingStatus"
          :promoting-wiki="promotingWiki"
          :sending-comment="sendingComment"
          @change-status="changeStatus"
          @promote-to-wiki="handlePromoteToWiki"
          @jump-to-promoted-wiki="jumpToPromotedWiki"
          @submit-comment="submitComment"
        />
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

    <CreateCollabModal
      v-if="createModalOpen"
      :default-app-id="createModalSeed.app_id"
      :alert-event-id="createModalSeed.alert_event_id"
      :initial-title="createModalSeed.title"
      :initial-severity="createModalSeed.severity"
      :initial-summary="createModalSeed.summary"
      @close="createModalOpen = false"
      @created="handleCollabCreated"
    />
  </section>
</template>
