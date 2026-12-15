<script setup lang="ts">
withDefaults(
  defineProps<{
    stages: Array<{ key?: string; name: string; description?: string; status: string }>
    compact?: boolean
  }>(),
  { compact: false },
)

const STATUS_TEXT: Record<string, string> = {
  success: '已完成',
  running: '进行中',
  pending: '待执行',
  warning: '需复核',
  danger: '阻断',
  failed: '失败',
}

function statusText(status: string): string {
  return STATUS_TEXT[status] ?? status
}
</script>

<template>
  <div class="pipeline-flow" :class="{ 'pipeline-flow-compact': compact }" role="list" aria-label="流水线阶段">
    <div
      v-for="(stage, index) in stages"
      :key="stage.key || `${stage.name}-${index}`"
      class="flow-stage"
      role="listitem"
    >
      <div class="flow-node" :class="`flow-${stage.status}`" aria-hidden="true">
        <span>{{ stage.status === 'success' ? '✓' : index + 1 }}</span>
      </div>
      <div v-if="index < stages.length - 1" class="flow-connector" :class="stage.status === 'success' ? 'flow-connector-done' : ''" aria-hidden="true"></div>
      <div class="flow-copy">
        <div class="flow-name">{{ stage.name }}</div>
        <div v-if="!compact && stage.description" class="flow-desc">{{ stage.description }}</div>
        <div class="flow-status" :class="`flow-status-${stage.status}`">{{ statusText(stage.status) }}</div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.pipeline-flow {
  display: flex;
  gap: 0;
  overflow-x: auto;
  padding: 0.35rem 0 0.25rem;
}

.flow-stage {
  position: relative;
  flex: 1 1 0;
  min-width: 145px;
  padding-right: 1.25rem;
}

.flow-node {
  position: relative;
  z-index: 1;
  display: flex;
  width: 2rem;
  height: 2rem;
  align-items: center;
  justify-content: center;
  border-radius: 999px;
  border: 1px solid #3a4655;
  background: #171e28;
  color: #9aa7b6;
  font-size: 0.75rem;
  font-weight: 700;
}

.pipeline-flow-compact .flow-node {
  width: 1.55rem;
  height: 1.55rem;
  font-size: 0.68rem;
}

.pipeline-flow-compact .flow-stage {
  min-width: 88px;
  padding-right: 0.5rem;
}

.pipeline-flow-compact .flow-name {
  font-size: 0.72rem;
  line-height: 1.35;
}

.pipeline-flow-compact .flow-status {
  font-size: 0.66rem;
}

.flow-success {
  border-color: rgba(95, 191, 143, 0.65);
  background: rgba(95, 191, 143, 0.14);
  color: #8ed2b0;
}

.flow-running {
  border-color: rgba(208, 138, 82, 0.8);
  background: rgba(208, 138, 82, 0.18);
  color: #f0b27c;
}

.flow-warning {
  border-color: rgba(226, 160, 63, 0.7);
  background: rgba(226, 160, 63, 0.14);
  color: #e7b65d;
}

.flow-danger {
  border-color: rgba(224, 108, 117, 0.75);
  background: rgba(224, 108, 117, 0.16);
  color: #eda1a7;
}

.flow-connector {
  position: absolute;
  top: 0.98rem;
  left: 2.1rem;
  right: 0.2rem;
  height: 1px;
  background: #2a3441;
}

.pipeline-flow-compact .flow-connector {
  top: 0.76rem;
  left: 1.6rem;
  right: 0.12rem;
}

.flow-connector-done {
  background: rgba(95, 191, 143, 0.55);
}

.flow-copy {
  padding-top: 0.55rem;
}

.flow-name {
  font-size: 0.78rem;
  font-weight: 600;
  color: #dbe3ed;
}

.flow-desc {
  margin-top: 0.25rem;
  font-size: 0.7rem;
  line-height: 1.5;
  color: #738193;
}

.flow-status {
  margin-top: 0.25rem;
  font-size: 0.68rem;
  color: #738193;
}

.flow-status-success {
  color: #8ed2b0;
}

.flow-status-running {
  color: #f0b27c;
}

.flow-status-warning {
  color: #e7b65d;
}

.flow-status-danger,
.flow-status-failed {
  color: #eda1a7;
}
</style>
