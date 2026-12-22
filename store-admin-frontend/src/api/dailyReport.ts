import { http } from './http'
import {
  CASH_REGISTER_FLOAT_DENOMINATIONS,
  createEmptyCashRegisterCounts,
  createEmptyCashRegisterFloat,
  normalizeDailyReportFormData,
  type DailyReportFormData,
} from '@/components/DailyReportForm.vue'

export interface DailyReportSeed extends DailyReportFormData {
  /** Only set on fetchPreviousDailyReport results (the date it was found for). */
  date?: string
  /** null when no report has ever been saved for this branch+date yet. */
  id: number | null
  /** null alongside id === null. Used to detect whether the server's copy
   * changed underneath an offline-saved draft before syncing it back —
   * see utils/dailyReportDraft.ts. */
  updatedAt: string | null
  /** 本日の現金残高 as the server computed it (cash − expenses); negative means
   * the day ended short, which the next day starts out carrying as 昨日不足分. */
  cashRemaining: number
}

const EMPTY_SEED: DailyReportFormData & { id: null; updatedAt: null; cashRemaining: number } = {
  ...normalizeDailyReportFormData({
    cashRegisterCounts: createEmptyCashRegisterCounts(),
    cashRegisterFloat: createEmptyCashRegisterFloat(),
  }),
  id: null,
  updatedAt: null,
  cashRemaining: 0,
}

interface DailyReportDto {
  id: number
  branch: string
  date: string
  person_in_charge: number | null
  total_revenue: string | number
  total_customers: number
  group_count: number
  morning_revenue: string | number
  morning_customers: number
  morning_group_count: number
  payment_amounts: Record<string, number>
  expenses: DailyReportFormData['expenses']
  cash_register_counts?: Record<string, number>
  cash_register_float?: Record<string, number>
  cash_remaining?: string | number
  updated_at: string
}

function fromDto(dto: DailyReportDto): DailyReportSeed {
  return {
    id: dto.id,
    updatedAt: dto.updated_at,
    cashRemaining: Number(dto.cash_remaining ?? 0),
    ...normalizeDailyReportFormData({
      personInCharge: dto.person_in_charge != null ? String(dto.person_in_charge) : '',
      totalRevenue: Number(dto.total_revenue),
      totalCustomers: dto.total_customers,
      groupCount: dto.group_count,
      morningRevenue: Number(dto.morning_revenue),
      morningCustomers: dto.morning_customers,
      morningGroupCount: dto.morning_group_count,
      paymentAmounts: dto.payment_amounts,
      expenses: dto.expenses,
      cashRegisterCounts: dto.cash_register_counts,
      cashRegisterFloat: dto.cash_register_float,
    }),
  }
}

function numericOrZero(value: number | null) {
  return value ?? 0
}

/** A cleared el-input[type=number] under v-model.number holds '' (not null),
 * which the API rejects as an invalid count — treat anything that isn't a
 * non-negative number as 0 and drop fractions. */
function countOrZero(value: unknown) {
  const n = Number(value)
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0
}

function toDto(branchId: string, date: string, data: DailyReportFormData) {
  return {
    date,
    // Branch-role accounts omit this on create — BranchScopedQuerysetMixin
    // fills it in server-side; on update it's implied by the row's own id.
    ...(branchId ? { branch: branchId } : {}),
    person_in_charge: data.personInCharge ? Number(data.personInCharge) : null,
    total_revenue: numericOrZero(data.totalRevenue),
    total_customers: numericOrZero(data.totalCustomers),
    group_count: numericOrZero(data.groupCount),
    morning_revenue: numericOrZero(data.morningRevenue),
    morning_customers: numericOrZero(data.morningCustomers),
    morning_group_count: numericOrZero(data.morningGroupCount),
    payment_amounts: Object.fromEntries(
      Object.entries(data.paymentAmounts).map(([key, value]) => [key, numericOrZero(value)]),
    ),
    expenses: data.expenses.map((expense) => ({ ...expense, amount: numericOrZero(expense.amount) })),
    cash_register_counts: Object.fromEntries(
      Object.entries({ ...createEmptyCashRegisterCounts(), ...data.cashRegisterCounts })
        .map(([key, value]) => [key, countOrZero(value)]),
    ),
    // Left out entirely when the data carries no float at all (e.g. an
    // offline draft saved before the float existed) so the server keeps the
    // float it has instead of having it reset to zeros.
    ...(data.cashRegisterFloat
      ? {
        cash_register_float: Object.fromEntries(
          CASH_REGISTER_FLOAT_DENOMINATIONS.map((d) => [String(d), countOrZero(data.cashRegisterFloat[String(d)])]),
        ),
      }
      : {}),
  }
}

