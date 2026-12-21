<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Moon, Radar, Sun } from '@lucide/vue'
import { ApiError } from '@/api/client'
import ChangePasswordModal from '@/components/ChangePasswordModal.vue'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { safeNextPath } from '@/utils/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const ui = useUiStore()
const appContext = useAppContextStore()

const form = reactive({ username: '', password: '', otp: '' })
const errors = reactive({ username: '', password: '', otp: '' })
const mfaRequired = ref(false)
const loginError = ref('')
const loading = ref(false)
const forcePasswordChangeOpen = ref(false)
const forcePasswordReason = ref<string | null>(null)

function nextPath(): string {
  return safeNextPath(route.query.next)
}

const aamLoginHref = computed(() => `/api/v1/auth/aam/login?next=${encodeURIComponent(nextPath())}`)

const AAM_ERRORS: Record<string, string> = {
  aam_state_invalid: 'AAM 登录状态已失效，请重新发起登录',
  aam_denied: 'AAM 授权未完成，请重新登录',
  aam_email_not_allowed: 'AAM 账号邮箱域不在允许范围内',
  aam_user_disabled: '该 AAM 账号在本地已被禁用',
  aam_user_not_provisioned: '该 AAM 账号尚未在本地开通',
  aam_token_failed: 'AAM 授权码校验失败，请重试',
  aam_userinfo_failed: 'AAM 用户信息校验失败，请重试',
  aam_provider_unreachable: 'AAM 身份服务暂时不可用，请稍后重试',
  aam_config_invalid: 'AAM 登录配置不完整，请联系管理员',
  aam_internal_error: 'AAM 登录处理异常，请稍后重试',
}

const aamErrorCode = typeof route.query.aam_error === 'string' ? route.query.aam_error : ''
if (aamErrorCode) loginError.value = AAM_ERRORS[aamErrorCode] || 'AAM 登录验证失败，请重新登录'

function validate(): boolean {
  errors.username = form.username.trim() ? '' : '请输入用户名'
  errors.password = form.password ? '' : '请输入密码'
  errors.otp = mfaRequired.value && !/^\d{6}$/.test(form.otp.trim()) ? '请输入 6 位数字动态口令' : ''
  return !errors.username && !errors.password && !errors.otp
}

function extractMfaRequired(error: unknown): boolean {
  if (!(error instanceof ApiError) || !error.detail || typeof error.detail !== 'object') return false
  return Boolean((error.detail as { mfa_required?: unknown }).mfa_required)
}

async function submit(): Promise<void> {
  loginError.value = ''
  if (!validate() || loading.value) return
  loading.value = true
  try {
    const user = await auth.login(form.username.trim(), form.password, mfaRequired.value ? form.otp.trim() : undefined)
    if (auth.passwordChangeRequired) {
      forcePasswordReason.value = auth.passwordChangeReason || '根据口令安全策略，请先修改密码后再进入控制台。'
      forcePasswordChangeOpen.value = true
      return
    }
    ui.notify(`欢迎回来，${user.full_name || user.username}`, 'success')
    void router.replace(nextPath())
  } catch (error) {
    if (extractMfaRequired(error)) {
      mfaRequired.value = true
    }
    loginError.value = (error as Error).message || '登录失败'
  } finally {
    loading.value = false
  }
}

async function onForcedPasswordSaved(): Promise<void> {
  forcePasswordChangeOpen.value = false
  forcePasswordReason.value = null
  form.password = ''
  form.otp = ''
  mfaRequired.value = false
  await auth.logout()
}

function fillDemoAccount(username: string, password: string): void {
  form.username = username
  form.password = password
  form.otp = ''
  mfaRequired.value = false
  loginError.value = ''
}
</script>

