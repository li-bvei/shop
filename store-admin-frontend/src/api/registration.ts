import { API_BASE, ApiError, acceptLanguageHeader } from './http'

export type BusinessType = 'restaurant' | 'retail' | 'service' | 'other'

export interface StoreRegistrationPayload {
  storeNameZh: string
  storeNameJa: string
  branchNameZh?: string
  branchNameJa?: string
  businessType: BusinessType
  contactName: string
  contactPhone?: string
  contactEmail?: string
  requestedAccount: string
  password: string
  requestedFeatures?: Record<string, boolean>
  locale: 'zh' | 'ja'
  note?: string
}

export interface StoreRegistrationResult {
  id: number
  status: 'pending'
  requestedAccount: string
  storeNameZh: string
  storeNameJa: string
}

/** Public self-service shop registration — intentionally sends no Authorization
 * header so it works cleanly regardless of any active session in another tab. */
export async function submitStoreRegistration(
  payload: StoreRegistrationPayload,
): Promise<StoreRegistrationResult> {
  const res = await fetch(`${API_BASE}/public/register/`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Accept-Language': acceptLanguageHeader(),
    },
    body: JSON.stringify({
      store_name_zh: payload.storeNameZh,
      store_name_ja: payload.storeNameJa,
      branch_name_zh: payload.branchNameZh ?? '',
      branch_name_ja: payload.branchNameJa ?? '',
      business_type: payload.businessType,
      contact_name: payload.contactName,
      contact_phone: payload.contactPhone ?? '',
      contact_email: payload.contactEmail ?? '',
      requested_account: payload.requestedAccount,
      password: payload.password,
      ...(payload.requestedFeatures ? { requested_features: payload.requestedFeatures } : {}),
      locale: payload.locale,
      note: payload.note ?? '',
    }),
  })

  if (!res.ok) {
    const body: unknown = await res.json().catch(() => ({}))
    throw new ApiError(res.status, body)
  }

  const d = await res.json()
  return {
    id: d.id,
    status: d.status,
    requestedAccount: d.requested_account,
    storeNameZh: d.store_name_zh,
    storeNameJa: d.store_name_ja,
  }
}
