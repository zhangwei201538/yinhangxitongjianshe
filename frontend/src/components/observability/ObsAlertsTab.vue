<script setup lang="ts">
import type { ObsAlertRule, ObsRoutingRule } from '@/api/obsCollab'
import { fmtObsDuration, fmtObsTime, obsTargetName, SEVERITY_TONE } from '@/utils/obsFormat'

defineProps<{
  activeApp: string
  filteredRules: ObsAlertRule[]
  routingRules: ObsRoutingRule[]
  canWrite: boolean
  isAdmin: boolean
  loading: boolean
}>()

const emit = defineEmits<{
  toggleRule: [rule: ObsAlertRule]
  evalRule: [rule: ObsAlertRule]
  editRule: [rule: ObsAlertRule]
  createIncident: [rule: ObsAlertRule]
  removeRule: [rule: ObsAlertRule]
  toggleRouting: [route: ObsRoutingRule]
  editRouting: [route: ObsRoutingRule]
  removeRouting: [route: ObsRoutingRule]
}>()
</script>

<template>
  <section class="bank-card">
    <div class="bank-card-head">
      <h2>告警阈值规则</h2>
      <span class="bank-card-meta"
        >{{ activeApp === 'all' ? '全部监控目标' : obsTargetName(activeApp) }} · {{ filteredRules.length }} 条规则</span
      >
    </div>
    <div class="bank-table-wrap">
      <table class="bank-table">
        <thead>
          <tr>
            <th>规则名称 / 编号</th>
            <th>目标</th>
            <th>阈值触发条件</th>
            <th>持续窗口</th>
            <th>级别</th>
            <th>通知渠道</th>
            <th>状态</th>
            <th>最近触发</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="rule in filteredRules" :key="rule.id">
            <td>
              <span class="bank-cell-main">{{ rule.name }}</span><span class="bank-cell-sub bank-mono"
                >{{ rule.code }} · 创建人 {{ rule.created_by || '—' }}</span
              >
            </td>
            <td>
              <span class="bank-badge is-neutral">{{ rule.target }}</span><span class="bank-cell-sub">{{
                obsTargetName(rule.target)
              }}</span>
            </td>
            <td>
              <span class="bank-rule-condition"
                >{{ rule.metric }} {{ rule.operator }} {{ rule.threshold }}{{ rule.unit }}</span
              >
            </td>
            <td>{{ fmtObsDuration(rule.duration_seconds) }}</td>
            <td>
              <span class="bank-badge" :class="`is-${SEVERITY_TONE[rule.severity] || 'neutral'}`">{{
                rule.severity
              }}</span>
            </td>
            <td>{{ rule.channels.join(' / ') || '—' }}</td>
            <td>
              <span class="bank-badge" :class="rule.state === 'firing' && rule.enabled ? 'is-bad' : 'is-ok'"
                ><i class="bank-dot"></i
                >{{ !rule.enabled ? '已停用' : rule.state === 'firing' ? '触发中' : '正常' }}</span
              >
            </td>
            <td class="is-nowrap">{{ fmtObsTime(rule.last_fired_at) }}</td>
            <td>
              <div class="bank-actions-cell">
                <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="emit('toggleRule', rule)">
                  {{ rule.enabled ? '停用' : '启用' }}
                </button>
                <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="emit('evalRule', rule)">
                  评估
                </button>
                <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="emit('editRule', rule)">
                  编辑
                </button>
                <button
                  v-if="canWrite && rule.state === 'firing'"
                  type="button"
                  class="bank-btn is-sm is-danger"
                  @click="emit('createIncident', rule)"
                >
                  发起协同
                </button>
                <button v-if="isAdmin" type="button" class="bank-btn is-sm is-danger" @click="emit('removeRule', rule)">
                  删除
                </button>
                <span v-if="!canWrite" class="bank-muted">只读</span>
              </div>
            </td>
          </tr>
          <tr v-if="!filteredRules.length">
            <td colspan="9">
              <div class="bank-empty">{{ loading ? '加载中…' : '当前目标暂无告警阈值规则。' }}</div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <section class="bank-card">
    <div class="bank-card-head">
      <h2>告警路由规则</h2>
      <span class="bank-card-meta">按级别与目标匹配通知渠道 · 支持去重窗口</span>
    </div>
    <div class="bank-table-wrap">
      <table class="bank-table">
        <thead>
          <tr>
            <th>路由名称 / 说明</th>
            <th>匹配级别</th>
            <th>匹配目标</th>
            <th>通知渠道</th>
            <th>去重窗口</th>
            <th>状态</th>
            <th>更新人</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="route in routingRules" :key="route.id">
            <td>
              <span class="bank-cell-main">{{ route.name }}</span><span class="bank-cell-sub">{{
                route.description || '—'
              }}</span>
            </td>
            <td>
              <span class="bank-badge is-neutral">{{ route.match_severity || '任意级别' }}</span>
            </td>
            <td>{{ route.match_target || '全部目标' }}</td>
            <td>{{ route.channels.join(' / ') || '—' }}</td>
            <td>{{ fmtObsDuration(route.dedup_window_seconds) }}</td>
            <td>
              <span class="bank-badge" :class="route.enabled ? 'is-ok' : 'is-neutral'"
                ><i class="bank-dot"></i>{{ route.enabled ? '已启用' : '已停用' }}</span
              >
            </td>
            <td>{{ route.updated_by || '—' }}</td>
            <td>
              <div class="bank-actions-cell">
                <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="emit('toggleRouting', route)">
                  {{ route.enabled ? '停用' : '启用' }}
                </button>
                <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="emit('editRouting', route)">
                  编辑
                </button>
                <button
                  v-if="isAdmin"
                  type="button"
                  class="bank-btn is-sm is-danger"
                  @click="emit('removeRouting', route)"
                >
                  删除
                </button>
                <span v-if="!canWrite" class="bank-muted">只读</span>
              </div>
            </td>
          </tr>
          <tr v-if="!routingRules.length">
            <td colspan="8">
              <div class="bank-empty">{{ loading ? '加载中…' : '暂无告警路由规则。' }}</div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
