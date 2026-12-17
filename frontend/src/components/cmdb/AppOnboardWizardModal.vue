<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import ErrorBanner from '@/components/shared/ErrorBanner.vue'
import { createApp, type BankApplication, type BankEnv } from '@/api/bankPlatform'
import type { Asset } from '@/api/types'
import { useAppContextStore } from '@/stores/appContext'
import { useCmdbStore } from '@/stores/cmdb'
import { useUiStore } from '@/stores/ui'

const props = defineProps<{
  fallbackAssets?: Asset[]
}>()

const emit = defineEmits<{
  (event: 'close'): void
  (event: 'created', app: BankApplication): void
}>()

const cmdb = useCmdbStore()
const appContext = useAppContextStore()
const ui = useUiStore()

const creatingApp = ref(false)
const createAppError = ref('')
const appForm = reactive({
  code: '',
  name: '',
  department: '',
  tier: 'tier1',
  dev_owner: '',
  qa_owner: '',
  ops_owner: '',
  description: '',
  dev_registry: '',
  preprod_registry: '',
  prod_registry: '',
})
const selectedServerBindings = reactive<Record<number, { selected: boolean; env: BankEnv; role_label: string }>>({})

const candidateServers = computed<Asset[]>(() =>
  cmdb.allAssets.length > 0 ? cmdb.allAssets : (props.fallbackAssets ?? []),
)

onMounted(() => {
  void cmdb.loadAllAssets()
})

function toggleServerBinding(serverId: number, checked: boolean): void {
  if (!selectedServerBindings[serverId]) {
    selectedServerBindings[serverId] = { selected: checked, env: 'prod', role_label: '' }
  } else {
    selectedServerBindings[serverId].selected = checked
  }
}

async function submitCreateApp(): Promise<void> {
  if (creatingApp.value) return
  createAppError.value = ''
  if (!appForm.code.trim() || appForm.code.trim().length < 2) {
    createAppError.value = '应用编码至少需要 2 个字符'
    return
  }
  if (!appForm.name.trim()) {
    createAppError.value = '请输入应用名称'
    return
  }

  const serversPayload = Object.entries(selectedServerBindings)
    .filter(([, cfg]) => cfg.selected)
    .map(([srvId, cfg]) => ({
      server_id: Number(srvId),
      env: cfg.env,
      role_label: cfg.role_label.trim(),
    }))

  creatingApp.value = true
  try {
    const created = await createApp({
      code: appForm.code.trim(),
      name: appForm.name.trim(),
      department: appForm.department.trim(),
      tier: appForm.tier,
      dev_owner: appForm.dev_owner.trim(),
      qa_owner: appForm.qa_owner.trim(),
      ops_owner: appForm.ops_owner.trim(),
      description: appForm.description.trim(),
      dev_registry: appForm.dev_registry.trim(),
      preprod_registry: appForm.preprod_registry.trim(),
      prod_registry: appForm.prod_registry.trim(),
      servers: serversPayload,
    })
    await appContext.refreshApps()
    if (appContext.authorizedApps.some((a) => a.id === created.id)) {
      appContext.selectApp(created.id)
    }
    ui.notify(`应用「${created.name}」纳管成功，已同步左侧应用菜单`, 'success')
    emit('created', created)
  } catch (err) {
    createAppError.value = (err as Error).message || '新增应用失败'
  } finally {
    creatingApp.value = false
  }
}
</script>

