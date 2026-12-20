import { ref, watch } from 'vue'

const DRAFT_PREFIX = 'aether_ops_draft:v1:'

/** Sensitive field names are strictly stripped before writing any draft to localStorage. */
const SENSITIVE_KEY_PATTERN =
  /(password|passwd|pwd|secret|token|apikey|api_key|private_key|privatekey|otp|totp|pin|cookie)/i

export function stripSensitiveFields<T extends Record<string, unknown>>(obj: T): Partial<T> {
  const cleaned: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(obj)) {
    if (SENSITIVE_KEY_PATTERN.test(key)) continue
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      cleaned[key] = stripSensitiveFields(value as Record<string, unknown>)
    } else {
      cleaned[key] = value
    }
  }
  return cleaned as Partial<T>
}

function buildDraftKey(username: string, routePath: string, formId: string): string {
  const safeUser = (username || 'anonymous').trim().toLowerCase()
  const safeRoute = (routePath || '/').trim()
  return `${DRAFT_PREFIX}${safeUser}:${safeRoute}:${formId}`
}

function hasMeaningfulContent(snapshot: Record<string, unknown>, defaults: Record<string, unknown>): boolean {
  for (const [key, value] of Object.entries(snapshot)) {
    if (SENSITIVE_KEY_PATTERN.test(key)) continue
    const initial = defaults[key]
    if (typeof value === 'string') {
      if (value.trim() !== '' && value !== initial) return true
    } else if (Array.isArray(value)) {
      if (value.length > 0 && JSON.stringify(value) !== JSON.stringify(initial)) return true
    } else if (value !== initial && value !== null && value !== undefined) {
      return true
    }
  }
  return false
}

export interface UseFormDraftOptions<T extends Record<string, unknown>> {
  username: () => string
  routePath: () => string
  formId: string
  form: T
  defaults: T
}

export function useFormDraft<T extends Record<string, unknown>>(options: UseFormDraftOptions<T>) {
  const restored = ref(false)
  const storageKey = buildDraftKey(options.username(), options.routePath(), options.formId)

  // Restore draft immediately on setup if present in localStorage.
  if (typeof window !== 'undefined' && window.localStorage) {
    try {
      const raw = window.localStorage.getItem(storageKey)
      if (raw) {
        const parsed = JSON.parse(raw) as Record<string, unknown>
        if (parsed && typeof parsed === 'object') {
          const safe = stripSensitiveFields(parsed)
          if (hasMeaningfulContent(safe as Record<string, unknown>, options.defaults)) {
            for (const [key, val] of Object.entries(safe)) {
              if (key in options.form && val !== undefined) {
                ;(options.form as Record<string, unknown>)[key] = val
              }
            }
            restored.value = true
          }
        }
      }
    } catch {
      // Ignore malformed draft payloads.
    }
  }

  function saveDraft(): void {
    if (typeof window === 'undefined' || !window.localStorage) return
    const safe = stripSensitiveFields(options.form)
    try {
      if (!hasMeaningfulContent(safe as Record<string, unknown>, options.defaults)) {
        window.localStorage.removeItem(storageKey)
        return
      }
      window.localStorage.setItem(storageKey, JSON.stringify(safe))
    } catch {
      // Ignore storage quota errors in restricted browsers.
    }
  }

  function clearDraft(resetForm = false): void {
    restored.value = false
    if (typeof window !== 'undefined' && window.localStorage) {
      try {
        window.localStorage.removeItem(storageKey)
      } catch {
        // Ignore storage errors.
      }
    }
    if (resetForm) {
      for (const [key, val] of Object.entries(options.defaults)) {
        ;(options.form as Record<string, unknown>)[key] =
          val && typeof val === 'object' ? JSON.parse(JSON.stringify(val)) : val
      }
    }
  }

  watch(
    () => ({ ...options.form }),
    () => {
      saveDraft()
    },
    { deep: true },
  )

  return {
    storageKey,
    restored,
    saveDraft,
    clearDraft,
  }
}
