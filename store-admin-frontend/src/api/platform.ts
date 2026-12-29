import { http, ApiError } from './http'

// Platform (super-admin) API — cross-tenant oversight, entitlements, accounts.

export interface PlatformOverviewOrg {
  id: number
  code: string
  name_zh: string
  name_ja: string
  active: boolean
  branch_count: number
  accounts: { total: number; active: number; inactive: number }
  features_enabled: number
  features_total: number
  disabled_features: string[]
  month_revenue: string
  month_revenue_delta_pct: number | null
  month_customers: number
  month_purchasing: string
  loyalty_customers: number
  active_campaigns: number
}

export interface PlatformOverview {
  month: string
  totals: {
    organizations: number
    branches: number
    accounts: number
    active_accounts: number
    month_revenue: string
    month_revenue_delta_pct: number | null
    month_customers: number
    month_purchasing: string
    loyalty_customers: number
    pending_registrations: number
  }
  organizations: PlatformOverviewOrg[]
}

export async function fetchPlatformOverview(): Promise<PlatformOverview> {
  return http.get<PlatformOverview>('/platform/overview/')
}

export interface OrgFeatureState {
  feature: string
  enabled: boolean
  name_zh: string
  name_ja: string
}

export interface PlatformOrg {
  id: number
  code: string
  nameZh: string
  nameJa: string
  businessType: string
  plan: string
  subscriptionStatus: string
  effectiveSubscriptionStatus: string
  expiresAt: string | null
  active: boolean
  branchCount: number
  features: OrgFeatureState[]
}

interface PlatformOrgDto {
  id: number
  code: string
  name_zh: string
  name_ja: string
  business_type?: string
  plan?: string
  subscription_status?: string
  effective_subscription_status?: string
  expires_at?: string | null
  active: boolean
  branch_count: number
  features: OrgFeatureState[]
}

function fromDto(d: PlatformOrgDto): PlatformOrg {
  return {
    id: d.id,
    code: d.code,
    nameZh: d.name_zh,
    nameJa: d.name_ja,
    businessType: d.business_type ?? '',
    plan: d.plan ?? 'starter',
    subscriptionStatus: d.subscription_status ?? 'active',
    effectiveSubscriptionStatus: d.effective_subscription_status ?? (d.active ? 'active' : 'suspended'),
    expiresAt: d.expires_at ?? null,
    active: d.active,
    branchCount: d.branch_count,
    features: d.features,
  }
}

export async function fetchPlatformOrganizations(): Promise<PlatformOrg[]> {
  const rows = await http.get<PlatformOrgDto[]>('/platform/organizations/')
  return rows.map(fromDto)
}

export async function setOrganizationFeature(
  orgId: number,
  feature: string,
  enabled: boolean,
): Promise<PlatformOrg> {
  return fromDto(
    await http.patch<PlatformOrgDto>(`/platform/organizations/${orgId}/features/`, { [feature]: enabled }),
  )
}

/** Onboards a brand-new tenant — organization, and optionally its first
 * branch and first admin account, all in one call (the UI form for what
 * `manage.py provision_organization` has always done from the shell). The
 * organization and branch codes are generated server-side. */
export async function createPlatformOrganization(payload: {
  nameZh: string
  nameJa: string
  branchNameZh?: string
  branchNameJa?: string
  adminAccount?: string
  adminPassword?: string
}): Promise<PlatformOrg> {
  return fromDto(await http.post<PlatformOrgDto>('/platform/organizations/', {
    name_zh: payload.nameZh, name_ja: payload.nameJa,
    branch_name_zh: payload.branchNameZh, branch_name_ja: payload.branchNameJa,
    admin_account: payload.adminAccount, admin_password: payload.adminPassword,
  }))
}

/** Rename a tenant, or suspend/reactivate it (`active`) — a suspended
 * tenant's accounts are rejected at login and on every request after. */
export async function updatePlatformOrganization(
  orgId: number,
  payload: {
    nameZh?: string
    nameJa?: string
    active?: boolean
    plan?: string
    subscriptionStatus?: string
    expiresAt?: string | null
  },
): Promise<PlatformOrg> {
  return fromDto(await http.patch<PlatformOrgDto>(`/platform/organizations/${orgId}/`, {
    ...(payload.nameZh !== undefined ? { name_zh: payload.nameZh } : {}),
    ...(payload.nameJa !== undefined ? { name_ja: payload.nameJa } : {}),
    ...(payload.active !== undefined ? { active: payload.active } : {}),
    ...(payload.plan !== undefined ? { plan: payload.plan } : {}),
    ...(payload.subscriptionStatus !== undefined ? { subscription_status: payload.subscriptionStatus } : {}),
    ...(payload.expiresAt !== undefined ? { expires_at: payload.expiresAt } : {}),
  }))
}

