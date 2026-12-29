import { API_BASE, ApiError, acceptLanguageHeader, getAccessToken, http } from './http'
import type { AccountingExportEncoding, AccountingExportFormat } from './monthlyExpenses'

async function downloadAuthedFile(path: string, fallbackFilename: string): Promise<{ lossyEncoding: boolean }> {
  const token = getAccessToken()
  const res = await fetch(`${API_BASE}${path}`, {
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      'Accept-Language': acceptLanguageHeader(),
    },
  })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new ApiError(res.status, body)
  }
  const lossyEncoding = res.headers.get('X-Encoding-Lossy') === '1'
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = fallbackFilename
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
  return { lossyEncoding }
}

export interface MonthlyClosingItem {
  branchId: string
  month: string
  status: 'open' | 'closed'
  accountantNote: string
  closedBy: string | null
  closedAt: string | null
  reopenedBy: string | null
  reopenedAt: string | null
  reopenReason: string
}

export interface MonthlyClosingResponse {
  month: string
  allClosed: boolean
  anyClosed: boolean
  items: MonthlyClosingItem[]
}

export async function fetchMonthlyClosing(month: string, branchId?: string): Promise<MonthlyClosingResponse> {
  const q = new URLSearchParams({ month })
  if (branchId) q.set('branch', branchId)
  return http.get<MonthlyClosingResponse>(`/dashboard/monthly-closing/?${q.toString()}`)
}

export async function updateMonthlyClosing(payload: {
  month: string
  branchId?: string
  action: 'close' | 'reopen' | 'note'
  accountantNote?: string
  reason?: string
}): Promise<MonthlyClosingResponse> {
  return http.post<MonthlyClosingResponse>('/dashboard/monthly-closing/', {
    month: payload.month,
    ...(payload.branchId ? { branch: payload.branchId } : {}),
    action: payload.action,
    ...(payload.accountantNote !== undefined ? { accountant_note: payload.accountantNote } : {}),
    ...(payload.reason !== undefined ? { reason: payload.reason } : {}),
  })
}

export interface MonthlyChecklist {
  month: string
  closedBranchIds: string[]
  allClosed: boolean
  missingReportDatesCount: number
  missingReportDates: { date: string; branchIds: string[] }[]
  suppliersMissingInvoiceCount: number
  suppliersMissingInvoice: { supplierId: number; supplierName: string; amount: string }[]
  uncategorizedExpenseCount: number
  uncategorizedExpenseAmount: string
  cashDiscrepancyCount: number
  cashDiscrepancies: { date: string; branchId: string; difference: number }[]
  unpaidSuppliersCount: number
  unpaidSuppliersAmount: string
}

export async function fetchMonthlyChecklist(month: string, branchId?: string): Promise<MonthlyChecklist> {
  const q = new URLSearchParams({ month })
  if (branchId) q.set('branch', branchId)
  return http.get<MonthlyChecklist>(`/dashboard/monthly-checklist/?${q.toString()}`)
}

export async function downloadAccountantPackZip(params: {
  month: string
  branchId?: string
  format: AccountingExportFormat
  encoding: AccountingExportEncoding
}): Promise<void> {
  const q = new URLSearchParams({
    month: params.month,
    software: params.format,
    encoding: params.encoding,
  })
  if (params.branchId) q.set('branch', params.branchId)
  await downloadAuthedFile(
    `/dashboard/accountant-pack/?${q.toString()}`,
    `accountant_pack_${params.format}_${params.month}.zip`,
  )
}

export async function downloadTenantFullExportZip(): Promise<void> {
  await downloadAuthedFile('/dashboard/tenant-export/', 'store_full_backup.zip')
}

export async function downloadZenginkyoCsv(params: {
  month: string
  branchId?: string
  unpaidOnly?: boolean
  encoding?: 'sjis' | 'utf8'
}): Promise<{ lossyEncoding: boolean }> {
  const q = new URLSearchParams({ month: params.month })
  if (params.branchId) q.set('branch', params.branchId)
  if (params.unpaidOnly) q.set('unpaid_only', '1')
  if (params.encoding) q.set('encoding', params.encoding)
  return downloadAuthedFile(`/suppliers/zenginkyo/?${q.toString()}`, `transfer_list_${params.month}.csv`)
}

export interface DashboardRadar {
  yesterday: string
  missingYesterdayBranches: { id: string; nameZh: string; nameJa: string }[]
  unpaidSuppliersCount: number
  unpaidSuppliersAmount: number
  priceSpikes: {
    itemName: string
    supplierName: string
    date: string
    unitPrice: number
    priorUnitPrice: number
    deltaPct: number
  }[]
  lowStockCount: number
  pendingCorrectionsCount: number
  monthRevenue: number
  monthlyRevenueTarget: number | null
  revenueTargetPct: number | null
  purchasingRatioPct: number | null
  purchasingRatioAlertPct: number | null
  purchasingRatioExceeded: boolean
  overdueInvoicesCount?: number
  overdueInvoicesAmount?: number
}

export async function fetchDashboardRadar(branchId?: string): Promise<DashboardRadar> {
  const q = branchId ? `?branch=${encodeURIComponent(branchId)}` : ''
  const d = await http.get<Omit<DashboardRadar, 'unpaidSuppliersAmount' | 'monthRevenue' | 'monthlyRevenueTarget' | 'overdueInvoicesAmount'> & {
    unpaidSuppliersAmount: string
    monthRevenue: string
    monthlyRevenueTarget: string | null
    overdueInvoicesAmount?: string
  }>(`/dashboard/radar/${q}`)
  return {
    ...d,
    unpaidSuppliersAmount: Number(d.unpaidSuppliersAmount),
    monthRevenue: Number(d.monthRevenue),
    monthlyRevenueTarget: d.monthlyRevenueTarget !== null ? Number(d.monthlyRevenueTarget) : null,
    overdueInvoicesAmount: d.overdueInvoicesAmount !== undefined ? Number(d.overdueInvoicesAmount) : 0,
  }
}

export interface OnboardingStatus {
  completed: number
  total: number
  allDone: boolean
  steps: { key: string; done: boolean; route: string }[]
}

export async function fetchOnboardingStatus(): Promise<OnboardingStatus> {
  return http.get<OnboardingStatus>('/dashboard/onboarding-status/')
}

export interface AuditLogEntry {
  id: number
  actor: string
  action: string
  target_type: string
  target_id: string
  summary: string
  metadata: Record<string, unknown>
  created_at: string
}

export async function fetchAuditLogs(actionFilter = ''): Promise<AuditLogEntry[]> {
  const q = actionFilter ? `?action=${encodeURIComponent(actionFilter)}` : ''
  return http.get<AuditLogEntry[]>(`/audit-logs/${q}`)
}

export interface BulkImportPreview {
  readyCount: number
  skippedDuplicates: number
  errors: { row: number; error: string }[]
}

export async function bulkImportSuppliers(
  rows: Record<string, unknown>[],
  confirm: boolean,
): Promise<BulkImportPreview | { importedCount: number }> {
  return http.post('/suppliers/bulk_import/', { rows, confirm })
}

export async function bulkImportProducts(
  rows: Record<string, unknown>[],
  confirm: boolean,
): Promise<BulkImportPreview | { importedCount: number }> {
  return http.post('/products/bulk_import/', { rows, confirm })
}
