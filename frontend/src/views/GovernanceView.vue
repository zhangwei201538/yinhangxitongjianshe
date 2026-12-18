<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  Check,
  ClipboardCheck,
  FileSearch,
  KeyRound,
  RefreshCw,
  ShieldCheck,
  Sliders,
  Users,
  XCircle,
} from '@lucide/vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import AuditView from '@/views/AuditView.vue'
import ReleaseSettingsView from '@/views/ReleaseSettingsView.vue'
import UsersView from '@/views/UsersView.vue'
import {
  listAppPermissionGrants,
  listMyActivePermissions,
  listPendingPermissionRequests,
  revokePermissionGrant,
  reviewPermissionRequest,
  type ActivePermissionItem,
  type PermissionRequestItem,
} from '@/api/bankPlatform'
import { ApiError } from '@/api/client'
import { useLatestRequest } from '@/composables/usePolling'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

type GovTab = 'permissions' | 'my-grants' | 'users' | 'audit' | 'settings'

const props = defineProps<{
  allowedTabs?: GovTab[]
}>()

function isTabAllowed(tab: GovTab): boolean {
  return !props.allowedTabs || props.allowedTabs.includes(tab)
}

const route = useRoute()
const auth = useAuthStore()
const appContext = useAppContextStore()
const ui = useUiStore()

function parseGovTab(raw: unknown): GovTab {
  if (raw === 'users' || raw === 'audit' || raw === 'settings' || raw === 'my-grants') return raw
  if (raw === 'approve') return 'permissions'
  return 'permissions'
}

const activeTab = ref<GovTab>(parseGovTab(route.query.tab))

watch(
  () => route.query.tab,
  (val) => {
    if (val) activeTab.value = parseGovTab(val)
  },
)
const pendingRequests = ref<PermissionRequestItem[]>([])
const activeGrants = ref<Array<ActivePermissionItem & { username?: string }>>([])
const myGrants = ref<ActivePermissionItem[]>([])
const loadingPending = ref(false)
const loadingMyGrants = ref(false)
const forbiddenNotice = ref('')
const loadError = ref('')
const busyReqIds = ref(new Set<number>())
const busyPermIds = ref(new Set<number>())

const durationDrafts = reactive<Record<number, string | number>>({})
const commentDrafts = reactive<Record<number, string>>({})

const pendingLatest = useLatestRequest()

function roleBadgeLabel(role: string): string {
  const norm = (role || '').toLowerCase()
  if (norm === 'dev') return 'DEV 研发'
  if (norm === 'qa') return 'QA 测试'
  if (norm === 'ops') return 'OPS 运维'
  if (norm === 'viewer') return 'VIEWER 只读'
  return role
}

async function loadActiveGrants(token: number): Promise<void> {
  const targetAppIds = appContext.selectedAppId
    ? [appContext.selectedAppId]
    : appContext.authorizedApps.map((a) => a.id)
  if (targetAppIds.length === 0) {
    if (pendingLatest.isCurrent(token)) activeGrants.value = []
    return
  }
  try {
    const results = await Promise.all(targetAppIds.map((appId) => listAppPermissionGrants(appId).catch(() => [])))
    if (pendingLatest.isCurrent(token)) {
      activeGrants.value = results.flat()
    }
  } catch {
    if (pendingLatest.isCurrent(token)) activeGrants.value = []
  }
}

async function loadMyGrants(): Promise<void> {
  loadingMyGrants.value = true
  try {
    const list = await listMyActivePermissions()
    myGrants.value = Array.isArray(list) ? list : []
  } catch {
    myGrants.value = []
  } finally {
    loadingMyGrants.value = false
  }
}