<template>
  <BaseModal
    title="新增业务应用纳管向导"
    width-class="max-w-2xl"
    :close-on-overlay="false"
    @close="emit('close')"
  >
    <form
      id="cmdb-create-app-form"
      data-testid="create-app-modal"
      class="space-y-3 text-ink"
      @submit.prevent="submitCreateApp"
    >
      <ErrorBanner :message="createAppError" />

      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">应用编码 *</label>
          <input
            v-model="appForm.code"
            type="text"
            data-testid="app-code-input"
            placeholder="如 core-ledger"
            class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">应用名称 *</label>
          <input
            v-model="appForm.name"
            type="text"
            data-testid="app-name-input"
            placeholder="如 核心账务系统"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">所属条线 / 部门</label>
          <input
            v-model="appForm.department"
            type="text"
            data-testid="app-dept-input"
            placeholder="如 核心银行科技部"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">应用等级</label>
          <select v-model="appForm.tier" data-testid="app-tier-select" class="cyber-input w-full px-3 py-1.5 text-xs">
            <option value="tier1">核心系统 (Tier-1)</option>
            <option value="tier2">重要系统 (Tier-2)</option>
            <option value="tier3">一般系统 (Tier-3)</option>
          </select>
        </div>
      </div>

      <div class="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">开发负责人 (Dev)</label>
          <input
            v-model="appForm.dev_owner"
            type="text"
            placeholder="输入开发负责人用户名"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">测试负责人 (QA)</label>
          <input
            v-model="appForm.qa_owner"
            type="text"
            placeholder="输入测试负责人用户名"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">运维负责人 (Ops)</label>
          <input
            v-model="appForm.ops_owner"
            type="text"
            placeholder="输入运维负责人用户名"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
      </div>

      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">系统描述</label>
        <input
          v-model="appForm.description"
          type="text"
          class="cyber-input w-full px-3 py-1.5 text-xs"
          placeholder="简述核心业务职责与上下游调用链路"
        />
      </div>

      <div class="grid grid-cols-1 gap-2.5 rounded-card border border-line bg-surface-raised p-3 sm:grid-cols-3">
        <div>
          <label class="mb-1 block text-[11px] font-semibold text-ink-muted">DEV 开发镜像库</label>
          <input
            v-model="appForm.dev_registry"
            type="text"
            data-testid="app-dev-registry-input"
            placeholder="harbor-dev.bank.internal/app"
            class="cyber-input w-full px-2.5 py-1.5 text-[11px] tabular-mono"
          />
        </div>
        <div>
          <label class="mb-1 block text-[11px] font-semibold text-ink-muted">PREPROD 模拟生产库</label>
          <input
            v-model="appForm.preprod_registry"
            type="text"
            data-testid="app-preprod-registry-input"
            placeholder="harbor-pre.bank.internal/app"
            class="cyber-input w-full px-2.5 py-1.5 text-[11px] tabular-mono"
          />
        </div>
        <div>
          <label class="mb-1 block text-[11px] font-semibold text-ink-muted">PROD 生产镜像库</label>
          <input
            v-model="appForm.prod_registry"
            type="text"
            data-testid="app-prod-registry-input"
            placeholder="harbor-prod.bank.internal/app"
            class="cyber-input w-full px-2.5 py-1.5 text-[11px] tabular-mono"
          />
        </div>
      </div>

      <div>
        <div class="mb-1.5 flex items-center justify-between text-xs font-medium text-ink-muted">
          <span>勾选绑定 CMDB 服务器节点</span>
          <span class="text-[11px] text-ink-subtle">可选，创建后亦可在应用档案调整</span>
        </div>
        <div class="max-h-48 divide-y divide-line overflow-y-auto rounded-card border border-line">
          <div v-if="candidateServers.length === 0" class="px-3 py-5 text-center text-xs text-ink-subtle">
            暂无可绑定的 CMDB 主机资产
          </div>
          <div
            v-for="srv in candidateServers"
            :key="srv.id"
            class="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs hover:bg-surface-hover/50"
          >
            <label class="flex cursor-pointer items-center gap-2">
              <input
                type="checkbox"
                :data-testid="`app-server-checkbox-${srv.id}`"
                :checked="Boolean(selectedServerBindings[srv.id]?.selected)"
                class="accent-brand-600"
                @change="toggleServerBinding(srv.id, ($event.target as HTMLInputElement).checked)"
              />
              <span class="font-medium text-ink-strong">{{ srv.hostname }}</span>
              <span class="tabular-mono text-[11px] text-ink-subtle">{{ srv.ip }}</span>
              <span class="text-[11px] text-ink-muted">{{ srv.group_name }}</span>
            </label>
            <div v-if="selectedServerBindings[srv.id]?.selected" class="flex items-center gap-1.5">
              <select v-model="selectedServerBindings[srv.id].env" class="cyber-input px-2 py-1 text-[11px]">
                <option value="dev">DEV</option>
                <option value="preprod">PREPROD</option>
                <option value="prod">PROD</option>
              </select>
              <input
                v-model="selectedServerBindings[srv.id].role_label"
                type="text"
                placeholder="角色标签(如 app-node)"
                class="cyber-input w-28 px-2 py-1 text-[11px]"
              />
            </div>
          </div>
        </div>
      </div>
    </form>
    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">取消</button>
      <button
        type="submit"
        form="cmdb-create-app-form"
        data-testid="app-create-submit-btn"
        class="btn btn-primary btn-sm"
        :disabled="creatingApp"
      >
        {{ creatingApp ? '提交中...' : '确认纳管并同步应用菜单' }}
      </button>
    </template>
  </BaseModal>
</template>
