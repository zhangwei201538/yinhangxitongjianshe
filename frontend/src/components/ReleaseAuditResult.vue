<script setup lang="ts">
import { computed, ref } from 'vue'
import { CircleAlert, CircleCheck, CircleX } from '@lucide/vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { fmtTime } from '@/utils/time'
import type { ReleaseRun } from '@/api/releaseTypes'

type Tone = 'success' | 'warning' | 'danger' | 'info' | 'neutral'

const props = defineProps<{ run: ReleaseRun }>()
const activeTab = ref<'trace' | 'report'>('trace')

const VERDICT: Record<string, { tone: Tone; label: string; hero: string }> = {
  PASS: { tone: 'success', label: '通过', hero: 'verdict-hero-pass' },
  WARN: { tone: 'warning', label: '暂缓', hero: 'verdict-hero-warn' },
  BLOCK: { tone: 'danger', label: '阻断', hero: 'verdict-hero-block' },
}

const STATUS: Record<string, { tone: Tone; label: string }> = {
  MATCH: { tone: 'success', label: '一致' },
  MISMATCH: { tone: 'danger', label: '不一致' },
  MISSING_IN_ENV: { tone: 'danger', label: '环境缺失' },
  UNDOCUMENTED: { tone: 'warning', label: '文档漏记' },
  POLICY_VIOLATION: { tone: 'danger', label: '红线命中' },
  DOC_CONFLICT: { tone: 'danger', label: '文档冲突' },
  EVIDENCE_MISSING: { tone: 'danger', label: '证据缺失' },
}

const RISK: Record<string, { tone: Tone; label: string }> = {
  HIGH: { tone: 'danger', label: '高风险' },
  MEDIUM: { tone: 'warning', label: '警告' },
  LOW: { tone: 'success', label: '正常' },
}

const verdict = computed(() => VERDICT[props.run.verdict] ?? { tone: 'neutral' as Tone, label: props.run.verdict, hero: '' })
const verdictIcon = computed(() => {
  if (props.run.verdict === 'PASS') return CircleCheck
  if (props.run.verdict === 'WARN') return CircleAlert
  return CircleX
})
const counts = computed(() => ({
  high: props.run.diffs.filter((item) => item.risk_level === 'HIGH').length,
  medium: props.run.diffs.filter((item) => item.risk_level === 'MEDIUM').length,
  issues: props.run.diffs.filter((item) => item.status !== 'MATCH').length,
}))

function statusInfo(status: string): { tone: Tone; label: string } {
  return STATUS[status] ?? { tone: 'info', label: status }
}

function riskInfo(risk: string): { tone: Tone; label: string } {
  return RISK[risk] ?? { tone: 'neutral', label: risk }
}
</script>