async function loadPendingRequests(): Promise<void> {
  const token = pendingLatest.begin()
  loadingPending.value = true
  forbiddenNotice.value = ''
  loadError.value = ''
  try {
    void loadActiveGrants(token)
    const rows = await listPendingPermissionRequests()
    if (!pendingLatest.isCurrent(token)) return
    pendingRequests.value = rows
    for (const req of rows) {
      if (durationDrafts[req.id] === undefined) {
        durationDrafts[req.id] = req.duration_days ? String(req.duration_days) : ''
      }
      if (commentDrafts[req.id] === undefined) {
        commentDrafts[req.id] = ''
      }
    }
  } catch (err) {
    if (!pendingLatest.isCurrent(token)) return
    if (err instanceof ApiError && err.status === 403) {
      forbiddenNotice.value = err.message || '仅系统管理员或应用负责人可审批应用权限申请'
      pendingRequests.value = []
    } else {
      loadError.value = (err as Error).message || '加载待审批权限列表失败'
    }
  } finally {
    if (pendingLatest.isCurrent(token)) {
      loadingPending.value = false
    }
  }
}

async function handleReview(req: PermissionRequestItem, action: 'approve' | 'reject'): Promise<void> {
  if (busyReqIds.value.has(req.id)) return
  busyReqIds.value.add(req.id)
  try {
    const rawDays = String(durationDrafts[req.id] ?? '').trim()
    const parsedDays = rawDays ? Number(rawDays) : undefined
    if (
      action === 'approve' &&
      parsedDays !== undefined &&
      (!Number.isInteger(parsedDays) || parsedDays < 1 || parsedDays > 365)
    ) {
      ui.notify('审批有效期天数须为 1~365 的整数', 'warning')
      return
    }

    await reviewPermissionRequest(req.id, {
      action,
      duration_days: action === 'approve' ? parsedDays : undefined,
      comment: (commentDrafts[req.id] ?? '').trim() || undefined,
    })
    ui.notify(
      action === 'approve'
        ? `已通过 ${req.applicant_username} 的「${req.app_name}」${req.role} 权限申请`
        : `已驳回 ${req.applicant_username} 的权限申请`,
      action === 'approve' ? 'success' : 'info',
    )
    await loadPendingRequests()
    void appContext.refreshApps()
  } catch (err) {
    ui.notify((err as Error).message || '审批操作失败', 'error')
  } finally {
    busyReqIds.value.delete(req.id)
  }
}

async function handleRevokeActiveGrant(perm: ActivePermissionItem & { username?: string }): Promise<void> {
  if (busyPermIds.value.has(perm.id)) return
  busyPermIds.value.add(perm.id)
  try {
    await revokePermissionGrant(perm.id)
    ui.notify(
      `已回收 ${perm.username || `User#${perm.user_id}`} 的「${perm.app_name || perm.app_code}」授权`,
      'success',
    )
    await loadPendingRequests()
    void appContext.refreshApps()
  } catch (err) {
    ui.notify((err as Error).message || '回收权限失败', 'error')
  } finally {
    busyPermIds.value.delete(perm.id)
  }
}

watch(
  () => [appContext.selectedAppId, appContext.authorizedApps.length],
  () => {
    void loadPendingRequests()
  },
)

watch(
  activeTab,
  (tab) => {
    if (tab === 'my-grants') {
      void loadMyGrants()
    }
  },
  { immediate: true },
)

void loadPendingRequests()
</script>