<template>
  <div class="auth-shell">
    <div class="fixed right-4 top-4 z-10">
      <button
        type="button"
        class="btn btn-secondary btn-sm inline-flex items-center gap-1.5"
        @click="appContext.toggleTheme()"
      >
        <Moon v-if="appContext.theme === 'light'" class="h-3.5 w-3.5" />
        <Sun v-else class="h-3.5 w-3.5" />
        <span>{{ appContext.theme === 'light' ? '切换深色值班' : '切换金融浅色' }}</span>
      </button>
    </div>

    <div class="flex flex-col items-center gap-1.5">
      <div class="brand-mark flex h-10 w-10 items-center justify-center rounded-lg">
        <Radar class="h-5 w-5 text-ink-brand" aria-hidden="true" />
      </div>
      <div class="text-lg font-bold tracking-wide text-ink-strong">银智研运 · BankOps</div>
      <div class="text-xs text-ink-muted">统一银行研发运维一体化平台 · 可观测性 · CMDB · 发布审核</div>
    </div>

    <section class="auth-card" aria-label="登录">
      <h1 class="text-xl font-semibold tracking-tight text-ink-strong">登录控制台</h1>
      <p class="mt-1 text-xs leading-5 text-ink-muted">使用已授权账号访问银智研运控制台。</p>

      <form v-if="auth.localLoginEnabled" class="mt-6 space-y-4" @submit.prevent="submit">
        <label for="login-username" class="field-label">
          登录账号
          <input
            id="login-username"
            v-model.trim="form.username"
            type="text"
            required
            autocomplete="username"
            spellcheck="false"
            class="field-input w-full px-3 py-2.5 text-sm"
            placeholder="请输入用户名"
            :aria-invalid="Boolean(errors.username)"
            :aria-describedby="errors.username ? 'login-username-error' : undefined"
          />
        </label>
        <p v-if="errors.username" id="login-username-error" class="-mt-2 text-xs text-status-danger" role="alert">
          {{ errors.username }}
        </p>
        <label for="login-password" class="field-label">
          安全密码
          <input
            id="login-password"
            v-model="form.password"
            type="password"
            required
            autocomplete="current-password"
            class="field-input w-full px-3 py-2.5 text-sm"
            placeholder="请输入密码"
            :aria-invalid="Boolean(errors.password)"
            :aria-describedby="errors.password ? 'login-password-error' : undefined"
          />
        </label>
        <p v-if="errors.password" id="login-password-error" class="-mt-2 text-xs text-status-danger" role="alert">
          {{ errors.password }}
        </p>
        <template v-if="mfaRequired">
          <label for="login-otp" class="field-label">
            动态口令 (TOTP)
            <input
              id="login-otp"
              v-model.trim="form.otp"
              type="text"
              inputmode="numeric"
              autocomplete="one-time-code"
              maxlength="6"
              class="field-input w-full px-3 py-2.5 text-sm"
              placeholder="请输入 6 位动态口令"
              :aria-invalid="Boolean(errors.otp)"
              :aria-describedby="errors.otp ? 'login-otp-error' : undefined"
            />
          </label>
          <p v-if="errors.otp" id="login-otp-error" class="-mt-2 text-xs text-status-danger" role="alert">
            {{ errors.otp }}
          </p>
        </template>
        <p
          v-if="loginError"
          id="login-form-error"
          role="alert"
          class="rounded-control border border-status-danger/40 bg-rose-500/10 px-3 py-2 text-xs leading-5 text-status-danger"
        >
          {{ loginError }}
        </p>
        <button type="submit" :disabled="loading" class="btn btn-primary w-full py-2.5 text-sm">
          {{ loading ? '正在登录...' : '登录' }}
        </button>
      </form>

      <div v-else class="info-callout mt-5 space-y-3">
        <p class="font-medium text-ink-strong">当前已启用 {{ auth.aamProviderName }} 强制登录</p>
        <p class="leading-5 text-ink-muted">本地口令登录已停用，请通过 AAM 统一身份验证进入系统。</p>
        <p
          v-if="loginError"
          role="alert"
          class="rounded-control border border-status-danger/40 bg-rose-500/10 px-3 py-2 leading-5 text-status-danger"
        >
          {{ loginError }}
        </p>
      </div>

      <div v-if="auth.aamEnabled" class="mt-6 space-y-3 border-t border-line pt-5">
        <div class="flex items-center gap-3 text-xs text-ink-subtle">
          <span class="h-px flex-1 bg-line"></span>
          统一身份验证
          <span class="h-px flex-1 bg-line"></span>
        </div>
        <a :href="aamLoginHref" class="btn btn-secondary w-full py-2.5 text-sm" data-testid="aam-login">
          使用 {{ auth.aamProviderName }} 登录
        </a>
        <p class="text-center text-xs leading-5 text-ink-subtle">
          登录将在 {{ auth.aamProviderName }} 完成授权，并在本系统创建受 RBAC 约束的本地会话。
        </p>
      </div>

      <div v-if="auth.demoMode && auth.localLoginEnabled" class="mt-6 border-t border-line pt-4">
        <div class="mb-2 text-xs text-ink-subtle">本地演示默认口令</div>
        <div class="flex flex-wrap gap-2">
          <button type="button" class="btn btn-secondary btn-sm" @click="fillDemoAccount('admin', 'admin123')">
            admin（本地演示默认口令）
          </button>
        </div>
      </div>
    </section>

    <p class="text-xs text-ink-subtle">登录与操作将写入统一安全审计</p>
    <ChangePasswordModal
      v-if="forcePasswordChangeOpen"
      :closable="false"
      :force="true"
      :reason="forcePasswordReason"
      @saved="onForcedPasswordSaved"
    />
  </div>
</template>
