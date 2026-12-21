import { isValidEmail, isValidHostname, isValidHttpUrl, isValidPort } from '@/utils/validation'

export const CHANNEL_MASK = '******'

export interface ChannelFormValues {
  webhook_url: string
  secret: string
  smtp_host: string
  smtp_port: number | string
  recipients: string
  sender: string
  username: string
  password: string
  provider?: string
  phone?: string
  template?: string
}

export type ChannelConfigErrors = Record<string, string>

/**
 * Build the config payload from the backend-returned (masked) config plus the
 * form fields. Unknown keys from the backend config are preserved so an edit
 * never drops settings this form doesn't know about.
 */
export function buildChannelConfig(
  channelType: string,
  baseConfig: Record<string, unknown> | null | undefined,
  form: ChannelFormValues,
): Record<string, unknown> {
  const config: Record<string, unknown> = { ...(baseConfig ?? {}) }

  if (channelType === 'email') {
    config.smtp_host = form.smtp_host.trim()
    config.smtp_port = Number(form.smtp_port)
    config.recipients = form.recipients
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean)
    const sender = form.sender.trim()
    if (sender) {
      config.sender = sender
    } else if (baseConfig && Object.prototype.hasOwnProperty.call(baseConfig, 'sender')) {
      // Editing an existing sender and clearing the field must clear it
      // server-side; the backend falls back to its default for an empty value.
      config.sender = ''
    } else {
      // New channel (or no existing sender): omit the key so the backend
      // default is used.
      delete config.sender
    }
    config.username = form.username.trim()
    config.password = form.password
    return config
  }

  if (channelType === 'sms') {
    config.provider = (form.provider ?? '').trim()
    config.phone = (form.phone ?? '').trim()
    config.template = (form.template ?? '').trim()
    return config
  }

  config.webhook_url = form.webhook_url.trim()
  if (channelType === 'dingtalk' || channelType === 'feishu') {
    config.secret = form.secret
  }
  return config
}

export function validateChannelForm(
  channelType: string,
  form: ChannelFormValues,
  editing: boolean,
): ChannelConfigErrors {
  const errors: ChannelConfigErrors = {}
  if (channelType === 'email') {
    errors.smtp_host = isValidHostname(form.smtp_host.trim()) ? '' : '请输入合法 SMTP 主机名'
    errors.smtp_port = isValidPort(form.smtp_port) ? '' : 'SMTP 端口必须是 1-65535 的整数'
    const recipients = form.recipients
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean)
    errors.recipients =
      recipients.length > 0 && recipients.every(isValidEmail) ? '' : '请输入至少一个合法收件人邮箱（逗号分隔）'
    const sender = form.sender.trim()
    errors.sender = !sender || isValidEmail(sender) ? '' : '发件人必须是合法邮箱'
    return errors
  }

  if (channelType === 'sms') {
    const provider = (form.provider ?? '').trim()
    const phone = (form.phone ?? '').trim()
    const template = (form.template ?? '').trim()
    const phoneMasked = editing && phone === CHANNEL_MASK
    errors.provider = provider ? '' : '请输入短信服务商 (provider)'
    errors.phone = phoneMasked || /^\+?\d{6,20}$/.test(phone) ? '' : '请输入合法手机号（支持国际区号，6-20位数字）'
    errors.template = template ? '' : '请输入短信模板 ID/名称'
    return errors
  }

  const masked = editing && form.webhook_url === CHANNEL_MASK
  errors.webhook_url = masked || isValidHttpUrl(form.webhook_url.trim()) ? '' : 'Webhook 必须是 http/https URL'
  return errors
}