<template>
  <section class="page-shell">
    <PageHeader
      title="安全与治理中心"
      description="统一承接应用级权限申请审批、全局 RBAC 用户角色管理、安全操作审计台账及 AI 发布审核模型设置。"
    >
      <template #actions>
        <div class="result-tabs" role="tablist" aria-label="安全与治理子页签">
          <button
            v-if="isTabAllowed('permissions')"
            type="button"
            role="tab"
            data-testid="gov-tab-permissions"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'permissions' }"
            :aria-selected="activeTab === 'permissions'"
            @click="activeTab = 'permissions'"
          >
            <ClipboardCheck class="h-3.5 w-3.5" />
            <span>权限申请审批 ({{ pendingRequests.length }})</span>
          </button>
          <button
            v-if="isTabAllowed('my-grants')"
            type="button"
            role="tab"
            data-testid="gov-tab-my-grants"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'my-grants' }"
            :aria-selected="activeTab === 'my-grants'"
            @click="activeTab = 'my-grants'"
          >
            <KeyRound class="h-3.5 w-3.5" />
            <span>我的授权</span>
          </button>
          <button
            v-if="isTabAllowed('users')"
            type="button"
            role="tab"
            data-testid="gov-tab-users"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'users' }"
            :aria-selected="activeTab === 'users'"
            @click="activeTab = 'users'"
          >
            <Users class="h-3.5 w-3.5" />
            <span>用户与角色</span>
          </button>
          <button
            v-if="isTabAllowed('audit')"
            type="button"
            role="tab"
            data-testid="gov-tab-audit"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'audit' }"
            :aria-selected="activeTab === 'audit'"
            @click="activeTab = 'audit'"
          >
            <FileSearch class="h-3.5 w-3.5" />
            <span>全局审计日志</span>
          </button>
          <button
            v-if="isTabAllowed('settings')"
            type="button"
            role="tab"
            data-testid="gov-tab-settings"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'settings' }"
            :aria-selected="activeTab === 'settings'"
            @click="activeTab = 'settings'"
          >
            <Sliders class="h-3.5 w-3.5" />
            <span>AI 审核与模型设置</span>
          </button>
        </div>
      </template>
    </PageHeader>

    <!-- Tab 1: Pending Application Permission Requests -->
    <div v-if="activeTab === 'permissions'" class="space-y-4">
      <div class="surface-card flex flex-wrap items-center justify-between gap-3 p-4">
        <div class="flex items-center gap-2">
          <ShieldCheck class="h-4 w-4 text-ink-brand" />
          <div>
            <h3 class="text-sm font-semibold text-ink-strong">待审批应用权限申请</h3>
            <p class="text-xs text-ink-muted">
              审批通过后即时授予申请人对应业务系统角色与环境权限（支持临时调整授权有效期天数）。
            </p>
          </div>
        </div>
        <button type="button" class="btn btn-secondary btn-sm" :disabled="loadingPending" @click="loadPendingRequests">
          <RefreshCw class="h-3.5 w-3.5" />
          <span>刷新待办</span>
        </button>
      </div>

      <div v-if="forbiddenNotice" class="info-callout text-xs">
        {{ forbiddenNotice }}
      </div>
      <div
        v-else-if="loadError"
        role="alert"
        class="rounded-control border border-rose-500/30 bg-rose-500/10 px-4 py-2 text-xs text-status-danger"
      >
        {{ loadError }}
      </div>

      <div v-else class="table-shell">
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
              <tr>
                <th class="px-4 py-2.5">申请单 / 业务系统</th>
                <th class="px-4 py-2.5">申请人与申请角色</th>
                <th class="px-4 py-2.5">环境范围</th>
                <th class="px-4 py-2.5">申请理由与提交时间</th>
                <th class="px-4 py-2.5">有效期调整 (天) &amp; 审批意见</th>
                <th class="px-4 py-2.5">审批操作</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr v-if="loadingPending && pendingRequests.length === 0">
                <td colspan="6" class="px-4 py-10 text-center text-ink-subtle">加载待审批列表中...</td>
              </tr>
              <tr v-else-if="pendingRequests.length === 0">
                <td colspan="6" class="px-4 py-10 text-center text-ink-subtle">当前无待审批的权限申请单</td>
              </tr>
              <tr v-for="req in pendingRequests" :key="req.id" class="hover:bg-surface-hover/60">
                <td class="px-4 py-3">
                  <div class="font-semibold text-ink-strong">{{ req.app_name || `App #${req.app_id}` }}</div>
                  <div class="tabular-mono mt-0.5 text-[11px] text-ink-subtle">#{{ req.id }} · {{ req.app_code }}</div>
                </td>
                <td class="px-4 py-3">
                  <div class="font-semibold text-ink-strong">{{ req.applicant_username }}</div>
                  <div class="mt-1">
                    <StatusBadge tone="info" :label="roleBadgeLabel(req.role)" />
                  </div>
                </td>
                <td class="px-4 py-3">
                  <div class="flex flex-wrap gap-1">
                    <span
                      v-for="envName in req.env_list"
                      :key="envName"
                      class="env-pill"
                      :class="`env-pill-${envName}`"
                    >
                      {{ envName.toUpperCase() }}
                    </span>
                  </div>
                </td>
                <td class="px-4 py-3">
                  <div class="max-w-xs text-ink">{{ req.reason || '（未填写申请理由）' }}</div>
                  <div class="tabular-mono mt-1 text-[11px] text-ink-subtle">
                    提交: {{ fmtTime(req.created_at) }}
                    <span v-if="req.duration_days"> · 原申请 {{ req.duration_days }} 天</span>
                  </div>
                </td>
                <td class="px-4 py-3">
                  <div class="flex flex-col gap-1.5">
                    <input
                      v-model="durationDrafts[req.id]"
                      type="number"
                      min="1"
                      max="365"
                      :data-testid="`perm-duration-${req.id}`"
                      placeholder="有效期天数 (1-365)"
                      class="cyber-input w-36 px-2.5 py-1 text-xs tabular-mono"
                    />
                    <input
                      v-model="commentDrafts[req.id]"
                      type="text"
                      :data-testid="`perm-comment-${req.id}`"
                      placeholder="审批备注（可选）"
                      class="cyber-input w-44 px-2.5 py-1 text-xs"
                    />
                  </div>
                </td>
                <td class="px-4 py-3">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      :data-testid="`perm-approve-${req.id}`"
                      class="btn btn-primary btn-sm"
                      :disabled="busyReqIds.has(req.id)"
                      @click="handleReview(req, 'approve')"
                    >
                      <Check class="h-3.5 w-3.5" />
                      <span>通过</span>
                    </button>
                    <button
                      type="button"
                      :data-testid="`perm-reject-${req.id}`"
                      class="btn btn-danger btn-sm"
                      :disabled="busyReqIds.has(req.id)"
                      @click="handleReview(req, 'reject')"
                    >
                      <XCircle class="h-3.5 w-3.5" />
                      <span>驳回</span>
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- Active Permissions Management Table (Admin / App Owner Revoke) -->
      <div v-if="!forbiddenNotice && activeGrants.length > 0" class="table-shell">
        <div class="flex items-center justify-between border-b border-line bg-surface-raised px-4 py-2.5">
          <h3 class="text-xs font-semibold text-ink-strong">当前已生效应用授权 ({{ activeGrants.length }})</h3>
          <span class="text-[11px] text-ink-subtle">支持管理员或应用负责人按需回收应用访问权限</span>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
              <tr>
                <th class="px-4 py-2 font-medium">授权用户</th>
                <th class="px-4 py-2 font-medium">业务系统</th>
                <th class="px-4 py-2 font-medium">角色 / 环境</th>
                <th class="px-4 py-2 font-medium">有效期</th>
                <th class="px-4 py-2 font-medium text-right">管理</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr v-for="perm in activeGrants" :key="perm.id" class="hover:bg-surface-hover/60">
                <td class="px-4 py-2.5 font-semibold text-ink-strong">
                  {{ perm.username || `User #${perm.user_id}` }}
                </td>
                <td class="px-4 py-2.5">
                  <span class="font-medium text-ink-strong">{{ perm.app_name || `App #${perm.app_id}` }}</span>
                  <span class="tabular-mono ml-1 text-[11px] text-ink-subtle">{{ perm.app_code }}</span>
                </td>
                <td class="px-4 py-2.5">
                  <StatusBadge tone="info" :label="roleBadgeLabel(perm.role)" />
                  <span class="ml-1.5 text-[11px] text-ink-muted">{{ perm.envs }}</span>
                </td>
                <td class="tabular-mono px-4 py-2.5 text-ink-muted">
                  {{ perm.expires_at ? fmtTime(perm.expires_at) : '长期有效' }}
                </td>
                <td class="px-4 py-2.5 text-right">
                  <button
                    type="button"
                    :data-testid="`gov-revoke-perm-${perm.id}`"
                    class="btn btn-danger btn-sm"
                    :disabled="busyPermIds.has(perm.id)"
                    @click="handleRevokeActiveGrant(perm)"
                  >
                    {{ busyPermIds.has(perm.id) ? '回收中...' : '回收授权' }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- Tab: My Active Grants -->
    <div v-else-if="activeTab === 'my-grants'" class="space-y-4">
      <div class="surface-card flex flex-wrap items-center justify-between gap-3 p-4">
        <div class="flex items-center gap-2">
          <KeyRound class="h-4 w-4 text-ink-brand" />
          <div>
            <h3 class="text-sm font-semibold text-ink-strong">我的已生效应用授权</h3>
            <p class="text-xs text-ink-muted">展示当前账号在各业务系统已生效的角色与环境权限明细。</p>
          </div>
        </div>
        <button type="button" class="btn btn-secondary btn-sm" :disabled="loadingMyGrants" @click="loadMyGrants">
          <RefreshCw class="h-3.5 w-3.5" />
          <span>刷新我的授权</span>
        </button>
      </div>

      <div class="table-shell">
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
              <tr>
                <th class="px-4 py-2.5">业务系统</th>
                <th class="px-4 py-2.5">应用角色</th>
                <th class="px-4 py-2.5">环境范围</th>
                <th class="px-4 py-2.5">授权人</th>
                <th class="px-4 py-2.5">有效期</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr v-if="loadingMyGrants && myGrants.length === 0">
                <td colspan="5" class="px-4 py-10 text-center text-ink-subtle">加载我的授权列表中...</td>
              </tr>
              <tr v-else-if="myGrants.length === 0">
                <td colspan="5" class="px-4 py-10 text-center text-ink-subtle">暂无生效中的应用授权</td>
              </tr>
              <tr v-for="grant in myGrants" :key="grant.id" class="hover:bg-surface-hover/60">
                <td class="px-4 py-2.5">
                  <div class="font-semibold text-ink-strong">{{ grant.app_name || `App #${grant.app_id}` }}</div>
                  <div class="tabular-mono text-[11px] text-ink-subtle">{{ grant.app_code }}</div>
                </td>
                <td class="px-4 py-2.5">
                  <StatusBadge tone="info" :label="roleBadgeLabel(grant.role)" />
                </td>
                <td class="px-4 py-2.5">
                  <div class="flex flex-wrap gap-1">
                    <span
                      v-for="envName in grant.env_list"
                      :key="envName"
                      class="env-pill"
                      :class="`env-pill-${envName}`"
                    >
                      {{ envName.toUpperCase() }}
                    </span>
                  </div>
                </td>
                <td class="px-4 py-2.5 text-ink-muted">{{ grant.granted_by || '—' }}</td>
                <td class="tabular-mono px-4 py-2.5 text-ink-muted">
                  {{ grant.expires_at ? fmtTime(grant.expires_at) : '长期有效' }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- Tab 2: Users & Roles (Reused Existing View, Admin Only) -->
    <div v-else-if="activeTab === 'users'" class="-mx-4 -my-4">
      <UsersView v-if="auth.isAdmin" />
      <div v-else class="mx-4 my-4 info-callout">
        当前账号为运维/审批人角色（operator），仅系统管理员（admin）可管理平台用户账号与全局角色。
      </div>
    </div>

    <!-- Tab 3: Global Audit Logs (Reused Existing View) -->
    <div v-else-if="activeTab === 'audit'" class="-mx-4 -my-4">
      <AuditView />
    </div>

    <!-- Tab 4: AI Audit & Model Settings (Reused Existing View, Admin Only) -->
    <div v-else class="-mx-4 -my-4">
      <ReleaseSettingsView v-if="auth.isAdmin" />
      <div v-else class="mx-4 my-4 info-callout">
        当前账号为运维/审批人角色（operator），仅系统管理员（admin）可修改 AI 发布审核模型接入配置。
      </div>
    </div>
  </section>
</template>
