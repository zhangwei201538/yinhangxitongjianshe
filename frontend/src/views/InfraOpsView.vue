<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import BankOpsShell from '@/components/BankOpsShell.vue'
import InfraCmdbTab from '@/components/infra/InfraCmdbTab.vue'
import InfraHostModal from '@/components/infra/InfraHostModal.vue'
import InfraParamModal from '@/components/infra/InfraParamModal.vue'
import InfraPolicyModal from '@/components/infra/InfraPolicyModal.vue'
import InfraPolicyTab from '@/components/infra/InfraPolicyTab.vue'
import { useInfraOpsData } from '@/composables/useInfraOpsData'
import { useInfraOpsModals } from '@/composables/useInfraOpsModals'
import { useAuthStore } from '@/stores/auth'
import { INFRA_PAGE_META, INFRA_TABS, resolveInfraTab, type InfraTabId } from '@/utils/infraFormat'

const InfraInspectTab = defineAsyncComponent(() => import('@/components/infra/InfraInspectTab.vue'))
const InfraDrTab = defineAsyncComponent(() => import('@/components/infra/InfraDrTab.vue'))
const InfraMiddlewareTab = defineAsyncComponent(() => import('@/components/infra/InfraMiddlewareTab.vue'))
const BatchView = defineAsyncComponent(() => import('@/views/BatchView.vue'))
const DrBcmPanel = defineAsyncComponent(() => import('@/components/dr/DrBcmPanel.vue'))
const FinOpsDashboardPanel = defineAsyncComponent(() => import('@/components/finops/FinOpsDashboardPanel.vue'))
const SshView = defineAsyncComponent(() => import('@/views/SshView.vue'))

const router = useRouter()
const auth = useAuthStore()
const canWrite = computed(() => auth.can('operator'))
const isAdmin = computed(() => auth.can('admin'))

function resolveInitialTab(): InfraTabId {
  const routePath = router?.currentRoute?.value?.fullPath
  if (routePath) return resolveInfraTab(routePath)
  return resolveInfraTab(`${window.location.pathname || ''}${window.location.search || ''}`)
}

const activeTab = ref<InfraTabId>(resolveInitialTab())
watch(
  () => router?.currentRoute?.value?.fullPath,
  (nextPath) => {
    if (nextPath) activeTab.value = resolveInfraTab(nextPath)
  },
)

const pageMeta = computed(() => INFRA_PAGE_META[activeTab.value])

let modalsRef: ReturnType<typeof useInfraOpsModals> | null = null
const data = useInfraOpsData(canWrite, (cid, firstClusterId, activeName) => {
  modalsRef?.syncClusterDefaults(cid, firstClusterId, activeName)
})
const modals = useInfraOpsModals({
  canWrite,
  isAdmin,
  activeClusterId: data.activeClusterId,
  clusters: data.clusters,
  busy: data.busy,
  notify: data.notify,
  loadClusterData: data.loadClusterData,
  refreshClusters: data.refreshClusters,
})
modalsRef = modals

function selectTab(id: string): void {
  activeTab.value = id as InfraTabId
  data.error.value = ''
}

onMounted(() => {
  void data.init()
})
</script>

