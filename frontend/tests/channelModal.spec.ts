// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ChannelModal from '@/components/modals/ChannelModal.vue'

const BaseModalStub = {
  template: '<div><slot /><slot name="footer" /></div>',
}

async function mountWithType(channelType: string) {
  const wrapper = mount(ChannelModal, {
    props: { channel: null },
    global: { stubs: { BaseModal: BaseModalStub } },
  })
  await wrapper.get('#channel-type').setValue(channelType)
  return wrapper
}

const EMAIL_ONLY = [
  '#channel-smtp',
  '#channel-port',
  '#channel-recipients',
  '#channel-sender',
  '#channel-smtp-user',
  '#channel-smtp-password',
]

describe('channel modal field visibility', () => {
  for (const channelType of ['dingtalk', 'wecom', 'webhook', 'email']) {
    it(`renders only the fields valid for ${channelType}`, async () => {
      const wrapper = await mountWithType(channelType)
      const isEmail = channelType === 'email'
      const isDingtalk = channelType === 'dingtalk'

      expect(wrapper.find('#channel-secret').exists()).toBe(isDingtalk)
      expect(wrapper.find('#channel-url').exists()).toBe(!isEmail)
      for (const selector of EMAIL_ONLY) {
        expect(wrapper.find(selector).exists()).toBe(isEmail)
      }
      wrapper.unmount()
    })
  }
})
