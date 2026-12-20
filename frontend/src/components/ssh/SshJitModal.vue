<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

interface PamGrantItem {
  id: number
  request_no: string
  applicant: string
  asset_id: number | null
  asset_name: string
  operation: string
  reason: string
  duration_minutes: number
  status: 'pending' | 'active' | 'rejected' | 'revoked' | 'expired' | string
  starts_at: string | null
  expires_at: string | null
}

const props = defineProps<{
  open: boolean
  assetId: number | null
  hostname: string
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'granted', payload: { expiresAt: number; reason: string }): void
}>()

const STATUS_LABELS: Record<string, string> = {
  pending: '待审批',
  active: '生效中',
  rejected: '已驳回',
  revoked: '已撤销',
  expired: '已到期',
}

const STATUS_CLASSES: Record<string, string> = {
  pending: 'status-badge status-badge-warning',
  active: 'status-badge status-badge-success',
  rejected: 'status-badge status-badge-danger',
  revoked: 'status-badge status-badge-neutral',
  expired: 'status-badge status-badge-neutral',
}

const auth = useAuthStore()
const ui = useUiStore()
const isAdmin = computed(() => auth.isAdmin)

const durationMinutes = ref(30)
const reason = ref('')
const submitting = ref(false)
const error = ref('')

const grants = ref<PamGrantItem[]>([])
const loadingGrants = ref(false)
const grantsError = ref('')
const showAllUsers = ref(false)
const decisionComment = ref('')
const actionBusyId = ref<number | null>(null)
const revokeReasons = reactive<Record<number, string>>({})

async function loadGrants(): Promise<void> {
  if (!props.open) return
  loadingGrants.value = true
  grantsError.value = ''
  try {
    const query = isAdmin.value && showAllUsers.value ? '?all=true' : ''
    const res = await api.get<{ items?: PamGrantItem[] }>(`/pam/grants${query}`, { timeoutMs: 6000 })
    grants.value = Array.isArray(res?.items) ? res.items : []
  } catch (err) {
    grants.value = []
    grantsError.value = (err as Error).message || '加载 JIT 申请列表失败'
  } finally {
    loadingGrants.value = false
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      error.value = ''
      void loadGrants()
    }
  },
  { immediate: true },
)

watch(showAllUsers, () => {
  void loadGrants()
})

function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status
}

function statusClass(status: string): string {
  return STATUS_CLASSES[status] ?? 'status-badge status-badge-neutral'
}

function canApprove(item: PamGrantItem): boolean {
  return isAdmin.value && item.status === 'pending' && item.applicant !== auth.user?.username
}

function canRevoke(item: PamGrantItem): boolean {
  const isOwner = item.applicant === auth.user?.username
  return (isOwner || isAdmin.value) && (item.status === 'pending' || item.status === 'active')
}

async function submitJit(): Promise<void> {
  if (!props.assetId) return
  const trimmedReason = reason.value.trim()
  if (trimmedReason.length < 4) {
    error.value = '请填写不少于 4 个字的提权申请理由'
    return
  }
  submitting.value = true
  error.value = ''
  try {
    const res = await api.post<{ item?: Partial<PamGrantItem> }>('/pam/grants', {
      asset_id: props.assetId,
      asset_name: props.hostname,
      operation: 'ssh.connect',
      reason: trimmedReason,
      duration_minutes: durationMinutes.value,
      high_risk: true,
    })
    const grant = res?.item ?? {}
    reason.value = ''
    if (grant.status === 'active' && grant.expires_at) {
      const expiresAt = new Date(grant.expires_at).getTime()
      if (Number.isFinite(expiresAt) && expiresAt > Date.now()) {
        ui.notify(`已生效 ${props.hostname} 的 PAM JIT 临时授权`, 'success')
        emit('granted', { expiresAt, reason: trimmedReason })
      }
    } else {
      ui.notify(
        `已提交 ${props.hostname} 的 PAM JIT 提权申请${grant.request_no ? `（${grant.request_no}）` : ''}，等待审批`,
        'info',
      )
    }
    await loadGrants()
  } catch (err) {
    error.value = (err as Error).message || 'PAM JIT 接口暂未启用或审批被拒绝'
  } finally {
    submitting.value = false
  }
}

async function decideGrant(item: PamGrantItem, decision: 'approve' | 'reject'): Promise<void> {
  actionBusyId.value = item.id
  try {
    await api.post(`/pam/grants/${item.id}/${decision}`, { comment: decisionComment.value.trim() })
    ui.notify(`已${decision === 'approve' ? '通过' : '驳回'}申请 ${item.request_no}`, 'success')
    decisionComment.value = ''
    await loadGrants()
  } catch (err) {
    ui.notify((err as Error).message || '审批操作失败', 'error')
  } finally {
    actionBusyId.value = null
  }
}

async function revokeGrant(item: PamGrantItem): Promise<void> {
  const revokeReason = (revokeReasons[item.id] ?? '').trim()
  if (!revokeReason) {
    ui.notify('请输入撤销理由后再提交', 'warning')
    return
  }
  actionBusyId.value = item.id
  try {
    await api.post(`/pam/grants/${item.id}/revoke`, { reason: revokeReason })
    ui.notify(`已撤销申请 ${item.request_no}`, 'success')
    revokeReasons[item.id] = ''
    await loadGrants()
  } catch (err) {
    ui.notify((err as Error).message || '撤销操作失败', 'error')
  } finally {
    actionBusyId.value = null
  }
}
</script>

