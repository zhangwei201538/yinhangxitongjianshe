<script setup lang="ts">
import { reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import { api } from '@/api/client'
import { isValidEmail, isValidUsername, validatePassword } from '@/utils/validation'

const emit = defineEmits<{ (event: 'close'): void; (event: 'saved'): void }>()

const saving = ref(false)
const serverError = ref('')
const form = reactive({ username: '', password: '', full_name: '', email: '', role: 'operator' })
const errors = reactive<Record<string, string>>({})

function validate(): boolean {
  errors.username = isValidUsername(form.username.trim()) ? '' : '用户名为 3-64 位字母/数字/._-'
  errors.password = validatePassword(form.password, form.username.trim()) ?? ''
  errors.email = !form.email.trim() || isValidEmail(form.email.trim()) ? '' : '请输入合法邮箱'
  return !Object.values(errors).some(Boolean)
}

async function save(): Promise<void> {
  serverError.value = ''
  if (!validate() || saving.value) return
  saving.value = true
  try {
    await api.post('/users', {
      username: form.username.trim(),
      password: form.password,
      full_name: form.full_name.trim(),
      email: form.email.trim(),
      role: form.role,
    })
    emit('saved')
  } catch (error) {
    serverError.value = (error as Error).message
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <BaseModal title="创建新用户" :close-on-overlay="false" focus-selector="input" @close="emit('close')">
    <form id="user-form" class="space-y-3" @submit.prevent="save">
      <div
        v-if="serverError"
        role="alert"
        class="rounded-control border border-status-danger/40 bg-rose-500/10 px-3 py-2 text-status-danger"
      >
        {{ serverError }}
      </div>
      <div>
        <label class="text-ink-muted" for="user-username">用户名 * (字母/数字/._-，至少3位)</label>
        <input
          id="user-username"
          v-model.trim="form.username"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          placeholder="ops_zhang"
          :aria-invalid="Boolean(errors.username)"
          :aria-describedby="errors.username ? 'user-username-error' : undefined"
        />
        <p v-if="errors.username" id="user-username-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.username }}
        </p>
      </div>
      <div>
        <label class="text-ink-muted" for="user-password">初始密码 * (至少8位，含字母与数字/符号)</label>
        <input
          id="user-password"
          v-model="form.password"
          type="password"
          autocomplete="new-password"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          placeholder="••••••••"
          :aria-invalid="Boolean(errors.password)"
          :aria-describedby="errors.password ? 'user-password-error' : undefined"
        />
        <p v-if="errors.password" id="user-password-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.password }}
        </p>
      </div>
      <div class="grid grid-cols-2 gap-2">
        <div>
          <label class="text-ink-muted" for="user-fullname">姓名</label>
          <input
            id="user-fullname"
            v-model.trim="form.full_name"
            class="cyber-input mt-1 w-full rounded-control px-3 py-2"
            placeholder="张工"
          />
        </div>
        <div>
          <label class="text-ink-muted" for="user-role">RBAC 角色</label>
          <select id="user-role" v-model="form.role" class="cyber-input mt-1 w-full rounded-control px-2 py-2">
            <option value="viewer">viewer (只读)</option>
            <option value="operator">operator (运维)</option>
            <option value="admin">admin (管理员)</option>
          </select>
        </div>
      </div>
      <div>
        <label class="text-ink-muted" for="user-email">邮箱</label>
        <input
          id="user-email"
          v-model.trim="form.email"
          type="email"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          placeholder="user@bank.local"
          :aria-invalid="Boolean(errors.email)"
          :aria-describedby="errors.email ? 'user-email-error' : undefined"
        />
        <p v-if="errors.email" id="user-email-error" role="alert" class="mt-1 text-status-danger">{{ errors.email }}</p>
      </div>
    </form>
    <template #footer>
      <button type="button" class="btn btn-secondary" @click="emit('close')">取消</button>
      <button type="submit" form="user-form" class="btn btn-primary" :disabled="saving">
        {{ saving ? '创建中...' : '创建用户' }}
      </button>
    </template>
  </BaseModal>
</template>
