import { http } from './http'
import type {
  PaymentMethodAmount, SupplierRankingRow, BranchComparisonRow, Insight,
  ExpenseCategoryRow, TaxBreakdownRow,
} from './monthlyAnalysis'

export interface MonthlyTrendPoint {
  month: string
  revenue: number
  customers: number
  avgSpend: number
  purchasing: number
}

export interface MonthlyDetailRow {
  month: string
  revenue: number
  customers: number
  avgSpend: number
  editCount: number
}

// Field names deliberately mirror MonthlyAnalysis wherever the concept is
// unchanged (see build_yearly_analysis's docstring) so the view layer can
// share one rendering path for both granularities.
export interface YearlyAnalysis {
  year: string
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
  monthlyTrend: MonthlyTrendPoint[]
  paymentMethodBreakdown: PaymentMethodAmount[]
  supplierRanking: SupplierRankingRow[]
  expenseByCategory: ExpenseCategoryRow[]
  taxBreakdown: TaxBreakdownRow[]
  branchComparison: BranchComparisonRow[] | null
  monthlyDetail: MonthlyDetailRow[]
  insights: Insight[]
}

interface YearlyAnalysisDto extends Omit<
  YearlyAnalysis,
  'revenue' | 'previousRevenue' | 'avgSpend' | 'previousAvgSpend' | 'purchasing' | 'previousPurchasing' |
  'expenses' | 'fixedExpenses' | 'previousFixedExpenses' | 'fixedExpensesDeltaPct' | 'wagesTotal' | 'estimatedPaymentFees' |
  'estimatedOperatingProfitExclWages' | 'estimatedOperatingProfitInclWages' |
  'tentativeOperatingGap' | 'dailyAverageRevenue' | 'highestRevenueDay' |
  'lowestRevenueDay' | 'monthlyTrend' | 'paymentMethodBreakdown' | 'supplierRanking' |
  'expenseByCategory' | 'taxBreakdown' | 'branchComparison' | 'monthlyDetail'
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
  monthlyTrend: { month: string; revenue: string; customers: number; avgSpend: string; purchasing: string }[]
  paymentMethodBreakdown: { paymentMethodId: string; amount: string; feeRate?: string; estimatedFee?: string }[]
  supplierRanking: { supplierId: string; supplierName: string; amount: string }[]
  expenseByCategory?: { category: string; nameJa: string; nameZh: string; dailyAmount: string; fixedAmount: string; totalAmount: string }[]
  taxBreakdown?: { taxRate: string; purchasing: string; expenses: string; fixedExpenses: string; total: string }[]
  branchComparison: { branchId: string; revenue: string; previousRevenue: string; deltaPct: number | null }[] | null
  monthlyDetail: { month: string; revenue: string; customers: number; avgSpend: string; editCount: number }[]
}

function fromDto(dto: YearlyAnalysisDto): YearlyAnalysis {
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
    monthlyTrend: dto.monthlyTrend.map((p) => ({
      month: p.month, revenue: Number(p.revenue), customers: p.customers,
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
    branchComparison: dto.branchComparison
      ? dto.branchComparison.map((b) => ({
          branchId: b.branchId, revenue: Number(b.revenue),
          previousRevenue: Number(b.previousRevenue), deltaPct: b.deltaPct,
        }))
      : null,
    monthlyDetail: dto.monthlyDetail.map((m) => ({
      month: m.month, revenue: Number(m.revenue), customers: m.customers,
      avgSpend: Number(m.avgSpend), editCount: m.editCount,
    })),
  }
}

export async function fetchYearlyAnalysis(year: string, branchId?: string): Promise<YearlyAnalysis> {
  const params = new URLSearchParams({ year })
  if (branchId) params.set('branch', branchId)
  const dto = await http.get<YearlyAnalysisDto>(`/dashboard/yearly-analysis/?${params.toString()}`)
  return fromDto(dto)
}
