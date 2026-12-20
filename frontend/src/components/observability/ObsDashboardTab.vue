<script setup lang="ts">
import type { ObsAlertRule, ObsIncident, ObsOverview } from '@/api/obsCollab'
import { fmtObsDuration, fmtObsTime, INCIDENT_STATUS, obsTargetName, SEVERITY_TONE } from '@/utils/obsFormat'

defineProps<{
  overview: ObsOverview | null
  firingRules: ObsAlertRule[]
  recentIncidents: ObsIncident[]
  firingBreakdown: Array<[string, number]>
  maxFiring: number
}>()

const emit = defineEmits<{
  openAlertRule: [rule: ObsAlertRule]
  openIncident: [incidentId: number]
}>()
</script>

<template>
  <section class="bank-card bank-card-accent-top">
    <div class="bank-card-body bank-card-row is-loose">
      <div>
        <p class="bank-ov-k">告警规则健康率 · 生产环境</p>
        <div class="bank-ov-v bank-ov-v-lg">{{ overview?.rule_health_rate ?? 100 }}<em>%</em></div>
        <p class="bank-desc">
          启用规则 {{ overview?.rules_enabled ?? 0 }} / 共 {{ overview?.rules_total ?? 0 }} 条 · 触发中
          {{ overview?.rules_firing ?? 0 }} 条 · 目标健康率 ≥ 95%
        </p>
      </div>
      <div class="bank-kv-row-wrap">
        <div class="bank-kv">
          <span>生效路由规则</span><b class="bank-kv-val-serif">{{ overview?.routing_rules_enabled ?? 0 }} 条</b>
        </div>
        <div class="bank-kv">
          <span>进行中应急事件</span><b class="bank-kv-val-serif is-bad">{{ overview?.open_incidents ?? 0 }} 起</b>
        </div>
        <div class="bank-kv">
          <span>日志 / 链路</span
          ><b class="bank-kv-val-serif">{{ overview?.logs_total ?? 0 }} / {{ overview?.traces_total ?? 0 }}</b>
        </div>
        <div class="bank-kv">
          <span>复盘知识文档</span><b class="bank-kv-val-serif">{{ overview?.wiki_docs ?? 0 }} 篇</b>
        </div>
      </div>
    </div>
  </section>

  <dl class="bank-overview">
    <div class="bank-ov-cell">
      <dt class="bank-ov-k">启用告警规则</dt>
      <dd class="bank-ov-v">
        {{ overview?.rules_enabled ?? 0 }}<em>/ {{ overview?.rules_total ?? 0 }} 条</em>
      </dd>
      <span class="bank-ov-sub">按应用维度配置阈值与持续窗口</span>
    </div>
    <div class="bank-ov-cell">
      <dt class="bank-ov-k">触发中告警</dt>
      <dd class="bank-ov-v" :class="(overview?.rules_firing ?? 0) > 0 ? 'is-bad' : 'is-ok'">
        {{ overview?.rules_firing ?? 0 }}<em>条</em>
      </dd>
      <span class="bank-ov-sub">{{ firingBreakdown.map(([k, v]) => `${k} ${v}`).join(' · ') }}</span>
    </div>
    <div class="bank-ov-cell">
      <dt class="bank-ov-k">进行中事件</dt>
      <dd class="bank-ov-v" :class="(overview?.open_incidents ?? 0) > 0 ? 'is-warn' : 'is-ok'">
        {{ overview?.open_incidents ?? 0 }}<em>起</em>
      </dd>
      <span class="bank-ov-sub">应急协同工单未关闭</span>
    </div>
    <div class="bank-ov-cell">
      <dt class="bank-ov-k">今日值班主岗</dt>
      <dd class="bank-ov-v bank-ov-v-md">{{ overview?.today_oncall?.primary_name || '未排班' }}</dd>
      <span class="bank-ov-sub">{{
        overview?.today_oncall
          ? `备岗 ${overview.today_oncall.secondary_name} · ${overview.today_oncall.shift_range}`
          : '请在应急协同中登记排班'
      }}</span>
    </div>
    <div class="bank-ov-cell">
      <dt class="bank-ov-k">生效路由规则</dt>
      <dd class="bank-ov-v">{{ overview?.routing_rules_enabled ?? 0 }}<em>条</em></dd>
      <span class="bank-ov-sub">分级通知与去重窗口</span>
    </div>
    <div class="bank-ov-cell">
      <dt class="bank-ov-k">日志与链路</dt>
      <dd class="bank-ov-v">{{ overview?.logs_total ?? 0 }}<em>条</em></dd>
      <span class="bank-ov-sub">{{ overview?.traces_total ?? 0 }} 条分布式链路</span>
    </div>
  </dl>

  <div class="bank-two-col">
    <section class="bank-card">
      <div class="bank-card-head">
        <h2>触发中的告警</h2>
        <span class="bank-card-meta">{{ firingRules.length }} 条 · 点击规则查看全部</span>
      </div>
      <div class="bank-table-wrap">
        <table class="bank-table">
          <thead>
            <tr>
              <th>级别</th>
              <th>规则 / 目标</th>
              <th>触发条件</th>
              <th>通知渠道</th>
              <th>最近触发</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="rule in firingRules"
              :key="rule.id"
              class="bank-cursor-pointer"
              @click="emit('openAlertRule', rule)"
            >
              <td>
                <span class="bank-badge" :class="`is-${SEVERITY_TONE[rule.severity] || 'neutral'}`">{{
                  rule.severity
                }}</span>
              </td>
              <td>
                <span class="bank-cell-main">{{ rule.name }}</span><span class="bank-cell-sub"
                  >{{ rule.target }} · {{ obsTargetName(rule.target) }}</span
                >
              </td>
              <td class="bank-rule-condition">
                {{ rule.metric }} {{ rule.operator }} {{ rule.threshold }}{{ rule.unit
                }}<span class="bank-cell-sub">持续 {{ fmtObsDuration(rule.duration_seconds) }}</span>
              </td>
              <td>{{ rule.channels.join(' / ') || '未绑定' }}</td>
              <td class="is-nowrap">{{ fmtObsTime(rule.last_fired_at) }}</td>
            </tr>
            <tr v-if="!firingRules.length">
              <td colspan="5"><div class="bank-empty">当前没有触发中的告警，全部启用规则运行正常。</div></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="bank-card">
      <div class="bank-card-head">
        <h2>告警级别分布</h2>
        <span class="bank-card-meta">触发中规则按级别统计</span>
      </div>
      <div class="bank-card-body">
        <div v-for="[label, count] in firingBreakdown" :key="label" class="bank-mb-12">
          <div class="bank-breakdown-head">
            <span>{{ label }}</span><b>{{ count }}</b>
          </div>
          <div class="bank-progress"><span :style="{ width: `${(Number(count) / maxFiring) * 100}%` }"></span></div>
        </div>
        <hr class="bank-sep" />
        <h3 class="bank-section-heading">近期应急事件</h3>
        <div
          v-for="inc in recentIncidents"
          :key="inc.id"
          class="bank-incident-row"
          @click="emit('openIncident', inc.id)"
        >
          <span class="bank-min-w-0"
            ><span class="bank-list-title">{{ inc.title }}</span
            ><span class="bank-list-sub">{{ inc.code }} · {{ inc.systems.join(' / ') || '—' }}</span></span
          >
          <span class="bank-badge" :class="`is-${INCIDENT_STATUS[inc.status]?.tone || 'neutral'}`">{{
            INCIDENT_STATUS[inc.status]?.label || inc.status
          }}</span>
        </div>
        <p v-if="!recentIncidents.length" class="bank-muted bank-text-xs">暂无应急事件。</p>
      </div>
    </section>
  </div>
</template>
