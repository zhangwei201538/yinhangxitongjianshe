<script setup lang="ts">
import { ref, watch } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import { enrollAamMfa, verifyAamMfa } from '@/api/aamPortal'
import { useUiStore } from '@/stores/ui'

const props = defineProps<{
  open: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'enrolled'): void
}>()

const ui = useUiStore()
const step = ref<1 | 2>(1)
const loading = ref(false)
const secret = ref('')
const otpauthUri = ref('')
const code = ref('')
const error = ref('')

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      step.value = 1
      secret.value = ''
      otpauthUri.value = ''
      code.value = ''
      error.value = ''
    }
  },
)

async function startEnroll(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const res = await enrollAamMfa()
    secret.value = res.secret
    otpauthUri.value = res.otpauth_uri
    step.value = 2
  } catch (err) {
    error.value = (err as Error).message || '生成 TOTP 密钥失败'
  } finally {
    loading.value = false
  }
}

function copyText(text: string, label: string): void {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    void navigator.clipboard.writeText(text).catch(() => {})
  }
  ui.notify(`已复制 ${label}`, 'info')
}

async function confirmVerify(): Promise<void> {
  const normalized = code.value.trim()
  if (!/^\d{6}$/.test(normalized)) {
    error.value = '请输入 6 位数字动态口令'
    return
  }
  loading.value = true
  error.value = ''
  try {
    await verifyAamMfa(normalized)
    ui.notify('TOTP MFA 绑定已生效', 'success')
    emit('enrolled')
    emit('close')
  } catch (err) {
    error.value = (err as Error).message || '动态口令校验失败'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <BaseModal v-if="open" title="TOTP MFA 离线绑定向导" width-class="max-w-lg" @close="emit('close')">
    <div class="mfa-wizard" data-testid="aam-mfa-wizard">
      <div class="mfa-steps">
        <span class="mfa-step" :class="{ 'is-active': step === 1 }">1. 生成离线密钥</span>
        <span class="mfa-step" :class="{ 'is-active': step === 2 }">2. 录入认证器并验证</span>
      </div>

      <div v-if="error" class="bank-alert-box is-err" role="alert">{{ error }}</div>

      <div v-if="step === 1" class="mfa-body">
        <p class="bank-muted">
          本系统采用完全离线的 RFC 6238 TOTP
          算法生成动态口令密钥，不依赖任何外部网络服务。绑定后，双人复核与高危登录将启用二次校验。
        </p>
        <div class="mfa-actions">
          <button type="button" class="bank-btn" @click="emit('close')">取消</button>
          <button
            type="button"
            class="bank-btn bank-btn-primary"
            :disabled="loading"
            data-testid="mfa-wizard-generate"
            @click="startEnroll"
          >
            {{ loading ? '生成中…' : '生成 TOTP 密钥' }}
          </button>
        </div>
      </div>

      <div v-else class="mfa-body">
        <label class="bank-field">
          <span>Base32 密钥（手动录入认证器）</span>
          <div class="mfa-copy-row">
            <input :value="secret" readonly class="mono mfa-input" />
            <button type="button" class="bank-btn" @click="copyText(secret, 'TOTP 密钥')">复制</button>
          </div>
        </label>
        <label class="bank-field">
          <span>标准 otpauth URI（支持离线扫码工具导入）</span>
          <div class="mfa-copy-row">
            <input :value="otpauthUri" readonly class="mono mfa-input" />
            <button type="button" class="bank-btn" @click="copyText(otpauthUri, 'otpauth URI')">复制</button>
          </div>
        </label>
        <label class="bank-field">
          <span>输入认证器显示的 6 位动态口令完成校验</span>
          <input
            v-model="code"
            maxlength="6"
            inputmode="numeric"
            placeholder="例如：123456"
            class="mono mfa-input"
            data-testid="mfa-wizard-code"
          />
        </label>
        <div class="mfa-actions">
          <button type="button" class="bank-btn" @click="startEnroll">重新生成</button>
          <button
            type="button"
            class="bank-btn bank-btn-primary"
            :disabled="loading"
            data-testid="mfa-wizard-verify"
            @click="confirmVerify"
          >
            {{ loading ? '校验中…' : '验证并启用 MFA' }}
          </button>
        </div>
      </div>
    </div>
  </BaseModal>
</template>

<style scoped>
.mfa-wizard {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.mfa-steps {
  display: flex;
  gap: 8px;
}

.mfa-step {
  flex: 1;
  text-align: center;
  padding: 6px 8px;
  font-size: 12px;
  font-weight: 700;
  border-radius: 4px;
  background: #f3f4f6;
  color: #6b7280;
}

.mfa-step.is-active {
  background: #111111;
  color: #ffffff;
}

.mfa-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.mfa-copy-row {
  display: flex;
  gap: 8px;
}

.mfa-input {
  flex: 1;
  min-width: 0;
  padding: 6px 10px;
  border: 1px solid #d1d5db;
  border-radius: 4px;
  font-size: 12px;
}

.mfa-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 4px;
}

.is-err {
  border-color: #b91c1c;
  background: #fef2f2;
  color: #991b1b;
}
</style>