<template>
  <div class="space-y-4">
    <div class="verdict-hero" :class="verdict.hero">
      <div
        class="verdict-icon"
        :class="{
          'text-emerald-300': verdict.tone === 'success',
          'text-amber-300': verdict.tone === 'warning',
          'text-rose-300': verdict.tone === 'danger',
        }"
      >
        <component :is="verdictIcon" class="h-5 w-5" aria-hidden="true" />
      </div>
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-2">
          <span class="text-lg font-bold text-slate-50">{{ verdict.label }}</span>
          <StatusBadge :tone="verdict.tone" :label="run.verdict" />
        </div>
        <p class="mt-1 break-words text-sm leading-6 text-slate-300">{{ run.summary }}</p>
        <div class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
          <span class="font-mono">审核 #{{ run.id }}</span>
          <span>{{ run.created_by }}</span>
          <span>{{ fmtTime(run.created_at) }}</span>
        </div>
      </div>
    </div>

    <div class="grid grid-cols-3 gap-3">
      <div class="glass-card rounded-xl px-4 py-3">
        <div class="text-xs text-slate-400">高风险阻断</div>
        <div class="mt-1 text-xl font-semibold text-slate-50">{{ counts.high }}</div>
      </div>
      <div class="glass-card rounded-xl px-4 py-3">
        <div class="text-xs text-slate-400">警告项</div>
        <div class="mt-1 text-xl font-semibold text-slate-50">{{ counts.medium }}</div>
      </div>
      <div class="glass-card rounded-xl px-4 py-3">
        <div class="text-xs text-slate-400">全部命中 / 差异</div>
        <div class="mt-1 text-xl font-semibold text-slate-50">{{ counts.issues }}</div>
      </div>
    </div>

    <div class="table-shell">
      <div class="section-header border-b border-slate-800 px-4 py-3">
        <div>
          <h3 class="section-title">参数一致性与策略命中</h3>
          <p class="section-caption">确定性比对结果与红线策略明细，共 {{ run.diffs.length }} 项</p>
        </div>
      </div>
      <div class="overflow-x-auto" tabindex="0" aria-label="审核差异明细表">
        <table class="w-full text-left text-xs">
          <thead class="border-b border-slate-800 bg-slate-900/50 text-slate-400">
            <tr>
              <th scope="col" class="px-4 py-3 font-medium">分类 / 规则</th>
              <th scope="col" class="px-4 py-3 font-medium">文档声明 / 测试环境</th>
              <th scope="col" class="px-4 py-3 font-medium">结果 / 风险</th>
              <th scope="col" class="px-4 py-3 font-medium">说明</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-800/80">
            <tr v-if="run.diffs.length === 0">
              <td colspan="4" class="px-4 py-10 text-center text-slate-400">本次审核没有差异项</td>
            </tr>
            <tr
              v-for="(item, index) in run.diffs"
              :key="`${index}-${item.category}-${item.key}-${item.status}`"
              class="align-top transition-colors hover:bg-slate-800/30"
            >
              <td class="px-4 py-3">
                <span class="code-inline text-[11px] text-brand-200">{{ item.category }}</span>
                <code class="mt-1.5 block break-all text-xs text-slate-200">{{ item.key }}</code>
              </td>
              <td class="max-w-xs px-4 py-3">
                <div class="break-all text-slate-300"><span class="text-slate-500">文档：</span>{{ item.doc_value }}</div>
                <div class="mt-1 break-all text-slate-300"><span class="text-slate-500">环境：</span>{{ item.env_value }}</div>
              </td>
              <td class="whitespace-nowrap px-4 py-3">
                <div class="flex flex-wrap gap-1.5">
                  <StatusBadge :tone="statusInfo(item.status).tone" :label="statusInfo(item.status).label" />
                  <StatusBadge :tone="riskInfo(item.risk_level).tone" :label="riskInfo(item.risk_level).label" />
                </div>
              </td>
              <td class="max-w-md break-words px-4 py-3 leading-6 text-slate-300">{{ item.note }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="result-tabs" role="tablist" aria-label="审核详情视图">
        <button
          type="button"
          role="tab"
          class="result-tab"
          :class="{ 'result-tab-active': activeTab === 'trace' }"
          :aria-selected="activeTab === 'trace'"
          @click="activeTab = 'trace'"
        >
          Agent Trace · {{ run.traces.length }}
        </button>
        <button
          type="button"
          role="tab"
          class="result-tab"
          :class="{ 'result-tab-active': activeTab === 'report' }"
          :aria-selected="activeTab === 'report'"
          @click="activeTab = 'report'"
        >
          系统审核报告
        </button>
      </div>
      <span class="text-xs text-slate-500">放行结论由系统确定性策略生成，模型输出仅作补充参考</span>
    </div>

    <div v-if="activeTab === 'trace'" class="glass-card rounded-xl p-4">
      <div v-if="run.traces.length === 0" class="py-8 text-center text-xs text-slate-400">无 Trace 记录</div>
      <div v-else class="space-y-2">
        <details
          v-for="(trace, index) in run.traces"
          :key="`${index}-${trace.step}-${trace.type}`"
          class="group rounded-lg border border-slate-800 bg-slate-950/30 px-3.5 py-3"
        >
          <summary class="flex cursor-pointer list-none flex-wrap items-center gap-2 text-xs text-slate-300">
            <span class="code-inline text-[11px] text-brand-200">Step {{ trace.step }}</span>
            <span class="font-medium text-slate-200">{{ trace.tool || trace.title || trace.type }}</span>
            <span class="text-slate-500">{{ trace.type }}</span>
            <span class="ml-auto text-slate-500 transition group-open:rotate-180">⌄</span>
          </summary>
          <div class="mt-3 space-y-2 border-t border-slate-800 pt-3 text-xs text-slate-400">
            <p v-if="trace.thought || trace.detail" class="whitespace-pre-wrap break-words leading-6 text-slate-300">
              {{ trace.thought || trace.detail }}
            </p>
            <div v-if="trace.arguments" class="code-inline break-all text-[11px] text-slate-400">
              args: {{ JSON.stringify(trace.arguments) }}
            </div>
            <pre
              v-if="trace.observation"
              class="max-h-56 overflow-auto whitespace-pre-wrap break-all rounded-lg border border-slate-800 bg-[#0b1016] p-3 font-mono text-[11px] leading-5 text-slate-300"
            >{{ JSON.stringify(trace.observation, null, 2) }}</pre>
          </div>
        </details>
      </div>
    </div>

    <div v-else class="glass-card rounded-xl p-4">
      <div class="section-header">
        <div>
          <h3 class="section-title">系统审核报告</h3>
          <p class="section-caption">由确定性数据生成，可直接作为发布评审附件</p>
        </div>
      </div>
      <pre class="code-block max-h-[520px] text-xs">{{ run.report_md }}</pre>
    </div>
  </div>
</template>
*** End Patch
