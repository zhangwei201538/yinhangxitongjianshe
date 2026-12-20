<script setup lang="ts">
import { reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { validatePassword } from '@/utils/validation'

const props = withDefaults(
  defineProps<{
    closable?: boolean
    force?: boolean
    reason?: string | null
  }>(),
  {
    closable: true,
    force: false,
    reason: null,
  },
)

const emit = defineEmits<{ (event: 'close'): void; (event: 'saved'): void }>()

const auth = useAuthStore()
const ui = useUiStore()
const saving = ref(false)
const serverError = ref('')
const form = reactive({ old_password: '', new_password: '', confirm_password: '' })
const errors = reactive<Record<string, string>>({})

function validate(): boolean {
  errors.old_password = form.old_password ? '' : '请输入原密码'
  const policyError = validatePassword(form.new_password, auth.user?.username ?? '')
  errors.new_password = policyError ?? ''
  errors.confirm_password = form.new_password === form.confirm_password ? '' : '两次输入的新密码不一致'
  return !errors.old_password && !errors.new_password && !errors.confirm_password
}

async function submit(): Promise<void> {
  serverError.value = ''
  if (!validate() || saving.value) return
  saving.value = true
  try {
    await api.post('/users/me/change-password', {
      old_password: form.old_password,
      new_password: form.new_password,
    })
    ui.notify('密码修改成功，请使用新密码重新登录', 'success')
    emit('saved')
  } catch (error) {
    serverError.value = (error as Error).message
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <BaseModal
    :title="props.force || !props.closable ? '首次登录 / 到期强制修改密码' : '修改当前账号密码'"
    :close-on-overlay="false"
    :closable="!props.force && props.closable"
    focus-selector="input"
    @close="emit('close')"
  >
    <form class="space-y-3" @submit.prevent="submit">
      <div
        v-if="props.reason"
        class="rounded-control border border-status-warning bg-amber-500/10 px-3 py-2 text-xs text-ink-strong"
        data-testid="forced-password-reason"
      >
        {{ props.reason }}
      </div>
      <p class="text-ink-muted">修改成功后将自动退出，请使用新密码重新登录。</p>
      <div
        v-if="serverError"
        role="alert"
        class="rounded-control border border-status-danger/40 bg-rose-500/10 px-3 py-2 text-status-danger"
      >
        {{ serverError }}
      </div>
      <div>
        <label class="text-ink-muted" for="cp-old">原密码 *</label>
        <input
          id="cp-old"
          v-model="form.old_password"
          type="password"
          autocomplete="current-password"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          :aria-invalid="Boolean(errors.old_password)"
          :aria-describedby="errors.old_password ? 'cp-old_password-error' : undefined"
        />
        <p v-if="errors.old_password" id="cp-old_password-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.old_password }}
        </p>
      </div>
      <div>
        <label class="text-ink-muted" for="cp-new">新密码 * (至少8位，含字母与数字/符号)</label>
        <input
          id="cp-new"
          v-model="form.new_password"
          type="password"
          autocomplete="new-password"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          :aria-invalid="Boolean(errors.new_password)"
          :aria-describedby="errors.new_password ? 'cp-new_password-error' : undefined"
        />
        <p v-if="errors.new_password" id="cp-new_password-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.new_password }}
        </p>
      </div>
      <div>
        <label class="text-ink-muted" for="cp-confirm">确认新密码 *</label>
        <input
          id="cp-confirm"
          v-model="form.confirm_password"
          type="password"
          autocomplete="new-password"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          :aria-invalid="Boolean(errors.confirm_password)"
          :aria-describedby="errors.confirm_password ? 'cp-confirm_password-error' : undefined"
        />
        <p v-if="errors.confirm_password" id="cp-confirm_password-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.confirm_password }}
        </p>
      </div>
      <div class="flex justify-end gap-2 pt-1">
        <button v-if="!props.force && props.closable" type="button" class="btn btn-secondary" @click="emit('close')">
          取消
        </button>
        <button type="submit" class="btn btn-primary" :disabled="saving">
          {{ saving ? '提交中...' : '确认修改' }}
        </button>
      </div>
    </form>
  </BaseModal>
</template>
