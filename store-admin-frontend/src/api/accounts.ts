import { http, ApiError } from './http'

export type AccountRole = 'admin' | 'branch' | 'staff'

export interface AccountRecord {
  id: number
  account: string
  displayName: string
  role: AccountRole
  branchId: string | null
  staffMemberId: string | null
  isActive: boolean
}

export async function fetchAccounts(): Promise<AccountRecord[]> {
  return http.get<AccountRecord[]>('/users/')
}

export interface CreateAccountPayload {
  account: string
  password: string
  displayName: string
  role: AccountRole
  branchId: string | null
  /** Required (and the source of branchId, which the server derives and
   * ignores from the client) when role is 'staff'. */
  staffMemberId?: string | null
}

export async function createAccount(payload: CreateAccountPayload): Promise<AccountRecord> {
  try {
    return await http.post<AccountRecord>('/users/', payload)
  } catch (err) {
    if (err instanceof ApiError && err.status === 400) {
      const msgs = err.messages()
      if (msgs.some((m) => m.includes('already has a login account'))) throw new Error('employee-already-has-account')
      // Only an error on the account name itself means "taken"; a weak
      // password (or anything else) is passed on so its real reason shows.
      const body = err.body as Record<string, unknown> | null
      if (body && typeof body === 'object' && 'account' in body) throw new Error('account-exists')
    }
    throw err
  }
}

export async function updateAccount(
  id: number,
  patch: { displayName: string; branchId: string | null },
): Promise<void> {
  await http.patch(`/users/${id}/`, patch)
}

export async function deleteAccount(id: number): Promise<void> {
  try {
    await http.delete(`/users/${id}/`)
  } catch (err) {
    if (err instanceof ApiError) {
      const msgs = err.messages()
      if (msgs.some((m) => m.includes('currently logged in'))) throw new Error('cannot-delete-self')
      if (msgs.some((m) => m.includes('at least one admin'))) throw new Error('cannot-delete-last-admin')
    }
    throw err
  }
}

/** Admin-only: overwrite any account's password without knowing the old one. */
export async function adminResetPassword(id: number, newPassword: string): Promise<void> {
  await http.post(`/users/${id}/reset_password/`, { password: newPassword })
}

/** Admin-only: enable / disable an account. A disabled account can't log in
 * and its live tokens stop working immediately. */
export async function setAccountActive(id: number, isActive: boolean): Promise<void> {
  try {
    await http.post(`/users/${id}/set_active/`, { is_active: isActive })
  } catch (err) {
    if (err instanceof ApiError) {
      const msgs = err.messages()
      if (msgs.some((m) => m.includes('currently logged in'))) throw new Error('cannot-disable-self')
      if (msgs.some((m) => m.includes('at least one active admin'))) throw new Error('cannot-disable-last-admin')
    }
    throw err
  }
}

/** Self-service: the currently logged-in account changes its own password. */
export async function changeOwnPassword(oldPassword: string, newPassword: string): Promise<void> {
  try {
    await http.post('/auth/change-password/', { old_password: oldPassword, new_password: newPassword })
  } catch (err) {
    if (err instanceof ApiError && err.status === 400) {
      const msgs = err.messages()
      if (msgs.some((m) => m.includes('invalid-old-password'))) throw new Error('invalid-old-password')
    }
    throw err
  }
}

export interface OrganizationInfo {
  code: string
  nameZh: string
  nameJa: string
  logoUrl: string
  /** Whether an admin has set a report-unlock password (see api/reportLock.ts)
   * — the hash itself is never exposed to the client. */
  reportUnlockPasswordSet: boolean
}

interface OrganizationDto {
  code: string
  name_zh: string
  name_ja: string
  logo_url: string
  report_unlock_password_set: boolean
}

function fromOrgDto(d: OrganizationDto): OrganizationInfo {
  return {
    code: d.code, nameZh: d.name_zh, nameJa: d.name_ja, logoUrl: d.logo_url,
    reportUnlockPasswordSet: d.report_unlock_password_set,
  }
}

export async function fetchOrganization(): Promise<OrganizationInfo> {
  return fromOrgDto(await http.get<OrganizationDto>('/organization/'))
}

export async function updateOrganization(patch: {
  nameZh?: string
  nameJa?: string
  logoUrl?: string
  /** Empty string clears it (turns the report-lock feature back off). */
  reportUnlockPassword?: string
}): Promise<OrganizationInfo> {
  return fromOrgDto(await http.patch<OrganizationDto>('/organization/', {
    ...(patch.nameZh !== undefined ? { name_zh: patch.nameZh } : {}),
    ...(patch.nameJa !== undefined ? { name_ja: patch.nameJa } : {}),
    ...(patch.logoUrl !== undefined ? { logo_url: patch.logoUrl } : {}),
    ...(patch.reportUnlockPassword !== undefined ? { report_unlock_password: patch.reportUnlockPassword } : {}),
  }))
}
