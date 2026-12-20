<script setup lang="ts">
import { ref, watch } from 'vue'
import { fetchAiopsContext, type AiopsContextResponse } from '@/api/round3Subsystems'

const props = defineProps<{
  incidentId?: string | number | null
}>()

const loading = ref(false)
const context = ref<AiopsContextResponse>({
  related_changes: [],
  similar_wikis: [],
  recommended_runbooks: [],
  source: 'unavailable',
})

async function loadContext(): Promise<void> {
  loading.value = true
  try {
    context.value = await fetchAiopsContext(props.incidentId ?? undefined)
  } finally {
    loading.value = false
  }
}

watch(
  () => props.incidentId,
  () => void loadContext(),
  { immediate: true },
)
</script>

<template>
  <aside class="aiops-panel" aria-label="AIOps 智能排障助手" data-testid="aiops-context-sidebar">
    <div class="aiops-head">
      <h3>AIOps 应急排障关联</h3>
      <button type="button" class="bank-btn" :disabled="loading" @click="loadContext">刷新</button>
    </div>

    <div v-if="context.source === 'unavailable'" class="aiops-notice">
      {{ context.message || '未配置 / 待采集：后端 AIOps 关联接口尚未接入。' }}
    </div>

    <template v-else>
      <div class="aiops-block">
        <h4>近 2 小时关联变更 CR</h4>
        <div v-if="context.related_changes.length === 0" class="aiops-empty">暂无关联变更</div>
        <ul v-else class="aiops-list">
          <li v-for="cr in context.related_changes" :key="cr.id">
            <strong>{{ cr.cr_number }}</strong> · {{ cr.title }} ({{ cr.status }})
          </li>
        </ul>
      </div>

      <div class="aiops-block">
        <h4>相似历史故障 Wiki</h4>
        <div v-if="context.similar_wikis.length === 0" class="aiops-empty">暂无相似历史案例</div>
        <ul v-else class="aiops-list">
          <li v-for="w in context.similar_wikis" :key="w.id">{{ w.title }} · {{ w.category }}</li>
        </ul>
      </div>

      <div class="aiops-block">
        <h4>推荐处置 Runbook</h4>
        <div v-if="context.recommended_runbooks.length === 0" class="aiops-empty">暂无推荐预案</div>
        <ul v-else class="aiops-list">
          <li v-for="rb in context.recommended_runbooks" :key="rb.id">
            <strong>{{ rb.title }}</strong>
            <div class="aiops-sub">{{ rb.summary }}</div>
          </li>
        </ul>
      </div>
    </template>
  </aside>
</template>

<style scoped>
.aiops-panel {
  background: #ffffff;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.aiops-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.aiops-head h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 800;
}

.aiops-block h4 {
  margin: 0 0 4px;
  font-size: 12px;
  font-weight: 700;
  color: #111111;
}

.aiops-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}

.aiops-sub,
.aiops-empty {
  font-size: 11px;
  color: #6b7280;
}

.aiops-notice {
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
  border-radius: 4px;
  padding: 8px;
  font-size: 12px;
}
</style>
