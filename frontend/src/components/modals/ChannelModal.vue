<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import { api } from '@/api/client'
import type { NotificationChannel } from '@/api/types'
import { buildChannelConfig, validateChannelForm } from '@/utils/channelConfig'

const props = defineProps<{ channel: NotificationChannel | null }>()
const emit = defineEmits<{ (event: 'close'): void; (event: 'saved'): void }>()

const editing = computed(() => props.channel !== null)
const saving = ref(false)
const serverError = ref('')

function configString(key: string): string {
  const value = props.channel?.config?.[key]
  return typeof value === 'string' ? value : ''
}

const form = reactive({
  name: props.channel?.name ?? '',
  channel_type: props.channel?.channel_type ?? 'dingtalk',
  webhook_url: configString('webhook_url') || configString('url') || '',
  secret: configString('secret'),
  smtp_host: configString('smtp_host'),
  smtp_port: Number(props.channel?.config?.smtp_port ?? 465),
  recipients: Array.isArray(props.channel?.config?.recipients)
    ? (props.channel?.config?.recipients as string[]).join(', ')
    : '',
  sender: configString('sender'),
  username: configString('username'),
  password: configString('password'),
  provider: configString('provider'),
  phone: configString('phone'),
  template: configString('template'),
  enabled: props.channel?.enabled ?? true,
})

const errors = reactive<Record<string, string>>({})

function validate(): boolean {
  for (const key of Object.keys(errors)) delete errors[key]
  Object.assign(errors, validateChannelForm(form.channel_type, form, editing.value))
  errors.name = form.name.trim() ? '' : '渠道名称不能为空'
  return !Object.values(errors).some(Boolean)
}

