<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  buildEmptyJourneyStages,
  fetchReleaseJourneys,
  type JourneyStageStatus,
  type ReleaseJourneyItem,
} from '@/api/metrics'

const props = defineProps<{
  appCode?: string
}>()

const loading = ref(false)
const source = ref<'live' | 'unconfigured'>('unconfigured')
const statusMessage = ref('')
const journeys = ref<ReleaseJourneyItem[]>([])
const selectedVersion = ref('')

const STAGE_META: Record<JourneyStageStatus, { label: string; tone: string }> = {
  passed: { label: '已通过', tone: 'is-ok' },
  in_progress: { label: '进行中', tone: 'is-info' },
  blocked: { label: '已阻断', tone: 'is-bad' },
  pending: { label: '待执行', tone: 'is-neutral' },
  unconfigured: { label: '未接入', tone: 'is-warn' },
}

const activeJourney = computed<ReleaseJourneyItem>(() => {
  const found = journeys.value.find((j) => j.version_ref === selectedVersion.value) ?? journeys.value[0]
  if (found) return found
  return {
    version_ref: '待接入',
    app_code: props.appCode || 'ALL',
    overall_status: 'unconfigured',
    stages: buildEmptyJourneyStages(),
  }
})

async function loadJourneys() {
  loading.value = true
  try {
    const res = await fetchReleaseJourneys(props.appCode)
    journeys.value = res.items
    source.value = res.source
    statusMessage.value = res.message || ''
    if (res.items.length > 0 && !res.items.some((i) => i.version_ref === selectedVersion.value)) {
      selectedVersion.value = res.items[0].version_ref
    }
  } finally {
    loading.value = false
  }
}

watch(
  () => props.appCode,
  () => void loadJourneys(),
)
onMounted(() => void loadJourneys())
</script>

<template>
  <section class="rj-root" data-testid="release-journey-timeline">
    <div class="bank-card-head">
      <div>
        <h2>版本端到端发布全景时间线</h2>
        <span class="bank-card-meta">变更单 CR → 镜像构建 → QA/UAT 门禁 → 合规审核 → 灰度发布 → 生产指标验证</span>
      </div>
      <div class="rj-controls">
        <select
          v-if="journeys.length > 0"
          v-model="selectedVersion"
          class="bank-select bank-mono"
          aria-label="选择发布版本"
        >
          <option v-for="j in journeys" :key="j.version_ref" :value="j.version_ref">
            {{ j.app_code }} · {{ j.version_ref }}
          </option>
        </select>
        <button type="button" class="bank-btn is-sm" :disabled="loading" @click="loadJourneys">刷新</button>
      </div>
    </div>

    <div v-if="source === 'unconfigured'" class="rj-banner" role="status" data-testid="rj-unconfigured-banner">
      {{ statusMessage || '未接入：/api/v1/metrics/release-journey 暂不可用，以下为 6 阶段占位视图。' }}
    </div>

    <ol class="rj-track" aria-label="版本发布 6 阶段时间线">
      <li v-for="(stage, idx) in activeJourney.stages" :key="stage.key" class="rj-node" :class="`is-${stage.status}`">
        <div class="rj-node-head">
          <span class="rj-step-num">{{ idx + 1 }}</span>
          <span class="bank-badge" :class="STAGE_META[stage.status].tone">{{ STAGE_META[stage.status].label }}</span>
        </div>
        <strong class="rj-node-title">{{ stage.label }}</strong>
        <span class="bank-mono rj-ref">{{ stage.ref || '—' }}</span>
        <span class="rj-summary">{{ stage.summary }}</span>
        <span class="rj-meta">{{ stage.owner }} · {{ stage.timestamp || '无时间记录' }}</span>
      </li>
    </ol>
  </section>
</template>

<style scoped>
.rj-root {
  border: 1px solid #d1d5db;
  background: #ffffff;
}

.rj-controls {
  display: flex;
  gap: 8px;
  align-items: center;
}

.rj-banner {
  padding: 8px 14px;
  background: #fffbeb;
  border-bottom: 1px solid #f59e0b;
  color: #92400e;
  font-size: 12px;
}

.rj-track {
  list-style: none;
  margin: 0;
  padding: 16px;
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 10px;
}

.rj-node {
  border: 1px solid #d1d5db;
  border-top: 4px solid #9ca3af;
  background: #fafafa;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.rj-node.is-passed {
  border-top-color: #1f6b2e;
  background: #f0f7f1;
}

.rj-node.is-in_progress {
  border-top-color: #1f4e79;
  background: #eef4fa;
}

.rj-node.is-blocked {
  border-top-color: #b91c1c;
  background: #fef2f2;
}

.rj-node.is-unconfigured {
  border-top-color: #d97706;
  background: #fffbeb;
}

.rj-node-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.rj-step-num {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: #111111;
  color: #ffffff;
  font-size: 11px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.rj-node-title {
  font-size: 13px;
  font-weight: 700;
  color: #111111;
}

.rj-ref {
  font-size: 11px;
  color: #374151;
  overflow-wrap: anywhere;
}

.rj-summary {
  font-size: 11px;
  color: #4b5563;
  line-height: 1.45;
}

.rj-meta {
  margin-top: auto;
  font-size: 10px;
  color: #6b7280;
}

@media (max-width: 1200px) {
  .rj-track {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .rj-track {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
