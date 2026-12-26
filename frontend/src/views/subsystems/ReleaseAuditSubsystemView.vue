<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import BankSubsystemShell, { type BankSidebarItem, type BankTabItem } from '@/components/BankSubsystemShell.vue'
import { getSubsystemUrl } from '@/config/subsystems'
import ReleaseAuditCoreTabs, {
  type AuditLogEntry,
  type DiffReport,
} from '@/components/release-audit/ReleaseAuditCoreTabs.vue'
import {
  freezeReleaseBundle,
  listPipelineRuns,
  listRegistryImages,
  listReleaseBundles,
  opsApprovePipelineRun,
  qaSignoffPipelineRun,
  runQaSecondaryDiff,
  type PipelineRunItem,
  type ReleaseBundleItem,
} from '@/api/bankPlatform'
import { api } from '@/api/client'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const AuditView = defineAsyncComponent(() => import('@/views/AuditView.vue'))
const ReleaseSettingsView = defineAsyncComponent(() => import('@/views/ReleaseSettingsView.vue'))
const QualityGatePanel = defineAsyncComponent(() => import('@/components/qa/QualityGatePanel.vue'))
const ReleaseJourneyTimeline = defineAsyncComponent(() => import('@/components/metrics/ReleaseJourneyTimeline.vue'))
const ComplianceAuditWorkbench = defineAsyncComponent(
  () => import('@/components/compliance/ComplianceAuditWorkbench.vue'),
)

type AuditTab =
  | 'overview'
  | 'tickets'
  | 'itsm'
  | 'qa-gate'
  | 'journey'
  | 'diff'
  | 'sod'
  | 'bundles'
  | 'knowledge'
  | 'audit-logs'
  | 'auditor-workbench'
  | 'settings'

type CoreAuditTab = 'overview' | 'tickets' | 'diff' | 'sod' | 'bundles' | 'knowledge'
const CORE_TABS = new Set<string>(['overview', 'tickets', 'diff', 'sod', 'bundles', 'knowledge'])

const route = useRoute()
const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()
const canAccessAuditorWorkbench = computed(() => Boolean(auth.canAccessAuditWorkbench))

function resolveInitialTab(): AuditTab {
  const path = route?.path || ''
  if (path === '/audit') return 'audit-logs'
  if (path === '/settings') return 'settings'
  const q = route?.query?.tab
  if (q === 'auditor-workbench' && canAccessAuditorWorkbench.value) return 'auditor-workbench'
  if (
    q === 'overview' ||
    q === 'tickets' ||
    q === 'itsm' ||
    q === 'qa-gate' ||
    q === 'journey' ||
    q === 'diff' ||
    q === 'sod' ||
    q === 'bundles' ||
    q === 'knowledge' ||
    q === 'audit-logs' ||
    q === 'settings'
  ) {
    return q
  }
  return 'overview'
}

const activeTab = ref<AuditTab>(resolveInitialTab())
watch(
  () => [route?.path, route?.query?.tab],
  () => {
    activeTab.value = resolveInitialTab()
  },
)

const pipelineRuns = ref<PipelineRunItem[]>([])
const bundles = ref<ReleaseBundleItem[]>([])
const auditLogs = ref<AuditLogEntry[]>([])
const diffForm = reactive({
  version_ref: 'v1.0.0',
  target_env: 'preprod' as 'preprod' | 'prod',
  change_doc_text: 'APP_ENV=preprod\nLOG_LEVEL=INFO',
})
const diffReport = ref<DiffReport | null>(null)
const sodComment = ref('核验通过，符合行内投产合规要求')

const isCoreTab = computed(() => CORE_TABS.has(activeTab.value))
const coreTab = computed<CoreAuditTab>(() => (isCoreTab.value ? (activeTab.value as CoreAuditTab) : 'overview'))
const activeApp = computed(() => appContext.selectedApp)
const itsmWorkbenchUrl = computed(() => getSubsystemUrl('itsm', '/?tab=changes'))

const tabs = computed<BankTabItem[]>(() => [
  { id: 'overview', label: '治理总览' },
  { id: 'tickets', label: '投产变更单', badge: pipelineRuns.value.length },
  { id: 'diff', label: 'AI 变量比对' },
  { id: 'sod', label: '三权分立审批' },
  { id: 'bundles', label: '冻结发布包', badge: bundles.value.length },
  { id: 'qa-gate', label: 'QA 准入门禁' },
  { id: 'journey', label: '发布全景' },
  { id: 'knowledge', label: '规范知识库与审计' },
  { id: 'audit-logs', label: '全局审计日志' },
  ...(canAccessAuditorWorkbench.value ? [{ id: 'auditor-workbench', label: '安全审计员专域' }] : []),
  { id: 'settings', label: '发布审核设置' },
])

const sidebarItems = computed<BankSidebarItem[]>(() =>
  appContext.authorizedApps.map((app) => ({
    id: String(app.id),
    title: app.name,
    code: app.code,
    meta: app.tier,
    status: '受控',
  })),
)

async function loadData() {
  const appId = appContext.selectedAppId
  if (!appId) return
  try {
    const [runs, bnds, audits] = await Promise.all([
      listPipelineRuns({ app_id: appId }),
      listReleaseBundles(appId),
      api.get<AuditLogEntry[]>('/audit/logs?limit=50').catch(() => []),
    ])
    pipelineRuns.value = runs
    bundles.value = bnds
    auditLogs.value = Array.isArray(audits) ? audits : []
    if (runs[0]?.version_ref) diffForm.version_ref = runs[0].version_ref
  } catch (err) {
    ui.notify((err as Error).message || '加载发布审核数据失败', 'error')
  }
}

