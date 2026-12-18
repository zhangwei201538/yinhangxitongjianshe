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
      <div
        v-if="index < stages.length - 1"
        class="flow-connector"
        :class="stage.status === 'success' ? 'flow-connector-done' : ''"
        aria-hidden="true"
      ></div>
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
  border: 1px solid var(--color-border-strong);
  background: var(--color-surface-raised);
  color: var(--color-muted);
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
  border-color: var(--color-badge-success-border);
  background: var(--color-badge-success-bg);
  color: var(--color-badge-success-fg);
}

.flow-running {
  border-color: var(--color-brand-border);
  background: var(--color-brand-soft);
  color: var(--color-brand);
}

.flow-warning {
  border-color: var(--color-badge-warning-border);
  background: var(--color-badge-warning-bg);
  color: var(--color-badge-warning-fg);
}

.flow-danger {
  border-color: var(--color-badge-danger-border);
  background: var(--color-badge-danger-bg);
  color: var(--color-badge-danger-fg);
}

.flow-connector {
  position: absolute;
  top: 0.98rem;
  left: 2.1rem;
  right: 0.2rem;
  height: 1px;
  background: var(--color-border);
}

.pipeline-flow-compact .flow-connector {
  top: 0.76rem;
  left: 1.6rem;
  right: 0.12rem;
}

.flow-connector-done {
  background: var(--color-success);
}

.flow-copy {
  padding-top: 0.55rem;
}

.flow-name {
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--color-text-strong);
}

.flow-desc {
  margin-top: 0.25rem;
  font-size: 0.7rem;
  line-height: 1.5;
  color: var(--color-muted);
}

.flow-status {
  margin-top: 0.25rem;
  font-size: 0.68rem;
  color: var(--color-subtle);
}

.flow-status-success {
  color: var(--color-badge-success-fg);
}

.flow-status-running {
  color: var(--color-brand);
}

.flow-status-warning {
  color: var(--color-badge-warning-fg);
}

.flow-status-danger,
.flow-status-failed {
  color: var(--color-badge-danger-fg);
}
</style>
