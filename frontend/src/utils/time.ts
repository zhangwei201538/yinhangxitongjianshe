function pad(value: number): string {
  return String(value).padStart(2, '0')
}

/** Backend datetimes are naive UTC ISO strings; add `Z` unless an offset is present. */
export function normalizeIso(iso: string): string {
  if (/[zZ]$|[+-]\d{2}:?\d{2}$/.test(iso)) return iso
  return `${iso}Z`
}

/** Format a UTC ISO timestamp in the browser's local timezone. */
export function fmtTime(iso?: string | null): string {
  if (!iso) return '-'
  const date = new Date(normalizeIso(String(iso)))
  if (Number.isNaN(date.getTime())) return String(iso)
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(
    date.getMinutes(),
  )}:${pad(date.getSeconds())}`
}

/** HH:MM:SS in local time, for chart axes. Accepts ISO timestamps or legacy HH:MM:SS. */
export function fmtTimeShort(iso?: string | null): string {
  if (!iso) return ''
  const raw = String(iso)
  if (/^\d{2}:\d{2}:\d{2}$/.test(raw)) return raw
  const date = new Date(normalizeIso(raw))
  if (Number.isNaN(date.getTime())) return raw
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

export function fmtClock(date = new Date()): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(
    date.getMinutes(),
  )}:${pad(date.getSeconds())}`
}

let cachedZoneLabel = ''

export function timeZoneLabel(): string {
  if (cachedZoneLabel) return cachedZoneLabel
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
    const parts = new Intl.DateTimeFormat('zh-CN', { timeZone: zone, timeZoneName: 'short' }).formatToParts(new Date())
    const short = parts.find((part) => part.type === 'timeZoneName')?.value
    cachedZoneLabel = short ? `${zone} (${short})` : zone
  } catch {
    cachedZoneLabel = '本地时区'
  }
  return cachedZoneLabel
}

export function localTimeColumnLabel(): string {
  return `时间 (${timeZoneLabel()})`
}
