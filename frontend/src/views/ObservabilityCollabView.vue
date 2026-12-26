<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import BankOpsShell from '@/components/BankOpsShell.vue'
import MobileActionBar, { type MobileActionItem } from '@/components/MobileActionBar.vue'
import ObsDashboardTab from '@/components/observability/ObsDashboardTab.vue'
import ObsModalsHost from '@/components/observability/ObsModalsHost.vue'
import { useObsData } from '@/composables/useObsData'
import { useObsIncidentsWiki } from '@/composables/useObsIncidentsWiki'
import { useObsRules } from '@/composables/useObsRules'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import {
  INCIDENT_STATUS,
  OBS_PAGE_META,
  obsTabFromQuery,
  obsTargetName,
  resolveObsTab,
  type ObsTabId,
} from '@/utils/obsFormat'

const ObsLogsTracesTab = defineAsyncComponent(() => import('@/components/observability/ObsLogsTracesTab.vue'))
const ObsAlertsTab = defineAsyncComponent(() => import('@/components/observability/ObsAlertsTab.vue'))
const ObsIncidentTab = defineAsyncComponent(() => import('@/components/observability/ObsIncidentTab.vue'))
const ObsWikiTab = defineAsyncComponent(() => import('@/components/observability/ObsWikiTab.vue'))
const DashboardView = defineAsyncComponent(() => import('@/views/DashboardView.vue'))
const MonitorCollabView = defineAsyncComponent(() => import('@/views/MonitorCollabView.vue'))
const ServicePortalView = defineAsyncComponent(() => import('@/views/ServicePortalView.vue'))
const ShiftHandoverPanel = defineAsyncComponent(() => import('@/components/observability/ShiftHandoverPanel.vue'))
const TopologyImpactPanel = defineAsyncComponent(() => import('@/components/observability/TopologyImpactPanel.vue'))
const ExecutiveMetricsPanel = defineAsyncComponent(() => import('@/components/metrics/ExecutiveMetricsPanel.vue'))
const ReleaseJourneyTimeline = defineAsyncComponent(() => import('@/components/metrics/ReleaseJourneyTimeline.vue'))

const router = useRouter()
const appContext = useAppContextStore()
const auth = useAuthStore()
const canWrite = computed(() => auth.can('operator'))
const isAdmin = computed(() => auth.can('admin'))
const currentUserName = computed(() => auth.user?.full_name || auth.user?.username || '')

function resolveInitialTab(): ObsTabId {
  const fullPath = router?.currentRoute?.value?.fullPath || window.location.pathname || ''
  return resolveObsTab(fullPath)
}

const activeTab = ref<ObsTabId>(resolveInitialTab())
watch(
  () => router?.currentRoute?.value?.fullPath,
  () => {
    const fullPath = router?.currentRoute?.value?.fullPath || ''
    const requested = obsTabFromQuery(fullPath)
    if (requested) {
      activeTab.value = requested
      return
    }
    const path = fullPath.split('?')[0]
    if (path === '/dashboard') activeTab.value = 'ops-overview'
    else if (['/monitor-collab', '/observability', '/alerts'].includes(path)) activeTab.value = 'monitor-collab'
    else if (path === '/wiki') activeTab.value = 'wiki'
  },
)

const data = useObsData()
const rulesCtrl = useObsRules({
  activeApp: data.activeApp,
  canWrite,
  isAdmin,
  notify: data.notify,
  loadRules: data.loadRules,
  loadRouting: data.loadRouting,
  loadOverview: data.loadOverview,
  loadIncidents: data.loadIncidents,
})
const incWiki = useObsIncidentsWiki({
  activeTab,
  busy: data.busy,
  canWrite,
  isAdmin,
  currentUserName,
  oncall: data.oncall,
  wikiDocs: data.wikiDocs,
  selectedWikiId: data.selectedWikiId,
  selectedWiki: data.selectedWiki,
  logFilters: data.logFilters,
  notify: data.notify,
  selectWiki: data.selectWiki,
  loadOverview: data.loadOverview,
  loadIncidents: data.loadIncidents,
  loadOncall: data.loadOncall,
  loadWiki: data.loadWiki,
  loadLogs: data.loadLogs,
  loadTraces: data.loadTraces,
})

