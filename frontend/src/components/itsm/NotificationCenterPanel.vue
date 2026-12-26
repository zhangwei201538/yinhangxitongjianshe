<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  notificationCenterApi,
  redactSensitiveText,
  type NotificationDeliveryAttemptRecord,
  type NotificationDeliveryRecord,
  type NotificationDigestRecord,
  type NotificationOncallRecord,
  type NotificationPreferenceRecord,
  type NotificationSubscriptionRecord,
} from '@/api/notificationCenter'
import BaseModal from '@/components/BaseModal.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { itsmErrorText } from '@/utils/itsmWorkbench'

type NcTab = 'prefs' | 'subs' | 'oncall' | 'deliveries'

const CHANNEL_OPTIONS = ['inbox', 'email', 'dingtalk', 'wecom', 'feishu', 'webhook', 'sms']
const SEVERITY_OPTIONS = ['info', 'warning', 'critical']

const auth = useAuthStore()
const ui = useUiStore()
const isAdmin = computed(() => auth.isAdmin)

const activeTab = ref<NcTab>('prefs')
const loading = ref(false)
const acting = ref(false)
const errorMsg = ref('')
const actionMsg = ref('')

const preferences = ref<NotificationPreferenceRecord | null>(null)
const subscriptions = ref<NotificationSubscriptionRecord[]>([])
const oncall = ref<NotificationOncallRecord[]>([])
const deliveries = ref<NotificationDeliveryRecord[]>([])
const digests = ref<NotificationDigestRecord[]>([])
const expandedDeliveryId = ref<number | null>(null)
const attempts = ref<NotificationDeliveryAttemptRecord[]>([])
const attemptsError = ref('')

const prefForm = reactive({
  timezone: 'Asia/Shanghai',
  dnd_enabled: false,
  dnd_start: '22:00',
  dnd_end: '08:00',
  digest_enabled: false,
  digest_frequency: 'daily',
  digest_hour: 9,
  digest_minute: 0,
})

function fillPrefForm(p: NotificationPreferenceRecord) {
  prefForm.timezone = p.timezone || 'UTC'
  prefForm.dnd_enabled = Boolean(p.dnd_enabled)
  prefForm.dnd_start = p.dnd_start || '22:00'
  prefForm.dnd_end = p.dnd_end || '08:00'
  prefForm.digest_enabled = Boolean(p.digest_enabled)
  prefForm.digest_frequency = p.digest_frequency || 'daily'
  prefForm.digest_hour = p.digest_hour ?? 9
  prefForm.digest_minute = p.digest_minute ?? 0
}

async function loadAll() {
  loading.value = true
  errorMsg.value = ''
  try {
    const [pref, subs, oc, dels, digs] = await Promise.all([
      notificationCenterApi.getPreferences(),
      notificationCenterApi.listSubscriptions(),
      notificationCenterApi.listOncall(),
      notificationCenterApi.listDeliveries(),
      notificationCenterApi.listDigests(),
    ])
    preferences.value = pref
    fillPrefForm(pref)
    subscriptions.value = subs.items || []
    oncall.value = oc.items || []
    deliveries.value = dels.items || []
    digests.value = digs.items || []
  } catch (err) {
    errorMsg.value = itsmErrorText(err, '通知中心数据加载失败')
  } finally {
    loading.value = false
  }
}

async function savePreferences() {
  errorMsg.value = ''
  actionMsg.value = ''
  acting.value = true
  try {
    const updated = await notificationCenterApi.updatePreferences({
      timezone: prefForm.timezone.trim() || 'UTC',
      dnd_enabled: prefForm.dnd_enabled,
      dnd_start: prefForm.dnd_start || undefined,
      dnd_end: prefForm.dnd_end || undefined,
      digest_enabled: prefForm.digest_enabled,
      digest_frequency: prefForm.digest_frequency,
      digest_hour: Number(prefForm.digest_hour),
      digest_minute: Number(prefForm.digest_minute),
    })
    preferences.value = updated
    fillPrefForm(updated)
    actionMsg.value = '通知偏好已由服务端持久化，刷新页面后仍然有效。'
  } catch (err) {
    errorMsg.value = itsmErrorText(err, '保存通知偏好失败')
  } finally {
    acting.value = false
  }
}

