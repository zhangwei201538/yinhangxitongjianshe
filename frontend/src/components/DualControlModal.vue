<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { approveDualControlChallenge, createDualControlChallenge } from '@/api/aamPortal'

export interface DualControlConfirmPayload {
  changeRequestId: string
  reviewer: string
  comment: string
  challengeId?: string
  approvalToken?: string
  mfaVerified?: boolean
  expiresAt?: string | null
}

const props = withDefaults(
  defineProps<{
    open: boolean
    title?: string
    description?: string
    applicant?: string
    confirmLabel?: string
    cancelLabel?: string
    minCommentLength?: number
    /** When true (or when action + resourceId are provided), executes real AAM challenge/approve token flow. */
    useBackendToken?: boolean
    action?: string
    resourceId?: string
    defaultChangeRequestId?: string
    ttlSeconds?: number
  }>(),
  {
    title: '双人复核确认（变更单 CR）',
    description: '高风险生产变更需填写变更单号（CR）、复核人账号与审批意见，禁止自提自批。',
    applicant: '',
    confirmLabel: '提交复核确认',
    cancelLabel: '取消',
    minCommentLength: 6,
    useBackendToken: false,
    action: '',
    resourceId: '',
    defaultChangeRequestId: '',
    ttlSeconds: 300,
  },
)

const emit = defineEmits<{
  cancel: []
  confirm: [payload: DualControlConfirmPayload]
}>()

const changeRequestId = ref('')
const reviewer = ref('')
const approverPassword = ref('')
const otpCode = ref('')
const comment = ref('')
const error = ref('')
const submitting = ref(false)
const challengeId = ref('')
const challengeExpiresAt = ref<string | null>(null)
const challengeLoading = ref(false)
const firstInputRef = ref<HTMLInputElement | null>(null)
let previouslyFocused: HTMLElement | null = null

const tokenFlowActive = computed(() => Boolean(props.useBackendToken || (props.action && props.resourceId)))

const isSelfReview = computed(() => {
  const a = props.applicant.trim().toLowerCase()
  const r = reviewer.value.trim().toLowerCase()
  return Boolean(a && r && a === r)
})

const canSubmit = computed(() => {
  const baseValid =
    changeRequestId.value.trim().length >= 3 &&
    reviewer.value.trim().length >= 2 &&
    comment.value.trim().length >= props.minCommentLength &&
    !isSelfReview.value
  if (!tokenFlowActive.value) return baseValid
  return baseValid && approverPassword.value.length > 0 && !submitting.value
})

async function initiateChallenge() {
  if (!tokenFlowActive.value || !props.action || !props.resourceId) return
  challengeLoading.value = true
  error.value = ''
  try {
    const ch = await createDualControlChallenge({
      action: props.action,
      resource_id: props.resourceId,
      requester: props.applicant || undefined,
      change_request_id: changeRequestId.value.trim() || undefined,
      ttl_seconds: props.ttlSeconds,
    })
    challengeId.value = ch.challenge_id
    challengeExpiresAt.value = ch.expires_at
  } catch (err) {
    error.value = err instanceof Error ? err.message : '发起双人复核请求失败'
  } finally {
    challengeLoading.value = false
  }
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && props.open) {
    event.preventDefault()
    emit('cancel')
  }
}

watch(
  () => props.open,
  async (isOpen) => {
    if (isOpen) {
      previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null
      error.value = ''
      approverPassword.value = ''
      otpCode.value = ''
      challengeId.value = ''
      challengeExpiresAt.value = null
      if (props.defaultChangeRequestId && !changeRequestId.value) {
        changeRequestId.value = props.defaultChangeRequestId
      }
      document.addEventListener('keydown', handleKeydown)
      await nextTick()
      firstInputRef.value?.focus()
    } else {
      document.removeEventListener('keydown', handleKeydown)
      previouslyFocused?.focus()
      previouslyFocused = null
    }
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  document.removeEventListener('keydown', handleKeydown)
})