const pageMeta = computed(() => OBS_PAGE_META[activeTab.value])

const mobileOncallActions = computed<MobileActionItem[]>(() => {
  if (!canWrite.value) return []
  if (activeTab.value === 'alerts' && data.firingRules.value.length > 0)
    return [{ id: 'create-inc', label: '发起应急协同', tone: 'danger' }]
  if (activeTab.value !== 'incident' || !incWiki.selectedIncident.value) return []
  const st = incWiki.selectedIncident.value.status
  return [
    {
      id: 'ack-investigating',
      label: '认领/处置中',
      tone: 'primary',
      disabled: st === 'investigating' || st === 'resolved',
    },
    { id: 'resolve-inc', label: '标记已恢复', disabled: st === 'resolved' },
    { id: 'focus-timeline', label: '追加时间线' },
  ]
})

function handleMobileOncallAction(actionId: string): void {
  if (actionId === 'create-inc' && data.firingRules.value[0]) incWiki.openIncidentModal(data.firingRules.value[0])
  else if (actionId === 'ack-investigating') void incWiki.changeIncidentStatus('investigating')
  else if (actionId === 'resolve-inc') void incWiki.changeIncidentStatus('resolved')
  else if (actionId === 'focus-timeline') {
    const el = document.querySelector<HTMLInputElement | HTMLTextAreaElement>('.bank-incident-timeline-input')
    el?.focus()
    el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }
}

function closeModal(name: 'trace' | 'rule' | 'routing' | 'eval' | 'incident' | 'shift' | 'wiki'): void {
  const modalMap = {
    trace: incWiki.traceModal,
    rule: rulesCtrl.ruleModal,
    routing: rulesCtrl.routingModal,
    eval: rulesCtrl.evalModal,
    incident: incWiki.incidentModal,
    shift: incWiki.shiftModal,
    wiki: incWiki.wikiModal,
  }
  modalMap[name].value = false
}

function selectTab(id: string): void {
  activeTab.value = id as ObsTabId
  data.flash.value = null
  void data.refreshTab(activeTab.value)
}

function selectApp(id: string | number): void {
  data.activeApp.value = String(id)
  if (activeTab.value === 'logs') data.traceFilters.service = 'all'
}

const incidentDeepLinkError = ref('')

function getRequestedIncidentId(): string {
  const q = router?.currentRoute?.value?.query?.incident
  const raw = Array.isArray(q) ? q[0] : q
  if (typeof raw === 'string' && raw.trim()) return raw.trim()
  return ''
}

async function resolveIncidentDeepLink(fallbackFirstId?: number): Promise<void> {
  const raw = getRequestedIncidentId()
  if (!raw) {
    incidentDeepLinkError.value = ''
    if (incWiki.selectedIncidentId.value === null && fallbackFirstId !== undefined) {
      await incWiki.selectIncident(fallbackFirstId)
    }
    return
  }
  const numId = Number(raw)
  const matched =
    Number.isInteger(numId) && numId > 0 ? data.incidents.value.find((item) => item.id === numId) : undefined
  if (matched) {
    incidentDeepLinkError.value = ''
    await incWiki.selectIncident(matched.id)
  } else {
    incWiki.selectedIncidentId.value = null
    incWiki.selectedIncident.value = null
    incidentDeepLinkError.value = `未找到目标应急事件（incident=${raw}），可能已关闭或编号无效。`
  }
}

onMounted(() => {
  void appContext.refreshApps()
  void appContext.refreshNotifications()
  void data.refreshAll(async (firstId) => {
    await resolveIncidentDeepLink(firstId)
  })
})

watch(
  () => router?.currentRoute?.value?.query?.incident,
  () => {
    if (data.incidents.value.length > 0 || getRequestedIncidentId()) {
      void resolveIncidentDeepLink()
    }
  },
)
</script>

