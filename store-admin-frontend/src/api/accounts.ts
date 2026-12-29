import { http, setTokens, ApiError } from './http'

export type AccountRole = 'admin' | 'branch' | 'staff' | 'accountant'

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
    const res = await http.post<{ access?: string; refresh?: string }>('/auth/change-password/', {
      old_password: oldPassword,
      new_password: newPassword,
    })
    if (res?.access && res?.refresh) {
      setTokens(res.access, res.refresh)
    }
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
  postalCode: string
  address: string
  phone: string
  invoiceNumber: string
  representative: string
  bankName: string
  bankNameFurigana: string
  branchName: string
  branchNameFurigana: string
  accountType: string
  accountNumber: string
  accountHolderFurigana: string
  stampUrl: string
  /** Whether an admin has set a report-unlock password (see api/reportLock.ts)
   * — the hash itself is never exposed to the client. */
  reportUnlockPasswordSet: boolean
  entitledFeatures: string[]
  hiddenFeatures: string[]
  plan: string
  subscriptionStatus: string
  expiresAt: string | null
}

interface OrganizationDto {
  code: string
  name_zh: string
  name_ja: string
  logo_url: string
  postal_code?: string
  address?: string
  phone?: string
  invoice_number?: string
  representative?: string
  bank_name?: string
  bank_name_furigana?: string
  branch_name?: string
  branch_name_furigana?: string
  account_type?: string
  account_number?: string
  account_holder_furigana?: string
  stamp_url?: string
  report_unlock_password_set: boolean
  entitled_features?: string[]
  hidden_features?: string[]
  plan?: string
  subscription_status?: string
  expires_at?: string | null
}

function fromOrgDto(d: OrganizationDto): OrganizationInfo {
  return {
    code: d.code,
    nameZh: d.name_zh,
    nameJa: d.name_ja,
    logoUrl: d.logo_url,
    postalCode: d.postal_code ?? '',
    address: d.address ?? '',
    phone: d.phone ?? '',
    invoiceNumber: d.invoice_number ?? '',
    representative: d.representative ?? '',
    bankName: d.bank_name ?? '',
    bankNameFurigana: d.bank_name_furigana ?? '',
    branchName: d.branch_name ?? '',
    branchNameFurigana: d.branch_name_furigana ?? '',
    accountType: d.account_type ?? '',
    accountNumber: d.account_number ?? '',
    accountHolderFurigana: d.account_holder_furigana ?? '',
    stampUrl: d.stamp_url ?? '',
    reportUnlockPasswordSet: d.report_unlock_password_set,
    entitledFeatures: d.entitled_features ?? [],
    hiddenFeatures: d.hidden_features ?? [],
    plan: d.plan ?? 'starter',
    subscriptionStatus: d.subscription_status ?? 'active',
    expiresAt: d.expires_at ?? null,
  }
}

export async function fetchOrganization(): Promise<OrganizationInfo> {
  return fromOrgDto(await http.get<OrganizationDto>('/organization/'))
}

export async function updateOrganization(patch: {
  nameZh?: string
  nameJa?: string
  logoUrl?: string
  postalCode?: string
  address?: string
  phone?: string
  invoiceNumber?: string
  representative?: string
  bankName?: string
  bankNameFurigana?: string
  branchName?: string
  branchNameFurigana?: string
  accountType?: string
  accountNumber?: string
  accountHolderFurigana?: string
  stampUrl?: string
  /** Empty string clears it (turns the report-lock feature back off). */
  reportUnlockPassword?: string
  hiddenFeatures?: string[]
}): Promise<OrganizationInfo> {
  return fromOrgDto(await http.patch<OrganizationDto>('/organization/', {
    ...(patch.nameZh !== undefined ? { name_zh: patch.nameZh } : {}),
    ...(patch.nameJa !== undefined ? { name_ja: patch.nameJa } : {}),
    ...(patch.logoUrl !== undefined ? { logo_url: patch.logoUrl } : {}),
    ...(patch.postalCode !== undefined ? { postal_code: patch.postalCode } : {}),
    ...(patch.address !== undefined ? { address: patch.address } : {}),
    ...(patch.phone !== undefined ? { phone: patch.phone } : {}),
    ...(patch.invoiceNumber !== undefined ? { invoice_number: patch.invoiceNumber } : {}),
    ...(patch.representative !== undefined ? { representative: patch.representative } : {}),
    ...(patch.bankName !== undefined ? { bank_name: patch.bankName } : {}),
    ...(patch.bankNameFurigana !== undefined ? { bank_name_furigana: patch.bankNameFurigana } : {}),
    ...(patch.branchName !== undefined ? { branch_name: patch.branchName } : {}),
    ...(patch.branchNameFurigana !== undefined ? { branch_name_furigana: patch.branchNameFurigana } : {}),
    ...(patch.accountType !== undefined ? { account_type: patch.accountType } : {}),
    ...(patch.accountNumber !== undefined ? { account_number: patch.accountNumber } : {}),
    ...(patch.accountHolderFurigana !== undefined ? { account_holder_furigana: patch.accountHolderFurigana } : {}),
    ...(patch.stampUrl !== undefined ? { stamp_url: patch.stampUrl } : {}),
    ...(patch.reportUnlockPassword !== undefined ? { report_unlock_password: patch.reportUnlockPassword } : {}),
    ...(patch.hiddenFeatures !== undefined ? { hidden_features: patch.hiddenFeatures } : {}),
  }))
}
