import { http } from './http'

export interface DailyTrendPoint {
  date: string
  revenue: number
  customers: number
  avgSpend: number
  purchasing: number
}

export interface PaymentMethodAmount {
  paymentMethodId: string
  amount: number
  feeRate: number
  estimatedFee: number
}

export interface ExpenseCategoryRow {
  category: string
  nameJa: string
  nameZh: string
  dailyAmount: number
  fixedAmount: number
  totalAmount: number
}

export interface TaxBreakdownRow {
  taxRate: string
  purchasing: number
  expenses: number
  fixedExpenses: number
  total: number
}

export interface SupplierRankingRow {
  supplierId: string
  supplierName: string
  amount: number
}

export interface WeekdayAverage {
  weekday: number
  nameZh: string
  nameJa: string
  averageRevenue: number | null
}

export interface BranchComparisonRow {
  branchId: string
  revenue: number
  previousRevenue: number
  deltaPct: number | null
}

export interface DailyDetailRow {
  date: string
  branchId: string
  revenue: number
  customers: number
  avgSpend: number
  editCount: number
}

export type InsightSeverity = 'info' | 'notice'

export interface Insight {
  rule: string
  severity: InsightSeverity
  /** Chinese wording from the server — shown only when the rule has no
   * translation here (see MonthlyAnalysisView's insightText). */
  message: string
  threshold: number | null
  value: number | null
  /** The pieces of the sentence (dates, amounts, ids), so it can be worded
   * in the viewer's language. Absent from older servers. */
  params?: Record<string, string | number>
}

export interface MonthlyAnalysis {
  month: string
  revenue: number
  previousRevenue: number
  revenueDeltaPct: number | null
  customers: number
  previousCustomers: number
  customersDeltaPct: number | null
  avgSpend: number
  previousAvgSpend: number
  avgSpendDeltaPct: number | null
  purchasing: number
  previousPurchasing: number
  purchasingDeltaPct: number | null
  expenses: number
  fixedExpenses: number
  previousFixedExpenses: number
  fixedExpensesDeltaPct: number | null
  wagesTotal: number | null
  estimatedPaymentFees: number
  estimatedOperatingProfitExclWages: number
  estimatedOperatingProfitInclWages: number | null
  tentativeOperatingGap: number
  daysWithReports: number
  dailyAverageRevenue: number
  highestRevenueDay: { date: string; revenue: number } | null
  lowestRevenueDay: { date: string; revenue: number } | null
  dailyTrend: DailyTrendPoint[]
  paymentMethodBreakdown: PaymentMethodAmount[]
  supplierRanking: SupplierRankingRow[]
  expenseByCategory: ExpenseCategoryRow[]
  taxBreakdown: TaxBreakdownRow[]
  weekdayAverages: WeekdayAverage[]
  branchComparison: BranchComparisonRow[] | null
  dailyDetail: DailyDetailRow[]
  insights: Insight[]
}

interface MonthlyAnalysisDto extends Omit<
  MonthlyAnalysis,
  'revenue' | 'previousRevenue' | 'avgSpend' | 'previousAvgSpend' | 'purchasing' | 'previousPurchasing' |
  'expenses' | 'fixedExpenses' | 'previousFixedExpenses' | 'fixedExpensesDeltaPct' | 'wagesTotal' | 'estimatedPaymentFees' |
  'estimatedOperatingProfitExclWages' | 'estimatedOperatingProfitInclWages' |
  'tentativeOperatingGap' | 'dailyAverageRevenue' | 'highestRevenueDay' |
  'lowestRevenueDay' | 'dailyTrend' | 'paymentMethodBreakdown' | 'supplierRanking' |
  'expenseByCategory' | 'taxBreakdown' | 'weekdayAverages' | 'branchComparison'
> {
  revenue: string
  previousRevenue: string
  avgSpend: string
  previousAvgSpend: string
  purchasing: string
  previousPurchasing: string
  expenses: string
  fixedExpenses?: string
  previousFixedExpenses?: string
  fixedExpensesDeltaPct?: number | null
  wagesTotal?: string
  estimatedPaymentFees?: string
  estimatedOperatingProfitExclWages?: string
  estimatedOperatingProfitInclWages?: string
  tentativeOperatingGap: string
  dailyAverageRevenue: string
  highestRevenueDay: { date: string; revenue: string } | null
  lowestRevenueDay: { date: string; revenue: string } | null
  dailyTrend: { date: string; revenue: string; customers: number; avgSpend: string; purchasing: string }[]
  paymentMethodBreakdown: { paymentMethodId: string; amount: string; feeRate?: string; estimatedFee?: string }[]
  supplierRanking: { supplierId: string; supplierName: string; amount: string }[]
  expenseByCategory?: { category: string; nameJa: string; nameZh: string; dailyAmount: string; fixedAmount: string; totalAmount: string }[]
  taxBreakdown?: { taxRate: string; purchasing: string; expenses: string; fixedExpenses: string; total: string }[]
  weekdayAverages: { weekday: number; nameZh: string; nameJa: string; averageRevenue: string | null }[]
  branchComparison: { branchId: string; revenue: string; previousRevenue: string; deltaPct: number | null }[] | null
}

