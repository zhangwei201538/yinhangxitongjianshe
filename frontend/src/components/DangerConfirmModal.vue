<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    open: boolean
    title?: string
    description?: string
    targetName: string
    countdownSeconds?: number
    confirmLabel?: string
    cancelLabel?: string
  }>(),
  {
    title: '高危操作二次确认',
    description: '此操作不可撤销，请仔细核对目标资源名称并等待安全倒计时结束。',
    countdownSeconds: 3,
    confirmLabel: '确认执行高危操作',
    cancelLabel: '取消',
  },
)

const emit = defineEmits<{
  cancel: []
  confirm: []
}>()

const typedName = ref('')
const remaining = ref(props.countdownSeconds)
const inputRef = ref<HTMLInputElement | null>(null)
let timer: ReturnType<typeof setInterval> | null = null
let previouslyFocused: HTMLElement | null = null

const nameMatches = computed(() => typedName.value.trim() === props.targetName.trim())
const canConfirm = computed(() => remaining.value <= 0 && nameMatches.value)

function clearTimer() {
  if (timer !== null) {
    clearInterval(timer)
    timer = null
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
    clearTimer()
    if (isOpen) {
      previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null
      typedName.value = ''
      remaining.value = Math.max(0, props.countdownSeconds)
      document.addEventListener('keydown', handleKeydown)
      if (remaining.value > 0) {
        timer = setInterval(() => {
          remaining.value = Math.max(0, remaining.value - 1)
          if (remaining.value <= 0) {
            clearTimer()
          }
        }, 1000)
      }
      await nextTick()
      inputRef.value?.focus()
    } else {
      document.removeEventListener('keydown', handleKeydown)
      previouslyFocused?.focus()
      previouslyFocused = null
    }
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  clearTimer()
  document.removeEventListener('keydown', handleKeydown)
})

function handleConfirm() {
  if (!canConfirm.value) return
  emit('confirm')
}
</script>

<template>
  <div
    v-if="open"
    class="bank-modal-backdrop"
    role="alertdialog"
    aria-modal="true"
    aria-labelledby="danger-confirm-modal-title"
    aria-describedby="danger-confirm-modal-desc"
    data-testid="danger-confirm-modal"
    @click.self="emit('cancel')"
  >
    <form class="bank-modal-card is-danger" @submit.prevent="handleConfirm">
      <div class="bank-modal-card-head">
        <h2 id="danger-confirm-modal-title">{{ title }}</h2>
        <button type="button" class="bank-btn is-sm" aria-label="关闭弹窗" @click="emit('cancel')">关闭</button>
      </div>
      <p id="danger-confirm-modal-desc" class="bank-muted bank-mb-12">
        {{ description }}
      </p>

      <div class="bank-panel bank-alert-banner is-compact" role="note">
        <span>目标资源名称：</span>
        <strong class="bank-mono" data-testid="danger-target-name">{{ targetName }}</strong>
      </div>

      <label class="bank-field">
        <span>请输入上方资源名称以确认操作</span>
        <input
          ref="inputRef"
          v-model="typedName"
          class="bank-input bank-mono"
          :placeholder="targetName"
          aria-label="输入目标资源名称以确认"
          autocomplete="off"
        />
      </label>

      <p v-if="remaining > 0" class="bank-muted bank-mt-8" role="status" aria-live="polite">
        安全保护倒计时：<strong>{{ remaining }}</strong> 秒后可确认执行
      </p>

      <div class="bank-form-actions bank-mt-14 bank-justify-end">
        <button type="button" class="bank-btn" @click="emit('cancel')">{{ cancelLabel }}</button>
        <button type="submit" class="bank-btn bank-btn-danger" :disabled="!canConfirm" data-testid="danger-confirm-btn">
          {{ remaining > 0 ? `${confirmLabel} (${remaining}s)` : confirmLabel }}
        </button>
      </div>
    </form>
  </div>
</template>
