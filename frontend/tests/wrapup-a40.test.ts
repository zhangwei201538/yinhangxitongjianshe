// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { stripSensitiveFields, useFormDraft } from '@/composables/useFormDraft'
import { confirmLeaveIfActiveSsh, setActiveSshSessionCount, useSshSessionGuard } from '@/composables/useSshSessionGuard'

describe('useSshSessionGuard (A-40)', () => {
  beforeEach(() => {
    setActiveSshSessionCount(0)
  })

  it('tracks active session count and exposes hasActiveSshSessions', () => {
    const guard = useSshSessionGuard()
    expect(guard.hasActiveSshSessions.value).toBe(false)
    expect(guard.activeSshSessionCount.value).toBe(0)

    setActiveSshSessionCount(2)
    expect(guard.hasActiveSshSessions.value).toBe(true)
    expect(guard.activeSshSessionCount.value).toBe(2)

    setActiveSshSessionCount(-3)
    expect(guard.activeSshSessionCount.value).toBe(0)
    expect(guard.hasActiveSshSessions.value).toBe(false)
  })

  it('registers beforeunload prompt only when active SSH sessions exist', () => {
    const addSpy = vi.spyOn(window, 'addEventListener')
    const removeSpy = vi.spyOn(window, 'removeEventListener')

    setActiveSshSessionCount(1)
    expect(addSpy).toHaveBeenCalledWith('beforeunload', expect.any(Function))

    const evt = new Event('beforeunload', { cancelable: true }) as BeforeUnloadEvent
    window.dispatchEvent(evt)
    expect(evt.defaultPrevented).toBe(true)

    setActiveSshSessionCount(0)
    expect(removeSpy).toHaveBeenCalledWith('beforeunload', expect.any(Function))

    addSpy.mockRestore()
    removeSpy.mockRestore()
  })

  it('prompts confirmation before leaving when SSH sessions are active', async () => {
    const confirmFn = vi.fn().mockResolvedValue(false)
    expect(await confirmLeaveIfActiveSsh(confirmFn)).toBe(true)
    expect(confirmFn).not.toHaveBeenCalled()

    setActiveSshSessionCount(1)
    expect(await confirmLeaveIfActiveSsh(confirmFn)).toBe(false)
    expect(confirmFn).toHaveBeenCalledTimes(1)
    expect(confirmFn.mock.calls[0][0].message).toContain('1 个活跃 Web SSH 会话')

    confirmFn.mockResolvedValueOnce(true)
    expect(await confirmLeaveIfActiveSsh(confirmFn)).toBe(true)
  })
})

function createMemoryStorage(): Storage {
  const store = new Map<string, string>()
  return {
    get length() {
      return store.size
    },
    clear() {
      store.clear()
    },
    getItem(key: string) {
      return store.has(key) ? store.get(key)! : null
    },
    key(index: number) {
      return Array.from(store.keys())[index] ?? null
    },
    removeItem(key: string) {
      store.delete(key)
    },
    setItem(key: string, value: string) {
      store.set(key, String(value))
    },
  }
}

describe('useFormDraft (A-40)', () => {
  beforeEach(() => {
    Object.defineProperty(window, 'localStorage', {
      value: createMemoryStorage(),
      configurable: true,
      writable: true,
    })
  })

  it('strips password/secret/token/otp fields before persisting', () => {
    const cleaned = stripSensitiveFields({
      title: '核心升级',
      password: 'do-not-store',
      api_key: 'sk-secret',
      totp_code: '123456',
      approvalToken: 'aam_dc_123',
      nested: {
        note: 'ok',
        private_key: 'PEM...',
      },
    })
    expect(cleaned).toEqual({
      title: '核心升级',
      nested: { note: 'ok' },
    })
  })

  it('saves, restores isolated by username + route, and clears on submit', async () => {
    const defaults = { title: '', summary: '', password: '' }
    const formA = reactive({ ...defaults })
    const draftA = useFormDraft({
      username: () => 'alice',
      routePath: () => '/itsm',
      formId: 'change-request',
      form: formA,
      defaults,
    })

    formA.title = '生产参数变更单'
    formA.summary = '调整连接池上限'
    formA.password = 'SuperSecret!123'
    await nextTick()

    const raw = window.localStorage.getItem(draftA.storageKey)
    expect(raw).not.toBeNull()
    expect(raw).not.toContain('SuperSecret!123')
    expect(raw).toContain('生产参数变更单')

    // Different user on same route must NOT see Alice's draft
    const formBob = reactive({ ...defaults })
    const draftBob = useFormDraft({
      username: () => 'bob',
      routePath: () => '/itsm',
      formId: 'change-request',
      form: formBob,
      defaults,
    })
    expect(draftBob.restored.value).toBe(false)
    expect(formBob.title).toBe('')

    // Same user re-entering route restores the draft
    const formAliceReload = reactive({ ...defaults })
    const draftAliceReload = useFormDraft({
      username: () => 'alice',
      routePath: () => '/itsm',
      formId: 'change-request',
      form: formAliceReload,
      defaults,
    })
    expect(draftAliceReload.restored.value).toBe(true)
    expect(formAliceReload.title).toBe('生产参数变更单')
    expect(formAliceReload.password).toBe('')

    // Clearing draft resets storage and optional form fields
    draftAliceReload.clearDraft(true)
    expect(draftAliceReload.restored.value).toBe(false)
    expect(formAliceReload.title).toBe('')
    expect(window.localStorage.getItem(draftA.storageKey)).toBeNull()
  })
})
