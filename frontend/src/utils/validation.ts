export function isNonEmpty(value: string): boolean {
  return value.trim().length > 0
}

export function isValidUsername(value: string): boolean {
  return /^[A-Za-z0-9_.-]{3,64}$/.test(value)
}

export function isValidPort(value: unknown): boolean {
  const parsed = Number(value)
  return Number.isInteger(parsed) && parsed >= 1 && parsed <= 65535
}

export function isValidIpv4(value: string): boolean {
  const parts = value.split('.')
  if (parts.length !== 4) return false
  return parts.every((part) => /^\d{1,3}$/.test(part) && Number(part) >= 0 && Number(part) <= 255)
}

export function isValidIpv6(value: string): boolean {
  if (!value.includes(':')) return false
  try {
    // WHATWG URL rejects malformed IPv6 literals.
    const parsed = new URL(`http://[${value}]`)
    return parsed.hostname.startsWith('[')
  } catch {
    return false
  }
}

export function isValidHostname(value: string): boolean {
  if (!value || value.length > 253) return false
  const labels = value.replace(/\.$/, '').split('.')
  if (labels.length === 0) return false
  return labels.every(
    (label) =>
      label.length >= 1 &&
      label.length <= 63 &&
      /^[A-Za-z0-9_](?:[A-Za-z0-9_-]*[A-Za-z0-9_])?$/.test(label),
  )
}

export function isValidIpOrHostname(value: string): boolean {
  const trimmed = value.trim()
  return isValidIpv4(trimmed) || isValidIpv6(trimmed) || isValidHostname(trimmed)
}

export function isValidEmail(value: string): boolean {
  if (!value) return false
  return /^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$/.test(value) && value.length <= 254
}

export function isValidHttpUrl(value: string): boolean {
  try {
    const parsed = new URL(value)
    return parsed.protocol === 'http:' || parsed.protocol === 'https:'
  } catch {
    return false
  }
}

/**
 * Mirrors the backend policy in `backend/api/users.py::_check_password_policy`:
 * >= 8 chars, not all digits/letters (needs letters + digit/symbol), and must not contain the username.
 */
export function validatePassword(password: string, username = ''): string | null {
  if (password.length < 8) return '密码长度至少 8 位'
  if (username && username.trim() && password.toLowerCase().includes(username.toLowerCase())) {
    return '密码不能包含用户名'
  }
  if (/^\d+$/.test(password) || /^[A-Za-z]+$/.test(password)) return '密码需同时包含字母与数字/符号'
  return null
}

export function isValidTagList(value: string): boolean {
  return value.split(',').every((tag) => tag.trim().length <= 64)
}
