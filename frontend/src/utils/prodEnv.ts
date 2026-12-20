const PROD_ASCII_TOKENS = new Set(['prod', 'production', 'prd'])
const PROD_CN_NEGATED_PREFIXES = new Set(['非', '未', '不', '准', '预'])
const PROD_TAG_KEYS = ['env', 'environment', 'stage', 'tier'] as const

function containsProdChinese(text: string): boolean {
  let idx = text.indexOf('生产')
  while (idx !== -1) {
    const prev = idx > 0 ? text[idx - 1] : ''
    if (!PROD_CN_NEGATED_PREFIXES.has(prev)) {
      return true
    }
    idx = text.indexOf('生产', idx + 2)
  }
  return false
}

/**
 * Shared production-environment predicate (contract C1).
 * Matches standalone ASCII tokens prod/production/prd (case-insensitive)
 * and Chinese "生产" unless immediately preceded by 非/未/不/准/预.
 */
export function containsProdEnv(value: unknown): boolean {
  if (value === null || value === undefined) return false
  const text = String(value).trim()
  if (!text) return false

  const lower = text.toLowerCase()
  const tokens = lower.split(/[^a-z0-9]+/)
  for (const token of tokens) {
    if (token && PROD_ASCII_TOKENS.has(token)) {
      return true
    }
  }
  return containsProdChinese(text)
}

export interface ProdAssetCandidate {
  group_name?: string | null
  region?: string | null
  hostname?: string | null
  tags?: string[] | Record<string, unknown> | string | null
}

export function isProdAsset(asset: ProdAssetCandidate): boolean {
  if (containsProdEnv(asset.group_name) || containsProdEnv(asset.region) || containsProdEnv(asset.hostname)) {
    return true
  }
  const tags = asset.tags
  if (!tags) return false
  if (typeof tags === 'string') {
    return containsProdEnv(tags)
  }
  if (Array.isArray(tags)) {
    for (const item of tags) {
      if (item && typeof item === 'object' && !Array.isArray(item)) {
        const record = item as Record<string, unknown>
        if (PROD_TAG_KEYS.some((key) => containsProdEnv(record[key]))) {
          return true
        }
      } else if (containsProdEnv(item)) {
        return true
      }
    }
    return false
  }
  if (typeof tags === 'object') {
    for (const key of PROD_TAG_KEYS) {
      if (containsProdEnv(tags[key])) return true
    }
    return Object.values(tags).some((val) => containsProdEnv(val))
  }
  return false
}
