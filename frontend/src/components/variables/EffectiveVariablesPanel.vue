<script setup lang="ts">
import { Layers } from '@lucide/vue'
import type { BankEnv, EffectiveVariableEntry } from '@/api/bankPlatform'

export type EffectiveEntryLike = EffectiveVariableEntry & {
  effective_value?: string
  override_chain?: string[]
}

defineProps<{
  scopeEnv: BankEnv
  entries: EffectiveEntryLike[]
  loading: boolean
}>()

function sourceLayerLabel(layer: string): string {
  const norm = (layer || '').toLowerCase()
  if (norm === 'version_node') return '版本-节点级'
  if (norm === 'version_common') return '版本-公共级'
  if (norm === 'env_node') return '环境-节点级'
  if (norm === 'env_common') return '环境-公共级'
  return layer
}
</script>

<template>
  <div data-testid="effective-variables-panel" class="surface-card flex flex-col xl:col-span-5">
    <div class="border-b border-line bg-surface-raised px-4 py-2.5">
      <div class="flex items-center justify-between gap-2">
        <div class="flex items-center gap-1.5">
          <Layers class="h-4 w-4 text-ink-brand" />
          <h3 class="text-xs font-semibold text-ink-strong">最终生效值与覆盖链预览</h3>
        </div>
        <span class="env-pill" :class="`env-pill-${scopeEnv}`">{{ scopeEnv.toUpperCase() }}</span>
      </div>
      <p class="mt-1 text-[11px] text-ink-subtle">
        优先级：版本-节点级 &gt; 版本-公共级 &gt; 环境-节点级 &gt; 环境-公共级
      </p>
    </div>

    <div class="max-h-[420px] flex-1 divide-y divide-line overflow-y-auto">
      <div v-if="loading" class="px-4 py-8 text-center text-xs text-ink-subtle">
        正在解析覆盖链...
      </div>
      <div v-else-if="entries.length === 0" class="px-4 py-8 text-center text-xs text-ink-subtle">
        当前环境/版本上下文下暂无生效变量
      </div>
      <div v-for="entry in entries" :key="entry.key" class="px-4 py-2.5">
        <div class="flex items-center justify-between gap-2">
          <span class="tabular-mono text-xs font-semibold text-ink-strong">{{ entry.key }}</span>
          <span class="rounded border border-line bg-surface-raised px-1.5 py-0.5 text-[10px] font-medium text-ink-brand">
            {{ sourceLayerLabel(entry.source_layer) }}
          </span>
        </div>
        <div class="mt-1 flex items-center justify-between gap-2">
          <code class="tabular-mono break-all text-[11px] text-ink">
            {{ entry.effective_value ?? entry.value }}
          </code>
          <span
            v-if="entry.override_chain && entry.override_chain.length > 1"
            class="text-[10px] text-ink-subtle"
          >
            覆盖链: {{ entry.override_chain.map(sourceLayerLabel).join(' → ') }}
          </span>
        </div>
      </div>
    </div>
  </div>
</template>