export async function fetchDailyReport(branchId: string, date: string): Promise<DailyReportSeed> {
  const params = new URLSearchParams({ branch: branchId, date })
  const rows = await http.get<DailyReportDto[]>(`/daily-reports/?${params.toString()}`)
  return rows[0] ? fromDto(rows[0]) : { ...EMPTY_SEED }
}

/** The most recent report strictly before `date` for the branch, or null.
 * A new day's report starts from this one's cash-register float, and the
 * screen/PDF derive the carried-over difference from it. */
export async function fetchPreviousDailyReport(branchId: string, date: string): Promise<DailyReportSeed | null> {
  const params = new URLSearchParams({ branch: branchId, date })
  const rows = await http.get<DailyReportDto[]>(`/daily-reports/previous/?${params.toString()}`)
  return rows[0] ? { ...fromDto(rows[0]), date: rows[0].date } : null
}

/** Upserts the branch+date's live report; returns its id (new or existing).
 * `unlockToken` is required when writing a date the server considers
 * locked (see api/reportLock.ts) — passed through untouched, so a write
 * that doesn't need it just omits it. */
export async function saveDailyReport(
  id: number | null,
  branchId: string,
  date: string,
  data: DailyReportFormData,
  unlockToken?: string,
): Promise<number> {
  const headers = unlockToken ? { 'X-Report-Unlock-Token': unlockToken } : undefined
  if (id) {
    // The row's date/branch never change on update: sending them would let
    // a stale id (from the day shown before a date switch) move that report
    // onto the new date.
    const { date: _date, branch: _branch, ...changes } = { branch: undefined, ...toDto(branchId, date, data) }
    await http.patch(`/daily-reports/${id}/`, changes, headers)
    return id
  }
  const created = await http.post<DailyReportDto>('/daily-reports/', toDto(branchId, date, data), headers)
  return created.id
}

export interface DailyReportHistoryEntry {
  id: string
  branchId: string
  date: string
  savedAt: string
  editedBy: string
  personInCharge: string
  totalRevenue: number
  cashRemaining: number
  data: DailyReportFormData
  /** True for a snapshot saved before reports carried their own float — its
   * `data.cashRegisterFloat` is just zeros, not a recorded value. */
  legacyFloat: boolean
}

interface HistoryDto {
  id: number
  branch: string
  date: string
  saved_at: string
  edited_by_name: string
  person_in_charge: number | null
  total_revenue: string | number
  cash_remaining: string | number
  data: DailyReportFormData
}

function fromHistoryDto(dto: HistoryDto): DailyReportHistoryEntry {
  return {
    id: String(dto.id),
    branchId: dto.branch,
    date: dto.date,
    savedAt: dto.saved_at,
    editedBy: dto.edited_by_name,
    personInCharge: dto.person_in_charge != null ? String(dto.person_in_charge) : '',
    totalRevenue: Number(dto.total_revenue),
    cashRemaining: Number(dto.cash_remaining),
    data: normalizeDailyReportFormData(dto.data),
    legacyFloat: !dto.data?.cashRegisterFloat,
  }
}

export async function fetchDailyReportHistory(branchId: string, date: string): Promise<DailyReportHistoryEntry[]> {
  const params = new URLSearchParams({ branch: branchId, date })
  const rows = await http.get<HistoryDto[]>(`/daily-report-history/?${params.toString()}`)
  return rows.map(fromHistoryDto).sort((a, b) => (a.savedAt < b.savedAt ? 1 : -1))
}

export interface SaveHistorySnapshotPayload {
  branchId: string
  date: string
  cashRemaining: number
  data: DailyReportFormData
}

/** Append-only — edited_by/saved_at are always set server-side from the
 * authenticated request, never trusted from the client. */
export async function saveDailyReportHistorySnapshot(payload: SaveHistorySnapshotPayload): Promise<void> {
  await http.post('/daily-report-history/', {
    ...(payload.branchId ? { branch: payload.branchId } : {}),
    date: payload.date,
    person_in_charge: payload.data.personInCharge ? Number(payload.data.personInCharge) : null,
    // 売上 is still blank on an in-progress day (null) — the column is NOT
    // NULL, and a 400 here made a save that had already succeeded look failed.
    total_revenue: payload.data.totalRevenue ?? 0,
    cash_remaining: payload.cashRemaining,
    data: payload.data,
  })
}
