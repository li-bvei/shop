import { http, ApiError } from './http'

export interface Branch {
  id: string
  nameZh: string
  nameJa: string
  enableMorningSplit: boolean
  enableCashRegisterCount: boolean
  enableTaxInvoice: boolean
  enableReportNote: boolean
  monthlyRevenueTarget: number | null
  purchasingRatioAlertPct: number | null
}

interface BranchDto {
  id: string
  name_zh: string
  name_ja: string
  enable_morning_split?: boolean
  enable_cash_register_count?: boolean
  enable_tax_invoice?: boolean
  enable_report_note?: boolean
  monthly_revenue_target?: string | number | null
  purchasing_ratio_alert_pct?: string | number | null
}

function fromBranchDto(dto: BranchDto): Branch {
  return {
    id: dto.id,
    nameZh: dto.name_zh,
    nameJa: dto.name_ja,
    enableMorningSplit: dto.enable_morning_split ?? true,
    enableCashRegisterCount: dto.enable_cash_register_count ?? true,
    enableTaxInvoice: dto.enable_tax_invoice ?? true,
    enableReportNote: dto.enable_report_note ?? true,
    monthlyRevenueTarget: dto.monthly_revenue_target != null ? Number(dto.monthly_revenue_target) : null,
    purchasingRatioAlertPct: dto.purchasing_ratio_alert_pct != null ? Number(dto.purchasing_ratio_alert_pct) : null,
  }
}

export async function fetchBranches(): Promise<Branch[]> {
  const rows = await http.get<BranchDto[]>('/branches/')
  return rows.map(fromBranchDto)
}

export async function addBranch(nameZh: string, nameJa: string): Promise<Branch> {
  // Backend requires `id` to be a valid slug (ASCII letters/digits/-/_ only).
  // Store names are always Chinese/Japanese, so nothing from the name itself
  // can go into it — generate an opaque one instead.
  const dto = await http.post<BranchDto>('/branches/', { id: generateBranchId(), name_zh: nameZh, name_ja: nameJa })
  return fromBranchDto(dto)
}