export interface PlatformBranch {
  id: string
  code: string
  nameZh: string
  nameJa: string
  accountCount: number
}

interface PlatformBranchDto {
  id: string
  code: string
  name_zh: string
  name_ja: string
  account_count: number
}

function fromBranchDto(d: PlatformBranchDto): PlatformBranch {
  return { id: d.id, code: d.code, nameZh: d.name_zh, nameJa: d.name_ja, accountCount: d.account_count }
}

export async function fetchPlatformBranches(orgId: number): Promise<PlatformBranch[]> {
  const rows = await http.get<PlatformBranchDto[]>(`/platform/organizations/${orgId}/branches/`)
  return rows.map(fromBranchDto)
}

/** The branch code is generated server-side. */
export async function createPlatformBranch(
  orgId: number,
  payload: { nameZh: string; nameJa: string },
): Promise<PlatformBranch> {
  return fromBranchDto(await http.post<PlatformBranchDto>(`/platform/organizations/${orgId}/branches/`, {
    name_zh: payload.nameZh, name_ja: payload.nameJa,
  }))
}

export async function updatePlatformBranch(
  branchId: string,
  payload: { nameZh?: string; nameJa?: string },
): Promise<PlatformBranch> {
  return fromBranchDto(await http.patch<PlatformBranchDto>(`/platform/branches/${branchId}/`, {
    ...(payload.nameZh !== undefined ? { name_zh: payload.nameZh } : {}),
    ...(payload.nameJa !== undefined ? { name_ja: payload.nameJa } : {}),
  }))
}

/** Rejects with an Error whose message is 'branch-has-accounts' (login
 * accounts still on it) or 'branch-has-data' (business records would be
 * cascade-deleted) — same guard as a tenant's own Settings screen. */
export async function deletePlatformBranch(branchId: string): Promise<void> {
  try {
    await http.delete(`/platform/branches/${branchId}/`)
  } catch (err) {
    if (err instanceof ApiError) {
      const msgs = err.messages()
      if (msgs.some((m) => m.includes('branch-has-accounts'))) throw new Error('branch-has-accounts')
      if (msgs.some((m) => m.includes('branch-has-data'))) throw new Error('branch-has-data')
    }
    throw err
  }
}

export interface PlatformUser {
  id: number
  account: string
  displayName: string
  role: 'admin' | 'branch' | 'staff' | 'accountant'
  branchId: string | null
  staffMemberId: string | null
  isActive: boolean
  isSuperuser: boolean
}

export async function fetchOrganizationUsers(orgId: number): Promise<PlatformUser[]> {
  return http.get<PlatformUser[]>(`/platform/organizations/${orgId}/users/`)
}

export async function createPlatformUser(orgId: number, payload: {
  account: string
  password: string
  displayName: string
  role: 'admin' | 'branch' | 'staff' | 'accountant'
  branchId?: string | null
  staffMemberId?: string | null
}): Promise<PlatformUser> {
  return http.post<PlatformUser>(`/platform/organizations/${orgId}/users/`, {
    account: payload.account, password: payload.password, display_name: payload.displayName,
    role: payload.role, branch_id: payload.branchId, staff_member_id: payload.staffMemberId,
  })
}

export async function updatePlatformUser(
  userId: number,
  payload: { displayName?: string; branchId?: string | null },
): Promise<PlatformUser> {
  return http.patch<PlatformUser>(`/platform/users/${userId}/`, {
    ...(payload.displayName !== undefined ? { display_name: payload.displayName } : {}),
    ...(payload.branchId !== undefined ? { branch_id: payload.branchId } : {}),
  })
}

export async function deletePlatformUser(userId: number): Promise<void> {
  await http.delete(`/platform/users/${userId}/`)
}

export async function resetPlatformUserPassword(userId: number, password: string): Promise<void> {
  await http.post(`/platform/users/${userId}/reset_password/`, { password })
}

export async function setPlatformUserActive(userId: number, isActive: boolean): Promise<PlatformUser> {
  return http.post<PlatformUser>(`/platform/users/${userId}/set_active/`, { is_active: isActive })
}