const subModalOpen = ref(false)
const subModalError = ref('')
const subForm = reactive({
  event_type: 'incident.created',
  min_severity: 'info',
  delivery_mode: 'immediate',
  enabled: true,
  channels: ['inbox'] as string[],
})

function toggleSubChannel(ch: string) {
  if (subForm.channels.includes(ch)) {
    subForm.channels = subForm.channels.filter((item) => item !== ch)
  } else {
    subForm.channels = [...subForm.channels, ch]
  }
}

function openSubModal() {
  subModalError.value = ''
  subModalOpen.value = true
}

async function submitSubscription() {
  subModalError.value = ''
  if (!subForm.event_type.trim()) {
    subModalError.value = '请填写事件类型（event_type）。'
    return
  }
  if (subForm.channels.length === 0) {
    subModalError.value = '至少选择一个通知渠道。'
    return
  }
  acting.value = true
  try {
    await notificationCenterApi.createSubscription({
      event_type: subForm.event_type.trim(),
      min_severity: subForm.min_severity,
      channels: subForm.channels,
      delivery_mode: subForm.delivery_mode,
      enabled: subForm.enabled,
    })
    subModalOpen.value = false
    actionMsg.value = '订阅已创建（跨刷新持久保存在服务端）'
    const res = await notificationCenterApi.listSubscriptions()
    subscriptions.value = res.items || []
  } catch (err) {
    subModalError.value = itsmErrorText(err, '创建订阅失败')
  } finally {
    acting.value = false
  }
}

async function toggleSubscription(sub: NotificationSubscriptionRecord) {
  errorMsg.value = ''
  actionMsg.value = ''
  acting.value = true
  try {
    const updated = await notificationCenterApi.updateSubscription(sub.id, { enabled: !sub.enabled })
    subscriptions.value = subscriptions.value.map((item) => (item.id === sub.id ? updated : item))
  } catch (err) {
    errorMsg.value = itsmErrorText(err, '更新订阅失败')
  } finally {
    acting.value = false
  }
}

async function removeSubscription(sub: NotificationSubscriptionRecord) {
  errorMsg.value = ''
  const ok = await ui.confirmDialog({
    title: '删除事件订阅',
    message: `确认删除订阅「${sub.event_type}（${sub.min_severity}+）」？删除后不再为该事件投递通知。`,
    confirmText: '确认删除',
    danger: true,
  })
  if (!ok) return
  acting.value = true
  try {
    await notificationCenterApi.deleteSubscription(sub.id)
    subscriptions.value = subscriptions.value.filter((item) => item.id !== sub.id)
    actionMsg.value = `订阅 #${sub.id} 已删除`
  } catch (err) {
    errorMsg.value = itsmErrorText(err, '删除订阅失败')
  } finally {
    acting.value = false
  }
}

const oncallModalOpen = ref(false)
const oncallModalError = ref('')
const oncallForm = reactive({
  principal_username: '',
  agent_username: '',
  starts_at: '',
  ends_at: '',
})

async function submitOncall() {
  oncallModalError.value = ''
  if (
    !oncallForm.principal_username.trim() ||
    !oncallForm.agent_username.trim() ||
    !oncallForm.starts_at ||
    !oncallForm.ends_at
  ) {
    oncallModalError.value = '请填写被代理人、值班代理人及起止时间。'
    return
  }
  const startsAt = new Date(oncallForm.starts_at)
  const endsAt = new Date(oncallForm.ends_at)
  if (Number.isNaN(startsAt.getTime()) || Number.isNaN(endsAt.getTime()) || endsAt.getTime() <= startsAt.getTime()) {
    oncallModalError.value = '结束时间必须晚于开始时间。'
    return
  }
  acting.value = true
  try {
    await notificationCenterApi.createOncall({
      principal_username: oncallForm.principal_username.trim(),
      agent_username: oncallForm.agent_username.trim(),
      starts_at: startsAt.toISOString(),
      ends_at: endsAt.toISOString(),
      enabled: true,
    })
    oncallModalOpen.value = false
    actionMsg.value = '值班代理已登记'
    const res = await notificationCenterApi.listOncall()
    oncall.value = res.items || []
  } catch (err) {
    oncallModalError.value = itsmErrorText(err, '登记值班代理失败')
  } finally {
    acting.value = false
  }
}

