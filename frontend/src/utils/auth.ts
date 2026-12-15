/** Return a safe same-origin path for post-login navigation. */
export function safeNextPath(raw: unknown, fallback = '/dashboard'): string {
  if (typeof raw !== 'string') return fallback
  const value = raw.trim()
  if (!value || value.length > 512 || !value.startsWith('/') || value.startsWith('//')) return fallback
  if (/[\\\r\n]/.test(value)) return fallback
  return value
}
