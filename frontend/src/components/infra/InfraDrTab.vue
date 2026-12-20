<script setup lang="ts">
import type { DrDrill, InfraCluster, InfraOverview } from '@/api/infraOps'
import { DRILL_MODE, DRILL_STATUS, fmtInfraTime } from '@/utils/infraFormat'

defineProps<{
  clusters: InfraCluster[]
  drills: DrDrill[]
  overview: InfraOverview | null
  drillError: string
  canWrite: boolean
  busy: string
  clusterNameById: (id: number) => string
}>()

const drillForm = defineModel<{
  cluster_id: number
  name: string
  mode: string
  target_rpo_seconds: number
  target_rto_seconds: number
  note: string
}>('drillForm', { required: true })

const emit = defineEmits<{
  touchForm: []
  submit: []
  run: [drill: DrDrill]
  rollback: [drill: DrDrill]
}>()
</script>

<template>
  <div class="bank-two-col">
    <section class="bank-card">
      <div class="bank-card-head">
        <h2>新建灾备切换演练</h2>
        <span class="bank-card-meta">演练计划</span>
      </div>
      <div class="bank-card-body">
        <form novalidate @submit.prevent="emit('submit')">
          <div class="bank-form-grid bank-grid-2">
            <label class="bank-field span-2"
              ><span>演练名称</span
              ><input
                v-model="drillForm.name"
                class="bank-input"
                type="text"
                maxlength="160"
                placeholder="例如：核心账务同城双活切换演练"
                :disabled="!canWrite"
                @input="emit('touchForm')"
            /></label>
            <label class="bank-field"
              ><span>演练集群</span>
              <select v-model.number="drillForm.cluster_id" class="bank-select" :disabled="!canWrite">
                <option v-for="c in clusters" :key="c.id" :value="c.id">{{ c.name }}（{{ c.code }}）</option>
              </select>
            </label>
            <label class="bank-field"
              ><span>演练模式</span>
              <select v-model="drillForm.mode" class="bank-select" :disabled="!canWrite">
                <option value="switchover">主备切换（switchover）</option>
                <option value="failback">回切演练（failback）</option>
              </select>
            </label>
            <label class="bank-field"
              ><span>目标 RPO（秒）</span
              ><input
                v-model.number="drillForm.target_rpo_seconds"
                class="bank-input"
                type="number"
                min="0"
                max="86400"
                :disabled="!canWrite"
            /></label>
            <label class="bank-field"
              ><span>目标 RTO（秒）</span
              ><input
                v-model.number="drillForm.target_rto_seconds"
                class="bank-input"
                type="number"
                min="1"
                max="86400"
                :disabled="!canWrite"
            /></label>
            <label class="bank-field span-2"
              ><span>演练说明 / 窗口备注</span
              ><textarea
                v-model="drillForm.note"
                class="bank-textarea"
                rows="3"
                maxlength="4000"
                placeholder="填写变更评审单号、演练窗口与参与人员"
                :disabled="!canWrite"
              ></textarea>
            </label>
          </div>
          <p v-if="drillError" class="bank-error-box" role="alert">{{ drillError }}</p>
          <div class="bank-form-actions">
            <button v-if="canWrite" type="submit" class="bank-btn is-primary" :disabled="busy === 'drill-create'">
              {{ busy === 'drill-create' ? '创建中…' : '创建演练计划' }}
            </button>
            <span class="bank-field-note"
              >默认步骤：冻结写入 → 停止主集群 → 提升灾备 → 切换流量 → 验证交易 → 记录结论</span
            >
          </div>
        </form>
      </div>
    </section>

    <section class="bank-card">
      <div class="bank-card-head">
        <h2>演练计划与执行记录</h2>
        <span class="bank-card-meta">{{ drills.length }} 条 · 已完成 {{ overview?.drills_completed ?? 0 }} 条</span>
      </div>
      <div class="bank-card-body">
        <div v-if="!drills.length" class="bank-empty">暂无灾备演练记录，可在左侧编制新的演练计划。</div>
        <article v-for="drill in drills" :key="drill.id" class="bank-sub-box">
          <div class="bank-drill-head">
            <div>
              <div class="bank-list-title">
                <span class="bank-badge is-dark">{{ drill.code }}</span>
                <span>{{ drill.name }}</span>
                <span class="bank-badge" :class="`is-${DRILL_STATUS[drill.status]?.tone || 'neutral'}`">{{
                  DRILL_STATUS[drill.status]?.label || drill.status
                }}</span>
              </div>
              <span class="bank-list-sub"
                >{{ clusterNameById(drill.cluster_id) }} · {{ DRILL_MODE[drill.mode] || drill.mode }} · 创建人
                {{ drill.created_by }} · {{ fmtInfraTime(drill.created_at) }}</span
              >
            </div>
            <div class="bank-actions-cell">
              <button
                v-if="canWrite && (drill.status === 'planned' || drill.status === 'failed')"
                type="button"
                class="bank-btn is-sm is-primary"
                :disabled="busy === `drill-${drill.id}`"
                @click="emit('run', drill)"
              >
                {{ busy === `drill-${drill.id}` ? '执行中…' : '执行切换' }}
              </button>
              <button
                v-if="canWrite && drill.status === 'completed'"
                type="button"
                class="bank-btn is-sm is-danger"
                :disabled="busy === `drill-${drill.id}`"
                @click="emit('rollback', drill)"
              >
                {{ busy === `drill-${drill.id}` ? '回切中…' : '演练回切' }}
              </button>
            </div>
          </div>
          <div class="bank-kv-grid bank-mt-10">
            <div class="bank-kv">
              <span>目标 RPO / RTO</span><b>{{ drill.target_rpo_seconds }}s / {{ drill.target_rto_seconds }}s</b>
            </div>
            <div class="bank-kv">
              <span>实际 RPO / RTO</span
              ><b
                >{{ drill.actual_rpo_seconds !== null ? `${drill.actual_rpo_seconds}s` : '—' }} /
                {{ drill.actual_rto_seconds !== null ? `${drill.actual_rto_seconds}s` : '—' }}</b
              >
            </div>
            <div class="bank-kv">
              <span>执行人</span><b>{{ drill.started_by || '—' }}</b>
            </div>
            <div class="bank-kv">
              <span>完成时间</span><b>{{ fmtInfraTime(drill.finished_at) }}</b>
            </div>
          </div>
          <div class="bank-progress bank-mt-10">
            <span
              :style="{
                width: `${drill.steps.length ? Math.round((drill.steps.filter((s) => s.status === 'done').length / drill.steps.length) * 100) : 0}%`,
              }"
            ></span>
          </div>
          <div class="bank-stack-4">
            <div v-for="(step, idx) in drill.steps" :key="idx" class="bank-card-row is-tight is-baseline">
              <span class="bank-mono bank-muted">{{ String(idx + 1).padStart(2, '0') }}</span>
              <span class="bank-badge" :class="step.status === 'done' ? 'is-ok' : 'is-neutral'">{{
                step.status === 'done' ? '完成' : '待执行'
              }}</span>
              <span class="bank-flex-1">{{ step.name }}</span>
              <span v-if="step.at_seconds !== null" class="bank-mono bank-muted">T+{{ step.at_seconds }}s</span>
            </div>
          </div>
          <p v-if="drill.note" class="bank-field-note bank-mt-8">备注：{{ drill.note }}</p>
        </article>
      </div>
    </section>
  </div>
</template>
