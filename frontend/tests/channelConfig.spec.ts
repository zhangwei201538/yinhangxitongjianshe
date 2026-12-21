import { describe, expect, it } from 'vitest'
import { CHANNEL_MASK, buildChannelConfig, validateChannelForm } from '@/utils/channelConfig'
import type { ChannelFormValues } from '@/utils/channelConfig'

function formValues(overrides: Partial<ChannelFormValues> = {}): ChannelFormValues {
  return {
    webhook_url: '',
    secret: '',
    smtp_host: '',
    smtp_port: 465,
    recipients: '',
    sender: '',
    username: '',
    password: '',
    ...overrides,
  }
}

describe('channel config construction', () => {
  it('builds a new email config and omits an empty sender', () => {
    const config = buildChannelConfig(
      'email',
      undefined,
      formValues({
        smtp_host: 'smtp.example.com',
        smtp_port: 465,
        recipients: 'ops@example.com, oncall@example.com',
        username: '  smtp-user  ',
      }),
    )
    expect(config).toEqual({
      smtp_host: 'smtp.example.com',
      smtp_port: 465,
      recipients: ['ops@example.com', 'oncall@example.com'],
      username: 'smtp-user',
      password: '',
    })
    expect('sender' in config).toBe(false)
  })

  it('builds a new dingtalk config with the signing secret', () => {
    const config = buildChannelConfig(
      'dingtalk',
      undefined,
      formValues({ webhook_url: 'https://hook.example/x', secret: 'S3cret' }),
    )
    expect(config).toEqual({ webhook_url: 'https://hook.example/x', secret: 'S3cret' })
  })

  it('passes masked values through and preserves unknown config keys', () => {
    const base = {
      webhook_url: CHANNEL_MASK,
      secret: CHANNEL_MASK,
      extra_unknown_key: 'keep-me',
    }
    const config = buildChannelConfig('dingtalk', base, formValues({ webhook_url: CHANNEL_MASK, secret: CHANNEL_MASK }))
    expect(config).toEqual({
      webhook_url: CHANNEL_MASK,
      secret: CHANNEL_MASK,
      extra_unknown_key: 'keep-me',
    })
  })

  it('sends an explicit empty password when the masked password is cleared', () => {
    const base = {
      smtp_host: 'smtp.example.com',
      smtp_port: 465,
      recipients: ['ops@example.com'],
      sender: 'old@example.com',
      username: 'smtp-user',
      password: CHANNEL_MASK,
      extra_unknown_key: 'keep-me',
    }
    const config = buildChannelConfig(
      'email',
      base,
      formValues({
        smtp_host: 'smtp.example.com',
        recipients: 'ops@example.com',
        sender: 'old@example.com',
        username: 'smtp-user',
        password: '',
      }),
    )
    expect(config.password).toBe('')
    expect(config.sender).toBe('old@example.com')
    expect(config.extra_unknown_key).toBe('keep-me')
  })
  it('clears an existing sender when the field is emptied while editing', () => {
    const base = {
      smtp_host: 'smtp.example.com',
      smtp_port: 465,
      recipients: ['ops@example.com'],
      sender: 'old@example.com',
      extra_unknown_key: 'keep-me',
    }
    const config = buildChannelConfig(
      'email',
      base,
      formValues({
        smtp_host: 'smtp.example.com',
        recipients: 'ops@example.com',
        sender: '',
      }),
    )
    expect(config.sender).toBe('')
    expect(config.extra_unknown_key).toBe('keep-me')
  })

  it('does not add a sender key when a new channel leaves it empty', () => {
    const config = buildChannelConfig(
      'email',
      undefined,
      formValues({ smtp_host: 'smtp.example.com', recipients: 'ops@example.com' }),
    )
    expect('sender' in config).toBe(false)
  })
})

describe('channel form validation', () => {
  it('rejects an invalid sender address', () => {
    const errors = validateChannelForm(
      'email',
      formValues({
        smtp_host: 'smtp.example.com',
        recipients: 'ops@example.com',
        sender: 'not-an-email',
      }),
      false,
    )
    expect(errors.sender).toBeTruthy()
    expect(errors.smtp_host).toBe('')
    expect(errors.recipients).toBe('')
  })

  it('accepts an empty sender and a valid sender', () => {
    const base = formValues({ smtp_host: 'smtp.example.com', recipients: 'ops@example.com' })
    expect(validateChannelForm('email', base, false).sender).toBe('')
    expect(validateChannelForm('email', { ...base, sender: 'alert@example.com' }, false).sender).toBe('')
  })

  it('only accepts a masked webhook when editing', () => {
    const masked = formValues({ webhook_url: CHANNEL_MASK })
    expect(validateChannelForm('dingtalk', masked, true).webhook_url).toBe('')
    expect(validateChannelForm('dingtalk', masked, false).webhook_url).toBeTruthy()
    expect(validateChannelForm('feishu', masked, true).webhook_url).toBe('')
    expect(validateChannelForm('feishu', masked, false).webhook_url).toBeTruthy()
  })

  it('builds and preserves masked secret for feishu channels', () => {
    const base = { webhook_url: CHANNEL_MASK, secret: CHANNEL_MASK, extra: 'keep' }
    const config = buildChannelConfig('feishu', base, formValues({ webhook_url: CHANNEL_MASK, secret: CHANNEL_MASK }))
    expect(config).toEqual({ webhook_url: CHANNEL_MASK, secret: CHANNEL_MASK, extra: 'keep' })
  })

  it('builds and validates sms channel config with masked phone support on edit', () => {
    const cfg = buildChannelConfig(
      'sms',
      undefined,
      formValues({ provider: 'aliyun', phone: '+8613800138000', template: 'SMS_01' }),
    )
    expect(cfg).toEqual({ provider: 'aliyun', phone: '+8613800138000', template: 'SMS_01' })

    expect(validateChannelForm('sms', formValues({ provider: '', phone: 'bad', template: '' }), false)).toEqual({
      provider: expect.any(String),
      phone: expect.any(String),
      template: expect.any(String),
    })
    expect(
      validateChannelForm('sms', formValues({ provider: 'aliyun', phone: CHANNEL_MASK, template: 'SMS_01' }), true),
    ).toEqual({
      provider: '',
      phone: '',
      template: '',
    })
  })
})
