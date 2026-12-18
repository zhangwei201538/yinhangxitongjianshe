<script setup lang="ts">
import { computed } from 'vue'
import type { BankEnv } from '@/api/bankPlatform'
import { useAppContextStore, type BankEnvScope } from '@/stores/appContext'

const props = withDefaults(
  defineProps<{
    modelValue?: BankEnvScope
    includeAll?: boolean
    showLabel?: boolean
    labelText?: string
    testIdPrefix?: string
    counts?: Partial<Record<BankEnvScope, number>>
    ariaLabel?: string
  }>(),
  {
    modelValue: undefined,
    includeAll: true,
    showLabel: false,
    labelText: '当前环境:',
    testIdPrefix: 'env-switch',
    counts: undefined,
    ariaLabel: '环境隔离切换',
  },
)

const emit = defineEmits<{
  (event: 'update:modelValue', value: BankEnvScope): void
  (event: 'change', value: BankEnvScope): void
}>()

const appContext = useAppContextStore()

const activeValue = computed<BankEnvScope>(() =>
  props.modelValue !== undefined ? props.modelValue : appContext.selectedEnv,
)

const items = computed<Array<{ value: BankEnvScope; label: string; activeClass: string }>>(() => {
  const base: Array<{ value: BankEnvScope; label: string; activeClass: string }> = [
    { value: 'dev', label: 'DEV', activeClass: 'env-pill-dev' },
    { value: 'preprod', label: 'PREPROD', activeClass: 'env-pill-preprod' },
    { value: 'prod', label: 'PROD', activeClass: 'env-pill-prod' },
  ]
  if (props.includeAll) {
    return [{ value: 'all', label: '全部', activeClass: 'border-brand-600 bg-brand-600 text-white' }, ...base]
  }
  return base
})

function selectEnv(next: BankEnvScope): void {
  if (props.modelValue === undefined) {
    appContext.setEnv(next)
  } else {
    emit('update:modelValue', next)
  }
  emit('change', next)
}

export type EnvSwitchValue = BankEnvScope | BankEnv
</script>

<template>
  <div class="flex items-center gap-1" role="group" :aria-label="ariaLabel">
    <span v-if="showLabel" class="mr-1 hidden text-[11px] text-ink-subtle sm:inline">{{ labelText }}</span>
    <button
      v-for="item in items"
      :key="item.value"
      type="button"
      :data-testid="`${testIdPrefix}-${item.value}`"
      class="env-pill cursor-pointer transition-opacity"
      :class="
        activeValue === item.value
          ? `${item.activeClass} font-semibold ring-1 ring-current`
          : 'border-line bg-surface-raised text-ink-subtle opacity-75 hover:opacity-100'
      "
      @click="selectEnv(item.value)"
    >
      {{ item.label
      }}<span v-if="counts && counts[item.value] !== undefined" class="ml-1 tabular-mono"
        >({{ counts[item.value] }})</span
      >
    </button>
  </div>
</template>
