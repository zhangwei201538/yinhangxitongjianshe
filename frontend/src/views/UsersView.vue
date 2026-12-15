<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import ResetPasswordModal from '@/components/modals/ResetPasswordModal.vue'
import UserModal from '@/components/modals/UserModal.vue'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime, timeZoneLabel } from '@/utils/time'
import type { User } from '@/api/types'

const router = useRouter()
const auth = useAuthStore()
const ui = useUiStore()

const users = ref<User[]>([])
const loading = ref(false)
const error = ref('')
const busyIds = ref(new Set<number>())
const userModalOpen = ref(false)
const resetTarget = ref<User | null>(null)

async function loadUsers(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    users.value = await api.get<User[]>('/users')
  } catch (err) {
    error.value = (err as Error).message
  } finally {
    loading.value = false
  }
}

async function changeRole(user: User, event: Event): Promise<void> {
  const target = event.target as HTMLSelectElement
  const role = target.value
  if (busyIds.value.has(user.id)) {
    target.value = user.role
    return
  }
  const ok = await ui.confirmDialog({
    title: '修改用户角色',
    message: `确认将用户「${user.username}」的角色从 ${user.role} 修改为 ${role}？角色决定其可执行的运维操作范围。`,
    confirmText: '确认修改',
    danger: role === 'admin',
  })
  if (!ok) {
    // 用户取消：恢复下拉框为原角色。
    target.value = user.role
    return
  }
  busyIds.value.add(user.id)
  try {
    await api.put(`/users/${user.id}`, { role })
    ui.notify(`已将 ${user.username} 角色更新为 ${role}`, 'success')
    await loadUsers()
  } catch (err) {
    ui.notify((err as Error).message, 'error')
    target.value = user.role
  } finally {
    busyIds.value.delete(user.id)
  }
}

async function toggleActive(user: User): Promise<void> {
  const nextState = !user.is_active
  const ok = await ui.confirmDialog({
    title: nextState ? '启用账号' : '禁用账号',
    message: `确认${nextState ? '启用' : '禁用'}账号「${user.username}」？`,
    confirmText: nextState ? '确认启用' : '确认禁用',
    danger: !nextState,
  })
  if (!ok || busyIds.value.has(user.id)) return
  busyIds.value.add(user.id)
  try {
    await api.put(`/users/${user.id}`, { is_active: nextState })
    ui.notify(`账号 ${user.username} 已${nextState ? '启用' : '禁用'}`, 'success')
    await loadUsers()
  } catch (err) {
    ui.notify((err as Error).message, 'error')
  } finally {
    busyIds.value.delete(user.id)
  }
}

function openReset(user: User): void {
  resetTarget.value = user
}

function onUserCreated(): void {
  userModalOpen.value = false
  ui.notify('用户创建成功', 'success')
  void loadUsers()
}

function onPasswordReset(): void {
  if (resetTarget.value) ui.notify(`已重置 ${resetTarget.value.username} 的密码`, 'success')
  // 管理员给自己重置密码会立即吊销当前会话令牌，必须退出重新登录。
  const selfReset = resetTarget.value?.id === auth.user?.id
  resetTarget.value = null
  if (selfReset) {
    auth.clearSession()
    void router.push('/login')
  }
}

void loadUsers()
</script>