function fromDto(dto: MonthlyAnalysisDto): MonthlyAnalysis {
  return {
    ...dto,
    revenue: Number(dto.revenue),
    previousRevenue: Number(dto.previousRevenue),
    avgSpend: Number(dto.avgSpend),
    previousAvgSpend: Number(dto.previousAvgSpend),
    purchasing: Number(dto.purchasing),
    previousPurchasing: Number(dto.previousPurchasing),
    expenses: Number(dto.expenses),
    fixedExpenses: Number(dto.fixedExpenses ?? 0),
    previousFixedExpenses: Number(dto.previousFixedExpenses ?? 0),
    fixedExpensesDeltaPct: dto.fixedExpensesDeltaPct ?? null,
    wagesTotal: dto.wagesTotal !== undefined && dto.wagesTotal !== null ? Number(dto.wagesTotal) : null,
    estimatedPaymentFees: Number(dto.estimatedPaymentFees ?? 0),
    estimatedOperatingProfitExclWages: Number(dto.estimatedOperatingProfitExclWages ?? dto.tentativeOperatingGap),
    estimatedOperatingProfitInclWages: dto.estimatedOperatingProfitInclWages !== undefined && dto.estimatedOperatingProfitInclWages !== null
      ? Number(dto.estimatedOperatingProfitInclWages)
      : null,
    tentativeOperatingGap: Number(dto.tentativeOperatingGap),
    dailyAverageRevenue: Number(dto.dailyAverageRevenue),
    highestRevenueDay: dto.highestRevenueDay
      ? { date: dto.highestRevenueDay.date, revenue: Number(dto.highestRevenueDay.revenue) }
      : null,
    lowestRevenueDay: dto.lowestRevenueDay
      ? { date: dto.lowestRevenueDay.date, revenue: Number(dto.lowestRevenueDay.revenue) }
      : null,
    dailyTrend: dto.dailyTrend.map((p) => ({
      date: p.date, revenue: Number(p.revenue), customers: p.customers,
      avgSpend: Number(p.avgSpend), purchasing: Number(p.purchasing),
    })),
    paymentMethodBreakdown: dto.paymentMethodBreakdown.map((p) => ({
      paymentMethodId: p.paymentMethodId,
      amount: Number(p.amount),
      feeRate: Number(p.feeRate ?? 0),
      estimatedFee: Number(p.estimatedFee ?? 0),
    })),
    supplierRanking: dto.supplierRanking.map((s) => ({
      supplierId: s.supplierId, supplierName: s.supplierName, amount: Number(s.amount),
    })),
    expenseByCategory: (dto.expenseByCategory ?? []).map((c) => ({
      category: c.category,
      nameJa: c.nameJa,
      nameZh: c.nameZh,
      dailyAmount: Number(c.dailyAmount),
      fixedAmount: Number(c.fixedAmount),
      totalAmount: Number(c.totalAmount),
    })),
    taxBreakdown: (dto.taxBreakdown ?? []).map((tb) => ({
      taxRate: tb.taxRate,
      purchasing: Number(tb.purchasing),
      expenses: Number(tb.expenses),
      fixedExpenses: Number(tb.fixedExpenses),
      total: Number(tb.total),
    })),
    weekdayAverages: dto.weekdayAverages.map((w) => ({
      weekday: w.weekday, nameZh: w.nameZh, nameJa: w.nameJa,
      averageRevenue: w.averageRevenue !== null ? Number(w.averageRevenue) : null,
    })),
    branchComparison: dto.branchComparison
      ? dto.branchComparison.map((b) => ({
          branchId: b.branchId, revenue: Number(b.revenue),
          previousRevenue: Number(b.previousRevenue), deltaPct: b.deltaPct,
        }))
      : null,
  }
}

export async function fetchMonthlyAnalysis(month: string, branchId?: string): Promise<MonthlyAnalysis> {
  const params = new URLSearchParams({ month })
  if (branchId) params.set('branch', branchId)
  const dto = await http.get<MonthlyAnalysisDto>(`/dashboard/monthly-analysis/?${params.toString()}`)
  return fromDto(dto)
}
