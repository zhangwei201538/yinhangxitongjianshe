<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import BankSubsystemShell, { type BankSidebarItem, type BankTabItem } from '@/components/BankSubsystemShell.vue'
import { listChangeRequests } from '@/api/itsm'
import { itsmPortalApi } from '@/api/itsmPortal'
import { workflowCenterApi } from '@/api/workflowCenter'
import type { SubsystemKey } from '@/config/subsystems'

const ChangeRequestPanel = defineAsyncComponent(() => import('@/components/itsm/ChangeRequestPanel.vue'))
const IncidentPanel = defineAsyncComponent(() => import('@/components/itsm/IncidentPanel.vue'))
const ProblemWorkbench = defineAsyncComponent(() => import('@/components/itsm/ProblemWorkbench.vue'))
const KnowledgeWorkspace = defineAsyncComponent(() => import('@/components/itsm/KnowledgeWorkspace.vue'))
const SlaPanel = defineAsyncComponent(() => import('@/components/itsm/SlaPanel.vue'))
const WorkflowCenterPanel = defineAsyncComponent(() => import('@/components/itsm/WorkflowCenterPanel.vue'))
const NotificationCenterPanel = defineAsyncComponent(() => import('@/components/itsm/NotificationCenterPanel.vue'))
const MasterDataPanel = defineAsyncComponent(() => import('@/components/itsm/MasterDataPanel.vue'))

type ItsmTab =
  'overview' | 'incidents' | 'changes' | 'problems' | 'knowledge' | 'sla' | 'workflow' | 'notifications' | 'master-data'

const VALID_TABS = new Set<ItsmTab>([
  'overview',
  'incidents',
  'changes',
  'problems',
  'knowledge',
  'sla',
  'workflow',
  'notifications',
  'master-data',
])

const FRONTEND_VERSION = '3.1.0'
const CURRENT_SUBSYSTEM: SubsystemKey = 'itsm'

const TABS: BankTabItem[] = [
  { id: 'overview', label: '服务台总览' },
  { id: 'incidents', label: '事件管理' },
  { id: 'changes', label: '变更与豁免' },
  { id: 'problems', label: '问题管理' },
  { id: 'knowledge', label: '已知错误与知识' },
  { id: 'sla', label: 'SLA 日历' },
  { id: 'workflow', label: '工作流中心' },
  { id: 'notifications', label: '通知中心' },
  { id: 'master-data', label: '主数据' },
]

function normalizeTab(raw: unknown): ItsmTab {
  const q = Array.isArray(raw) ? raw[0] : raw
  if (q === 'itsm') return 'changes' // legacy deep link migration
  return typeof q === 'string' && VALID_TABS.has(q as ItsmTab) ? (q as ItsmTab) : 'overview'
}

const route = useRoute()
const router = useRouter()

const activeTab = ref<ItsmTab>(normalizeTab(route?.query?.tab))

watch(
  () => route?.query?.tab,
  (val) => {
    activeTab.value = normalizeTab(val)
  },
)

function setActiveTab(id: string) {
  const next = normalizeTab(id)
  activeTab.value = next
  if (router?.replace) {
    void router.replace({
      path: '/',
      query: { ...(route?.query || {}), tab: next },
    })
  }
}

const probeState = ref<'loading' | 'live' | 'unavailable'>('loading')
const openProblemCount = ref<number | null>(null)
const changeCount = ref<number | null>(null)
const workflowCount = ref<number | null>(null)

const sidebarItems = computed<BankSidebarItem[]>(() => [
  {
    id: 'changes',
    title: '变更与封板豁免',
    code: 'CHG',
    meta: changeCount.value === null ? '实时读数不可用' : `共 ${changeCount.value} 单`,
  },
  {
    id: 'problems',
    title: '问题管理',
    code: 'PRB',
    meta: openProblemCount.value === null ? '实时读数不可用' : `共 ${openProblemCount.value} 单`,
  },
  {
    id: 'workflow',
    title: '统一工作流中心',
    code: 'WF',
    meta: workflowCount.value === null ? '实时读数不可用' : `实例 ${workflowCount.value}`,
  },
  { id: 'notifications', title: '通知中心', code: 'NTF', meta: '偏好 / 订阅 / 投递' },
])

function handleSidebar(id: string) {
  setActiveTab(id)
}

onMounted(async () => {
  try {
    const [chgs, prbs, wfs] = await Promise.all([
      listChangeRequests(),
      itsmPortalApi.listProblems(),
      workflowCenterApi.listInstances(),
    ])
    openProblemCount.value = prbs.total ?? prbs.items.length
    changeCount.value = chgs.items.length
    workflowCount.value = wfs.total ?? wfs.items.length
    probeState.value = chgs.source === 'live' ? 'live' : 'unavailable'
  } catch {
    probeState.value = 'unavailable'
  }
})
</script>

