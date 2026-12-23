<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import PermissionRevokeModal from '@/components/PermissionRevokeModal.vue'
import {
  createPermissionRequest,
  listAllApps,
  listMyActivePermissions,
  listMyPermissionRequests,
  revokeMyPermission,
  type ActivePermissionItem,
  type AppBasicItem,
  type BankEnv,
  type PermissionRequestItem,
} from '@/api/bankPlatform'
import { useAppContextStore } from '@/stores/appContext'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

const props = withDefaults(
  defineProps<{
    initialTab?: 'apply' | 'mine' | 'grants'
  }>(),
  {
    initialTab: 'apply',
  },
)

const emit = defineEmits<{
  (event: 'close'): void
  (event: 'submitted'): void
  (event: 'revoked'): void
}>()

const ui = useUiStore()
const appContext = useAppContextStore()
const activeTab = ref<'apply' | 'mine' | 'grants'>(props.initialTab)

const allApps = ref<AppBasicItem[]>([])
const appKeyword = ref('')
const loadingApps = ref(false)
const myRequests = ref<PermissionRequestItem[]>([])
const loadingRequests = ref(false)
const myGrants = ref<ActivePermissionItem[]>([])
const loadingGrants = ref(false)
const revokingId = ref<number | null>(null)
const revokeTarget = ref<ActivePermissionItem | null>(null)
const revokeError = ref('')
const submitting = ref(false)
const errorMessage = ref('')

const filteredApps = computed(() => {
  const kw = appKeyword.value.trim().toLowerCase()
  if (!kw) return allApps.value
  return allApps.value.filter(
    (app) =>
      app.name.toLowerCase().includes(kw) ||
      app.code.toLowerCase().includes(kw) ||
      (app.department || '').toLowerCase().includes(kw),
  )
})

const form = reactive<{
  app_id: number | ''
  role: 'dev' | 'qa' | 'ops' | 'viewer'
  envs: BankEnv[]
  duration_days: number
  reason: string
}>({
  app_id: '',
  role: 'dev',
  envs: ['dev'],
  duration_days: 30,
  reason: '',
})

const ROLE_OPTIONS: Array<{ value: 'dev' | 'qa' | 'ops' | 'viewer'; label: string; hint: string }> = [
  { value: 'dev', label: '研发 (Dev)', hint: '研发变量、开发镜像与流水线触发' },
  { value: 'qa', label: '测试 (QA)', hint: '模拟环境验证、二次比对与发布包签核冻结' },
  { value: 'ops', label: '运维 (Ops)', hint: '生产审批、镜像晋级与变更执行' },
  { value: 'viewer', label: '只读观察 (Viewer)', hint: '只读查看应用档案、变量与监控' },
]

const ENV_OPTIONS: Array<{ value: BankEnv; label: string; pillClass: string }> = [
  { value: 'dev', label: 'DEV 开发环境', pillClass: 'env-pill env-pill-dev' },
  { value: 'preprod', label: 'PREPROD 模拟生产', pillClass: 'env-pill env-pill-preprod' },
  { value: 'prod', label: 'PROD 生产环境', pillClass: 'env-pill env-pill-prod' },
]

const DURATION_OPTIONS = [
  { value: 7, label: '7 天（临时排障）' },
  { value: 30, label: '30 天（迭代周期）' },
  { value: 90, label: '90 天（季度授权）' },
  { value: 180, label: '180 天（半年授权）' },
  { value: 365, label: '365 天（年度常驻）' },
  { value: 0, label: '长期（永久有效，需审批从严）' },
]

async function loadAllApps(): Promise<void> {
  loadingApps.value = true
  try {
    allApps.value = await listAllApps()
    if (form.app_id === '' && allApps.value.length > 0) {
      form.app_id = allApps.value[0].id
    }
  } catch (err) {
    errorMessage.value = (err as Error).message || '加载应用目录失败'
  } finally {
    loadingApps.value = false
  }
}

async function loadMyRequests(): Promise<void> {
  loadingRequests.value = true
  try {
    myRequests.value = await listMyPermissionRequests()
  } catch (err) {
    errorMessage.value = (err as Error).message || '加载我的权限申请记录失败'
  } finally {
    loadingRequests.value = false
  }
}

async function loadMyGrants(): Promise<void> {
  loadingGrants.value = true
  try {
    myGrants.value = await listMyActivePermissions()
  } catch (err) {
    errorMessage.value = (err as Error).message || '加载我的生效权限失败'
  } finally {
    loadingGrants.value = false
  }
}

function openRevokeGrantModal(perm: ActivePermissionItem): void {
  if (revokingId.value !== null) return
  revokeError.value = ''
  revokeTarget.value = perm
}

function closeRevokeGrantModal(): void {
  if (revokingId.value !== null) return
  revokeTarget.value = null
  revokeError.value = ''
}

