<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import { api } from '@/api/client'
import type { AlertRule, NotificationChannel } from '@/api/types'

const props = defineProps<{
  rule: AlertRule | null
  channels: NotificationChannel[]
  groups: string[]
}>()
const emit = defineEmits<{ (event: 'close'): void; (event: 'saved'): void }>()

const editing = computed(() => props.rule !== null)
const saving = ref(false)
const serverError = ref('')

const form = reactive({
  name: props.rule?.name ?? '',
  metric: props.rule?.metric ?? 'cpu_usage',
  operator: props.rule?.operator ?? '>=',
  threshold: props.rule?.threshold ?? 85,
  severity: props.rule?.severity ?? 'warning',
  target_group: props.rule?.target_group ?? 'ALL',
  denoise_window_seconds: props.rule?.denoise_window_seconds ?? 180,
  for_seconds: props.rule?.for_seconds ?? 0,
  notify_on_resolve: props.rule?.notify_on_resolve ?? true,
  channel_ids: [...(props.rule?.channel_ids ?? [])],
})

const errors = reactive<Record<string, string>>({})

// offline 规则由后端按“状态==离线”判定：自动锁定 operator >= / threshold 1，
// 隐藏无意义的百分比阈值输入，避免配置陷阱。
const isOfflineRule = computed(() => form.metric === 'offline')

watch(
  () => form.metric,
  (metric) => {
    if (metric === 'offline') {
      form.operator = '>='
      form.threshold = 1
    }
  },
)

function validate(): boolean {
  errors.name = form.name.trim() ? '' : '规则名称不能为空'
  errors.threshold = Number.isFinite(Number(form.threshold)) ? '' : '阈值必须是数字'
  errors.denoise_window_seconds =
    Number.isInteger(Number(form.denoise_window_seconds)) && Number(form.denoise_window_seconds) >= 0
      ? ''
      : '降噪窗口必须是 ≥0 的整数秒'
  errors.for_seconds =
    Number.isInteger(Number(form.for_seconds)) && Number(form.for_seconds) >= 0 && Number(form.for_seconds) <= 86400
      ? ''
      : '持续时长必须是 0~86400 的整数秒'
  return !Object.values(errors).some(Boolean)
}