async function toggleOncall(item: NotificationOncallRecord) {
  errorMsg.value = ''
  acting.value = true
  try {
    await notificationCenterApi.updateOncall(item.id, { enabled: !item.enabled })
    const res = await notificationCenterApi.listOncall()
    oncall.value = res.items || []
  } catch (err) {
    errorMsg.value = itsmErrorText(err, '更新值班代理失败')
  } finally {
    acting.value = false
  }
}

async function removeOncall(item: NotificationOncallRecord) {
  const ok = await ui.confirmDialog({
    title: '删除值班代理',
    message: `确认移除 ${item.principal_username} → ${item.agent_username} 的值班代理？`,
    confirmText: '确认移除',
    danger: true,
  })
  if (!ok) return
  try {
    await notificationCenterApi.deleteOncall(item.id)
    oncall.value = oncall.value.filter((row) => row.id !== item.id)
  } catch (err) {
    errorMsg.value = itsmErrorText(err, '删除值班代理失败')
  }
}

async function showAttempts(delivery: NotificationDeliveryRecord) {
  expandedDeliveryId.value = delivery.id
  attemptsError.value = ''
  attempts.value = []
  try {
    const res = await notificationCenterApi.listDeliveryAttempts(delivery.id)
    attempts.value = res.items || []
  } catch (err) {
    attemptsError.value = itsmErrorText(err, '加载投递尝试失败')
  }
}

async function triggerDigests() {
  errorMsg.value = ''
  actionMsg.value = ''
  acting.value = true
  try {
    const summary = await notificationCenterApi.runDigests()
    actionMsg.value = `通知维护周期完成：生成摘要 ${summary.digests_generated ?? 0}，发送摘要 ${summary.digests_sent ?? 0}，投递尝试 ${summary.deliveries_attempted ?? 0}，投递失败 ${summary.deliveries_failed ?? 0}`
    await loadAll()
  } catch (err) {
    errorMsg.value = itsmErrorText(err, '执行摘要/通知周期失败')
  } finally {
    acting.value = false
  }
}