<template>
  <BankOpsShell
    system-code="OBS-COLLAB"
    system-name="可观测性与协同中心"
    system-en="OBSERVABILITY & COLLABORATION HUB"
    system-tag="总行运维支撑平台 · 监控 / 应急 / 复盘"
    :tabs="data.tabs.value"
    :active-tab="activeTab"
    sidebar-label="监控应用 / APPLICATION"
    :sidebar-items="data.sidebarItems.value"
    :active-sidebar-id="data.activeApp.value"
    side-note-title="视角说明"
    side-note="左侧选择监控目标后，告警规则与触发状态按目标过滤；日志、链路、值班与事件保持全局视图，可按 Trace 关联定位。"
    :side-foot-lines="data.sideFootLines.value"
    @update:active-tab="selectTab"
    @select-sidebar="selectApp"
  >
    <div class="bank-view-head">
      <div>
        <p class="bank-crumb">
          当前视角 /
          <b>{{ data.activeApp.value === 'all' ? '全局聚合视角' : obsTargetName(data.activeApp.value) }}</b> /
          {{ pageMeta.title }}
        </p>
        <h1>{{ pageMeta.title }}</h1>
        <p class="bank-desc">{{ pageMeta.desc }}</p>
      </div>
      <div class="bank-actions">
        <button
          v-if="activeTab === 'logs'"
          type="button"
          class="bank-btn"
          :disabled="data.busy.value === 'logs'"
          @click="incWiki.applyLogFilters"
        >
          刷新日志
        </button>
        <button
          v-if="activeTab === 'alerts' && canWrite"
          type="button"
          class="bank-btn is-red"
          data-testid="add-rule-btn"
          @click="rulesCtrl.openRuleModal()"
        >
          ＋ 新增阈值规则
        </button>
        <button
          v-if="activeTab === 'alerts' && canWrite"
          type="button"
          class="bank-btn"
          @click="rulesCtrl.openRoutingModal()"
        >
          ＋ 新增路由规则
        </button>
        <button
          v-if="activeTab === 'incident' && canWrite"
          type="button"
          class="bank-btn is-red"
          data-testid="add-incident-btn"
          @click="incWiki.openIncidentModal()"
        >
          ＋ 发起应急事件
        </button>
        <button
          v-if="activeTab === 'wiki' && canWrite"
          type="button"
          class="bank-btn is-red"
          @click="incWiki.openWikiModal()"
        >
          ＋ 新增文档
        </button>
      </div>
    </div>

    <div v-if="!canWrite" class="bank-readonly-tip" data-testid="obs-readonly-tip">
      当前为只读角色（viewer）：可检索日志、链路、规则、事件与知识库；规则配置、事件处置与 Wiki 编辑需要 operator
      及以上角色。
    </div>
    <div v-if="incidentDeepLinkError" class="bank-error-box" role="alert" data-testid="incident-deeplink-error">
      {{ incidentDeepLinkError }}
    </div>
    <div
      v-if="data.flash.value"
      :class="[data.flash.value.tone === 'ok' ? 'bank-info-box' : 'bank-error-box', 'bank-toolbar-spread']"
      role="status"
    >
      <span>{{ data.flash.value.text }}</span>
      <button type="button" class="bank-link-btn" @click="data.flash.value = null">关闭</button>
    </div>

    <ObsDashboardTab
      v-if="activeTab === 'dashboard'"
      :overview="data.overview.value"
      :firing-rules="data.firingRules.value"
      :recent-incidents="data.recentIncidents.value"
      :firing-breakdown="data.firingBreakdown.value"
      :max-firing="data.maxFiring.value"
      @open-alert-rule="
        (rule) => {
          activeTab = 'alerts'
          data.activeApp.value = rule.target
          void data.refreshTab('alerts')
        }
      "
      @open-incident="(id) => ((activeTab = 'incident'), void incWiki.selectIncident(id))"
    />
    <ObsLogsTracesTab
      v-else-if="activeTab === 'logs'"
      v-model:log-filters="data.logFilters"
      v-model:trace-filters="data.traceFilters"
      :logs="data.logs.value"
      :traces="data.traces.value"
      :known-services="data.knownServices.value"
      :busy="data.busy.value"
      @apply-log-filters="incWiki.applyLogFilters"
      @reset-log-filters="incWiki.resetLogFilters"
      @apply-trace-filters="incWiki.applyTraceFilters"
      @filter-by-trace="incWiki.filterByTrace"
      @open-trace="incWiki.openTrace"
    />
    <ObsAlertsTab
      v-else-if="activeTab === 'alerts'"
      :active-app="data.activeApp.value"
      :filtered-rules="data.filteredRules.value"
      :routing-rules="data.routingRules.value"
      :can-write="canWrite"
      :is-admin="isAdmin"
      :loading="data.loading.value"
      @toggle-rule="rulesCtrl.toggleRule"
      @eval-rule="rulesCtrl.openEvalModal"
      @edit-rule="rulesCtrl.openRuleModal"
      @create-incident="incWiki.openIncidentModal"
      @remove-rule="rulesCtrl.removeRule"
      @toggle-routing="rulesCtrl.toggleRouting"
      @edit-routing="rulesCtrl.openRoutingModal"
      @remove-routing="rulesCtrl.removeRouting"
    />
    <ObsIncidentTab
      v-else-if="activeTab === 'incident'"
      v-model:timeline-text="incWiki.timelineText.value"
      v-model:timeline-kind="incWiki.timelineKind.value"
      v-model:responder-form="incWiki.responderForm"
      :incidents="data.incidents.value"
      :selected-incident="incWiki.selectedIncident.value"
      :selected-incident-id="incWiki.selectedIncidentId.value"
      :incident-loading="incWiki.incidentLoading.value"
      :oncall="data.oncall.value"
      :can-write="canWrite"
      :busy="data.busy.value"
      @select-incident="incWiki.selectIncident"
      @change-status="incWiki.changeIncidentStatus"
      @promote-to-wiki="incWiki.promoteToWiki"
      @open-wiki="incWiki.openWikiFromIncident"
      @submit-timeline="incWiki.submitTimeline"
      @ack-responder="incWiki.ackResponder"
      @submit-responder="incWiki.submitResponder"
      @edit-shift="incWiki.openShiftModal"
    />
    <ObsWikiTab
      v-else-if="activeTab === 'wiki'"
      v-model:query="data.wikiQuery.query"
      v-model:category="data.wikiQuery.category"
      :filtered-wiki="data.filteredWiki.value"
      :selected-wiki="data.selectedWiki.value"
      :selected-wiki-id="data.selectedWikiId.value"
      :wiki-count-label="data.wikiCountLabel.value"
      :can-write="canWrite"
      :is-admin="isAdmin"
      @apply-filters="incWiki.applyWikiFilters"
      @select="data.selectWiki"
      @edit="incWiki.openWikiModal"
      @remove="incWiki.removeWiki"
    />
    <DashboardView v-else-if="activeTab === 'ops-overview'" />
    <MonitorCollabView v-else-if="activeTab === 'monitor-collab'" />
    <ShiftHandoverPanel v-else-if="activeTab === 'handover'" />
    <TopologyImpactPanel v-else-if="activeTab === 'topology'" />
    <ServicePortalView v-else-if="activeTab === 'portal'" />
    <template v-else-if="activeTab === 'executive'">
      <ExecutiveMetricsPanel />
      <div class="bank-mt-14">
        <ReleaseJourneyTimeline :app-code="data.activeApp.value !== 'all' ? data.activeApp.value : undefined" />
      </div>
    </template>

    <ObsModalsHost :rules="data.rules.value" :rules-ctrl="rulesCtrl" :inc-wiki="incWiki" @close="closeModal" />

    <MobileActionBar
      aria-label="移动端值班快捷操作栏"
      :summary="
        activeTab === 'incident' && incWiki.selectedIncident.value
          ? `${incWiki.selectedIncident.value.code} · ${INCIDENT_STATUS[incWiki.selectedIncident.value.status]?.label || incWiki.selectedIncident.value.status}`
          : data.firingRules.value.length > 0
            ? `触发中告警 ${data.firingRules.value.length} 条`
            : ''
      "
      :actions="mobileOncallActions"
      @action="handleMobileOncallAction"
    />
  </BankOpsShell>
</template>