function generateBranchId(): string {
  return `branch-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
}

export async function updateBranch(id: string, nameZh: string, nameJa: string): Promise<void> {
  await http.patch(`/branches/${id}/`, { name_zh: nameZh, name_ja: nameJa })
}

export async function updateBranchConfig(
  id: string,
  config: {
    enableMorningSplit?: boolean
    enableCashRegisterCount?: boolean
    enableTaxInvoice?: boolean
    enableReportNote?: boolean
    monthlyRevenueTarget?: number | null
    purchasingRatioAlertPct?: number | null
  },
): Promise<Branch> {
  const dto = await http.patch<BranchDto>(`/branches/${id}/`, {
    ...(config.enableMorningSplit !== undefined ? { enable_morning_split: config.enableMorningSplit } : {}),
    ...(config.enableCashRegisterCount !== undefined ? { enable_cash_register_count: config.enableCashRegisterCount } : {}),
    ...(config.enableTaxInvoice !== undefined ? { enable_tax_invoice: config.enableTaxInvoice } : {}),
    ...(config.enableReportNote !== undefined ? { enable_report_note: config.enableReportNote } : {}),
    ...(config.monthlyRevenueTarget !== undefined ? { monthly_revenue_target: config.monthlyRevenueTarget } : {}),
    ...(config.purchasingRatioAlertPct !== undefined ? { purchasing_ratio_alert_pct: config.purchasingRatioAlertPct } : {}),
  })
  return fromBranchDto(dto)
}

export async function deleteBranch(id: string): Promise<void> {
  try {
    await http.delete(`/branches/${id}/`)
  } catch (err) {
    if (err instanceof ApiError) {
      const msgs = err.messages()
      if (msgs.some((m) => m.includes('branch-has-accounts'))) throw new Error('branch-has-accounts')
      if (msgs.some((m) => m.includes('branch-has-data'))) throw new Error('branch-has-data')
    }
    throw err
  }
}

export interface PaymentMethodDef {
  id: number
  code: string
  branchId: string
  i18nKey: string
  customName?: string
  sortOrder: number
  protected: boolean
  /** 'previous_shortage' for the 昨日不足分 row: its daily-report amount is
   * never typed — the server fills it from the previous report's shortfall.
   * '' for an ordinary method. */
  autoSource: string
  /** Optional settlement commission rate in percent (0.00–100.00). */
  feeRate: number
  /** False once "deleted" — the row itself is kept (not hard-deleted) so
   * historical daily-report amounts filed under its id can still resolve
   * to a name in monthly/yearly reports instead of showing a bare number.
   * Callers that build an entry-form list (not a historical name lookup)
   * should filter this out themselves; fetchPaymentMethods intentionally
   * returns both active and inactive rows. */
  active: boolean
}

interface PaymentMethodDto {
  id: number
  code: string
  branch: string
  i18n_key: string
  custom_name: string
  sort_order: number
  protected: boolean
  active: boolean
  auto_source?: string
  fee_rate?: string | number
}

function fromPaymentMethodDto(dto: PaymentMethodDto): PaymentMethodDef {
  return {
    id: dto.id,
    code: dto.code,
    branchId: dto.branch,
    i18nKey: dto.i18n_key,
    customName: dto.custom_name,
    sortOrder: dto.sort_order,
    protected: dto.protected,
    autoSource: dto.auto_source ?? '',
    feeRate: Number(dto.fee_rate ?? 0),
    active: dto.active,
  }
}

export async function fetchPaymentMethods(branchId: string): Promise<PaymentMethodDef[]> {
  const rows = await http.get<PaymentMethodDto[]>(`/payment-methods/?branch=${encodeURIComponent(branchId)}`)
  return rows.map(fromPaymentMethodDto).sort((a, b) => a.sortOrder - b.sortOrder)
}

export async function renamePaymentMethod(id: number, name: string): Promise<void> {
  await http.patch(`/payment-methods/${id}/`, { custom_name: name })
}

export async function updatePaymentMethodFeeRate(id: number, feeRate: number): Promise<void> {
  await http.patch(`/payment-methods/${id}/`, { fee_rate: feeRate.toFixed(2) })
}

export async function deletePaymentMethod(id: number): Promise<void> {
  await http.delete(`/payment-methods/${id}/`)
}

export async function addPaymentMethod(branchId: string, name: string): Promise<PaymentMethodDef> {
  const existing = await fetchPaymentMethods(branchId)
  const maxSort = existing.reduce((max, m) => Math.max(max, m.sortOrder), 0)
  const dto = await http.post<PaymentMethodDto>('/payment-methods/', {
    branch: branchId,
    code: `custom-${Date.now()}`,
    custom_name: name,
    i18n_key: '',
    sort_order: maxSort + 1,
  })
  return fromPaymentMethodDto(dto)
}

/** Atomically rewrites the branch's full sort order from a dragged id list
 * — `orderedIds` must be exactly the branch's existing method ids, each
 * once (including the cash row, which is reorderable even though it can't
 * be renamed or deleted). */
export async function reorderPaymentMethods(branchId: string, orderedIds: number[]): Promise<PaymentMethodDef[]> {
  const rows = await http.post<PaymentMethodDto[]>('/payment-methods/reorder/', {
    branch: branchId, order: orderedIds,
  })
  return rows.map(fromPaymentMethodDto)
}

export interface ExpenseSuggestion {
  itemName: string
  lastAmount: number
  lastPurpose: string
  lastCategory?: string
  lastTaxRate?: string
  useCount: number
}

/**
 * Ranks item names this branch has used before by frequency + recency,
 * so the most relevant suggestion surfaces first while typing.
 */
export async function fetchExpenseSuggestions(branchId: string, keyword = ''): Promise<ExpenseSuggestion[]> {
  const params = new URLSearchParams({ branch: branchId, q: keyword })
  return http.get<ExpenseSuggestion[]>(`/daily-reports/expense_suggestions/?${params.toString()}`)
}
