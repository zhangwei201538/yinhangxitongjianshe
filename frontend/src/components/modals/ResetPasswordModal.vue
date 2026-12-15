<script setup lang="ts">
import { reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import { api } from '@/api/client'
import type { User } from '@/api/types'
import { validatePassword } from '@/utils/validation'

const props = defineProps<{ user: User }>()
const emit = defineEmits<{ (event: 'close'): void; (event: 'saved'): void }>()

const saving = ref(false)
const serverError = ref('')
const form = reactive({ password: '' })
const errors = reactive<Record<string, string>>({})

function validate(): boolean {
  errors.password = validatePassword(form.password, props.user.username) ?? ''
  return !errors.password
}

async function save(): Promise<void> {
  serverError.value = ''
  if (!validate() || saving.value) return
  saving.value = true
  try {
    await api.post(`/users/${props.user.id}/reset-password`, { new_password: form.password })
    emit('saved')
  } catch (error) {
    serverError.value = (error as Error).message
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <BaseModal :title="`重置用户密码: ${user.username}`" :close-on-overlay="false" focus-selector="input" @close="emit('close')">
    <form id="reset-pw-form" class="space-y-3" @submit.prevent="save">
      <p class="text-slate-400">重置后，该用户所有已签发的登录令牌将立即失效。</p>
      <div v-if="serverError" role="alert" class="rounded border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-rose-200">
        {{ serverError }}
      </div>
      <div>
        <label class="text-slate-400" for="reset-pw">新密码 * (至少8位，含字母与数字/符号)</label>
        <input
          id="reset-pw"
          v-model="form.password"
          type="password"
          autocomplete="new-password"
          class="cyber-input mt-1 w-full rounded-lg px-3 py-2"
          :aria-invalid="Boolean(errors.password)"
            :aria-describedby="errors.password ? 'reset-password-error' : undefined"
        />
        <p v-if="errors.password" id="reset-password-error" role="alert" class="mt-1 text-rose-300">{{ errors.password }}</p>
      </div>
    </form>
    <template #footer>
      <button type="button" class="rounded-lg bg-slate-800 px-4 py-2 text-slate-300" @click="emit('close')">取消</button>
      <button type="submit" form="reset-pw-form" class="cyber-btn rounded-lg px-4 py-2 font-medium" :disabled="saving">
        {{ saving ? '重置中...' : '确认重置' }}
      </button>
    </template>
  </BaseModal>
</template>