async function handleSubmit() {
  const cr = changeRequestId.value.trim()
  const rev = reviewer.value.trim()
  const msg = comment.value.trim()

  if (!cr || cr.length < 3) {
    error.value = '请输入有效的变更单号（CR），至少 3 位字符。'
    return
  }
  if (!rev) {
    error.value = '请输入复核人账号。'
    return
  }
  if (isSelfReview.value) {
    error.value = '违反 SoD 四眼原则：复核人不能与申请人相同。'
    return
  }
  if (msg.length < props.minCommentLength) {
    error.value = `审批意见至少需要 ${props.minCommentLength} 个字符。`
    return
  }

  if (!tokenFlowActive.value) {
    error.value = ''
    emit('confirm', {
      changeRequestId: cr,
      reviewer: rev,
      comment: msg,
    })
    return
  }

  if (!approverPassword.value) {
    error.value = '请输入第二复核人登录密码以签发一次性令牌。'
    return
  }

  submitting.value = true
  error.value = ''
  try {
    let activeChallengeId = challengeId.value
    if (!activeChallengeId) {
      const ch = await createDualControlChallenge({
        action: props.action || 'change:approve',
        resource_id: props.resourceId || cr,
        requester: props.applicant || undefined,
        change_request_id: cr,
        ttl_seconds: props.ttlSeconds,
      })
      activeChallengeId = ch.challenge_id
      challengeId.value = ch.challenge_id
      challengeExpiresAt.value = ch.expires_at
    }

    const approved = await approveDualControlChallenge({
      challenge_id: activeChallengeId,
      approver_username: rev,
      approver_password: approverPassword.value,
      otp: otpCode.value.trim() || undefined,
      comment: msg,
    })
    approverPassword.value = ''
    otpCode.value = ''
    emit('confirm', {
      changeRequestId: cr,
      reviewer: approved.approver,
      comment: msg,
      challengeId: approved.challenge_id,
      approvalToken: approved.approval_token,
      mfaVerified: approved.mfa_verified,
      expiresAt: approved.expires_at,
    })
  } catch (err) {
    error.value = err instanceof Error ? err.message : '双人复核令牌签发失败，请核对复核人凭据或稍后重试。'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div
    v-if="open"
    class="bank-modal-backdrop"
    role="dialog"
    aria-modal="true"
    aria-labelledby="dual-control-modal-title"
    aria-describedby="dual-control-modal-desc"
    data-testid="dual-control-modal"
    @click.self="emit('cancel')"
  >
    <form class="bank-modal-card" @submit.prevent="handleSubmit">
      <div class="bank-modal-card-head">
        <h2 id="dual-control-modal-title">{{ title }}</h2>
        <button type="button" class="bank-btn is-sm" aria-label="关闭弹窗" @click="emit('cancel')">关闭</button>
      </div>
      <p id="dual-control-modal-desc" class="bank-muted bank-mb-12">
        {{ description }}
        <span v-if="applicant"
          >（申请人：<strong>{{ applicant }}</strong
          >）</span
        >
      </p>

      <div v-if="tokenFlowActive" class="bank-info-box bank-mb-12" data-testid="dual-control-token-banner">
        <div class="bank-card-row">
          <span>
            已启用 AAM 一次性令牌校验：
            <strong v-if="challengeId" class="bank-mono">{{ challengeId }}</strong>
            <span v-else>提交时自动发起挑战</span>
          </span>
          <button
            v-if="!challengeId"
            type="button"
            class="bank-btn is-sm"
            :disabled="challengeLoading"
            data-testid="dual-control-challenge-btn"
            @click="initiateChallenge"
          >
            {{ challengeLoading ? '发起中…' : '预生成复核单' }}
          </button>
        </div>
        <div v-if="challengeExpiresAt" class="bank-text-xs bank-muted bank-mt-8">
          有效期至：{{ challengeExpiresAt }}
        </div>
      </div>

      <div class="bank-form-stack">
        <label class="bank-field">
          <span>变更单号（CR）</span>
          <input
            ref="firstInputRef"
            v-model="changeRequestId"
            class="bank-input bank-mono"
            placeholder="例如：CR-2026-0042"
            aria-label="变更单号 CR"
            required
          />
        </label>
        <label class="bank-field">
          <span>复核人账号</span>
          <input
            v-model="reviewer"
            class="bank-input"
            placeholder="输入第二复核人用户名"
            aria-label="复核人账号"
            required
          />
        </label>
        <template v-if="tokenFlowActive">
          <div class="bank-row-2">
            <label class="bank-field">
              <span>复核人登录密码</span>
              <input
                v-model="approverPassword"
                type="password"
                class="bank-input"
                placeholder="输入第二复核人密码"
                aria-label="复核人登录密码"
                autocomplete="off"
                required
              />
            </label>
            <label class="bank-field">
              <span>TOTP 动态口令（已绑定 MFA 必填）</span>
              <input
                v-model="otpCode"
                class="bank-input bank-mono"
                maxlength="6"
                placeholder="6 位数字验证码"
                aria-label="TOTP 动态口令"
                autocomplete="one-time-code"
              />
            </label>
          </div>
        </template>
        <label class="bank-field">
          <span>审批意见（至少 {{ minCommentLength }} 字）</span>
          <textarea
            v-model="comment"
            class="bank-textarea"
            rows="3"
            placeholder="说明核验依据与放行结论"
            aria-label="审批意见"
            required
          />
        </label>
      </div>

      <p v-if="error || isSelfReview" class="bank-text-danger bank-mt-8" role="alert" aria-live="assertive">
        {{ isSelfReview ? '违反 SoD 四眼原则：复核人不能与申请人相同。' : error }}
      </p>

      <div class="bank-form-actions bank-mt-14 bank-justify-end">
        <button type="button" class="bank-btn" @click="emit('cancel')">{{ cancelLabel }}</button>
        <button
          type="submit"
          class="bank-btn bank-btn-primary"
          :disabled="!canSubmit"
          data-testid="dual-control-confirm-btn"
        >
          {{ submitting ? '签发令牌中…' : confirmLabel }}
        </button>
      </div>
    </form>
  </div>
</template>
