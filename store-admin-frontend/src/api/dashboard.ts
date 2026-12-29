import { http } from './http'

export interface DailyRevenuePoint {
  date: string
  revenue: number
}

export interface BranchRevenue {
  branchId: string
  revenue: number
}

export interface DashboardSummary {
  todayRevenue: number
  /** null when the day (or month) before has nothing to compare against */
  todayRevenueDeltaPct: number | null
  customerCount: number
  customerCountDelta: number
  avgSpend: number
  avgSpendDeltaPct: number | null
  monthlyPurchasing: number
  monthlyPurchasingDeltaPct: number | null
  revenueTrend: DailyRevenuePoint[]
  branchRevenueToday: BranchRevenue[]
}

export async function fetchDashboardSummary(branchId?: string): Promise<DashboardSummary> {
  const q = branchId ? `?branch=${encodeURIComponent(branchId)}` : ''
  return http.get<DashboardSummary>(`/dashboard/summary/${q}`)
}
