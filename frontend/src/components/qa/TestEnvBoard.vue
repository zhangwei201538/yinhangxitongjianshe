<script setup lang="ts">
import type { TestEnvReservation } from '@/api/qaGate'

defineProps<{
  envs: TestEnvReservation[]
  source: 'live' | 'unconfigured'
}>()

const ENV_STATUS_MAP: Record<TestEnvReservation['status'], { label: string; tone: string }> = {
  occupied: { label: '占用中', tone: 'is-warn' },
  available: { label: '空闲可用', tone: 'is-ok' },
  maintenance: { label: '维护锁定', tone: 'is-bad' },
  unknown: { label: '未采集', tone: 'is-neutral' },
}

const DEFAULT_SLOTS = ['SIT', 'UAT', 'PREPROD']
</script>

<template>
  <section class="env-board" data-testid="test-env-board">
    <div class="bank-card-head">
      <div>
        <h3>SIT / UAT / 准生产环境占用看板</h3>
        <span class="bank-card-meta">实时展示版本基线、占用人/变更单与锁定状态</span>
      </div>
      <span class="bank-badge" :class="source === 'live' ? 'is-info' : 'is-warn'">
        {{ source === 'live' ? '已接入实时数据' : '未配置 / 未采集' }}
      </span>
    </div>

    <div v-if="envs.length > 0" class="env-grid">
      <article v-for="env in envs" :key="env.id" class="env-card" :class="{ 'is-locked': env.locked }">
        <div class="env-card-top">
          <strong class="bank-mono env-name">{{ env.env_name }}</strong>
          <span class="bank-badge" :class="ENV_STATUS_MAP[env.status]?.tone || 'is-neutral'">
            {{ ENV_STATUS_MAP[env.status]?.label || '未知' }}
          </span>
        </div>
        <dl class="env-kv">
          <div>
            <dt>基线版本</dt>
            <dd class="bank-mono">{{ env.baseline_version || '未采集' }}</dd>
          </div>
          <div>
            <dt>占用人 / 应用 / 用途</dt>
            <dd>{{ env.owner || '—' }} · {{ env.application || '未指定应用' }} · {{ env.purpose || '未备注用途' }}</dd>
          </div>
          <div>
            <dt>变更单</dt>
            <dd class="bank-mono">{{ env.change_request_id || '—' }}</dd>
          </div>
          <div>
            <dt>锁定状态</dt>
            <dd>
              <span class="bank-badge" :class="env.locked ? 'is-bad' : 'is-ok'">
                {{ env.locked ? '已锁定' : '未锁定' }}
              </span>
              <span v-if="env.locked_until" class="bank-mono env-until"> 至 {{ env.locked_until }}</span>
            </dd>
          </div>
        </dl>
      </article>
    </div>

    <div v-else class="env-grid">
      <article v-for="slot in DEFAULT_SLOTS" :key="slot" class="env-card is-unconfigured">
        <div class="env-card-top">
          <strong class="bank-mono env-name">{{ slot }}</strong>
          <span class="bank-badge is-warn">未采集</span>
        </div>
        <p class="bank-muted env-empty-text">
          后端环境锁接口（/api/v1/qa/environments）暂未接入或当前无活动占用锁，无法确认实时占用状态。
        </p>
      </article>
    </div>
  </section>
</template>

<style scoped>
.env-board {
  border: 1px solid #d1d5db;
  background: #ffffff;
}

.env-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  padding: 14px;
}

.env-card {
  border: 1px solid #d1d5db;
  border-top: 3px solid #111111;
  padding: 12px;
  background: #fafafa;
}

.env-card.is-locked {
  border-top-color: #b91c1c;
  background: #fef2f2;
}

.env-card.is-unconfigured {
  border-top-color: #d97706;
  background: #fffbeb;
}

.env-card-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}

.env-name {
  font-size: 14px;
  font-weight: 800;
}

.env-kv {
  margin: 0;
  display: grid;
  gap: 6px;
  font-size: 12px;
}

.env-kv dt {
  color: #4b5563;
  font-size: 11px;
}

.env-kv dd {
  margin: 1px 0 0;
  font-weight: 600;
}

.env-until {
  font-size: 11px;
  color: #6b7280;
}

.env-empty-text {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
}

@media (max-width: 900px) {
  .env-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