function handleSelectSidebar(id: string) {
  const numId = Number(id)
  if (!Number.isNaN(numId)) appContext.selectApp(numId)
}

async function handleRunDiff() {
  if (!activeApp.value) return
  try {
    const res = await runQaSecondaryDiff({
      app_id: activeApp.value.id,
      version_ref: diffForm.version_ref,
      target_env: diffForm.target_env,
      change_doc: diffForm.change_doc_text,
    })
    diffReport.value = res as unknown as DiffReport
    ui.notify(`二次比对完成：${diffReport.value.verdict}`, 'success')
  } catch (err) {
    ui.notify((err as Error).message || '执行变量比对失败', 'error')
  }
}

async function handleFreezeBundle() {
  if (!activeApp.value) return
  try {
    const imgs = await listRegistryImages(activeApp.value.id)
    const imageRecordId = imgs[0]?.id
    if (!imageRecordId) {
      ui.notify('当前应用暂无可冻结的镜像记录，请先在研发交付中心登记镜像', 'warning')
      return
    }
    await freezeReleaseBundle({
      app_id: activeApp.value.id,
      version_ref: diffForm.version_ref,
      image_record_id: imageRecordId,
      change_summary: `${activeApp.value.code} ${diffForm.version_ref} 冻结发布包`,
      change_doc: diffForm.change_doc_text,
    })
    ui.notify('冻结发布包已生成并完成 SHA256 签名', 'success')
    await loadData()
  } catch (err) {
    ui.notify((err as Error).message || '冻结发布包失败', 'error')
  }
}

async function handleQaSignoff(runId: number) {
  try {
    await qaSignoffPipelineRun(runId, { comment: sodComment.value })
    ui.notify(`变更单 #${runId} 质量签核通过`, 'success')
  } catch (err) {
    ui.notify((err as Error).message || '质量签核被门禁拦截', 'error')
  } finally {
    await loadData()
  }
}

async function handleOpsApprove(runId: number) {
  try {
    await opsApprovePipelineRun(runId, { comment: sodComment.value })
    ui.notify(`变更单 #${runId} 运维终审放行成功`, 'success')
  } catch (err) {
    ui.notify((err as Error).message || '运维终审被门禁拦截', 'error')
  } finally {
    await loadData()
  }
}

onMounted(async () => {
  await appContext.refreshApps()
  await loadData()
})

watch(
  () => appContext.selectedAppId,
  () => {
    void loadData()
  },
)
</script>

<template>
  <BankSubsystemShell
    system-name="发布审核与合规中心"
    system-code="REL-AUDIT-03"
    brand-mark="审"
    :tabs="tabs"
    :active-tab="activeTab"
    sidebar-title="待审应用"
    :sidebar-items="sidebarItems"
    :active-sidebar-id="appContext.selectedAppId ? String(appContext.selectedAppId) : undefined"
    @update:active-tab="(id) => (activeTab = id as AuditTab)"
    @select-sidebar="handleSelectSidebar"
  >
    <ReleaseAuditCoreTabs
      v-if="isCoreTab"
      :tab="coreTab"
      :active-app="activeApp"
      :pipeline-runs="pipelineRuns"
      :bundles="bundles"
      :audit-logs="auditLogs"
      :diff-form="diffForm"
      :diff-report="diffReport"
      :sod-comment="sodComment"
      @run-diff="handleRunDiff"
      @freeze-bundle="handleFreezeBundle"
      @qa-signoff="handleQaSignoff"
      @ops-approve="handleOpsApprove"
      @update:sod-comment="(v) => (sodComment = v)"
      @update:diff-form="(v) => Object.assign(diffForm, v)"
    />
    <section v-else-if="activeTab === 'audit-logs'" class="bank-section">
      <AuditView />
    </section>
    <section v-else-if="activeTab === 'auditor-workbench'" class="bank-section">
      <ComplianceAuditWorkbench />
    </section>
    <section v-else-if="activeTab === 'settings'" class="bank-section">
      <ReleaseSettingsView />
    </section>
    <section
      v-else-if="activeTab === 'itsm'"
      class="bank-section"
      aria-label="ITSM 权威写面迁移说明"
      data-testid="release-audit-itsm-moved"
    >
      <div class="bank-card">
        <div class="bank-card-head"><h2>ITSM 权威写面已迁移</h2></div>
        <div class="bank-card-body">
          <p>
            事件、变更与 ITSM 工作台权威写面已迁至 ITSM
            服务管理中心（itsm.localhost:8186）。本中心保留发布合规（ReleaseProductionApproval、QA
            门禁、冻结包与审计合规）能力，不再提供 ITSM 写按钮。
          </p>
          <a class="bank-btn is-sm is-primary" :href="itsmWorkbenchUrl" data-testid="release-audit-itsm-link"
            >前往 ITSM 服务管理中心</a
          >
        </div>
      </div>
    </section>
    <section v-else-if="activeTab === 'qa-gate'" class="bank-section" aria-label="QA 质量门禁与 UAT 签字">
      <QualityGatePanel :app-code="activeApp?.code" />
    </section>
    <section v-else-if="activeTab === 'journey'" class="bank-section" aria-label="版本发布全景时间线">
      <ReleaseJourneyTimeline :app-code="activeApp?.code" />
    </section>
  </BankSubsystemShell>
</template>

<style scoped src="@/styles/releaseAuditSubsystem.css"></style>