function fmtTime(raw: string | null | undefined): string {
  return raw ? raw.replace('T', ' ').replace('Z', ' UTC') : '—'
}

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <div class="itsm-panel nc-panel" data-testid="notification-center-panel">
    <div class="bank-card">
      <div class="bank-card-head">
        <div>
          <h2>统一通知中心</h2>
          <span class="bank-card-meta">事件/严重度订阅 · 免打扰 · 值班代理路由 · 摘要偏好 · 敏感信息脱敏</span>
        </div>
        <div class="itsm-actions">
          <button type="button" class="bank-btn is-sm" data-testid="nc-refresh-btn" @click="loadAll">刷新</button>
          <button
            v-if="isAdmin"
            type="button"
            class="bank-btn is-sm is-primary"
            :disabled="acting"
            data-testid="nc-run-digests-btn"
            @click="triggerDigests"
          >
            立即执行投递/摘要周期
          </button>
        </div>
      </div>

      <div class="nc-tabs" role="tablist" aria-label="通知中心子页签">
        <button
          v-for="item in [
            { id: 'prefs', label: '偏好与免打扰' },
            { id: 'subs', label: `事件订阅 (${subscriptions.length})` },
            { id: 'oncall', label: `值班代理 (${oncall.length})` },
            { id: 'deliveries', label: `投递与摘要 (${deliveries.length})` },
          ]"
          :key="item.id"
          type="button"
          role="tab"
          class="nc-tab-btn"
          :class="{ 'is-active': activeTab === item.id }"
          :aria-selected="activeTab === item.id"
          :data-testid="`nc-tab-${item.id}`"
          @click="activeTab = item.id as NcTab"
        >
          {{ item.label }}
        </button>
      </div>

      <p v-if="actionMsg" class="nc-ok" role="status" data-testid="nc-action-msg">{{ actionMsg }}</p>
      <p v-if="errorMsg" class="nc-error" role="alert" data-testid="nc-error">{{ errorMsg }}</p>
      <div v-if="loading" class="bank-empty">加载中…</div>

      <div v-if="!loading && activeTab === 'prefs' && preferences" class="bank-card-body" data-testid="nc-prefs-form">
        <div class="nc-pref-grid">
          <div>
            <label for="nc-tz">时区（timezone）</label>
            <input id="nc-tz" v-model="prefForm.timezone" class="bank-input" data-testid="nc-pref-timezone" />
          </div>
          <div class="nc-check-row">
            <label
              ><input v-model="prefForm.dnd_enabled" type="checkbox" data-testid="nc-pref-dnd-enabled" /> 启用免打扰
              (DND)</label
            >
          </div>
          <div>
            <label for="nc-dnd-start">免打扰开始（HH:MM）</label>
            <input
              id="nc-dnd-start"
              v-model="prefForm.dnd_start"
              class="bank-input"
              placeholder="22:00"
              data-testid="nc-pref-dnd-start"
            />
          </div>
          <div>
            <label for="nc-dnd-end">免打扰结束（HH:MM）</label>
            <input
              id="nc-dnd-end"
              v-model="prefForm.dnd_end"
              class="bank-input"
              placeholder="08:00"
              data-testid="nc-pref-dnd-end"
            />
          </div>
          <div class="nc-check-row">
            <label
              ><input v-model="prefForm.digest_enabled" type="checkbox" data-testid="nc-pref-digest-enabled" />
              启用定时摘要</label
            >
          </div>
          <div>
            <label for="nc-digest-freq">摘要频率</label>
            <select
              id="nc-digest-freq"
              v-model="prefForm.digest_frequency"
              class="bank-select"
              data-testid="nc-pref-digest-freq"
            >
              <option value="daily">每日 daily</option>
              <option value="hourly">每小时 hourly</option>
              <option value="weekly">每周 weekly</option>
            </select>
          </div>
          <div>
            <label for="nc-digest-hour">摘要发送小时（0-23）</label>
            <input
              id="nc-digest-hour"
              v-model.number="prefForm.digest_hour"
              type="number"
              min="0"
              max="23"
              class="bank-input"
              data-testid="nc-pref-digest-hour"
            />
          </div>
          <div>
            <label for="nc-digest-min">摘要发送分钟（0-59）</label>
            <input
              id="nc-digest-min"
              v-model.number="prefForm.digest_minute"
              type="number"
              min="0"
              max="59"
              class="bank-input"
              data-testid="nc-pref-digest-min"
            />
          </div>
        </div>
        <div class="itsm-actions nc-mt">
          <button
            type="button"
            class="bank-btn is-primary"
            :disabled="acting"
            data-testid="nc-save-prefs-btn"
            @click="savePreferences"
          >
            保存通知偏好
          </button>
          <span class="bank-muted">最近更新：{{ fmtTime(preferences.updated_at) }}</span>
        </div>
      </div>

      <div v-else-if="!loading && activeTab === 'subs'">
        <div class="itsm-toolbar">
          <button type="button" class="bank-btn is-sm is-primary" data-testid="nc-new-sub-btn" @click="openSubModal">
            新建订阅
          </button>
          <span class="bank-muted">支持事件通配（如 *.created）与最低严重度过滤；非管理员仅能看到自己的订阅。</span>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table" data-testid="nc-sub-table">
            <thead>
              <tr>
                <th>用户</th>
                <th>事件类型</th>
                <th>最低级别</th>
                <th>渠道</th>
                <th>投递方式</th>
                <th>启用</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="subscriptions.length === 0">
                <td colspan="7" class="bank-empty">暂无订阅规则</td>
              </tr>
              <tr v-for="sub in subscriptions" :key="sub.id" :data-testid="`nc-sub-row-${sub.id}`">
                <td>{{ sub.username }}</td>
                <td>
                  <code>{{ sub.event_type }}</code>
                </td>
                <td>{{ sub.min_severity }}</td>
                <td>{{ sub.channels.join(', ') }}</td>
                <td>{{ sub.delivery_mode === 'digest' ? '摘要合并' : '即时投递' }}</td>
                <td>{{ sub.enabled ? '是' : '否' }}</td>
                <td class="itsm-actions">
                  <button
                    type="button"
                    class="bank-btn is-sm"
                    :data-testid="`nc-toggle-sub-${sub.id}`"
                    @click="toggleSubscription(sub)"
                  >
                    {{ sub.enabled ? '停用' : '启用' }}
                  </button>
                  <button
                    type="button"
                    class="bank-btn is-sm is-danger"
                    :data-testid="`nc-del-sub-${sub.id}`"
                    @click="removeSubscription(sub)"
                  >
                    删除
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div v-else-if="!loading && activeTab === 'oncall'">
        <div class="itsm-toolbar">
          <button
            v-if="isAdmin"
            type="button"
            class="bank-btn is-sm is-primary"
            data-testid="nc-new-oncall-btn"
            @click="oncallModalOpen = true"
          >
            登记值班代理
          </button>
          <span class="bank-muted">代理仅负责路由投递目标，不改变原业务权限；增删改由管理员权限管控。</span>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table" data-testid="nc-oncall-table">
            <thead>
              <tr>
                <th>原负责人</th>
                <th>值班代理人</th>
                <th>生效窗口</th>
                <th>状态</th>
                <th v-if="isAdmin">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="oncall.length === 0">
                <td colspan="5" class="bank-empty">暂无值班代理</td>
              </tr>
              <tr v-for="oc in oncall" :key="oc.id">
                <td>{{ oc.principal_username }}</td>
                <td>{{ oc.agent_username }}</td>
                <td>{{ fmtTime(oc.starts_at) }} 至 {{ fmtTime(oc.ends_at) }}</td>
                <td>{{ oc.enabled ? '启用' : '停用' }}</td>
                <td v-if="isAdmin" class="itsm-actions">
                  <button type="button" class="bank-btn is-sm" @click="toggleOncall(oc)">
                    {{ oc.enabled ? '停用' : '启用' }}
                  </button>
                  <button type="button" class="bank-btn is-sm is-danger" @click="removeOncall(oc)">移除</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div v-else-if="!loading && activeTab === 'deliveries'" class="bank-card-body">
        <p class="bank-muted nc-note">
          摘要明细由后端通知运行时按窗口投递；接口暴露摘要元数据与脱敏失败原因，敏感字段（口令/密钥/Token）默认脱敏，不在浏览器回显原文。
        </p>

        <h3 class="itsm-subhead">投递记录</h3>
        <div class="bank-table-wrap">
          <table class="bank-table" data-testid="nc-delivery-table">
            <thead>
              <tr>
                <th>事件 / 级别</th>
                <th>接收人</th>
                <th>渠道</th>
                <th>脱敏摘要</th>
                <th>状态</th>
                <th>失败原因（脱敏）</th>
                <th>详情</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="deliveries.length === 0">
                <td colspan="7" class="bank-empty">暂无投递记录（新环境默认零投递）</td>
              </tr>
              <tr v-for="d in deliveries" :key="d.id" :data-testid="`nc-delivery-row-${d.id}`">
                <td>
                  {{ d.event_type }}
                  <div class="bank-muted">{{ d.severity }}</div>
                </td>
                <td>
                  {{ d.recipient }}
                  <div v-if="d.on_call_routed" class="bank-badge is-info">值班代理自 {{ d.principal_username }}</div>
                </td>
                <td>{{ d.channel }}</td>
                <td class="nc-msg-cell">{{ redactSensitiveText(d.message, 120) || '—' }}</td>
                <td>
                  <span
                    class="bank-badge"
                    :class="
                      d.status === 'sent' || d.status === 'delivered'
                        ? 'is-ok'
                        : d.status === 'failed' || d.status === 'dead_letter'
                          ? 'is-bad'
                          : 'is-info'
                    "
                  >
                    {{ d.status }}
                  </span>
                  <div class="bank-muted">尝试 {{ d.attempts }}/{{ d.max_attempts }}</div>
                </td>
                <td class="nc-msg-cell">{{ redactSensitiveText(d.last_error, 100) || '—' }}</td>
                <td>
                  <button
                    type="button"
                    class="bank-btn is-sm"
                    :data-testid="`nc-attempts-btn-${d.id}`"
                    @click="showAttempts(d)"
                  >
                    尝试记录
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div v-if="expandedDeliveryId !== null" class="nc-attempts-box" data-testid="nc-attempts-panel">
          <div class="itsm-actions">
            <strong>投递 #{{ expandedDeliveryId }} 尝试明细</strong>
            <button type="button" class="bank-btn is-sm" @click="expandedDeliveryId = null">收起</button>
          </div>
          <p v-if="attemptsError" class="nc-error" role="alert">{{ attemptsError }}</p>
          <ul>
            <li v-for="att in attempts" :key="att.id">
              #{{ att.attempt_no }} · {{ att.channel }} · {{ att.status }} · {{ fmtTime(att.attempted_at) }}
              <span v-if="att.error"> · 原因：{{ redactSensitiveText(att.error, 200) }}</span>
            </li>
            <li v-if="attempts.length === 0 && !attemptsError" class="bank-muted">该投递尚无重试尝试记录</li>
          </ul>
        </div>

        <h3 class="itsm-subhead">摘要批次（digests）</h3>
        <div class="bank-table-wrap">
          <table class="bank-table" data-testid="nc-digest-table">
            <thead>
              <tr>
                <th>ID / 用户</th>
                <th>窗口</th>
                <th>状态</th>
                <th>条目数</th>
                <th>发送时间</th>
                <th>失败原因（脱敏）</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="digests.length === 0">
                <td colspan="6" class="bank-empty">暂无摘要批次</td>
              </tr>
              <tr v-for="g in digests" :key="g.id">
                <td>#{{ g.id }} · {{ g.username }}</td>
                <td>{{ fmtTime(g.window_start) }} ～ {{ fmtTime(g.window_end) }}</td>
                <td>{{ g.status }}</td>
                <td>{{ g.item_count }}</td>
                <td>{{ fmtTime(g.sent_at) }}</td>
                <td>{{ redactSensitiveText(g.last_error, 120) || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <BaseModal v-if="subModalOpen" title="新建事件订阅" width-class="max-w-lg" @close="subModalOpen = false">
      <div class="itsm-form-stack">
        <label for="nc-sub-event">事件类型（如 incident.created 或 *.created）</label>
        <input id="nc-sub-event" v-model="subForm.event_type" class="bank-input" data-testid="nc-sub-event" />
        <label for="nc-sub-sev">最低严重度</label>
        <select id="nc-sub-sev" v-model="subForm.min_severity" class="bank-select" data-testid="nc-sub-severity">
          <option v-for="s in SEVERITY_OPTIONS" :key="s" :value="s">{{ s }}</option>
        </select>
        <label for="nc-sub-mode">投递方式</label>
        <select id="nc-sub-mode" v-model="subForm.delivery_mode" class="bank-select" data-testid="nc-sub-mode">
          <option value="immediate">即时 immediate</option>
          <option value="digest">摘要 digest</option>
        </select>
        <fieldset class="nc-fieldset">
          <legend>通知渠道（可多选）</legend>
          <label v-for="ch in CHANNEL_OPTIONS" :key="ch" class="nc-ch-label">
            <input
              type="checkbox"
              :checked="subForm.channels.includes(ch)"
              :value="ch"
              :data-testid="`nc-sub-channel-${ch}`"
              @change="toggleSubChannel(ch)"
            />
            {{ ch }}
          </label>
        </fieldset>
        <p v-if="subModalError" class="nc-modal-error" role="alert" data-testid="nc-sub-error">{{ subModalError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="subModalOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="nc-sub-submit"
          @click="submitSubscription"
        >
          创建订阅
        </button>
      </template>
    </BaseModal>

    <BaseModal v-if="oncallModalOpen" title="登记值班代理人" @close="oncallModalOpen = false">
      <div class="itsm-form-stack">
        <label>原负责人用户名</label>
        <input v-model="oncallForm.principal_username" class="bank-input" data-testid="nc-oncall-principal" />
        <label>代理人用户名</label>
        <input v-model="oncallForm.agent_username" class="bank-input" data-testid="nc-oncall-agent" />
        <label>开始时间</label>
        <input v-model="oncallForm.starts_at" type="datetime-local" class="bank-input" data-testid="nc-oncall-start" />
        <label>结束时间</label>
        <input v-model="oncallForm.ends_at" type="datetime-local" class="bank-input" data-testid="nc-oncall-end" />
        <p v-if="oncallModalError" class="nc-modal-error" role="alert" data-testid="nc-oncall-error">
          {{ oncallModalError }}
        </p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="oncallModalOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="nc-oncall-submit"
          @click="submitOncall"
        >
          登记
        </button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.itsm-panel {
  --b-line: #c9cdd2;
  --b-ink: #111214;
  --b-muted: #5b6167;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.itsm-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.itsm-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-bottom: 1px solid #e2e5e9;
  background: #fafafa;
}
.itsm-form-stack {
  --b-line: #c9cdd2;
  --b-ink: #111214;
  --b-muted: #5b6167;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.itsm-subhead {
  margin: 14px 0 8px;
  font-size: 13px;
  font-weight: 700;
  color: #111214;
}
.nc-tabs {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
  padding: 8px 14px 0;
  border-bottom: 1px solid #e2e5e9;
}
.nc-tab-btn {
  border: 1px solid transparent;
  border-bottom: none;
  background: transparent;
  padding: 8px 12px;
  cursor: pointer;
  font-size: 13px;
}
.nc-tab-btn.is-active {
  background: #fff;
  border-color: #dc4446;
  color: #8e1b1d;
  font-weight: 700;
}
.nc-ok {
  margin: 8px 14px 0;
  padding: 8px 12px;
  background: #f0f7f1;
  color: #1f6b2e;
}
.nc-error,
.nc-modal-error {
  margin: 8px 14px;
  padding: 8px 12px;
  background: #fbeded;
  color: #8e1b1d;
  border: 1px solid #dc4446;
}
.nc-modal-error {
  margin: 0;
}
.nc-pref-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.nc-pref-grid > div {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.nc-check-row {
  justify-content: flex-end;
}
.nc-mt {
  margin-top: 14px;
}
.nc-fieldset {
  border: 1px solid #d7dbe0;
  padding: 8px;
}
.nc-ch-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-right: 12px;
}
.nc-note {
  margin-top: 0;
}
.nc-msg-cell {
  max-width: 260px;
  word-break: break-all;
}
.nc-attempts-box {
  margin: 10px 0;
  border: 1px solid #d7dbe0;
  background: #fafafa;
  padding: 8px 12px;
}
@media (max-width: 768px) {
  .nc-pref-grid {
    grid-template-columns: 1fr;
  }
  .nc-msg-cell {
    max-width: 180px;
  }
}
</style>
