<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { assignAamTriadRole, listAamTriadRoles, type AamTriadRoleItem } from '@/api/aamPortal'
import { useUiStore } from '@/stores/ui'

defineProps<{
  isAdmin: boolean
}>()

const ui = useUiStore()
const loading = ref(false)
const items = ref<AamTriadRoleItem[]>([])
const exclusiveRoles = ref<string[]>(['sys_admin', 'sec_admin', 'auditor'])
const drafts = reactive<Record<string, { triad_role: string; department: string; business_line: string }>>({})
const savingUser = ref('')

const ROLE_OPTIONS = [
  { value: 'sys_admin', label: '系统管理员（sys_admin）' },
  { value: 'sec_admin', label: '安全保密员（sec_admin）' },
  { value: 'auditor', label: '安全审计员（auditor）' },
  { value: 'operator', label: '运维操作员（operator）' },
  { value: 'viewer', label: '只读观察员（viewer）' },
]

async function loadRoles(): Promise<void> {
  loading.value = true
  try {
    const res = await listAamTriadRoles()
    items.value = res.items
    if (res.exclusive_roles?.length) exclusiveRoles.value = res.exclusive_roles
    for (const row of res.items) {
      drafts[row.username] = {
        triad_role: row.triad_role,
        department: row.department || '',
        business_line: row.business_line || '',
      }
    }
  } catch (err) {
    ui.notify((err as Error).message || '加载三权分立角色失败', 'error')
  } finally {
    loading.value = false
  }
}

async function saveRow(username: string): Promise<void> {
  const draft = drafts[username]
  if (!draft) return
  savingUser.value = username
  try {
    await assignAamTriadRole(username, {
      triad_role: draft.triad_role,
      department: draft.department.trim(),
      business_line: draft.business_line.trim(),
    })
    ui.notify(`已更新 ${username} 的三权分立角色与租户范围`, 'success')
    await loadRoles()
  } catch (err) {
    ui.notify((err as Error).message || '保存三权分立角色失败', 'error')
  } finally {
    savingUser.value = ''
  }
}

onMounted(() => {
  void loadRoles()
})
</script>

<template>
  <section class="bank-section" aria-label="三权分立角色治理" data-testid="aam-triad-roles-tab">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">银行强合规 · 三权分立与租户范围</p>
        <h1>系统管理员 / 安全保密员 / 安全审计员</h1>
      </div>
      <button type="button" class="bank-btn" :disabled="loading" @click="loadRoles">刷新</button>
    </div>

    <div class="bank-alert-box" role="note">
      互斥角色组：<strong>{{ exclusiveRoles.join(' / ') }}</strong> — 同一账号禁止兼任两个三权分立互斥角色，并下发
      <code>triad_role</code>、<code>department</code>、<code>business_line</code> 至 OIDC 令牌声明。
    </div>

    <div class="bank-panel">
      <div v-if="loading" class="bank-muted">正在加载三权分立角色台账…</div>
      <table v-else class="bank-table">
        <thead>
          <tr>
            <th>账号</th>
            <th>姓名</th>
            <th>兼容角色</th>
            <th>三权分立角色</th>
            <th>所属部门</th>
            <th>业务条线</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in items" :key="row.username" :data-testid="`triad-row-${row.username}`">
            <td class="mono">{{ row.username }}</td>
            <td>{{ row.full_name || '—' }}</td>
            <td class="mono">{{ row.legacy_role }}</td>
            <td>
              <select
                v-if="drafts[row.username]"
                v-model="drafts[row.username].triad_role"
                :disabled="!isAdmin"
                class="bank-inline-input"
                :aria-label="`${row.username} 三权角色`"
              >
                <option v-for="opt in ROLE_OPTIONS" :key="opt.value" :value="opt.value">
                  {{ opt.label }}
                </option>
              </select>
            </td>
            <td>
              <input
                v-if="drafts[row.username]"
                v-model="drafts[row.username].department"
                :disabled="!isAdmin"
                class="bank-inline-input"
                placeholder="如：信息科技部"
                :aria-label="`${row.username} 所属部门`"
              />
            </td>
            <td>
              <input
                v-if="drafts[row.username]"
                v-model="drafts[row.username].business_line"
                :disabled="!isAdmin"
                class="bank-inline-input"
                placeholder="如：零售信贷条线"
                :aria-label="`${row.username} 业务条线`"
              />
            </td>
            <td>
              <button
                v-if="isAdmin"
                type="button"
                class="bank-btn bank-btn-primary"
                :disabled="savingUser === row.username"
                :data-testid="`triad-save-${row.username}`"
                @click="saveRow(row.username)"
              >
                {{ savingUser === row.username ? '保存中…' : '保存' }}
              </button>
              <span v-else class="bank-muted">只读</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