export type RegistrationStatus = 'pending' | 'approved' | 'rejected'

export interface PlatformRegistration {
  id: number
  status: RegistrationStatus
  storeNameZh: string
  storeNameJa: string
  branchNameZh: string
  branchNameJa: string
  businessType: string
  contactName: string
  contactPhone: string
  contactEmail: string
  note: string
  requestedAccount: string
  requestedFeatures: Record<string, boolean>
  locale: string
  reviewNote: string
  reviewedBy: string | null
  reviewedAt: string | null
  organizationId: number | null
  organizationCode: string | null
  createdAt: string
}

interface PlatformRegistrationDto {
  id: number
  status: RegistrationStatus
  store_name_zh: string
  store_name_ja: string
  branch_name_zh: string
  branch_name_ja: string
  business_type: string
  contact_name: string
  contact_phone: string
  contact_email: string
  note: string
  requested_account: string
  requested_features?: Record<string, boolean>
  locale: string
  review_note: string
  reviewed_by: string | null
  reviewed_at: string | null
  organization_id: number | null
  organization_code: string | null
  created_at: string
}

function fromRegistrationDto(d: PlatformRegistrationDto): PlatformRegistration {
  return {
    id: d.id,
    status: d.status,
    storeNameZh: d.store_name_zh,
    storeNameJa: d.store_name_ja,
    branchNameZh: d.branch_name_zh,
    branchNameJa: d.branch_name_ja,
    businessType: d.business_type,
    contactName: d.contact_name,
    contactPhone: d.contact_phone,
    contactEmail: d.contact_email,
    note: d.note,
    requestedAccount: d.requested_account,
    requestedFeatures: d.requested_features ?? {},
    locale: d.locale,
    reviewNote: d.review_note,
    reviewedBy: d.reviewed_by,
    reviewedAt: d.reviewed_at,
    organizationId: d.organization_id,
    organizationCode: d.organization_code,
    createdAt: d.created_at,
  }
}

export async function fetchPlatformRegistrations(
  status: RegistrationStatus | 'all' = 'all',
): Promise<{ pendingCount: number; results: PlatformRegistration[] }> {
  const qs = status && status !== 'all' ? `?status=${encodeURIComponent(status)}` : ''
  const data = await http.get<{ pending_count: number; results: PlatformRegistrationDto[] }>(
    `/platform/registrations/${qs}`,
  )
  return {
    pendingCount: data.pending_count,
    results: data.results.map(fromRegistrationDto),
  }
}

export async function approvePlatformRegistration(
  regId: number,
  payload: {
    features?: Record<string, boolean>
    reviewNote?: string
    nameZh?: string
    nameJa?: string
    branchNameZh?: string
    branchNameJa?: string
    plan?: string
    subscriptionStatus?: string
    expiresAt?: string | null
  } = {},
): Promise<{ registration: PlatformRegistration; organization: PlatformOrg }> {
  const data = await http.post<{ registration: PlatformRegistrationDto; organization: PlatformOrgDto }>(
    `/platform/registrations/${regId}/approve/`,
    {
      ...(payload.features !== undefined ? { features: payload.features } : {}),
      ...(payload.reviewNote !== undefined ? { review_note: payload.reviewNote } : {}),
      ...(payload.nameZh !== undefined ? { name_zh: payload.nameZh } : {}),
      ...(payload.nameJa !== undefined ? { name_ja: payload.nameJa } : {}),
      ...(payload.branchNameZh !== undefined ? { branch_name_zh: payload.branchNameZh } : {}),
      ...(payload.branchNameJa !== undefined ? { branch_name_ja: payload.branchNameJa } : {}),
      ...(payload.plan !== undefined ? { plan: payload.plan } : {}),
      ...(payload.subscriptionStatus !== undefined ? { subscription_status: payload.subscriptionStatus } : {}),
      ...(payload.expiresAt !== undefined ? { expires_at: payload.expiresAt } : {}),
    },
  )
  return {
    registration: fromRegistrationDto(data.registration),
    organization: fromDto(data.organization),
  }
}

export async function rejectPlatformRegistration(
  regId: number,
  reviewNote = '',
): Promise<PlatformRegistration> {
  const data = await http.post<PlatformRegistrationDto>(
    `/platform/registrations/${regId}/reject/`,
    { review_note: reviewNote },
  )
  return fromRegistrationDto(data)
}