<template>
  <section class="space-y-5 p-4 sm:p-6">
    <div class="glass-card flex flex-wrap items-center justify-between gap-3 rounded-xl p-4">
      <div>
        <h3 class="text-sm font-semibold text-brand-200">RBAC 角色与账号生命周期管理</h3>
        <p class="mt-0.5 text-xs text-slate-400">
          角色权限层级: <code class="text-slate-300">viewer</code> (只读) &lt;
          <code class="text-brand-300">operator</code> (日常运维) &lt;
          <code class="text-brand-300">admin</code> (删除/本机终端/用户管理)
        </p>
      </div>
      <button type="button" class="cyber-btn rounded-lg px-3.5 py-1.5 text-xs font-medium" @click="userModalOpen = true">
        + 创建新用户
      </button>
    </div>

    <div v-if="error" role="alert" class="rounded border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs text-rose-200">
      {{ error }}
    </div>

    <div class="glass-card overflow-x-auto rounded-xl">
      <table class="w-full text-left text-xs">
        <thead class="border-b border-brand-500/20 bg-slate-900/50 text-slate-400">
          <tr>
            <th scope="col" class="px-4 py-3">用户名 / 姓名</th>
            <th scope="col" class="px-4 py-3">邮箱</th>
            <th scope="col" class="px-4 py-3">角色 (RBAC)</th>
            <th scope="col" class="px-4 py-3">状态</th>
            <th scope="col" class="px-4 py-3">最近登录 ({{ timeZoneLabel() }})</th>
            <th scope="col" class="px-4 py-3 text-right">管理操作</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-800/70">
          <template v-if="loading && users.length === 0">
            <tr v-for="index in 5" :key="`skeleton-${index}`" class="animate-pulse">
              <td colspan="6" class="px-4 py-6"><div class="h-4 w-full rounded bg-slate-800"></div></td>
            </tr>
          </template>
          <tr v-else-if="users.length === 0">
            <td colspan="6" class="px-4 py-10 text-center text-slate-400">暂无用户账号</td>
          </tr>
          <tr v-for="user in users" :key="user.id" class="hover:bg-brand-500/5">
            <td class="px-4 py-3">
              <div class="font-semibold text-brand-200">
                {{ user.username }}
                <span v-if="user.id === auth.user?.id" class="ml-1 rounded bg-brand-500/20 px-1.5 py-0.5 text-[10px] text-brand-300">
                  当前
                </span>
              </div>
              <div class="text-slate-400">{{ user.full_name }}</div>
            </td>
            <td class="px-4 py-3 font-mono text-slate-300">{{ user.email }}</td>
            <td class="px-4 py-3">
              <select
                :value="user.role"
                :disabled="user.id === auth.user?.id || busyIds.has(user.id)"
                class="cyber-input rounded px-2 py-1 text-xs disabled:opacity-50"
                :aria-label="`修改 ${user.username} 的角色`"
                @change="changeRole(user, $event)"
              >
                <option value="viewer">viewer</option>
                <option value="operator">operator</option>
                <option value="admin">admin</option>
              </select>
            </td>
            <td class="px-4 py-3">
              <span
                class="rounded-full px-2 py-0.5 text-[10px]"
                :class="
                  user.is_active
                    ? 'border border-emerald-400/40 bg-emerald-500/15 text-emerald-300'
                    : 'border border-rose-400/40 bg-rose-500/20 text-rose-300'
                "
              >
                {{ user.is_active ? '已启用' : '已禁用' }}
              </span>
            </td>
            <td class="px-4 py-3 font-mono text-slate-400">{{ fmtTime(user.last_login_at) }}</td>
            <td class="whitespace-nowrap px-4 py-3 text-right">
              <button
                type="button"
                class="rounded bg-amber-500/15 px-2 py-1 text-amber-200 hover:bg-amber-500/30"
                @click="openReset(user)"
              >
                重置密码
              </button>
              <button
                v-if="user.id !== auth.user?.id"
                type="button"
                class="ml-1.5 rounded px-2 py-1 disabled:opacity-50"
                :class="
                  user.is_active
                    ? 'bg-rose-500/15 text-rose-300 hover:bg-rose-500/30'
                    : 'bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/30'
                "
                :disabled="busyIds.has(user.id)"
                @click="toggleActive(user)"
              >
                {{ user.is_active ? '禁用' : '启用' }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <UserModal v-if="userModalOpen" @close="userModalOpen = false" @saved="onUserCreated" />
    <ResetPasswordModal
      v-if="resetTarget"
      :user="resetTarget"
      @close="resetTarget = null"
      @saved="onPasswordReset"
    />
  </section>
</template>