async function save(): Promise<void> {
  serverError.value = ''
  if (!validate() || saving.value) return
  saving.value = true
  const payload = {
    name: form.name.trim(),
    metric: form.metric,
    operator: form.operator,
    threshold: Number(form.threshold),
    severity: form.severity,
    target_group: form.target_group,
    denoise_window_seconds: Number(form.denoise_window_seconds),
    for_seconds: Number(form.for_seconds),
    notify_on_resolve: form.notify_on_resolve,
    channel_ids: form.channel_ids,
  }
  try {
    if (editing.value && props.rule) await api.put(`/alerts/rules/${props.rule.id}`, payload)
    else await api.post('/alerts/rules', payload)
    emit('saved')
  } catch (error) {
    serverError.value = (error as Error).message
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <BaseModal
    :title="editing ? '编辑告警规则' : '新增告警规则'"
    :close-on-overlay="false"
    focus-selector="input"
    @close="emit('close')"
  >
    <form id="rule-form" class="space-y-3" @submit.prevent="save">
      <div
        v-if="serverError"
        role="alert"
        class="rounded-control border border-status-danger/40 bg-rose-500/10 px-3 py-2 text-status-danger"
      >
        {{ serverError }}
      </div>
      <div>
        <label class="text-ink-muted" for="rule-name">规则名称 *</label>
        <input
          id="rule-name"
          v-model.trim="form.name"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          placeholder="例如: 生产节点 CPU 过高"
          :aria-invalid="Boolean(errors.name)"
          :aria-describedby="errors.name ? 'rule-name-error' : undefined"
        />
        <p v-if="errors.name" id="rule-name-error" role="alert" class="mt-1 text-status-danger">{{ errors.name }}</p>
      </div>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-3">
        <div>
          <label class="text-ink-muted" for="rule-metric">指标</label>
          <select id="rule-metric" v-model="form.metric" class="cyber-input mt-1 w-full rounded-control px-2 py-2">
            <option value="cpu_usage">CPU %</option>
            <option value="mem_usage">内存 %</option>
            <option value="disk_usage">磁盘 %</option>
            <option value="load_avg">负载</option>
            <option value="offline">节点离线</option>
          </select>
        </div>
        <div>
          <label class="text-ink-muted" for="rule-operator">操作符</label>
          <select
            id="rule-operator"
            v-model="form.operator"
            class="cyber-input mt-1 w-full rounded-control px-2 py-2 disabled:opacity-60"
            :disabled="isOfflineRule"
          >
            <option value=">=">&gt;=</option>
            <option value=">">&gt;</option>
            <option value="==">==</option>
            <option value="<=">&lt;=</option>
            <option value="<">&lt;</option>
          </select>
        </div>
        <div>
          <template v-if="!isOfflineRule">
            <label class="text-ink-muted" for="rule-threshold">阈值</label>
            <input
              id="rule-threshold"
              v-model.number="form.threshold"
              type="number"
              step="0.1"
              class="cyber-input mt-1 w-full rounded-control px-2 py-2"
              :aria-invalid="Boolean(errors.threshold)"
              :aria-describedby="errors.threshold ? 'rule-threshold-error' : undefined"
            />
            <p v-if="errors.threshold" id="rule-threshold-error" role="alert" class="mt-1 text-status-danger">
              {{ errors.threshold }}
            </p>
          </template>
          <template v-else>
            <label class="text-ink-muted" for="rule-threshold-offline">阈值</label>
            <input
              id="rule-threshold-offline"
              value="1"
              disabled
              class="cyber-input mt-1 w-full rounded-control px-2 py-2 opacity-60"
            />
            <p class="mt-1 text-status-warning">节点离线状态触发，1 表示离线</p>
          </template>
        </div>
      </div>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <div>
          <label class="text-ink-muted" for="rule-group">目标分组</label>
          <select id="rule-group" v-model="form.target_group" class="cyber-input mt-1 w-full rounded-control px-2 py-2">
            <option value="ALL">全部集群 (ALL)</option>
            <option v-for="group in groups" :key="group" :value="group">{{ group }}</option>
          </select>
        </div>
        <div>
          <label class="text-ink-muted" for="rule-severity">级别</label>
          <select id="rule-severity" v-model="form.severity" class="cyber-input mt-1 w-full rounded-control px-2 py-2">
            <option value="info">信息 (info)</option>
            <option value="warning">警告 (warning)</option>
            <option value="critical">严重 (critical)</option>
          </select>
        </div>
      </div>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <div>
          <label class="text-ink-muted" for="rule-denoise">降噪去重窗口 (秒)</label>
          <input
            id="rule-denoise"
            v-model.number="form.denoise_window_seconds"
            type="number"
            min="0"
            class="cyber-input mt-1 w-full rounded-control px-2 py-2"
            :aria-invalid="Boolean(errors.denoise_window_seconds)"
            :aria-describedby="errors.denoise_window_seconds ? 'rule-denoise_window_seconds-error' : undefined"
          />
          <p
            v-if="errors.denoise_window_seconds"
            id="rule-denoise_window_seconds-error"
            role="alert"
            class="mt-1 text-status-danger"
          >
            {{ errors.denoise_window_seconds }}
          </p>
        </div>
        <div>
          <label class="text-ink-muted" for="rule-for-seconds">持续触发时长 (秒)</label>
          <input
            id="rule-for-seconds"
            v-model.number="form.for_seconds"
            type="number"
            min="0"
            max="86400"
            class="cyber-input mt-1 w-full rounded-control px-2 py-2"
            :aria-invalid="Boolean(errors.for_seconds)"
            :aria-describedby="errors.for_seconds ? 'rule-for_seconds-error' : undefined"
          />
          <p v-if="errors.for_seconds" id="rule-for_seconds-error" role="alert" class="mt-1 text-status-danger">
            {{ errors.for_seconds }}
          </p>
        </div>
      </div>
      <label class="flex cursor-pointer items-center gap-2">
        <input v-model="form.notify_on_resolve" type="checkbox" />
        <span class="text-ink">条件恢复时发送恢复通知</span>
        <span class="text-[11px] text-ink-subtle">（仅当触发通知曾成功送达时发送）</span>
      </label>
      <div v-if="channels.length > 0">
        <label class="mb-1 block text-ink-muted">绑定通知渠道</label>
        <div class="max-h-28 space-y-1 overflow-y-auto rounded-control border border-line bg-surface-raised p-2">
          <label v-for="channel in channels" :key="channel.id" class="flex cursor-pointer items-center gap-2">
            <input v-model="form.channel_ids" type="checkbox" :value="channel.id" />
            <span class="text-ink-strong">{{ channel.name }}</span>
            <span class="text-[10px] uppercase text-ink-subtle">({{ channel.channel_type }})</span>
          </label>
        </div>
      </div>
    </form>
    <template #footer>
      <button type="button" class="btn btn-secondary" @click="emit('close')">取消</button>
      <button type="submit" form="rule-form" class="btn btn-primary" :disabled="saving">
        {{ saving ? '保存中...' : editing ? '保存修改' : '创建规则' }}
      </button>
    </template>
  </BaseModal>
</template>