function formatGrantLabel(perm: ActivePermissionItem): string {
  return `「${perm.app_name || perm.app_code || `App #${perm.app_id}`}」(${perm.role}/${perm.envs})`
}

async function confirmRevokeGrant(reason: string): Promise<void> {
  const perm = revokeTarget.value
  if (!perm || revokingId.value !== null) return
  revokingId.value = perm.id
  revokeError.value = ''
  try {
    const trimmed = reason.trim()
    await revokeMyPermission(perm.id, trimmed ? { reason: trimmed } : undefined)
    ui.notify(`已撤销「${perm.app_name || `App #${perm.app_id}`}」的 ${perm.role} 权限`, 'success')
    revokeTarget.value = null
    await loadMyGrants()
    emit('revoked')
    void appContext.refreshApps()
  } catch (err) {
    const msg = (err as Error).message || '撤销权限失败'
    revokeError.value = msg
    ui.notify(msg, 'error')
  } finally {
    revokingId.value = null
  }
}

async function handleSubmit(): Promise<void> {
  errorMessage.value = ''
  if (!form.app_id) {
    errorMessage.value = '请选择目标业务系统'
    return
  }
  if (form.envs.length === 0) {
    errorMessage.value = '请至少选择一个环境范围'
    return
  }
  if (!form.reason.trim()) {
    errorMessage.value = '请填写申请理由（用于合规审计）'
    return
  }

  submitting.value = true
  try {
    await createPermissionRequest({
      app_id: Number(form.app_id),
      role: form.role,
      envs: form.envs,
      duration_days: Number(form.duration_days) === 0 ? null : Number(form.duration_days),
      reason: form.reason.trim(),
    })
    ui.notify('应用权限申请已提交，等待管理员或应用负责人审批', 'success')
    form.reason = ''
    emit('submitted')
    activeTab.value = 'mine'
  } catch (err) {
    errorMessage.value = (err as Error).message || '提交权限申请失败'
  } finally {
    submitting.value = false
  }
}

function statusLabel(status: string): string {
  if (status === 'approved') return '已通过'
  if (status === 'rejected') return '已驳回'
  return '待审批'
}

function statusBadgeClass(status: string): string {
  if (status === 'approved') return 'bg-emerald-500/10 text-status-success border-emerald-500/30'
  if (status === 'rejected') return 'bg-rose-500/10 text-status-danger border-rose-500/30'
  return 'bg-amber-500/10 text-status-warning border-amber-500/30'
}

watch(activeTab, (tab) => {
  errorMessage.value = ''
  if (tab === 'apply' && allApps.value.length === 0) {
    void loadAllApps()
  } else if (tab === 'mine') {
    void loadMyRequests()
  } else if (tab === 'grants') {
    void loadMyGrants()
  }
})

onMounted(() => {
  if (activeTab.value === 'apply') {
    void loadAllApps()
  } else if (activeTab.value === 'grants') {
    void loadMyGrants()
  } else {
    void loadMyRequests()
  }
})
</script>

<template>
  <BaseModal title="应用权限申请与审批进度" width-class="max-w-2xl" :close-on-overlay="true" @close="emit('close')">
    <div data-testid="permission-request-modal" class="space-y-4 text-ink">
      <!-- Tabs -->
      <div class="flex items-center gap-2 border-b border-line pb-2" role="tablist">
        <button
          type="button"
          role="tab"
          data-testid="perm-tab-apply"
          :aria-selected="activeTab === 'apply'"
          class="rounded-control px-3 py-1.5 text-xs font-medium transition-colors"
          :class="
            activeTab === 'apply'
              ? 'bg-brand-600 text-white'
              : 'bg-surface-raised text-ink-muted hover:bg-surface-hover hover:text-ink'
          "
          @click="activeTab = 'apply'"
        >
          申请应用权限
        </button>
        <button
          type="button"
          role="tab"
          data-testid="perm-tab-mine"
          :aria-selected="activeTab === 'mine'"
          class="rounded-control px-3 py-1.5 text-xs font-medium transition-colors"
          :class="
            activeTab === 'mine'
              ? 'bg-brand-600 text-white'
              : 'bg-surface-raised text-ink-muted hover:bg-surface-hover hover:text-ink'
          "
          @click="activeTab = 'mine'"
        >
          我的权限申请
        </button>
        <button
          type="button"
          role="tab"
          data-testid="perm-tab-grants"
          :aria-selected="activeTab === 'grants'"
          class="rounded-control px-3 py-1.5 text-xs font-medium transition-colors"
          :class="
            activeTab === 'grants'
              ? 'bg-brand-600 text-white'
              : 'bg-surface-raised text-ink-muted hover:bg-surface-hover hover:text-ink'
          "
          @click="activeTab = 'grants'"
        >
          我的生效权限
        </button>
      </div>

      <div
        v-if="errorMessage"
        role="alert"
        class="rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
      >
        {{ errorMessage }}
      </div>

      <!-- Tab 1: Apply -->
      <form v-if="activeTab === 'apply'" class="space-y-3.5" @submit.prevent="handleSubmit">
        <div>
          <label for="perm-app-select" class="mb-1 block text-xs font-medium text-ink-muted"> 目标业务系统 * </label>
          <input
            v-model="appKeyword"
            type="search"
            data-testid="perm-app-search"
            placeholder="按应用名 / 编码 / 部门搜索过滤..."
            class="cyber-input mb-2 w-full rounded-control px-3 py-1.5 text-xs"
          />
          <select
            id="perm-app-select"
            v-model="form.app_id"
            class="cyber-input w-full rounded-control px-3 py-2 text-xs"
            :disabled="loadingApps"
          >
            <option v-if="loadingApps" value="">正在加载全行应用目录...</option>
            <option v-else-if="filteredApps.length === 0" value="" disabled>无匹配应用</option>
            <option v-for="app in filteredApps" :key="app.id" :value="app.id">
              {{ app.name }} ({{ app.code }}) · {{ app.department || '未分组' }}
            </option>
          </select>
        </div>

        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label for="perm-role-select" class="mb-1 block text-xs font-medium text-ink-muted"> 申请角色 * </label>
            <select
              id="perm-role-select"
              v-model="form.role"
              class="cyber-input w-full rounded-control px-3 py-2 text-xs"
            >
              <option v-for="opt in ROLE_OPTIONS" :key="opt.value" :value="opt.value">
                {{ opt.label }}
              </option>
            </select>
            <p class="mt-1 text-[11px] text-ink-subtle">
              {{ ROLE_OPTIONS.find((r) => r.value === form.role)?.hint }}
            </p>
          </div>

          <div>
            <label for="perm-duration-select" class="mb-1 block text-xs font-medium text-ink-muted">
              申请有效期 *
            </label>
            <select
              id="perm-duration-select"
              v-model.number="form.duration_days"
              class="cyber-input w-full rounded-control px-3 py-2 text-xs"
            >
              <option v-for="opt in DURATION_OPTIONS" :key="opt.value" :value="opt.value">
                {{ opt.label }}
              </option>
            </select>
          </div>
        </div>

        <div>
          <span class="mb-1.5 block text-xs font-medium text-ink-muted">环境范围（可多选）*</span>
          <div class="flex flex-wrap gap-2">
            <label
              v-for="envOpt in ENV_OPTIONS"
              :key="envOpt.value"
              class="flex cursor-pointer items-center gap-1.5 rounded-control border border-line bg-surface-raised px-2.5 py-1.5 text-xs transition-colors hover:bg-surface-hover"
            >
              <input
                v-model="form.envs"
                type="checkbox"
                :value="envOpt.value"
                :data-testid="`perm-env-${envOpt.value}`"
                class="accent-brand-600"
              />
              <span :class="envOpt.pillClass">{{ envOpt.label }}</span>
            </label>
          </div>
        </div>

        <div>
          <label for="perm-reason-input" class="mb-1 block text-xs font-medium text-ink-muted">
            申请理由与工单号 *
          </label>
          <textarea
            id="perm-reason-input"
            v-model="form.reason"
            rows="3"
            placeholder="请填写变更单号、需求迭代说明或应急排障事由..."
            class="cyber-input w-full rounded-control px-3 py-2 text-xs"
          ></textarea>
        </div>

        <div class="flex justify-end gap-2 border-t border-line pt-3">
          <button
            type="button"
            class="rounded-control border border-line bg-surface px-4 py-1.5 text-xs font-medium text-ink-muted hover:bg-surface-hover"
            @click="emit('close')"
          >
            取消
          </button>
          <button
            type="submit"
            data-testid="perm-submit-btn"
            class="rounded-control bg-brand-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-brand-700 disabled:opacity-60"
            :disabled="submitting"
          >
            {{ submitting ? '提交中...' : '提交审批申请' }}
          </button>
        </div>
      </form>

      <!-- Tab 2: My Requests -->
      <div v-else-if="activeTab === 'mine'" class="space-y-3">
        <div v-if="loadingRequests" class="py-6 text-center text-xs text-ink-muted">正在加载我的权限申请记录...</div>
        <div
          v-else-if="myRequests.length === 0"
          class="rounded-card border border-line bg-surface-raised py-8 text-center text-xs text-ink-muted"
        >
          暂无历史权限申请记录
        </div>
        <div v-else class="max-h-80 overflow-y-auto rounded-card border border-line">
          <table class="w-full border-collapse text-left text-xs">
            <thead class="sticky top-0 bg-surface-raised text-[11px] text-ink-muted">
              <tr class="border-b border-line">
                <th class="px-3 py-2 font-medium">目标应用</th>
                <th class="px-3 py-2 font-medium">角色 / 环境</th>
                <th class="px-3 py-2 font-medium">有效期</th>
                <th class="px-3 py-2 font-medium">审批状态</th>
                <th class="px-3 py-2 font-medium">审批意见</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr v-for="req in myRequests" :key="req.id" class="hover:bg-surface-hover/60">
                <td class="px-3 py-2">
                  <div class="font-medium text-ink-strong">{{ req.app_name || `App #${req.app_id}` }}</div>
                  <div class="tabular-mono text-[11px] text-ink-subtle">{{ req.app_code }}</div>
                  <div v-if="req.reason" class="mt-0.5 text-[11px] text-ink-muted">{{ req.reason }}</div>
                </td>
                <td class="px-3 py-2">
                  <span class="mr-1 rounded bg-surface-raised px-1.5 py-0.5 font-mono text-[11px] uppercase text-ink">
                    {{ req.role }}
                  </span>
                  <span class="text-[11px] text-ink-muted">{{ req.envs }}</span>
                </td>
                <td class="tabular-mono px-3 py-2 text-ink-muted">
                  {{ req.duration_days ? `${req.duration_days}天` : '长期' }}
                </td>
                <td class="px-3 py-2">
                  <span
                    class="inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium"
                    :class="statusBadgeClass(req.status)"
                  >
                    {{ statusLabel(req.status) }}
                  </span>
                </td>
                <td class="px-3 py-2 text-[11px] text-ink-muted">
                  <span v-if="req.reviewer_username">{{ req.reviewer_username }}: </span>
                  {{ req.review_comment || (req.status === 'pending' ? '等待审批' : '—') }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="flex justify-end border-t border-line pt-3">
          <button
            type="button"
            class="rounded-control border border-line bg-surface px-4 py-1.5 text-xs font-medium text-ink-muted hover:bg-surface-hover"
            @click="emit('close')"
          >
            关闭
          </button>
        </div>
      </div>

      <!-- Tab 3: My Active Grants -->
      <div v-else class="space-y-3">
        <div v-if="loadingGrants" class="py-6 text-center text-xs text-ink-muted">正在加载我的生效授权...</div>
        <div
          v-else-if="myGrants.length === 0"
          class="rounded-card border border-line bg-surface-raised py-8 text-center text-xs text-ink-muted"
        >
          当前暂无应用级生效权限
        </div>
        <div v-else class="max-h-80 overflow-y-auto rounded-card border border-line">
          <table class="w-full border-collapse text-left text-xs">
            <thead class="sticky top-0 bg-surface-raised text-[11px] text-ink-muted">
              <tr class="border-b border-line">
                <th class="px-3 py-2 font-medium">授权应用</th>
                <th class="px-3 py-2 font-medium">角色 / 环境</th>
                <th class="px-3 py-2 font-medium">过期时间</th>
                <th class="px-3 py-2 font-medium text-right">操作</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr v-for="perm in myGrants" :key="perm.id" class="hover:bg-surface-hover/60">
                <td class="px-3 py-2">
                  <div class="font-medium text-ink-strong">{{ perm.app_name || `App #${perm.app_id}` }}</div>
                  <div class="tabular-mono text-[11px] text-ink-subtle">{{ perm.app_code }}</div>
                </td>
                <td class="px-3 py-2">
                  <span class="mr-1 rounded bg-surface-raised px-1.5 py-0.5 font-mono text-[11px] uppercase text-ink">
                    {{ perm.role }}
                  </span>
                  <span class="text-[11px] text-ink-muted">{{ perm.envs }}</span>
                </td>
                <td class="tabular-mono px-3 py-2 text-ink-muted">
                  {{ perm.expires_at ? fmtTime(perm.expires_at) : '长期有效' }}
                </td>
                <td class="px-3 py-2 text-right">
                  <button
                    type="button"
                    :data-testid="`revoke-my-perm-${perm.id}`"
                    class="btn btn-danger btn-sm"
                    :disabled="revokingId === perm.id"
                    @click="openRevokeGrantModal(perm)"
                  >
                    {{ revokingId === perm.id ? '撤销中...' : '撤销' }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="flex justify-end border-t border-line pt-3">
          <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">关闭</button>
        </div>
      </div>
    </div>

    <PermissionRevokeModal
      v-if="revokeTarget"
      mode="self"
      :target-label="formatGrantLabel(revokeTarget)"
      :busy="revokingId === revokeTarget.id"
      :error-message="revokeError"
      @close="closeRevokeGrantModal"
      @confirm="confirmRevokeGrant"
    />
  </BaseModal>
</template>
