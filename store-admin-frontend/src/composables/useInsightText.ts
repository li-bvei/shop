import { useI18n } from 'vue-i18n'
import type { Insight, InsightBranch, PeriodComparison } from '@/api/monthlyAnalysis'
import { useBranchStore } from '@/stores/branches'
import { branchDisplayName, formatCurrency, formatMonthKanji, formatNumber, formatSignedCurrency } from '@/utils/format'

export interface InsightText {
  title: string
  detail: string
  /** The memo a manager left on that day's report, when there is one. */
  note: string
}

const BRANCHES_LISTED = 6

/** Words the server's findings (dashboard/highlights.py) in the viewer's
 * language: a short conclusion, and the numbers behind it. The server only
 * sends rule names and `params`, so the page, the PDF and the workbook all
 * read the same sentence from here. */
export function useInsightText() {
  const { t, te, locale } = useI18n()
  const branchStore = useBranchStore()

  function branchName(id: string, fallback = id) {
    return branchDisplayName(branchStore.list.find((b) => b.id === id), locale.value, fallback)
  }

  /** Python's Monday = 0 → the shared Sunday-first list of day names. */
  function weekdayName(weekday: number) {
    const short = t('common.weekdayShort').split(',')[(weekday + 1) % 7] ?? ''
    return t('monthlyAnalysis.weekdayName', { d: short })
  }

  function shortDate(iso: string, withWeekday = false) {
    const [y = 0, m = 0, d = 0] = iso.split('-').map(Number)
    const day = `${m}/${d}`
    if (!withWeekday) return day
    return t('monthlyAnalysis.dateWithWeekday', { day, weekday: weekdayName((new Date(y, m - 1, d).getDay() + 6) % 7) })
  }

  /** What the period is compared with: 上月 / 上月同期 / 去年同期 … */
  function baseName(unit: 'month' | 'year', comparison: Pick<PeriodComparison, 'partial' | 'months'>) {
    if (comparison.months?.length) {
      return t('monthlyAnalysis.insightBase.yearMonths', { months: comparison.months.join('、') })
    }
    return t(`monthlyAnalysis.insightBase.${unit}${comparison.partial ? 'Same' : 'Whole'}`)
  }

  function branchList(branches: InsightBranch[]) {
    const shown = branches.slice(0, BRANCHES_LISTED)
      .map((b) => `${branchName(b.branchId, b.branchName)} ${b.pct > 0 ? '+' : ''}${b.pct}%`)
    return shown.join('、') + (branches.length > BRANCHES_LISTED ? '…' : '')
  }

  function words(insight: Insight, base: string) {
    const out: Record<string, string | number> = { base }
    for (const [name, value] of Object.entries(insight.params)) {
      if (Array.isArray(value)) out[name] = branchList(value)
      else if (/amount$/i.test(name) || /^spend(Before|After)$/.test(name)) out[name] = formatCurrency(Number(value))
      else if (name.endsWith('Effect')) out[name] = formatSignedCurrency(Number(value))
      else if (name.startsWith('customers')) out[name] = formatNumber(Number(value))
      else if (name.endsWith('Weekday')) out[name] = weekdayName(Number(value))
      else if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)) out[name] = shortDate(value, name === 'date')
      else if (typeof value === 'string' && /^\d{4}-\d{2}$/.test(value)) out[name] = formatMonthKanji(value)
      else out[name] = value
    }
    if (insight.params.branchId) {
      out.branch = branchName(String(insight.params.branchId), String(insight.params.branchName ?? ''))
    }
    if (insight.value !== null) out.signedPct = `${insight.value > 0 ? '+' : ''}${insight.value}`
    return out
  }

  /** `rule_variant` when that wording exists, else the rule's own. */
  function wording(kind: 'insightTitles' | 'insightDetails', insight: Insight) {
    const own = `monthlyAnalysis.${kind}.${insight.rule}`
    const variant = `${own}_${insight.params.variant}`
    if (insight.params.variant && te(variant)) return variant
    return te(own) ? own : null
  }

  function describe(insight: Insight, base: string): InsightText {
    const params = words(insight, base)
    const title = wording('insightTitles', insight)
    const detail = wording('insightDetails', insight)
    // A change of revenue without customer counts has no split to show.
    const missingSplit = insight.rule === 'revenue_change' && insight.params.customersAfter === undefined
    return {
      title: title ? t(title, params) : insight.message,
      detail: title && detail && !missingSplit ? t(detail, params) : '',
      note: typeof insight.params.note === 'string' ? insight.params.note : '',
    }
  }

  return { baseName, describe, branchName }
}