<template>
  <BaseModal v-if="props.open" title="PAM JIT 临时特权授权" width-class="max-w-2xl" @close="emit('close')">
    <form class="space-y-3" data-testid="ssh-jit-modal" @submit.prevent="submitJit">
      <p class="text-xs text-ink-muted">
        目标主机：<span class="font-mono font-semibold text-ink-strong">{{ props.hostname || '未选择' }}</span>
      </p>
      <div
        v-if="error"
        role="alert"
        class="rounded-control border border-status-danger bg-rose-500/10 p-2 text-xs text-status-danger"
      >
        {{ error }}
      </div>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-3">
        <label class="block space-y-1 text-xs">
          <span class="text-ink-strong">授权时长</span>
          <select v-model.number="durationMinutes" class="cyber-input w-full rounded-control px-2.5 py-1.5 text-xs">
            <option :value="15">15 分钟</option>
            <option :value="30">30 分钟</option>
            <option :value="60">60 分钟</option>
            <option :value="120">120 分钟</option>
          </select>
        </label>
        <label class="block space-y-1 text-xs sm:col-span-2">
          <span class="text-ink-strong">申请原因（写入审计链）</span>
          <textarea
            v-model="reason"
            rows="2"
            class="cyber-input w-full rounded-control px-2.5 py-1.5 text-xs"
            placeholder="例如：配合变更单 CR-2026-0098 排查生产数据库连接池告警"
          />
        </label>
      </div>
      <div class="flex justify-end gap-2">
        <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">关闭</button>
        <button type="submit" class="btn btn-primary btn-sm" :disabled="submitting">
          {{ submitting ? '申请中…' : '提交 JIT 授权申请' }}
        </button>
      </div>
    </form>

    <section class="mt-4 space-y-2 border-t border-line pt-3" aria-label="我的 JIT 申请">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h4 class="text-xs font-semibold text-ink-strong">我的 JIT 申请</h4>
        <div class="flex items-center gap-2 text-xs">
          <label v-if="isAdmin" class="flex cursor-pointer items-center gap-1 text-ink-muted">
            <input v-model="showAllUsers" type="checkbox" data-testid="jit-all-users-toggle" />
            全部用户
          </label>
          <button type="button" class="btn btn-secondary btn-sm" :disabled="loadingGrants" @click="loadGrants">
            刷新
          </button>
        </div>
      </div>

      <input
        v-if="isAdmin && showAllUsers"
        v-model="decisionComment"
        type="text"
        class="cyber-input w-full rounded-control px-2.5 py-1 text-xs"
        placeholder="审批/驳回意见（可选）"
        aria-label="审批意见"
        data-testid="jit-decision-comment"
      />

      <div
        v-if="grantsError"
        role="alert"
        class="rounded-control border border-status-danger bg-rose-500/10 p-2 text-xs text-status-danger"
      >
        {{ grantsError }}
      </div>
      <div v-else-if="loadingGrants" class="py-4 text-center text-xs text-ink-muted">正在加载 JIT 申请…</div>
      <div v-else-if="grants.length === 0" class="py-4 text-center text-xs text-ink-muted">暂无 JIT 申请</div>
      <ul v-else class="max-h-60 space-y-2 overflow-y-auto">
        <li
          v-for="item in grants"
          :key="item.id"
          class="space-y-1.5 rounded-control border border-line bg-surface-raised p-2.5 text-xs"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="font-mono font-semibold text-ink-strong">
              {{ item.request_no }} · {{ item.asset_name || '未命名主机' }} ({{ item.operation }})
            </span>
            <span :class="statusClass(item.status)">{{ statusLabel(item.status) }}</span>
          </div>
          <div class="text-ink-muted">
            申请人：{{ item.applicant }} · 时长：{{ item.duration_minutes }} 分钟
            <span v-if="item.starts_at"> · 生效：{{ fmtTime(item.starts_at) }}</span>
            <span v-if="item.expires_at"> · 到期：{{ fmtTime(item.expires_at) }}</span>
          </div>
          <div class="text-ink-strong">理由：{{ item.reason }}</div>

          <div v-if="canApprove(item) || canRevoke(item)" class="flex flex-wrap items-center gap-1.5 pt-1">
            <template v-if="canApprove(item)">
              <button
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="actionBusyId === item.id"
                :data-testid="`jit-approve-${item.id}`"
                @click="decideGrant(item, 'approve')"
              >
                通过
              </button>
              <button
                type="button"
                class="btn btn-danger btn-sm"
                :disabled="actionBusyId === item.id"
                :data-testid="`jit-reject-${item.id}`"
                @click="decideGrant(item, 'reject')"
              >
                驳回
              </button>
            </template>
            <template v-if="canRevoke(item)">
              <input
                v-model="revokeReasons[item.id]"
                type="text"
                class="cyber-input w-36 rounded-control px-2 py-1 text-xs"
                placeholder="撤销理由"
                :aria-label="`撤销 ${item.request_no} 理由`"
                :data-testid="`jit-revoke-reason-${item.id}`"
              />
              <button
                type="button"
                class="btn btn-secondary btn-sm"
                :disabled="actionBusyId === item.id"
                :data-testid="`jit-revoke-${item.id}`"
                @click="revokeGrant(item)"
              >
                撤销
              </button>
            </template>
          </div>
        </li>
      </ul>
    </section>
  </BaseModal>
</template>
