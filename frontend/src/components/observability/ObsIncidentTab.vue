<script setup lang="ts">
import { defineAsyncComponent } from 'vue'
import type { ObsIncident, ObsOncallShift } from '@/api/obsCollab'
import { fmtObsTime, INCIDENT_STATUS, SEVERITY_TONE, TIMELINE_KIND } from '@/utils/obsFormat'

const AiopsContextSidebar = defineAsyncComponent(() => import('@/components/observability/AiopsContextSidebar.vue'))

defineProps<{
  incidents: ObsIncident[]
  selectedIncident: ObsIncident | null
  selectedIncidentId: number | null
  incidentLoading: boolean
  oncall: ObsOncallShift[]
  canWrite: boolean
  busy: string
}>()

const responderForm = defineModel<{ name: string; role: string; team: string }>('responderForm', { required: true })
const timelineText = defineModel<string>('timelineText', { required: true })
const timelineKind = defineModel<string>('timelineKind', { required: true })

const emit = defineEmits<{
  selectIncident: [id: number]
  changeStatus: [status: string]
  promoteToWiki: []
  openWiki: [docId: number]
  submitTimeline: []
  ackResponder: [responderId: number]
  submitResponder: []
  editShift: [shift: ObsOncallShift]
}>()
</script>

<template>
  <div class="bank-mb-12">
    <AiopsContextSidebar :incident-id="selectedIncident?.id ?? null" />
  </div>
  <div class="bank-split is-narrow-left">
    <div>
      <section class="bank-card">
        <div class="bank-card-head">
          <h2>应急事件</h2>
          <span class="bank-card-meta">{{ incidents.length }} 起</span>
        </div>
        <div class="bank-list">
          <button
            v-for="inc in incidents"
            :key="inc.id"
            type="button"
            class="bank-list-item"
            :class="{ 'is-active': selectedIncidentId === inc.id }"
            @click="emit('selectIncident', inc.id)"
          >
            <span class="bank-list-title">
              <span class="bank-badge" :class="`is-${SEVERITY_TONE[inc.severity] || 'neutral'}`">{{
                inc.severity
              }}</span>
              {{ inc.title }}
            </span>
            <span class="bank-list-sub"
              >{{ inc.code }} · {{ INCIDENT_STATUS[inc.status]?.label || inc.status }} ·
              {{ inc.systems.join(' / ') || '—' }}</span
            >
          </button>
          <div v-if="!incidents.length" class="bank-empty">
            暂无应急事件。{{ canWrite ? '点击右上角「发起应急事件」。' : '' }}
          </div>
        </div>
      </section>
    </div>
    <div>
      <section v-if="selectedIncident" class="bank-card">
        <div class="bank-card-head">
          <div>
            <h2>{{ selectedIncident.title }}</h2>
            <span class="bank-card-meta bank-mono"
              >{{ selectedIncident.code }} · 创建 {{ fmtObsTime(selectedIncident.created_at) }} · 创建人
              {{ selectedIncident.created_by }}</span
            >
          </div>
          <div class="bank-actions">
            <span class="bank-badge" :class="`is-${SEVERITY_TONE[selectedIncident.severity] || 'neutral'}`">{{
              selectedIncident.severity
            }}</span>
            <span class="bank-badge" :class="`is-${INCIDENT_STATUS[selectedIncident.status]?.tone || 'neutral'}`">{{
              INCIDENT_STATUS[selectedIncident.status]?.label || selectedIncident.status
            }}</span>
          </div>
        </div>
        <div class="bank-card-body">
          <p class="bank-text-lead">{{ selectedIncident.summary || '暂无事件摘要。' }}</p>
          <div class="bank-kv-grid bank-mt-12">
            <div class="bank-kv">
              <span>处置指挥</span><b>{{ selectedIncident.commander || '—' }}</b>
            </div>
            <div class="bank-kv">
              <span>责任人</span><b>{{ selectedIncident.owner || '—' }}</b>
            </div>
            <div class="bank-kv">
              <span>影响系统</span><b>{{ selectedIncident.systems.join(' / ') || '—' }}</b>
            </div>
            <div class="bank-kv">
              <span>影响业务</span><b>{{ selectedIncident.impact.join(' / ') || '—' }}</b>
            </div>
          </div>
          <div class="bank-form-actions bank-mt-12">
            <template v-if="canWrite">
              <button
                v-if="selectedIncident.status === 'open'"
                type="button"
                class="bank-btn is-primary"
                :disabled="busy.startsWith('incident-status')"
                @click="emit('changeStatus', 'investigating')"
              >
                开始处置
              </button>
              <button
                v-if="selectedIncident.status !== 'resolved'"
                type="button"
                class="bank-btn"
                :disabled="busy.startsWith('incident-status')"
                @click="emit('changeStatus', 'resolved')"
              >
                标记恢复并关闭
              </button>
              <button
                v-if="selectedIncident.status === 'resolved'"
                type="button"
                class="bank-btn"
                :disabled="busy.startsWith('incident-status')"
                @click="emit('changeStatus', 'investigating')"
              >
                重新打开
              </button>
              <button
                type="button"
                class="bank-btn is-red"
                :disabled="busy === 'promote-wiki'"
                @click="emit('promoteToWiki')"
              >
                {{
                  busy === 'promote-wiki'
                    ? '沉淀中…'
                    : selectedIncident.promoted_wiki_id
                      ? '重新同步复盘 Wiki'
                      : '一键沉淀 Wiki'
                }}
              </button>
            </template>
            <button
              v-if="selectedIncident.promoted_wiki_id"
              type="button"
              class="bank-btn"
              @click="emit('openWiki', selectedIncident.promoted_wiki_id)"
            >
              查看复盘文档 #{{ selectedIncident.promoted_wiki_id }}
            </button>
          </div>
        </div>
      </section>
      <div v-else-if="incidentLoading" class="bank-card"><div class="bank-empty">正在加载事件详情…</div></div>
      <div v-else class="bank-card"><div class="bank-empty">请选择左侧事件查看处置详情。</div></div>

      <section v-if="selectedIncident" class="bank-card">
        <div class="bank-card-head">
          <h2>处置时间线</h2>
          <span class="bank-card-meta">{{ selectedIncident.timeline?.length || 0 }} 条记录</span>
        </div>
        <div class="bank-card-body">
          <div class="bank-timeline">
            <div v-for="item in selectedIncident.timeline || []" :key="item.id" class="bank-timeline-item">
              <div class="bank-timeline-meta">
                <span class="bank-badge is-neutral bank-mr-5">{{ TIMELINE_KIND[item.kind] || item.kind }}</span><b>{{
                  item.actor || '系统'
                }}</b>
                · {{ fmtObsTime(item.created_at, true) }}
              </div>
              <div>{{ item.text }}</div>
            </div>
          </div>
          <form v-if="canWrite" class="bank-inline-edit bank-mt-14" @submit.prevent="emit('submitTimeline')">
            <select v-model="timelineKind" class="bank-select bank-w-110-sm" aria-label="进展类型">
              <option value="human">人工</option>
              <option value="comms">协同</option>
              <option value="system">系统</option>
              <option value="notify">通知</option>
            </select>
            <input
              v-model="timelineText"
              class="bank-input bank-flex-grow-input bank-incident-timeline-input"
              type="text"
              placeholder="记录处置进展、回滚结果或 @协作人"
            />
            <button type="submit" class="bank-btn is-primary" :disabled="busy === 'timeline' || !timelineText.trim()">
              追加进展
            </button>
          </form>
        </div>
      </section>

      <section v-if="selectedIncident" class="bank-card">
        <div class="bank-card-head">
          <h2>响应人员</h2>
          <span class="bank-card-meta"
            >已响应 {{ selectedIncident.responders?.filter((r) => r.state === 'acked').length || 0 }} /
            {{ selectedIncident.responders?.length || 0 }}</span
          >
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>姓名</th>
                <th>角色</th>
                <th>团队</th>
                <th>响应状态</th>
                <th>确认时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="resp in selectedIncident.responders || []" :key="resp.id">
                <td>
                  <span class="bank-cell-main">{{ resp.name }}</span>
                </td>
                <td>{{ resp.role }}</td>
                <td>{{ resp.team || '—' }}</td>
                <td>
                  <span class="bank-badge" :class="resp.state === 'acked' ? 'is-ok' : 'is-warn'">{{
                    resp.state === 'acked' ? '已响应' : '待响应'
                  }}</span>
                </td>
                <td>{{ fmtObsTime(resp.acked_at, true) }}</td>
                <td>
                  <button
                    v-if="canWrite && resp.state !== 'acked'"
                    type="button"
                    class="bank-btn is-sm"
                    @click="emit('ackResponder', resp.id)"
                  >
                    确认响应
                  </button>
                </td>
              </tr>
              <tr v-if="!(selectedIncident.responders || []).length">
                <td colspan="6"><div class="bank-empty">暂无响应人员。</div></td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="canWrite" class="bank-toolbar bank-bar-top-sep">
          <input
            v-model="responderForm.name"
            class="bank-input bank-w-140"
            type="text"
            placeholder="姓名"
            aria-label="响应人姓名"
          />
          <input
            v-model="responderForm.role"
            class="bank-input bank-w-130"
            type="text"
            placeholder="角色"
            aria-label="响应人角色"
          />
          <input
            v-model="responderForm.team"
            class="bank-input bank-w-150"
            type="text"
            placeholder="所属团队"
            aria-label="响应人团队"
          />
          <button type="button" class="bank-btn is-sm" @click="emit('submitResponder')">添加响应人</button>
        </div>
      </section>
    </div>
  </div>

  <section class="bank-card bank-mt-14">
    <div class="bank-card-head">
      <h2>值班排班表</h2>
      <span class="bank-card-meta">7 天轮值 · 换班登记将同步更新今日值班与操作审计</span>
    </div>
    <div class="bank-table-wrap">
      <table class="bank-table">
        <thead>
          <tr>
            <th>日期</th>
            <th>星期</th>
            <th>主值班</th>
            <th>备值班</th>
            <th>值班手机</th>
            <th>值班时段</th>
            <th>变更状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="shift in oncall" :key="shift.id">
            <td class="bank-mono">{{ shift.shift_date }}</td>
            <td>{{ shift.day_label }}</td>
            <td>
              <span class="bank-cell-main">{{ shift.primary_name }}</span>
            </td>
            <td>{{ shift.secondary_name || '—' }}</td>
            <td class="bank-mono">{{ shift.phone_masked || '—' }}</td>
            <td>{{ shift.shift_range }}</td>
            <td>
              <span class="bank-badge" :class="shift.changed ? 'is-warn' : 'is-neutral'">{{
                shift.changed ? `已换班 · ${shift.changed_by}` : '原始排班'
              }}</span><span v-if="shift.change_note" class="bank-cell-sub">{{ shift.change_note }}</span>
            </td>
            <td>
              <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="emit('editShift', shift)">
                调整 / 换班</button
              ><span v-else class="bank-muted">只读</span>
            </td>
          </tr>
          <tr v-if="!oncall.length">
            <td colspan="8">
              <div class="bank-empty">
                暂无值班排班记录。{{ canWrite ? '点击右上角「发起应急事件」旁可新增，或刷新页面。' : '' }}
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
