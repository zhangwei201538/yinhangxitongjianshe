<script setup lang="ts">
import type { BankApplication, PipelineRunItem, ReleaseBundleItem } from '@/api/bankPlatform'
import { fmtTime } from '@/utils/time'

export interface AuditLogEntry {
  id: number
  username: string
  module: string
  action: string
  target: string
  detail: string
  client_ip: string
  created_at: string
}

export interface DiffReport {
  verdict: string
  summary: {
    doc_keys_count: number
    matched_count: number
    mismatched_count: number
    missing_in_platform_count: number
    undocumented_changes_count: number
  }
  diffs: {
    mismatched: Array<Record<string, unknown>>
    missing_in_platform: Array<Record<string, unknown>>
    undocumented_changes: Array<Record<string, unknown>>
  }
}

defineProps<{
  tab: 'overview' | 'tickets' | 'diff' | 'sod' | 'bundles' | 'knowledge'
  activeApp: BankApplication | null
  pipelineRuns: PipelineRunItem[]
  bundles: ReleaseBundleItem[]
  auditLogs: AuditLogEntry[]
  diffForm: {
    version_ref: string
    target_env: 'preprod' | 'prod'
    change_doc_text: string
  }
  diffReport: DiffReport | null
  sodComment: string
}>()

const emit = defineEmits<{
  (e: 'runDiff'): void
  (e: 'freezeBundle'): void
  (e: 'qaSignoff', runId: number): void
  (e: 'opsApprove', runId: number): void
  (e: 'update:sodComment', value: string): void
  (e: 'update:diffForm', value: { version_ref: string; target_env: 'preprod' | 'prod'; change_doc_text: string }): void
}>()
</script>