<template>
  <BankOpsShell
    system-code="INFRA-OPS"
    system-name="基础设施与运维中心"
    system-en="INFRASTRUCTURE & OPERATIONS CENTER"
    system-tag="行内生产系统 · 全量操作审计"
    :tabs="INFRA_TABS"
    :active-tab="activeTab"
    sidebar-label="业务集群 / CLUSTER"
    :sidebar-items="data.sidebarItems.value"
    :active-sidebar-id="data.activeSidebarId.value"
    side-note-title="操作须知"
    side-note="集群切换将同步切换主机清单、巡检记录、灾备演练、中间件参数与网关策略；所有下发动作写入行内审计库。"
    :side-foot-lines="data.sideFootLines.value"
    @update:active-tab="selectTab"
    @select-sidebar="data.selectCluster"
  >
    <div class="bank-view-head">
      <div>
        <p class="bank-crumb">
          当前集群 / <b>{{ data.clusterName.value }}</b> / {{ pageMeta.title }}
        </p>
        <h1>{{ pageMeta.title }}</h1>
        <p class="bank-desc">{{ pageMeta.desc }}</p>
      </div>
      <div class="bank-actions">
        <button
          v-if="activeTab === 'cmdb' && canWrite"
          type="button"
          class="bank-btn is-red"
          data-testid="add-host-btn"
          @click="modals.openHostModal()"
        >
          ＋ 新增主机
        </button>
        <button
          v-if="(activeTab === 'cmdb' || activeTab === 'inspect') && canWrite"
          type="button"
          class="bank-btn"
          :disabled="data.busy.value === 'inspect-all' || data.loading.value"
          @click="data.inspectAll"
        >
          {{
            data.busy.value === 'inspect-all'
              ? '巡检中…'
              : data.activeClusterId.value !== null
                ? '同步探活全集群'
                : '巡检全部纳管主机'
          }}
        </button>
        <button
          v-if="activeTab === 'middleware' && canWrite"
          type="button"
          class="bank-btn is-red"
          @click="modals.openParamModal()"
        >
          ＋ 新增参数
        </button>
        <button
          v-if="activeTab === 'policy' && canWrite"
          type="button"
          class="bank-btn is-red"
          @click="modals.openPolicyModal()"
        >
          ＋ 新增策略
        </button>
      </div>
    </div>

    <div v-if="!canWrite" class="bank-readonly-tip" data-testid="infra-readonly-tip">
      当前为只读角色（viewer）：可查看全部台账与配置，新增 / 修改 / 删除操作需要 operator 及以上角色。
    </div>
    <div
      v-if="data.flash.value"
      :class="[data.flash.value.tone === 'ok' ? 'bank-info-box' : 'bank-error-box', 'bank-toolbar-spread']"
      role="status"
    >
      <span>{{ data.flash.value.text }}</span>
      <button type="button" class="bank-link-btn" @click="data.flash.value = null">关闭</button>
    </div>

    <InfraCmdbTab
      v-if="activeTab === 'cmdb'"
      v-model:host-filters="data.hostFilters"
      :overview="data.overview.value"
      :active-cluster="data.activeCluster.value"
      :hosts="data.hosts.value"
      :filtered-hosts="data.filteredHosts.value"
      :idc-options="data.idcOptions.value"
      :env-options="data.envOptions.value"
      :can-write="canWrite"
      :is-admin="isAdmin"
      :loading="data.loading.value"
      :busy="data.busy.value"
      :cluster-name-by-id="data.clusterNameById"
      @inspect="data.inspectOne"
      @edit="modals.openHostModal"
      @remove="modals.removeHost"
    />
    <InfraInspectTab
      v-else-if="activeTab === 'inspect'"
      :cluster-name="data.clusterName.value"
      :hosts="data.hosts.value"
      :inspections="data.inspections.value"
      :can-write="canWrite"
      :loading="data.loading.value"
      :busy="data.busy.value"
      @inspect="data.inspectOne"
    />
    <InfraDrTab
      v-else-if="activeTab === 'dr'"
      v-model:drill-form="modals.drillForm"
      :clusters="data.clusters.value"
      :drills="data.drills.value"
      :overview="data.overview.value"
      :drill-error="modals.drillError.value"
      :can-write="canWrite"
      :busy="data.busy.value"
      :cluster-name-by-id="data.clusterNameById"
      @touch-form="modals.drillFormTouched.value = true"
      @submit="modals.submitDrill"
      @run="modals.runDrill"
      @rollback="modals.rollbackDrillAction"
    />
    <InfraMiddlewareTab
      v-else-if="activeTab === 'middleware'"
      v-model:param-filters="data.paramFilters"
      :params="data.params.value"
      :filtered-params="data.filteredParams.value"
      :component-options="data.componentOptions.value"
      :can-write="canWrite"
      :is-admin="isAdmin"
      :loading="data.loading.value"
      :cluster-name-by-id="data.clusterNameById"
      @edit="modals.openParamModal"
      @remove="modals.removeParam"
    />
    <InfraPolicyTab
      v-else-if="activeTab === 'policy'"
      v-model:kind-filter="data.policyFilters.kind"
      :filtered-policies="data.filteredPolicies.value"
      :can-write="canWrite"
      :is-admin="isAdmin"
      :loading="data.loading.value"
      @toggle="modals.togglePolicy"
      @edit="modals.openPolicyModal"
      @remove="modals.removePolicy"
    />
    <DrBcmPanel v-else-if="activeTab === 'dr-bcm'" />
    <FinOpsDashboardPanel v-else-if="activeTab === 'finops'" />
    <BatchView v-else-if="activeTab === 'batch'" />
    <SshView v-else-if="activeTab === 'ssh'" />

    <InfraHostModal
      v-model:host-form="modals.hostForm"
      :open="modals.hostModal.value"
      :editing-host-id="modals.editingHostId.value"
      :clusters="data.clusters.value"
      :error="modals.hostFormError.value"
      @close="modals.hostModal.value = false"
      @save="modals.saveHost"
    />
    <InfraParamModal
      v-model:param-form="modals.paramForm"
      :open="modals.paramModal.value"
      :editing-param-id="modals.editingParamId.value"
      :clusters="data.clusters.value"
      :error="modals.paramError.value"
      @close="modals.paramModal.value = false"
      @save="modals.saveParam"
    />
    <InfraPolicyModal
      v-model:policy-form="modals.policyForm"
      :open="modals.policyModal.value"
      :editing-policy-id="modals.editingPolicyId.value"
      :clusters="data.clusters.value"
      :error="modals.policyError.value"
      @close="modals.policyModal.value = false"
      @save="modals.savePolicy"
    />
  </BankOpsShell>
</template>
