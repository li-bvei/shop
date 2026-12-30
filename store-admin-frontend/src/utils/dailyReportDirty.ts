/**
 * Canonical snapshot serializer for DailyReport unsaved-changes detection.
 *
 * Raw `JSON.stringify(reportForm)` falsely marks an untouched report as dirty
 * whenever child forms (`DailyReportForm` / `DailyReportMobileForm`) finish
 * their async `fetchPaymentMethods()` after `fillReport()` and backfill `null`
 * keys into `paymentAmounts`, or when missing vs `null` denomination keys or
 * optional expense fields (`category`, `taxRate`) differ in representation.
 */

export interface DailyReportDirtyShape {
  personInCharge?: string
  totalRevenue?: number | null
  totalCustomers?: number | null
  groupCount?: number | null
  morningRevenue?: number | null
  morningCustomers?: number | null
  morningGroupCount?: number | null
  paymentAmounts?: Record<string, number | null | undefined>
  expenses?: {
    itemName?: string
    amount?: number | null
    purpose?: string
    category?: string
    taxRate?: string
  }[]
  cashRegisterCounts?: Record<string, number | null | undefined>
  cashRegisterFloat?: Record<string, number | null | undefined>
  note?: string
}

const REGISTER_DENOMS = ['10000', '5000', '1000', '500', '100', '50', '10', '5', '1'] as const
const FLOAT_DENOMS = ['500', '100', '50', '10', '5'] as const

function normNum(value: number | null | undefined): number | null {
  return value == null || Number.isNaN(value) ? null : value
}

export function dailyReportSnapshotKey(data: DailyReportDirtyShape): string {
  // Ignore null/undefined entries in paymentAmounts and sort keys so adding
  // empty payment method slots (or key order differences) never flips dirty.
  const paymentEntries = Object.entries(data.paymentAmounts ?? {})
    .map(([k, v]) => [k, normNum(v)] as const)
    .filter(([, v]) => v !== null)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))

  const cashRegisterCounts = REGISTER_DENOMS.map((d) => [d, normNum(data.cashRegisterCounts?.[d])])
  const cashRegisterFloat = FLOAT_DENOMS.map((d) => [d, normNum(data.cashRegisterFloat?.[d])])

  const expenses = (data.expenses ?? []).map((row) => ({
    itemName: row.itemName ?? '',
    amount: normNum(row.amount),
    purpose: row.purpose ?? '',
    category: row.category ?? '',
    taxRate: row.taxRate ?? '',
  }))

  return JSON.stringify({
    personInCharge: data.personInCharge ?? '',
    totalRevenue: normNum(data.totalRevenue),
    totalCustomers: normNum(data.totalCustomers),
    groupCount: normNum(data.groupCount),
    morningRevenue: normNum(data.morningRevenue),
    morningCustomers: normNum(data.morningCustomers),
    morningGroupCount: normNum(data.morningGroupCount),
    paymentAmounts: paymentEntries,
    expenses,
    cashRegisterCounts,
    cashRegisterFloat,
    note: data.note ?? '',
  })
}
