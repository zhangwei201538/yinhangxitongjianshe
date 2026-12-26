import type { Role, RoleRequirement, TriadRole, User } from '@/api/types'

export const VALID_ROLES: ReadonlySet<Role> = new Set<Role>([
  'viewer',
  'operator',
  'admin',
  'auditor',
  'sec_admin',
  'sys_admin',
])

export const VALID_TRIAD_ROLES: ReadonlySet<TriadRole> = new Set<TriadRole>([
  'sys_admin',
  'sec_admin',
  'auditor',
  'operator',
  'viewer',
])

const SYSTEM_ADMIN_ROLES: ReadonlySet<Role> = new Set<Role>(['admin', 'sys_admin'])
const AUDITOR_ROLES: ReadonlySet<Role> = new Set<Role>(['admin', 'sys_admin', 'sec_admin', 'auditor'])
const SECRET_VERIFIER_ROLES: ReadonlySet<Role> = new Set<Role>(['admin', 'sys_admin', 'sec_admin'])
const ACTIVE_SESSION_MANAGER_ROLES: ReadonlySet<Role> = new Set<Role>(['admin', 'sec_admin'])

const ROLE_LABELS: Record<Role, string> = {
  admin: '系统管理员',
  sys_admin: '系统管理员',
  sec_admin: '安全保密员',
  auditor: '安全审计员',
  operator: '运维操作员',
  viewer: '只读观察员',
}

export function normalizeRole(raw?: string | null): Role | null {
  const value = String(raw ?? '')
    .trim()
    .toLowerCase() as Role
  return VALID_ROLES.has(value) ? value : null
}

export function normalizeTriadRole(raw?: string | null): TriadRole | null {
  const value = String(raw ?? '')
    .trim()
    .toLowerCase() as TriadRole
  return VALID_TRIAD_ROLES.has(value) ? value : null
}

/**
 * Resolve the effective backend role for a user, failing closed (`null`) on unknown roles.
 * Honors backend triad roles carried in `user.role` directly (UserOut) as well as optional
 * read-only triad annotations on legacy `viewer` records.
 */
export function resolveEffectiveRole(user?: Pick<User, 'role' | 'triad_role'> | null): Role | null {
  if (!user) return null
  const primary = normalizeRole(user.role)
  if (!primary) return null
  if (primary === 'auditor' || primary === 'sec_admin' || primary === 'sys_admin' || primary === 'admin') {
    return primary
  }
  const explicitTriad = normalizeTriadRole(user.triad_role)
  if (primary === 'viewer' && (explicitTriad === 'auditor' || explicitTriad === 'sec_admin')) {
    return explicitTriad
  }
  return primary
}

export function resolveTriadRole(user?: Pick<User, 'role' | 'triad_role'> | null): TriadRole | null {
  const effective = resolveEffectiveRole(user)
  if (!effective) return null
  if (effective === 'admin') return 'sys_admin'
  return effective
}

/** Mirrors backend/core/security.py:role_at_least with fail-closed unknown role handling. */
export function roleAtLeast(
  user: Pick<User, 'role' | 'triad_role'> | null | undefined,
  minimum: RoleRequirement,
): boolean {
  const effective = resolveEffectiveRole(user)
  if (!effective) return false
  if (minimum === 'auditor') return AUDITOR_ROLES.has(effective)
  if (minimum === 'admin') return SYSTEM_ADMIN_ROLES.has(effective)
  if (minimum === 'operator') return effective === 'operator' || SYSTEM_ADMIN_ROLES.has(effective)
  if (minimum === 'viewer') return VALID_ROLES.has(effective)
  return false
}

export function canVerifySecretsForUser(user?: Pick<User, 'role' | 'triad_role'> | null): boolean {
  const effective = resolveEffectiveRole(user)
  return effective !== null && SECRET_VERIFIER_ROLES.has(effective)
}

/** Matches backend/api/pam.py:_require_session_kill_operator (admin | sec_admin). */
export function canManageActiveSessionsForUser(user?: Pick<User, 'role' | 'triad_role'> | null): boolean {
  const effective = resolveEffectiveRole(user)
  return effective !== null && ACTIVE_SESSION_MANAGER_ROLES.has(effective)
}

export function formatRoleLabel(user?: Pick<User, 'role' | 'triad_role'> | null): string {
  if (!user) return '未登录'
  const effective = resolveEffectiveRole(user)
  if (!effective) return '未知角色（未授权）'
  return ROLE_LABELS[effective]
}