<template>
  <!-- 1. 治理总览 -->
  <section v-if="tab === 'overview'" class="bank-section" aria-label="发布审核总览">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">REL-AUDIT-03 · 受控域治理台</p>
        <h1>发布审核与合规总览 ({{ activeApp?.name || '—' }})</h1>
      </div>
      <span class="bank-seal">受控</span>
    </div>

    <div class="bank-kpi-grid">
      <div class="bank-kpi-card">
        <span class="bank-kpi-label">投产变更单总数</span>
        <strong class="bank-kpi-value">{{ pipelineRuns.length }}</strong>
      </div>
      <div class="bank-kpi-card">
        <span class="bank-kpi-label">待质量/运维签核</span>
        <strong class="bank-kpi-value is-red">
          {{ pipelineRuns.filter((r) => !['completed', 'failed', 'rolled_back'].includes(r.status)).length }}
        </strong>
      </div>
      <div class="bank-kpi-card">
        <span class="bank-kpi-label">已冻结发布包 (SHA256)</span>
        <strong class="bank-kpi-value">{{ bundles.length }}</strong>
      </div>
      <div class="bank-kpi-card">
        <span class="bank-kpi-label">SoD 三权分立链</span>
        <strong class="bank-kpi-value">研发 → 质量 → 运维</strong>
      </div>
    </div>

    <div v-if="activeApp" class="bank-panel">
      <h2>应用投产合规参数</h2>
      <dl class="bank-param-grid">
        <div>
          <dt>应用名称 / 编号</dt>
          <dd>{{ activeApp.name }} ({{ activeApp.code }})</dd>
        </div>
        <div>
          <dt>应用主责人 / 部门</dt>
          <dd>{{ activeApp.owner_username || '—' }} · {{ activeApp.department || '金融科技部' }}</dd>
        </div>
        <div>
          <dt>冻结门禁规则</dt>
          <dd>QA 二次比对无 BLOCK 差异后生成不可变 SHA256 冻结包</dd>
        </div>
        <div>
          <dt>越权拦截审计</dt>
          <dd>同人兼任开发/质量/运维签核强制 403 阻断并写入不可篡改审计日志</dd>
        </div>
      </dl>
    </div>
  </section>

  <!-- 2. 投产变更单 -->
  <section v-else-if="tab === 'tickets'" class="bank-section" aria-label="投产变更工单列表">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">变更窗口与流转台账</p>
        <h1>投产变更单 ({{ activeApp?.code || '—' }})</h1>
      </div>
    </div>
    <div class="bank-panel">
      <table class="bank-table" aria-label="发布审核数据表">
        <thead>
          <tr>
            <th>单号</th>
            <th>版本</th>
            <th>执行模式</th>
            <th>当前状态</th>
            <th>开发提交人</th>
            <th>质量签核人</th>
            <th>运维审批人</th>
            <th>开始时间</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="run in pipelineRuns" :key="run.id">
            <td class="mono">#{{ run.id }}</td>
            <td class="mono">{{ run.version_ref }}</td>
            <td class="mono">{{ run.execution_mode }}</td>
            <td>{{ run.status }}</td>
            <td>{{ run.submitted_by_username || run.triggered_by || '—' }}</td>
            <td>{{ run.qa_signed_by || '待签核' }}</td>
            <td>{{ run.ops_approved_by || '待审批' }}</td>
            <td class="mono">{{ fmtTime(run.started_at) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <!-- 3. AI 变量比对 -->
  <section v-else-if="tab === 'diff'" class="bank-section" aria-label="配置差异核验">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">变更文档 vs 平台三维变量库</p>
        <h1>测试二次比对与差异阻断</h1>
      </div>
    </div>
    <div class="bank-grid-2">
      <form class="bank-panel bank-form" @submit.prevent="emit('runDiff')">
        <h2>比对参数</h2>
        <div class="bank-row-2">
          <label class="bank-field">
            <span>版本基线</span>
            <input
              :value="diffForm.version_ref"
              required
              @input="
                emit('update:diffForm', {
                  ...diffForm,
                  version_ref: ($event.target as HTMLInputElement).value,
                })
              "
            />
          </label>
          <label class="bank-field">
            <span>目标环境</span>
            <select
              :value="diffForm.target_env"
              @change="
                emit('update:diffForm', {
                  ...diffForm,
                  target_env: ($event.target as HTMLSelectElement).value as 'preprod' | 'prod',
                })
              "
            >
              <option value="preprod">preprod</option>
              <option value="prod">prod</option>
            </select>
          </label>
        </div>
        <label class="bank-field">
          <span>变更文档变量清单（KEY=VALUE）</span>
          <textarea
            :value="diffForm.change_doc_text"
            rows="5"
            @input="
              emit('update:diffForm', {
                ...diffForm,
                change_doc_text: ($event.target as HTMLTextAreaElement).value,
              })
            "
          />
        </label>
        <div class="bank-form-actions">
          <button type="submit" class="bank-btn bank-btn-primary">执行二次比对</button>
          <button type="button" class="bank-btn" @click="emit('freezeBundle')">生成 SHA256 冻结包</button>
        </div>
      </form>

      <div class="bank-panel">
        <h2>比对结果</h2>
        <div v-if="diffReport" class="bank-stack">
          <div>
            <strong>裁决结果：</strong>
            <span class="bank-badge" :class="diffReport.verdict === 'PASS' ? 'is-ok' : 'is-red'">
              {{ diffReport.verdict }}
            </span>
          </div>
          <p class="mono">
            文档变量: {{ diffReport.summary.doc_keys_count }} · 匹配: {{ diffReport.summary.matched_count }} · 不一致:
            {{ diffReport.summary.mismatched_count }} · 缺失: {{ diffReport.summary.missing_in_platform_count }}
          </p>
        </div>
        <p v-else class="bank-muted">点击左侧“执行二次比对”查看变量一致性报告。</p>
      </div>
    </div>
  </section>

  <!-- 4. 三权分立审批 -->
  <section v-else-if="tab === 'sod'" class="bank-section" aria-label="SoD 三权分立审批门禁">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">开发提交 ≠ 质量签核 ≠ 运维放行</p>
        <h1>SoD 三权分立审批门禁</h1>
      </div>
    </div>
    <div class="bank-panel bank-alert-banner is-compact" role="note" data-testid="sod-four-eyes-banner">
      <strong>自提自批禁止（SoD 四眼原则）</strong>
      <p class="bank-muted bank-alert-desc">
        同一用户（含全局管理员）不得兼任同一发布单的开发提交、质量签核与运维放行；违规审批将由后端强制返回 403
        并写入审计链。
      </p>
    </div>
    <div class="bank-panel">
      <label class="bank-field bank-max-w-480 bank-mb-12">
        <span>审批意见</span>
        <input :value="sodComment" @input="emit('update:sodComment', ($event.target as HTMLInputElement).value)" />
      </label>
      <table class="bank-table" aria-label="发布审核数据表">
        <thead>
          <tr>
            <th>变更单</th>
            <th>版本</th>
            <th>提交人</th>
            <th>状态</th>
            <th>签核操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="run in pipelineRuns" :key="run.id">
            <td class="mono">#{{ run.id }}</td>
            <td class="mono">{{ run.version_ref }}</td>
            <td>{{ run.submitted_by_username || run.triggered_by || '—' }}</td>
            <td>{{ run.status }}</td>
            <td class="bank-actions">
              <button type="button" class="bank-btn" @click="emit('qaSignoff', run.id)">质量签核 (QA)</button>
              <button type="button" class="bank-btn bank-btn-primary" @click="emit('opsApprove', run.id)">
                运维终审 (Ops)
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <!-- 5. 冻结发布包 -->
  <section v-else-if="tab === 'bundles'" class="bank-section" aria-label="冻结发布包清单">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">不可变发布基线与 SHA256 校验</p>
        <h1>冻结发布包</h1>
      </div>
      <button type="button" class="bank-btn bank-btn-primary" @click="emit('freezeBundle')">冻结当前版本</button>
    </div>
    <div class="bank-panel">
      <table class="bank-table" aria-label="发布审核数据表">
        <thead>
          <tr>
            <th>Bundle ID</th>
            <th>版本</th>
            <th>状态</th>
            <th>SHA256 校验摘要</th>
            <th>质量签核人</th>
            <th>签核时间</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="b in bundles" :key="b.id">
            <td class="mono">#{{ b.id }}</td>
            <td class="mono">{{ b.version_ref }}</td>
            <td class="mono">{{ b.status }}</td>
            <td class="mono">{{ b.bundle_sha256 }}</td>
            <td>{{ b.qa_signed_by }}</td>
            <td class="mono">{{ fmtTime(b.qa_signed_at) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <!-- 6. 规范知识库与审计 -->
  <section v-else class="bank-section" aria-label="发布审核知识库">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">越权/SoD 拦截强制留痕</p>
        <h1>合规审计日志</h1>
      </div>
    </div>
    <div class="bank-panel">
      <table class="bank-table" aria-label="发布审核数据表">
        <thead>
          <tr>
            <th>时间</th>
            <th>模块</th>
            <th>动作</th>
            <th>操作人</th>
            <th>目标</th>
            <th>详情</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="a in auditLogs" :key="a.id">
            <td class="mono">{{ fmtTime(a.created_at) }}</td>
            <td class="mono">{{ a.module }}</td>
            <td class="mono">{{ a.action }}</td>
            <td>{{ a.username }}</td>
            <td class="mono">{{ a.target }}</td>
            <td>{{ a.detail }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped src="@/styles/releaseAuditSubsystem.css"></style>