<template>
  <BankSubsystemShell
    system-name="ITSM 服务管理中心"
    system-code="ITSM-HUB"
    brand-mark="IT"
    :tabs="TABS"
    :active-tab="activeTab"
    :current-subsystem="CURRENT_SUBSYSTEM"
    sidebar-title="快捷工作域"
    :sidebar-items="sidebarItems"
    :active-sidebar-id="activeTab"
    @update:active-tab="setActiveTab"
    @select-sidebar="handleSidebar"
  >
    <div v-if="activeTab === 'overview'" class="itsm-overview" data-testid="itsm-overview-tab">
      <div class="bank-card">
        <div class="bank-card-head">
          <div>
            <h2>ITSM 服务台总览</h2>
            <span class="bank-card-meta">
              AAM code ITSM-HUB · client bank-itsm-service-hub · 前端版本 v{{ FRONTEND_VERSION }}
            </span>
          </div>
          <span
            class="bank-badge"
            :class="probeState === 'live' ? 'is-ok' : probeState === 'loading' ? 'is-info' : 'is-bad'"
            data-testid="itsm-live-health"
          >
            {{
              probeState === 'live'
                ? '后端已连接 (live)'
                : probeState === 'loading'
                  ? '探测中…'
                  : '后端不可用 (unavailable)'
            }}
          </span>
        </div>
        <div class="bank-card-body">
          <p>
            ITSM
            服务管理中心承载权威事件、变更写面以及问题、已知错误、知识、SLA、统一工作流与通知中心。所有页面由真实后端
            API 驱动；无配置、无数据、无权限与请求失败均为可区分状态。
          </p>
          <div class="itsm-stat-grid">
            <div class="itsm-stat">
              <div class="bank-muted">问题单总数</div>
              <strong>{{ openProblemCount ?? '—' }}</strong>
            </div>
            <div class="itsm-stat">
              <div class="bank-muted">变更单总数</div>
              <strong>{{ changeCount ?? '—' }}</strong>
            </div>
            <div class="itsm-stat">
              <div class="bank-muted">工作流实例</div>
              <strong>{{ workflowCount ?? '—' }}</strong>
            </div>
          </div>
        </div>
      </div>

      <div class="itsm-overview-grid">
        <div
          v-for="card in [
            {
              id: 'changes',
              title: '变更与封板豁免',
              desc: '复用 ChangeRequestPanel 权威写面（CAB、双人复核、封板豁免、PVT 与复盘）',
            },
            {
              id: 'problems',
              title: '问题管理 (Problem)',
              desc: '状态机：new → assessing → root_cause_known → change_in_progress → resolved → closed；重开必填原因并留审计',
            },
            {
              id: 'knowledge',
              title: '已知错误与知识库',
              desc: 'draft → in_review → published → retired；审核发布退役经工作流引擎',
            },
            {
              id: 'workflow',
              title: '统一工作流中心',
              desc: '只读定义版本、实例时间线、会签/或签、委托、超时与 fail-closed 服务器决策',
            },
            {
              id: 'notifications',
              title: '通知中心',
              desc: '订阅、免打扰、值班代理、摘要与投递记录；敏感字段默认脱敏',
            },
            {
              id: 'sla',
              title: 'SLA 业务日历',
              desc: '业务日历、暂停原因、剩余时间、逾期与升级全部来自服务端计算',
            },
          ]"
          :key="card.id"
          class="bank-card"
        >
          <div class="bank-card-body">
            <h3 class="itsm-card-title">{{ card.title }}</h3>
            <p class="bank-muted">{{ card.desc }}</p>
            <button
              type="button"
              class="bank-btn is-sm is-primary"
              :data-testid="`overview-jump-${card.id}`"
              @click="setActiveTab(card.id)"
            >
              进入{{ card.title }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <section v-else-if="activeTab === 'incidents'" class="itsm-section" aria-label="事件管理">
      <IncidentPanel />
    </section>
    <section v-else-if="activeTab === 'changes'" class="itsm-section" aria-label="变更管理">
      <ChangeRequestPanel />
    </section>
    <section v-else-if="activeTab === 'problems'" class="itsm-section" aria-label="问题管理">
      <ProblemWorkbench />
    </section>
    <section v-else-if="activeTab === 'knowledge'" class="itsm-section" aria-label="已知错误与知识库">
      <KnowledgeWorkspace />
    </section>
    <section v-else-if="activeTab === 'sla'" class="itsm-section" aria-label="SLA 业务日历">
      <SlaPanel />
    </section>
    <section v-else-if="activeTab === 'workflow'" class="itsm-section" aria-label="统一工作流中心">
      <WorkflowCenterPanel />
    </section>
    <section v-else-if="activeTab === 'notifications'" class="itsm-section" aria-label="通知中心">
      <NotificationCenterPanel />
    </section>
    <section v-else-if="activeTab === 'master-data'" class="itsm-section" aria-label="主数据管理">
      <MasterDataPanel />
    </section>
  </BankSubsystemShell>
</template>

<style scoped>
.itsm-overview-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 12px;
}
.itsm-stat-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin-top: 10px;
}
.itsm-stat {
  border: 1px solid #e2e5e9;
  padding: 10px;
  font-size: 20px;
}
.itsm-card-title {
  margin: 0 0 6px;
  font-size: 14px;
}
@media (max-width: 640px) {
  .itsm-stat-grid {
    grid-template-columns: 1fr;
  }
}
</style>
