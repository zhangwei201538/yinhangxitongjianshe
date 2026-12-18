<script setup lang="ts">
import { ref, watch } from 'vue'
import { AlertTriangle } from '@lucide/vue'
import StatusBadge from '@/components/StatusBadge.vue'
import LegacyEnvAssetsPanel from '@/components/cmdb/LegacyEnvAssetsPanel.vue'
import StandardPipelinesPanel from '@/components/release/StandardPipelinesPanel.vue'
import LegacyReleaseBatchDeployPanel from '@/components/release/legacy/LegacyReleaseBatchDeployPanel.vue'
import LegacyReleasePipelinesPanel from '@/components/release/legacy/LegacyReleasePipelinesPanel.vue'

export type LegacyToolTab = 'pipelines' | 'standard' | 'batch' | 'assets'

const props = defineProps<{
  initialTool?: LegacyToolTab
}>()

const activeTool = ref<LegacyToolTab>(props.initialTool ?? 'pipelines')

watch(
  () => props.initialTool,
  (val) => {
    if (val) activeTool.value = val
  },
)

const LEGACY_TABS: Array<{ key: LegacyToolTab; label: string }> = [
  { key: 'pipelines', label: '发布流水线' },
  { key: 'standard', label: '标准化流水线' },
  { key: 'batch', label: '批量机部署' },
  { key: 'assets', label: '发布环境资产' },
]
</script>

<template>
  <div data-testid="legacy-release-tools-panel" class="space-y-4">
    <div class="rounded-control border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs text-status-warning">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <AlertTriangle class="h-4 w-4 shrink-0" />
          <span
            ><strong>旧版发布工具</strong> —
            旧版，迁移完成后移除。建议新业务统一使用「可视化流水线」与「分层变量管理」。</span
          >
        </div>
        <StatusBadge tone="warning" label="旧版，迁移完成后移除" />
      </div>
    </div>

    <div class="flex flex-wrap items-center gap-2">
      <button
        v-for="tab in LEGACY_TABS"
        :key="tab.key"
        type="button"
        :data-testid="`legacy-tool-${tab.key}`"
        class="btn btn-sm"
        :class="activeTool === tab.key ? 'btn-primary' : 'btn-secondary'"
        @click="activeTool = tab.key"
      >
        {{ tab.label }}
      </button>
    </div>

    <LegacyReleasePipelinesPanel v-if="activeTool === 'pipelines'" />
    <StandardPipelinesPanel v-else-if="activeTool === 'standard'" />
    <LegacyReleaseBatchDeployPanel v-else-if="activeTool === 'batch'" />
    <LegacyEnvAssetsPanel v-else />
  </div>
</template>
