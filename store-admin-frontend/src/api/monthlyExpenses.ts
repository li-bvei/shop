import { API_BASE, ApiError, acceptLanguageHeader, getAccessToken, http } from './http'
import type { ExpenseCategory, TaxRate } from '@/utils/accounting'

export interface MonthlyExpense {
  id: string
  branchId: string
  month: string // 'YYYY-MM'
  category: ExpenseCategory
  name: string
  amount: number
  taxRate: TaxRate
  isRecurring: boolean
  note: string
  updatedAt: string
}

interface MonthlyExpenseDto {
  id: number
  branch: string
  month: string
  category: ExpenseCategory
  name: string
  amount: string | number
  tax_rate: TaxRate
  is_recurring: boolean
  note: string
  updated_at: string
}

function fromDto(dto: MonthlyExpenseDto): MonthlyExpense {
  return {
    id: String(dto.id),
    branchId: dto.branch,
    month: dto.month,
    category: dto.category,
    name: dto.name,
    amount: Number(dto.amount),
    taxRate: dto.tax_rate,
    isRecurring: dto.is_recurring,
    note: dto.note,
    updatedAt: dto.updated_at,
  }
}

export async function fetchMonthlyExpenses(params: {
  month: string
  branchId?: string
}): Promise<MonthlyExpense[]> {
  const query = new URLSearchParams({ month: params.month })
  if (params.branchId) query.set('branch', params.branchId)
  const rows = await http.get<MonthlyExpenseDto[]>(`/monthly-expenses/?${query.toString()}`)
  return rows.map(fromDto)
}

export interface MonthlyExpenseWrite {
  branchId?: string
  month: string
  category: ExpenseCategory
  name: string
  amount: number
  taxRate: TaxRate
  isRecurring: boolean
  note?: string
}

export async function createMonthlyExpense(payload: MonthlyExpenseWrite): Promise<MonthlyExpense> {
  const dto = await http.post<MonthlyExpenseDto>('/monthly-expenses/', {
    ...(payload.branchId ? { branch: payload.branchId } : {}),
    month: payload.month,
    category: payload.category,
    name: payload.name,
    amount: payload.amount,
    tax_rate: payload.taxRate,
    is_recurring: payload.isRecurring,
    note: payload.note ?? '',
  })
  return fromDto(dto)
}

export async function updateMonthlyExpense(id: string, payload: Partial<MonthlyExpenseWrite>): Promise<MonthlyExpense> {
  const dto = await http.patch<MonthlyExpenseDto>(`/monthly-expenses/${id}/`, {
    ...(payload.month !== undefined ? { month: payload.month } : {}),
    ...(payload.category !== undefined ? { category: payload.category } : {}),
    ...(payload.name !== undefined ? { name: payload.name } : {}),
    ...(payload.amount !== undefined ? { amount: payload.amount } : {}),
    ...(payload.taxRate !== undefined ? { tax_rate: payload.taxRate } : {}),
    ...(payload.isRecurring !== undefined ? { is_recurring: payload.isRecurring } : {}),
    ...(payload.note !== undefined ? { note: payload.note } : {}),
  })
  return fromDto(dto)
}

export async function deleteMonthlyExpense(id: string): Promise<void> {
  await http.delete(`/monthly-expenses/${id}/`)
}

export async function copyPreviousMonthlyExpenses(month: string, branchId?: string): Promise<number> {
  const res = await http.post<{ copiedCount: number }>('/monthly-expenses/copy_previous/', {
    month,
    ...(branchId ? { branch: branchId } : {}),
  })
  return res.copiedCount
}

export type AccountingExportFormat = 'freee' | 'mf' | 'yayoi'
export type AccountingExportEncoding = 'utf8' | 'sjis'

export async function downloadAccountingCsv(params: {
  month: string
  branchId?: string
  format: AccountingExportFormat
  encoding: AccountingExportEncoding
}): Promise<{ lossyEncoding: boolean }> {
  const query = new URLSearchParams({
    month: params.month,
    software: params.format,
    encoding: params.encoding,
  })
  if (params.branchId) query.set('branch', params.branchId)

  const token = getAccessToken()
  const res = await fetch(`${API_BASE}/dashboard/accounting-export/?${query.toString()}`, {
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
  link.download = `journal_${params.format}_${params.month}.csv`
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
  return { lossyEncoding }
}