async function save(): Promise<void> {
  serverError.value = ''
  if (!validate() || saving.value) return
  saving.value = true
  const config = buildChannelConfig(form.channel_type, props.channel?.config, form)
  try {
    if (editing.value && props.channel) {
      await api.put(`/alerts/channels/${props.channel.id}`, {
        name: form.name.trim(),
        config,
        enabled: form.enabled,
      })
    } else {
      await api.post('/alerts/channels', {
        name: form.name.trim(),
        channel_type: form.channel_type,
        config,
        enabled: form.enabled,
      })
    }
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
    :title="editing ? '编辑通知渠道' : '新增通知渠道'"
    :close-on-overlay="false"
    focus-selector="input"
    @close="emit('close')"
  >
    <form id="channel-form" class="space-y-3" @submit.prevent="save">
      <div
        v-if="serverError"
        role="alert"
        class="rounded-control border border-status-danger/40 bg-rose-500/10 px-3 py-2 text-status-danger"
      >
        {{ serverError }}
      </div>
      <div>
        <label class="text-ink-muted" for="channel-name">渠道名称 *</label>
        <input
          id="channel-name"
          v-model.trim="form.name"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          :aria-invalid="Boolean(errors.name)"
          :aria-describedby="errors.name ? 'channel-name-error' : undefined"
        />
        <p v-if="errors.name" id="channel-name-error" role="alert" class="mt-1 text-status-danger">{{ errors.name }}</p>
      </div>
      <div>
        <label class="text-ink-muted" for="channel-type">渠道类型</label>
        <select
          id="channel-type"
          v-model="form.channel_type"
          :disabled="Boolean(editing)"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2 disabled:opacity-50"
        >
          <option value="dingtalk">钉钉机器人 (DingTalk)</option>
          <option value="feishu">飞书机器人 (Feishu)</option>
          <option value="wecom">企业微信 (WeCom)</option>
          <option value="webhook">通用 Webhook</option>
          <option value="email">邮件 (SMTP Email)</option>
          <option value="sms">短信通知 (SMS)</option>
        </select>
      </div>
      <div v-if="form.channel_type !== 'email' && form.channel_type !== 'sms'">
        <label class="text-ink-muted" for="channel-url">
          Webhook URL {{ editing ? '(保留 ****** 则不修改原地址)' : '' }}
        </label>
        <input
          id="channel-url"
          v-model.trim="form.webhook_url"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          placeholder="https://..."
          :aria-invalid="Boolean(errors.webhook_url)"
          :aria-describedby="errors.webhook_url ? 'channel-webhook_url-error' : undefined"
        />
        <p v-if="errors.webhook_url" id="channel-webhook_url-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.webhook_url }}
        </p>
      </div>
      <template v-if="form.channel_type === 'email'">
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-3">
          <div class="sm:col-span-2">
            <label class="text-ink-muted" for="channel-smtp">SMTP 主机</label>
            <input
              id="channel-smtp"
              v-model.trim="form.smtp_host"
              class="cyber-input mt-1 w-full rounded-control px-3 py-2"
              placeholder="smtp.example.com"
              :aria-invalid="Boolean(errors.smtp_host)"
              :aria-describedby="errors.smtp_host ? 'channel-smtp_host-error' : undefined"
            />
            <p v-if="errors.smtp_host" id="channel-smtp_host-error" role="alert" class="mt-1 text-status-danger">
              {{ errors.smtp_host }}
            </p>
          </div>
          <div>
            <label class="text-ink-muted" for="channel-port">端口</label>
            <input
              id="channel-port"
              v-model.number="form.smtp_port"
              type="number"
              class="cyber-input mt-1 w-full rounded-control px-2 py-2"
              :aria-invalid="Boolean(errors.smtp_port)"
              :aria-describedby="errors.smtp_port ? 'channel-smtp_port-error' : undefined"
            />
            <p v-if="errors.smtp_port" id="channel-smtp_port-error" role="alert" class="mt-1 text-status-danger">
              {{ errors.smtp_port }}
            </p>
          </div>
        </div>
        <div>
          <label class="text-ink-muted" for="channel-recipients">收件人邮箱 (逗号分隔)</label>
          <input
            id="channel-recipients"
            v-model="form.recipients"
            class="cyber-input mt-1 w-full rounded-control px-3 py-2"
            placeholder="ops@example.com"
            :aria-invalid="Boolean(errors.recipients)"
            :aria-describedby="errors.recipients ? 'channel-recipients-error' : undefined"
          />
          <p v-if="errors.recipients" id="channel-recipients-error" role="alert" class="mt-1 text-status-danger">
            {{ errors.recipients }}
          </p>
        </div>
        <div>
          <label class="text-ink-muted" for="channel-sender">发件人地址 (sender)</label>
          <input
            id="channel-sender"
            v-model.trim="form.sender"
            class="cyber-input mt-1 w-full rounded-control px-3 py-2"
            placeholder="留空使用后端默认发件人"
            :aria-invalid="Boolean(errors.sender)"
            :aria-describedby="errors.sender ? 'channel-sender-error' : undefined"
          />
          <p v-if="errors.sender" id="channel-sender-error" role="alert" class="mt-1 text-status-danger">
            {{ errors.sender }}
          </p>
        </div>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div>
            <label class="text-ink-muted" for="channel-smtp-user">SMTP 用户名</label>
            <input
              id="channel-smtp-user"
              v-model.trim="form.username"
              class="cyber-input mt-1 w-full rounded-control px-3 py-2"
              placeholder="(可选) 登录用户名"
            />
          </div>
          <div>
            <label class="text-ink-muted" for="channel-smtp-password">SMTP 密码</label>
            <input
              id="channel-smtp-password"
              v-model="form.password"
              type="password"
              autocomplete="new-password"
              class="cyber-input mt-1 w-full rounded-control px-3 py-2"
              placeholder="••••••••"
            />
            <p v-if="editing" class="mt-1 text-[11px] text-ink-subtle">保持 ****** 表示不修改；清空并保存表示清除。</p>
          </div>
        </div>
      </template>
      <template v-if="form.channel_type === 'sms'">
        <div>
          <label class="text-ink-muted" for="channel-sms-provider">短信服务商 (provider) *</label>
          <input
            id="channel-sms-provider"
            v-model.trim="form.provider"
            class="cyber-input mt-1 w-full rounded-control px-3 py-2"
            placeholder="例如 aliyun / tencent（需后端配置 OPS_SMS_PROVIDER）"
            :aria-invalid="Boolean(errors.provider)"
            :aria-describedby="errors.provider ? 'channel-provider-error' : undefined"
          />
          <p v-if="errors.provider" id="channel-provider-error" role="alert" class="mt-1 text-status-danger">
            {{ errors.provider }}
          </p>
        </div>
        <div>
          <label class="text-ink-muted" for="channel-sms-phone">
            接收手机号 (phone) * {{ editing ? '(保留 ****** 则不修改原号码)' : '' }}
          </label>
          <input
            id="channel-sms-phone"
            v-model.trim="form.phone"
            class="cyber-input mt-1 w-full rounded-control px-3 py-2"
            placeholder="+8613800138000"
            :aria-invalid="Boolean(errors.phone)"
            :aria-describedby="errors.phone ? 'channel-phone-error' : undefined"
          />
          <p v-if="errors.phone" id="channel-phone-error" role="alert" class="mt-1 text-status-danger">
            {{ errors.phone }}
          </p>
        </div>
        <div>
          <label class="text-ink-muted" for="channel-sms-template">短信模板 (template) *</label>
          <input
            id="channel-sms-template"
            v-model.trim="form.template"
            class="cyber-input mt-1 w-full rounded-control px-3 py-2"
            placeholder="SMS_ALERT_001"
            :aria-invalid="Boolean(errors.template)"
            :aria-describedby="errors.template ? 'channel-template-error' : undefined"
          />
          <p v-if="errors.template" id="channel-template-error" role="alert" class="mt-1 text-status-danger">
            {{ errors.template }}
          </p>
        </div>
      </template>
      <div v-if="form.channel_type === 'dingtalk' || form.channel_type === 'feishu'">
        <label class="text-ink-muted" for="channel-secret">加签密钥 (secret)</label>
        <input
          id="channel-secret"
          v-model="form.secret"
          type="password"
          autocomplete="new-password"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          :placeholder="form.channel_type === 'feishu' ? '飞书机器人签名密钥（可选）' : '钉钉机器人加签 secret（可选）'"
        />
        <p v-if="editing" class="mt-1 text-[11px] text-ink-subtle">
          编辑时保持 ****** 表示不修改；清空并保存表示清除。
        </p>
      </div>
      <label class="flex cursor-pointer items-center gap-2 pt-1 text-ink">
        <input v-model="form.enabled" type="checkbox" />
        <span>启用该通知渠道</span>
      </label>
    </form>
    <template #footer>
      <button type="button" class="btn btn-secondary" @click="emit('close')">取消</button>
      <button type="submit" form="channel-form" class="btn btn-primary" :disabled="saving">
        {{ saving ? '保存中...' : '保存渠道' }}
      </button>
    </template>
  </BaseModal>
</template>
