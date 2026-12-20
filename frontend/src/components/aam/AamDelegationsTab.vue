<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { createAamDelegation, listAamDelegations, revokeAamDelegation, type AamDelegationItem } from '@/api/aamPortal'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

defineProps<{
  isAdmin: boolean
}>()

const auth = useAuthStore()
const ui = useUiStore()
const loading = ref(false)
const submitting = ref(false)
const items = ref<AamDelegationItem[]>([])

const SCOPE_OPTIONS = [
  { id: 'change_approval', label: '变更单审批' },
  { id: 'dual_control', label: '双人复核审批' },
  { id: 'permission_request', label: '权限申请审批' },
  { id: 'release_approval', label: '投产发布审批' },
]

function toLocalDateTimeInput(offsetHours: number): string {
  const dt = new Date(Date.now() + offsetHours * 3600 * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`
}

const form = reactive({
  delegator: '',
  delegatee: '',
  scopes: ['change_approval'] as string[],
  starts_at: toLocalDateTimeInput(0),
  ends_at: toLocalDateTimeInput(24 * 3),
  reason: '',
})

async function loadDelegations(): Promise<void> {
  loading.value = true
  try {
    const res = await listAamDelegations({ include_inactive: true })
    items.value = res.items
  } catch (err) {
    ui.notify((err as Error).message || '加载审批代理列表失败', 'error')
  } finally {
    loading.value = false
  }
}

function toggleScope(id: string): void {
  if (form.scopes.includes(id)) {
    form.scopes = form.scopes.filter((s) => s !== id)
  } else {
    form.scopes = [...form.scopes, id]
  }
}

async function submitForm(): Promise<void> {
  if (!form.delegatee.trim()) {
    ui.notify('请输入代理人账号', 'warning')
    return
  }
  if (form.scopes.length === 0) {
    ui.notify('请至少选择一项代理范围', 'warning')
    return
  }
  submitting.value = true
  try {
    await createAamDelegation({
      delegator: form.delegator.trim() || undefined,
      delegatee: form.delegatee.trim(),
      scopes: form.scopes,
      starts_at: new Date(form.starts_at).toISOString(),
      ends_at: new Date(form.ends_at).toISOString(),
      reason: form.reason.trim(),
    })
    form.delegatee = ''
    form.reason = ''
    ui.notify('审批代理已生效并写入审计链', 'success')
    await loadDelegations()
  } catch (err) {
    ui.notify((err as Error).message || '创建审批代理失败', 'error')
  } finally {
    submitting.value = false
  }
}

async function handleRevoke(id: string): Promise<void> {
  try {
    await revokeAamDelegation(id)
    ui.notify('审批代理已撤销', 'success')
    await loadDelegations()
  } catch (err) {
    ui.notify((err as Error).message || '撤销审批代理失败', 'error')
  }
}

function statusLabel(status: string): string {
  if (status === 'active') return '生效中'
  if (status === 'expired') return '已到期'
  if (status === 'revoked') return '已撤销'
  return status
}

onMounted(() => {
  void loadDelegations()
})
</script>

<template>
  <section class="bank-section" aria-label="审批代理设置" data-testid="aam-delegations-tab">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">休假与值班连续性</p>
        <h1>审批代理与转交设置（Delegation）</h1>
      </div>
      <button type="button" class="bank-btn" :disabled="loading" @click="loadDelegations">刷新</button>
    </div>

    <div class="bank-alert-box" role="note">
      系统强制拦截<strong>自代理</strong>与<strong>循环代理链</strong>（如 A→B→A），代理最长 90 天，全生命周期写入 AAM
      审计哈希链。
    </div>

    <div class="bank-grid-2">
      <form class="bank-panel bank-form" @submit.prevent="submitForm">
        <h2>新增审批代理</h2>
        <label v-if="isAdmin" class="bank-field">
          <span>委托人账号（留空默认为当前登录账号 {{ auth.user?.username }}）</span>
          <input v-model="form.delegator" placeholder="留空表示本人" />
        </label>
        <label class="bank-field">
          <span>代理人账号</span>
          <input v-model="form.delegatee" required placeholder="输入行员 username" data-testid="dlg-delegatee-input" />
        </label>
        <div class="bank-field">
          <span>代理范围</span>
          <div class="dlg-scopes">
            <label v-for="sc in SCOPE_OPTIONS" :key="sc.id" class="bank-checkbox">
              <input type="checkbox" :checked="form.scopes.includes(sc.id)" @change="toggleScope(sc.id)" />
              <span>{{ sc.label }}</span>
            </label>
          </div>
        </div>
        <div class="bank-row-2">
          <label class="bank-field">
            <span>生效时间</span>
            <input v-model="form.starts_at" type="datetime-local" required />
          </label>
          <label class="bank-field">
            <span>结束时间</span>
            <input v-model="form.ends_at" type="datetime-local" required />
          </label>
        </div>
        <label class="bank-field">
          <span>代理说明</span>
          <input v-model="form.reason" placeholder="例如：年假期间临时授权同组主管代审" />
        </label>
        <div class="bank-form-actions">
          <button type="submit" class="bank-btn bank-btn-primary" :disabled="submitting" data-testid="dlg-submit-btn">
            {{ submitting ? '提交中…' : '创建审批代理' }}
          </button>
        </div>
      </form>

      <div class="bank-panel">
        <h2>代理记录台账</h2>
        <div v-if="loading" class="bank-muted">加载中…</div>
        <div v-else-if="items.length === 0" class="bank-muted">暂无审批代理记录。</div>
        <table v-else class="bank-table">
          <thead>
            <tr>
              <th>委托 → 代理</th>
              <th>范围</th>
              <th>有效期</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in items" :key="row.delegation_id">
              <td class="mono">{{ row.delegator }} → {{ row.delegatee }}</td>
              <td>{{ row.scopes.join(', ') }}</td>
              <td class="mono dlg-time">
                <div>{{ row.starts_at }}</div>
                <div>{{ row.ends_at }}</div>
              </td>
              <td>
                <span class="bank-badge" :class="row.status === 'active' ? 'is-ok' : 'is-red'">
                  {{ statusLabel(row.status) }}
                </span>
              </td>
              <td>
                <button
                  v-if="row.status === 'active'"
                  type="button"
                  class="bank-link-btn is-red"
                  @click="handleRevoke(row.delegation_id)"
                >
                  撤销
                </button>
                <span v-else class="bank-muted">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </section>
</template>

<style scoped>
.dlg-scopes {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  margin-top: 4px;
}

.dlg-time {
  font-size: 11px;
  line-height: 1.4;
}
</style>
