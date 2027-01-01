<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import type { EChartsOption } from 'echarts'
import type ExcelJS from 'exceljs'
import { ArrowRight, CircleCheck, Document, Download, Lock, Printer, Wallet } from '@element-plus/icons-vue'
import { fetchMonthlyAnalysis, type Insight, type MonthlyAnalysis } from '@/api/monthlyAnalysis'
import { fetchYearlyAnalysis, type YearlyAnalysis } from '@/api/yearlyAnalysis'
import { fetchOrganization, type OrganizationInfo } from '@/api/accounts'
import { fetchMonthlyClosing } from '@/api/v2'
import MonthlyExpensesDrawer from '@/components/MonthlyExpensesDrawer.vue'
import AccountingExportDialog from '@/components/AccountingExportDialog.vue'
import FoldSection from '@/components/analysis/FoldSection.vue'
import MoneyFlow, { type MoneyFlowRow } from '@/components/analysis/MoneyFlow.vue'
import PaymentMix from '@/components/analysis/PaymentMix.vue'
import { useAuthStore } from '@/stores/auth'
import { useBranchStore } from '@/stores/branches'
import {
  formatCurrency, formatNumber, branchDisplayName, todayJst, formatMonthKanji,
  excelAmount, EXCEL_CURRENCY_FORMAT, EXCEL_COUNT_FORMAT, MISSING_AMOUNT_TEXT,
} from '@/utils/format'
import { useChartTheme } from '@/composables/useChartTheme'
import { useDelayedLoading } from '@/composables/useDelayedLoading'
import { useInsightText } from '@/composables/useInsightText'
import { useIsMobile } from '@/composables/useIsMobile'
import { usePagedDocumentPrint } from '@/composables/usePagedDocumentPrint'
import { applyA4PageSetup, downloadCustomExcel } from '@/utils/excelExport'
import type { PaymentRow } from '@/utils/paymentMix'
import { MONTH_PATTERN, queryText } from '@/utils/routeQuery'
import { renderOffscreenPagesToPdf } from '@/utils/pdfExport'
import {
  ANALYSIS_REPORT_PAGE_WIDTH_PX, buildAnalysisReportPages,
  type AnalysisReportCell, type AnalysisReportDocument,
} from '@/utils/reports/analysisReport'

const { t, te, locale } = useI18n()
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const branchStore = useBranchStore()
const chartTheme = useChartTheme()
const isMobile = useIsMobile()
const { baseName, describe, branchName } = useInsightText()
const isAdmin = computed(() => auth.role === 'admin' || auth.role === 'accountant')

/** More branches than this and the pills would fill the bar: use a list. */
const MAX_BRANCH_PILLS = 5

// What is on screen is kept in the address: the dashboard hands over the
// branch it was showing, and coming back from a daily report opened here
// returns to the same month instead of starting over.
const yearInQuery = queryText(route, 'year', /^\d{4}$/)
const viewMode = ref<'month' | 'year'>(yearInQuery ? 'year' : 'month')
const selectedMonth = ref(queryText(route, 'month', MONTH_PATTERN) || todayJst().slice(0, 7))
const selectedYear = ref(yearInQuery || todayJst().slice(0, 4))
const selectedBranchId = ref(auth.branchId ?? '')
const fixedExpensesOpen = ref(false)
const accountingExportOpen = ref(false)
const monthClosed = ref(false)
const includeWagesInPnl = ref(false)
const orgInfo = ref<OrganizationInfo | null>(null)
const { loading, run } = useDelayedLoading()
const monthlyAnalysis = ref<MonthlyAnalysis | null>(null)
const yearlyAnalysis = ref<YearlyAnalysis | null>(null)
// Fields shared by both shapes (see build_yearly_analysis's docstring on the
// backend for why the names line up) — this lets the KPI/payment/supplier/
// insights sections below read from one place regardless of viewMode.
const analysis = computed<MonthlyAnalysis | YearlyAnalysis | null>(() => (
  viewMode.value === 'month' ? monthlyAnalysis.value : yearlyAnalysis.value
))
// Only the newest request may fill the page: switching month or store
// quickly used to let a slow older answer land last and show the wrong month.
let loadSeq = 0

async function load() {
  const seq = ++loadSeq
  await run(async () => {
    const branchId = isAdmin.value ? (selectedBranchId.value || undefined) : (auth.branchId ?? undefined)
    if (viewMode.value === 'month') {
      const [result, cl] = await Promise.all([
        fetchMonthlyAnalysis(selectedMonth.value, branchId),
        fetchMonthlyClosing(selectedMonth.value, branchId).catch(() => null),
      ])
      if (seq !== loadSeq) return
      monthlyAnalysis.value = result
      monthClosed.value = !!cl?.allClosed
    } else {
      monthClosed.value = false
      const result = await fetchYearlyAnalysis(selectedYear.value, branchId)
      if (seq !== loadSeq) return
      yearlyAnalysis.value = result
    }
  })
}

onMounted(async () => {
  await branchStore.ensureLoaded()
  const branch = queryText(route, 'branch')
  if (isAdmin.value && branchStore.list.some((b) => b.id === branch)) selectedBranchId.value = branch
  await nextTick()
  watch([viewMode, selectedMonth, selectedYear, selectedBranchId], () => {
    void router.replace({
      query: {
        ...(viewMode.value === 'month' ? { month: selectedMonth.value } : { year: selectedYear.value }),
        ...(isAdmin.value && selectedBranchId.value ? { branch: selectedBranchId.value } : {}),
      },
    })
    void load()
  })
  orgInfo.value = await fetchOrganization().catch(() => null)
  await load()
})

// --- Conclusions ------------------------------------------------------------

/** 上月同期 / 上月 / 去年同期 … — what every change on the page is against. */
const baseText = computed(() => (analysis.value ? baseName(viewMode.value, analysis.value.comparison) : ''))

/** `goodWhenUp: false` for a cost: rising is the bad direction there. */
function delta(pct: number | null, goodWhenUp = true) {
  if (pct === null) return { text: MISSING_AMOUNT_TEXT, tone: '' }
  if (pct === 0) return { text: '±0%', tone: '' }
  return { text: `${pct > 0 ? '↑' : '↓'} ${Math.abs(pct)}%`, tone: (pct > 0) === goodWhenUp ? 'up' : 'down' }
}

const revenueDelta = computed(() => delta(analysis.value?.comparison.revenueDeltaPct ?? null))

const purchasingRatio = computed(() => {
  const a = analysis.value
  return a && a.revenue > 0 ? (a.purchasing / a.revenue) * 100 : null
})

const kpis = computed(() => {
  const a = analysis.value
  if (!a) return []
  const customers = delta(a.comparison.customersDeltaPct)
  const avgSpend = delta(a.comparison.avgSpendDeltaPct)
  const ratio = purchasingRatio.value
  const before = a.comparison.previousPurchasingRatioPct
  return [
    { label: t('monthlyAnalysis.customers'), value: formatNumber(a.customers), delta: customers.text, tone: customers.tone },
    { label: t('monthlyAnalysis.avgSpend'), value: formatCurrency(a.avgSpend), delta: avgSpend.text, tone: avgSpend.tone },
    {
      label: t('monthlyAnalysis.ratioLabel'),
      value: ratio === null ? MISSING_AMOUNT_TEXT : `${ratio.toFixed(1)}%`,
      delta: before === null ? '' : t('monthlyAnalysis.ratioBefore', { base: baseName(viewMode.value, { ...a.comparison, months: null }), pct: before.toFixed(1) }),
      tone: '',
    },
  ]
})

const progressText = computed(() => {
  const c = analysis.value?.comparison
  if (!c?.partial || !c.through) return ''
  const [, month, day] = c.through.split('-').map(Number)
  return t('monthlyAnalysis.monthInProgress', { date: `${month}/${day}` })
})

const leftOutText = computed(() => {
  const c = analysis.value?.comparison
  // With nothing left to compare the findings already say so.
  if (!c?.leftOutBranchIds.length || c.revenueDeltaPct === null) return ''
  return t('monthlyAnalysis.comparedLeftOut', {
    branches: c.leftOutBranchIds.map((id) => branchName(id)).join('、'), base: baseText.value,
  })
})

const RING_R = 54
const RING_C = 2 * Math.PI * RING_R
const outlook = computed(() => (viewMode.value === 'month' ? monthlyAnalysis.value?.outlook ?? null : null))

function openMonth(month: string) {
  selectedMonth.value = month
  viewMode.value = 'month'
}

/** Where tapping a finding leads: the day's report, or that supplier's
 * purchases of the month. Undefined when there is nothing to open. */
function destination(insight: Insight): (() => void) | undefined {
  const link = insight.link
  if (!link) return undefined
  const branch = selectedBranchId.value ? { branch: selectedBranchId.value } : {}
  if (link.type === 'daily-report') return () => goToDailyReport(link.date ?? '', link.branchId ?? '')
  if (link.type === 'month') return () => openMonth(link.month ?? '')
  const month = viewMode.value === 'month' ? selectedMonth.value : 'all'
  // The phone version of 进货 is an entry form without filters.
  if (auth.hasFeature('purchasing') && !isMobile.value) {
    const supplier = link.supplierId ? { supplier: String(link.supplierId) } : {}
    return () => { void router.push({ name: 'purchasing', query: { month, ...supplier, ...branch } }) }
  }
  if (!auth.hasFeature('suppliers')) return undefined
  return () => {
    void router.push({ name: 'suppliers', query: { ...(month === 'all' ? {} : { month }), ...branch } })
  }
}

const insightRows = computed(() => (analysis.value?.insights ?? []).map((insight) => ({
  ...describe(insight, baseText.value), level: insight.level, tone: insight.tone, go: destination(insight),
})))
const keyInsights = computed(() => insightRows.value.filter((i) => i.level === 'key'))
const moreInsights = computed(() => insightRows.value.filter((i) => i.level === 'more'))
const highlightsTitle = computed(() => (
  t(viewMode.value === 'month' ? 'monthlyAnalysis.highlightsTitleMonth' : 'monthlyAnalysis.highlightsTitleYear')
))

const moreInsightsOpen = ref(false)
const moreInsightsAnchor = ref<HTMLElement>()
async function showMoreInsights() {
  moreInsightsOpen.value = true
  await nextTick()
  moreInsightsAnchor.value?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}

// --- Charts and lists -------------------------------------------------------

/** 1,234,567 → "123万": axis and bar labels, where exact yen won't fit. */
function compactAmount(value: number) {
  return new Intl.NumberFormat(locale.value === 'ja' ? 'ja-JP' : 'zh-CN', {
    notation: 'compact', maximumFractionDigits: value < 1e5 ? 1 : 0,
  }).format(value)
}

const trendOption = computed<EChartsOption>(() => {
  const theme = chartTheme.value
  const monthly = viewMode.value === 'month'
  const points = monthly
    ? (monthlyAnalysis.value?.dailyTrend ?? []).map((p) => ({
        label: p.date.slice(5).split('-').map(Number).join('/'), revenue: p.revenue, purchasing: p.purchasing, usual: p.usual,
      }))
    : (yearlyAnalysis.value?.monthlyTrend ?? []).map((p) => ({
        label: `${Number(p.month.slice(5))}月`, revenue: p.revenue, purchasing: p.purchasing, usual: null,
      }))
  // One axis for everything: all three are yen, and a second hidden scale
  // used to draw a small purchase as tall as a day's revenue.
  return {
    grid: { left: 4, right: 12, top: 36, bottom: 4, containLabel: true },
    legend: { top: 0, right: 0, itemWidth: 14, itemHeight: 8, textStyle: { color: theme.textSecondary, fontSize: 12 } },
    tooltip: {
      trigger: 'axis', confine: true,
      valueFormatter: (v) => (typeof v === 'number' ? formatCurrency(v) : MISSING_AMOUNT_TEXT),
    },
    xAxis: {
      type: 'category', data: points.map((p) => p.label),
      axisLine: { lineStyle: { color: theme.axisLine } }, axisTick: { show: false },
      axisLabel: { color: theme.textTertiary, fontSize: 11, hideOverlap: true },
    },
    yAxis: {
      type: 'value', splitNumber: 4,
      // A small return shouldn't push the whole chart up to show "-30万".
      min: (range: { min: number; max: number }) => (range.min < -range.max * 0.1 ? range.min : 0),
      splitLine: { lineStyle: { color: theme.axisLine } },
      axisLabel: { color: theme.textTertiary, fontSize: 11, formatter: (v: number) => compactAmount(v) },
    },
    series: [
      {
        name: t('monthlyAnalysis.purchasing'), type: 'bar', data: points.map((p) => p.purchasing),
        barMaxWidth: 14, itemStyle: { color: theme.slate, borderRadius: [3, 3, 0, 0] },
      },
      ...(points.some((p) => p.usual !== null) ? [{
        name: t('monthlyAnalysis.usualLine'), type: 'line' as const, data: points.map((p) => p.usual),
        showSymbol: false, itemStyle: { color: theme.textTertiary },
        lineStyle: { color: theme.textTertiary, width: 1.5, type: 'dashed' as const },
      }] : []),
      {
        name: t('monthlyAnalysis.revenue'), type: 'line', data: points.map((p) => p.revenue),
        showSymbol: false, symbolSize: 8, itemStyle: { color: theme.teal }, lineStyle: { color: theme.teal, width: 2.5 },
      },
    ],
  }
})

const paymentMethodRows = computed<PaymentRow[]>(() => {
  const groups = analysis.value?.paymentMethodGroups ?? []
  const total = groups.reduce((sum, g) => sum + g.amount, 0)
  return groups.map((g) => ({
    key: g.key,
    name: g.i18nKey && te(g.i18nKey) ? t(g.i18nKey) : g.customName || g.key,
    amount: g.amount,
    pct: total > 0 ? (g.amount / total) * 100 : 0,
    feeRate: g.feeRate,
    estimatedFee: g.estimatedFee,
  }))
})

/** The supplier ranking is a "top N" by design, on screen and in every
 * export — the full list belongs to the purchasing module. */
const SCREEN_SUPPLIER_LIMIT = 6
const supplierRows = computed(() => {
  const rows = analysis.value?.supplierRanking ?? []
  const total = rows.reduce((sum, r) => sum + r.amount, 0)
  const top = Math.max(1, rows[0]?.amount ?? 1)
  return rows.slice(0, SCREEN_SUPPLIER_LIMIT).map((r) => ({
    ...r, share: total > 0 ? (r.amount / total) * 100 : 0, bar: Math.max(0, (r.amount / top) * 100),
  }))
})

const showWagesTotal = computed(() => (
  auth.hasFeature('wages')
  && auth.hasFeature('wages_total')
  && analysis.value?.wagesTotal != null
  && analysis.value?.estimatedOperatingProfitInclWages != null
))

const effectiveIncludeWages = computed(() => showWagesTotal.value && includeWagesInPnl.value)

const moneyFlowRows = computed<MoneyFlowRow[]>(() => {
  const a = analysis.value
  if (!a) return []
  const row = (key: string, label: string, amount: number, kind: MoneyFlowRow['kind'] = 'cost', hint?: string): MoneyFlowRow => ({
    key, label, amount, kind, hint, share: a.revenue > 0 ? (amount / a.revenue) * 100 : null,
  })
  const withWages = effectiveIncludeWages.value && a.estimatedOperatingProfitInclWages != null
  return [
    row('revenue', t('monthlyAnalysis.revenue'), a.revenue, 'revenue'),
    row('purchasing', t('monthlyAnalysis.purchasing'), a.purchasing),
    row('expenses', t('monthlyAnalysis.expenses'), a.expenses),
    row('gap', t('monthlyAnalysis.tentativeOperatingGap'), a.tentativeOperatingGap, 'subtotal', t('monthlyAnalysis.tentativeOperatingGapHint')),
    row('fixed', t('monthlyAnalysis.fixedExpenses'), a.fixedExpenses),
    ...(a.estimatedPaymentFees > 0 ? [row('fees', t('monthlyAnalysis.estimatedPaymentFees'), a.estimatedPaymentFees)] : []),
    ...(withWages ? [row('wages', t('monthlyAnalysis.wagesConfirmed'), a.wagesTotal ?? 0)] : []),
    row(
      'result',
      t(withWages ? 'monthlyAnalysis.estimatedProfitInclWages' : 'monthlyAnalysis.estimatedProfitExclWages'),
      withWages ? a.estimatedOperatingProfitInclWages! : a.estimatedOperatingProfitExclWages,
      'result',
    ),
  ]
})

const nonZeroTaxRows = computed(() => (
  auth.hasFeature('tax')
    ? (analysis.value?.taxBreakdown ?? []).filter((r) => r.total !== 0)
    : []
))

const weekdayOption = computed<EChartsOption>(() => {
  const theme = chartTheme.value
  const rows = monthlyAnalysis.value?.weekdayAverages ?? []
  const names = locale.value === 'ja' ? rows.map((r) => r.nameJa) : rows.map((r) => r.nameZh)
  return {
    grid: { left: 4, right: 4, top: 24, bottom: 4, containLabel: true },
    tooltip: {
      trigger: 'axis', confine: true,
      valueFormatter: (v) => (typeof v === 'number' ? formatCurrency(v) : MISSING_AMOUNT_TEXT),
    },
    xAxis: {
      type: 'category', data: names, axisLine: { lineStyle: { color: theme.axisLine } }, axisTick: { show: false },
      axisLabel: { color: theme.textSecondary, fontSize: 12 },
    },
    yAxis: { type: 'value', show: false },
    series: [{
      type: 'bar', data: rows.map((r) => r.averageRevenue), barMaxWidth: 36,
      itemStyle: { color: theme.teal, borderRadius: [4, 4, 0, 0] },
      label: {
        show: true, position: 'top', color: theme.textSecondary, fontSize: 11,
        formatter: (p: { value?: unknown }) => (typeof p.value === 'number' ? compactAmount(p.value) : ''),
      },
    }],
  }
})

function goToDailyReport(date: string, branchId: string) {
  router.push({ name: 'daily-report', query: { date, branch: branchId } })
}

function currentBranchLabel() {
  return isAdmin.value && !selectedBranchId.value
    ? t('monthlyAnalysis.allBranches')
    : branchName(isAdmin.value ? selectedBranchId.value : (auth.branchId ?? ''))
}

// --- Report document ------------------------------------------------------
// One description of the report, built once and rendered to all three
// destinations (PDF download, print, Excel) so they can't disagree about
// content, pagination, titles or how an amount reads. Amounts stay raw
// numbers right up to the point each destination renders them — PDF/print
// through analysisReport's accounting cells, Excel into numeric cells with
// an accounting number format — so no destination ever receives a
// pre-formatted string it can no longer calculate with.

/** Period label used in headings and filenames: "2026年9月" / "2026年". */
const periodLabel = computed(() => (
  viewMode.value === 'month' ? formatMonthKanji(selectedMonth.value) : `${selectedYear.value}年`
))

const reportTypeText = computed(() => (
  viewMode.value === 'month' ? t('monthlyAnalysis.pdfSuffixMonthly') : t('monthlyAnalysis.pdfSuffixYearly')
))

/** Shared by the PDF download and the print dialog's "Save as PDF" name, so
 * both routes produce an identically named file. */
const reportFileName = computed(() => (
  `${periodLabel.value}_${currentBranchLabel()}_${reportTypeText.value}`
))

/** The detail table differs only in its leading column (date vs month) and
 * in which analysis supplies the rows — everything else about the report is
 * identical between the two view modes, which is why they share this view. */
function detailTableSpec() {
  const amount = { align: 'right' as const }
  const common = [
    { label: t('monthlyAnalysis.revenue'), ...amount },
    { label: t('monthlyAnalysis.customers'), ...amount },
    { label: t('monthlyAnalysis.avgSpend'), ...amount },
  ]
  if (viewMode.value === 'month') {
    return {
      title: t('monthlyAnalysis.dailyDetailTitle'),
      columns: [{ label: t('monthlyAnalysis.detailDateColumn'), align: 'left' as const }, ...common],
      rows: (monthlyAnalysis.value?.dailyDetail ?? []).map((r): AnalysisReportCell[] => [
        { kind: 'text', text: r.date },
        { kind: 'currency', value: r.revenue, bold: true },
        { kind: 'count', value: r.customers },
        { kind: 'currency', value: r.avgSpend },
      ]),
    }
  }
  return {
    title: t('monthlyAnalysis.monthlyDetailTitle'),
    columns: [{ label: t('monthlyAnalysis.detailMonthColumn'), align: 'left' as const }, ...common],
    rows: (yearlyAnalysis.value?.monthlyDetail ?? []).map((r): AnalysisReportCell[] => [
      { kind: 'text', text: r.month },
      { kind: 'currency', value: r.revenue, bold: true },
      { kind: 'count', value: r.customers },
      { kind: 'currency', value: r.avgSpend },
    ]),
  }
}

function buildReportDocument(a: MonthlyAnalysis | YearlyAnalysis): AnalysisReportDocument {
  const detail = detailTableSpec()
  return {
    titleText: `${currentBranchLabel()}　${periodLabel.value}`,
    reportTypeText: reportTypeText.value,
    hero: { label: t('monthlyAnalysis.revenue'), value: a.revenue },
    summary: [
      { label: t('monthlyAnalysis.customers'), cell: { kind: 'count', value: a.customers } },
      { label: t('monthlyAnalysis.avgSpend'), cell: { kind: 'currency', value: a.avgSpend } },
      { label: t('monthlyAnalysis.purchasing'), cell: { kind: 'currency', value: a.purchasing } },
      { label: t('monthlyAnalysis.expenses'), cell: { kind: 'currency', value: a.expenses } },
      { label: t('monthlyAnalysis.fixedExpenses'), cell: { kind: 'currency', value: a.fixedExpenses } },
      ...(a.estimatedPaymentFees > 0
        ? [{ label: t('monthlyAnalysis.estimatedPaymentFees'), cell: { kind: 'currency', value: a.estimatedPaymentFees } as AnalysisReportCell }]
        : []),
      {
        label: t(effectiveIncludeWages.value ? 'monthlyAnalysis.estimatedProfitInclWages' : 'monthlyAnalysis.estimatedProfitExclWages'),
        cell: {
          kind: 'currency',
          value: effectiveIncludeWages.value && a.estimatedOperatingProfitInclWages != null
            ? a.estimatedOperatingProfitInclWages
            : a.estimatedOperatingProfitExclWages,
        },
      },
      { label: t('monthlyAnalysis.daysWithReports'), cell: { kind: 'count', value: a.daysWithReports } },
      { label: t('monthlyAnalysis.dailyAverageRevenue'), cell: { kind: 'currency', value: a.dailyAverageRevenue } },
    ],
    sections: [
      // The conclusions only. A manager's memo on a daily report stays on
      // screen: this document is handed to accountants and landlords.
      ...(keyInsights.value.length ? [{
        kind: 'list' as const,
        title: highlightsTitle.value,
        rows: keyInsights.value.map((i): AnalysisReportCell[] => [
          { kind: 'text', text: i.title, bold: true },
          { kind: 'text', text: i.detail },
        ]),
      }] : []),
      {
        kind: 'table',
        title: t('monthlyAnalysis.paymentMethodChart'),
        columns: [
          { label: t('monthlyAnalysis.paymentMethodColumn'), align: 'left' },
          { label: t('monthlyAnalysis.amountColumn'), align: 'right' },
          { label: t('monthlyAnalysis.paymentMethodShare'), align: 'right' },
          { label: t('monthlyAnalysis.paymentFeeTotal'), align: 'right' },
        ],
        rows: paymentMethodRows.value.map((r): AnalysisReportCell[] => [
          { kind: 'text', text: r.name, bold: true },
          { kind: 'currency', value: r.amount, bold: true },
          { kind: 'ratio', text: `${r.pct.toFixed(1)}%` },
          { kind: 'currency', value: r.estimatedFee },
        ]),
      },
      {
        kind: 'list',
        title: t('monthlyAnalysis.supplierRankingChart'),
        rows: a.supplierRanking.slice(0, PDF_SUPPLIER_LIMIT).map((r): AnalysisReportCell[] => [
          { kind: 'text', text: r.supplierName, bold: true },
          { kind: 'currency', value: r.amount, bold: true },
        ]),
      },
      { kind: 'table', title: detail.title, columns: detail.columns, rows: detail.rows },
    ],
    emptyText: t('monthlyAnalysis.noData'),
    issuer: {
      orgName: orgInfo.value ? (locale.value === 'ja' ? orgInfo.value.nameJa : orgInfo.value.nameZh) : '',
      branchName: isAdmin.value && !selectedBranchId.value
        ? t('monthlyAnalysis.allBranches')
        : branchName(isAdmin.value ? selectedBranchId.value : (auth.branchId ?? '')),
      postalCode: orgInfo.value?.postalCode,
      address: orgInfo.value?.address,
      phone: orgInfo.value?.phone,
      invoiceNumber: auth.hasFeature('tax') ? orgInfo.value?.invoiceNumber : undefined,
      representative: orgInfo.value?.representative || auth.displayName || auth.account,
      printedAt: todayJst(),
      englishSubtitle: viewMode.value === 'month' ? 'MONTHLY BUSINESS REPORT' : 'YEARLY BUSINESS REPORT',
      periodText: periodLabel.value,
    },
  }
}

const PDF_SUPPLIER_LIMIT = 15

// --- Excel ----------------------------------------------------------------

/** Writes one `label | amount` row with the amount as a real number in an
 * accounting-formatted cell. Never a formatted string: a string column
 * can't be summed, charted or re-formatted by whoever opens the workbook,
 * which is the whole reason to export a spreadsheet rather than a PDF. */
function addExcelAmountRow(ws: ExcelJS.Worksheet, label: string, cell: AnalysisReportCell) {
  const raw = cell.kind === 'currency' || cell.kind === 'count' ? excelAmount(cell.value) : null
  const row = ws.addRow([label, raw])
  row.getCell(1).font = { bold: true }
  const valueCell = row.getCell(2)
  valueCell.numFmt = cell.kind === 'count' ? EXCEL_COUNT_FORMAT : EXCEL_CURRENCY_FORMAT
  valueCell.alignment = { horizontal: 'right' }
}

function addExcelHeaderRow(ws: ExcelJS.Worksheet, columns: { label: string; align: 'left' | 'right' }[]) {
  const row = ws.addRow(columns.map((c) => c.label))
  row.font = { bold: true }
  row.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FFEFEFEF' } }
  columns.forEach((c, i) => { row.getCell(i + 1).alignment = { horizontal: c.align } })
}

// Building a 31-day workbook with three sheets takes long enough on a phone
// to look like a dead button, so Excel gets the same in-progress state the
// PDF download already had.
const excelDownloading = ref(false)

async function handleDownload() {
  const a = analysis.value
  if (!a) return
  excelDownloading.value = true
  try {
    await writeExcelWorkbook(a)
  } finally {
    excelDownloading.value = false
  }
}

async function writeExcelWorkbook(a: MonthlyAnalysis | YearlyAnalysis) {
  const doc = buildReportDocument(a)
  const detail = detailTableSpec()

  await downloadCustomExcel(
    reportFileName.value,
    t('monthlyAnalysis.pageTitle'),
    (ws) => {
      // Same heading / hero / summary / detail order as the PDF, so the two
      // files read as the same report in two formats.
      ws.addRow([doc.titleText, doc.reportTypeText])
      ws.getRow(1).font = { bold: true, size: 13 }
      ws.addRow([])
      addExcelAmountRow(ws, doc.hero.label, { kind: 'currency', value: doc.hero.value })
      for (const item of doc.summary) addExcelAmountRow(ws, item.label, item.cell)
      ws.addRow([])

      // Admin viewing every branch at once needs the branch column to tell
      // the rows apart; a branch account's rows are all its own.
      const showBranch = isAdmin.value && viewMode.value === 'month'
      const detailColumns = showBranch
        ? [detail.columns[0]!, { label: t('monthlyAnalysis.branch'), align: 'left' as const }, ...detail.columns.slice(1)]
        : detail.columns
      addExcelHeaderRow(ws, detailColumns)

      const sourceRows = viewMode.value === 'month'
        ? (monthlyAnalysis.value?.dailyDetail ?? []).map((r) => ({
            key: r.date, branchId: r.branchId, revenue: r.revenue, customers: r.customers, avgSpend: r.avgSpend,
          }))
        : (yearlyAnalysis.value?.monthlyDetail ?? []).map((r) => ({
            key: r.month, branchId: '', revenue: r.revenue, customers: r.customers, avgSpend: r.avgSpend,
          }))

      for (const r of sourceRows) {
        const row = ws.addRow([
          r.key,
          ...(showBranch ? [branchName(r.branchId)] : []),
          excelAmount(r.revenue), excelAmount(r.customers), excelAmount(r.avgSpend),
        ])
        const firstAmountColumn = showBranch ? 3 : 2
        row.getCell(firstAmountColumn).numFmt = EXCEL_CURRENCY_FORMAT
        row.getCell(firstAmountColumn + 1).numFmt = EXCEL_COUNT_FORMAT
        row.getCell(firstAmountColumn + 2).numFmt = EXCEL_CURRENCY_FORMAT
        for (let i = firstAmountColumn; i <= firstAmountColumn + 2; i += 1) {
          row.getCell(i).alignment = { horizontal: 'right' }
        }
      }

      if (keyInsights.value.length) {
        const insightSheet = ws.workbook.addWorksheet(highlightsTitle.value)
        addExcelHeaderRow(insightSheet, [
          { label: t('monthlyAnalysis.insightConclusion'), align: 'left' },
          { label: t('monthlyAnalysis.insightBasis'), align: 'left' },
        ])
        for (const i of keyInsights.value) {
          insightSheet.addRow([i.title, i.detail]).alignment = { wrapText: true, vertical: 'top' }
        }
        insightSheet.columns.forEach((col) => { col.width = 52 })
        applyA4PageSetup(insightSheet)
      }

      // Payment-method and supplier breakdowns get their own sheets rather
      // than being appended under the detail table — on one sheet their
      // columns would have to share the detail table's widths and header,
      // and a reader could no longer sort or total either list on its own.
      const paymentSheet = ws.workbook.addWorksheet(t('monthlyAnalysis.paymentMethodChart'))
      addExcelHeaderRow(paymentSheet, [
        { label: t('monthlyAnalysis.paymentMethodColumn'), align: 'left' },
        { label: t('monthlyAnalysis.amountColumn'), align: 'right' },
        { label: t('monthlyAnalysis.paymentMethodShare'), align: 'right' },
        { label: t('monthlyAnalysis.feeRateColumn'), align: 'right' },
        { label: t('monthlyAnalysis.paymentFeeTotal'), align: 'right' },
      ])
      for (const r of paymentMethodRows.value) {
        const row = paymentSheet.addRow([
          r.name, excelAmount(r.amount), r.pct / 100, r.feeRate === null ? null : r.feeRate / 100, excelAmount(r.estimatedFee),
        ])
        row.getCell(2).numFmt = EXCEL_CURRENCY_FORMAT
        row.getCell(3).numFmt = '0.0%'
        row.getCell(4).numFmt = '0.00%'
        row.getCell(5).numFmt = EXCEL_CURRENCY_FORMAT
        for (let i = 2; i <= 5; i += 1) row.getCell(i).alignment = { horizontal: 'right' }
      }
      paymentSheet.columns.forEach((col) => { col.width = 22 })
      applyA4PageSetup(paymentSheet)

      const supplierSheet = ws.workbook.addWorksheet(t('monthlyAnalysis.supplierRankingChart'))
      addExcelHeaderRow(supplierSheet, [
        { label: t('monthlyAnalysis.supplierRankingChart'), align: 'left' },
        { label: t('monthlyAnalysis.purchasing'), align: 'right' },
      ])
      for (const r of a.supplierRanking.slice(0, PDF_SUPPLIER_LIMIT)) {
        const row = supplierSheet.addRow([r.supplierName, excelAmount(r.amount)])
        row.getCell(2).numFmt = EXCEL_CURRENCY_FORMAT
        row.getCell(2).alignment = { horizontal: 'right' }
      }
      supplierSheet.columns.forEach((col) => { col.width = 26 })
      applyA4PageSetup(supplierSheet)

      // Wide enough for a long branch/supplier name and a 9-digit amount,
      // so a cell shows its value rather than Excel's ### overflow marker.
      ws.columns.forEach((col) => { col.width = 20 })
    },
  )
}

// --- PDF and print --------------------------------------------------------

const pdfDownloading = ref(false)
const { printing, printPagedDocument } = usePagedDocumentPrint(ANALYSIS_REPORT_PAGE_WIDTH_PX)

async function handleDownloadPdf() {
  const a = analysis.value
  if (!a) return
  pdfDownloading.value = true
  try {
    await renderOffscreenPagesToPdf(
      reportFileName.value,
      ANALYSIS_REPORT_PAGE_WIDTH_PX,
      (addPage) => buildAnalysisReportPages(addPage, buildReportDocument(a)),
    )
  } finally {
    pdfDownloading.value = false
  }
}

/** Prints the exact document handleDownloadPdf writes — same builder, same
 * pagination, same amount formatting — never the live page, which would
 * otherwise print the filter bar, the charts and the editable controls. */
async function handlePrint() {
  const a = analysis.value
  if (!a) return
  await printPagedDocument(
    reportFileName.value,
    (addPage) => buildAnalysisReportPages(addPage, buildReportDocument(a)),
  )
}

</script>

<template>
  <div class="bento-dashboard monthly-analysis-view" v-loading="loading">
    <div class="scope-bar">
      <div class="filter-controls">
        <div class="scope-pills" role="tablist">
          <button
            v-for="mode in (['month', 'year'] as const)" :key="mode" type="button" class="scope-pill"
            :class="{ active: viewMode === mode }" @click="viewMode = mode"
          >
            {{ t(mode === 'month' ? 'monthlyAnalysis.viewModeMonth' : 'monthlyAnalysis.viewModeYear') }}
          </button>
        </div>
        <el-date-picker
          v-if="viewMode === 'month'" v-model="selectedMonth" type="month" value-format="YYYY-MM"
          style="width: 140px" :clearable="false"
        />
        <el-date-picker
          v-else v-model="selectedYear" type="year" value-format="YYYY"
          style="width: 140px" :clearable="false"
        />
        <template v-if="isAdmin">
          <div v-if="branchStore.list.length <= MAX_BRANCH_PILLS" class="scope-pills" role="tablist">
            <button type="button" class="scope-pill" :class="{ active: !selectedBranchId }" @click="selectedBranchId = ''">
              {{ t('monthlyAnalysis.allBranches') }}
            </button>
            <button
              v-for="b in branchStore.list" :key="b.id" type="button" class="scope-pill"
              :class="{ active: selectedBranchId === b.id }" @click="selectedBranchId = b.id"
            >
              {{ branchDisplayName(b, locale) }}
            </button>
          </div>
          <el-select v-else v-model="selectedBranchId" style="width: 180px" :placeholder="t('monthlyAnalysis.allBranches')" clearable>
            <el-option v-for="b in branchStore.list" :key="b.id" :value="b.id" :label="branchDisplayName(b, locale)" />
          </el-select>
        </template>
        <div v-else class="scope-single-badge">
          <span class="live-dot" />
          <span>{{ currentBranchLabel() }}</span>
        </div>
        <el-tag
          v-if="viewMode === 'month' && monthClosed"
          size="small"
          type="success"
          round
          style="cursor: pointer"
          @click="accountingExportOpen = true"
        >
          <el-icon style="vertical-align: -2px; margin-right: 3px"><Lock /></el-icon>
          {{ t('monthlyClosing.statusClosed') }}
        </el-tag>
      </div>
      <!-- Print / Excel / PDF are one group of equal-weight export actions,
           in the same order and with the same icons and labels as the daily
           report's, so the two pages' export bars read identically. On a
           phone they become a three-up grid of full-height buttons: each
           keeps a 44px tap target and its own label never has to share a
           line with a neighbour, which is what used to squash them. -->
      <div class="filter-actions no-print" :class="{ 'is-mobile': isMobile }">
        <el-button
          v-if="viewMode === 'month' && !auth.isReadOnly"
          :icon="Wallet"
          @click="fixedExpensesOpen = true"
        >
          {{ t('monthlyExpenses.manageBtn') }}
        </el-button>
        <el-button
          v-if="viewMode === 'month'"
          data-tour="accounting-export"
          :icon="Document"
          @click="accountingExportOpen = true"
        >
          {{ t('accountingExport.openBtn') }}
        </el-button>
        <el-button :icon="Printer" :loading="printing" @click="handlePrint">
          {{ t(isMobile ? 'common.printShort' : 'common.print') }}
        </el-button>
        <el-button :icon="Download" :loading="excelDownloading" @click="handleDownload">
          {{ t(isMobile ? 'common.downloadExcelShort' : 'common.downloadExcel') }}
        </el-button>
        <el-button :icon="Download" :loading="pdfDownloading" @click="handleDownloadPdf">
          {{ t(isMobile ? 'common.downloadPdfShort' : 'common.downloadPdf') }}
        </el-button>
      </div>
    </div>

    <template v-if="analysis">
      <!-- Conclusions first: the period's figures, and what is worth a look. -->
      <div class="bento-top">
        <section class="obsidian-card hero-command">
          <div class="hero-glow" aria-hidden="true" />
          <div class="hero-body">
            <div class="hero-main">
              <div class="hero-eyebrow">
                <span class="live-dot" />
                <span class="scope-tag">{{ currentBranchLabel() }}</span>
                <span class="eyebrow-sep">·</span>
                <span>{{ periodLabel }} {{ t('monthlyAnalysis.revenue') }}</span>
                <span v-if="progressText" class="hero-progress">{{ progressText }}</span>
              </div>
              <div class="hero-kpi-row">
                <span class="hero-kpi-value">{{ formatCurrency(analysis.revenue) }}</span>
                <span v-if="analysis.comparison.revenueDeltaPct !== null" class="hero-delta-pill" :class="revenueDelta.tone">
                  {{ t('monthlyAnalysis.vsBase', { base: baseText }) }} {{ revenueDelta.text }}
                </span>
              </div>
              <div class="hero-micro-grid">
                <div v-for="kpi in kpis" :key="kpi.label" class="micro-stat">
                  <span class="micro-lbl">{{ kpi.label }}</span>
                  <span class="micro-val">{{ kpi.value }}</span>
                  <span class="micro-delta" :class="kpi.tone">{{ kpi.delta }}</span>
                </div>
              </div>
              <p v-if="leftOutText" class="hero-note">{{ leftOutText }}</p>
            </div>

            <div v-if="outlook && (outlook.target !== null || outlook.forecast !== null)" class="hero-gauge-col">
              <div v-if="outlook.actualPct !== null" class="gauge-ring-wrap">
                <svg viewBox="0 0 128 128" class="gauge-svg">
                  <circle cx="64" cy="64" :r="RING_R" class="gauge-track" />
                  <circle
                    cx="64" cy="64" :r="RING_R" class="gauge-fill" stroke="#2DD4BF"
                    :stroke-dasharray="RING_C"
                    :stroke-dashoffset="RING_C * (1 - Math.min(100, outlook.actualPct) / 100)"
                  />
                </svg>
                <div class="gauge-center">
                  <span class="gauge-pct">{{ Math.round(outlook.actualPct) }}<small>%</small></span>
                  <span class="gauge-sub">{{ t('monthlyAnalysis.targetReached') }}</span>
                </div>
              </div>
              <div class="gauge-figures">
                <template v-if="outlook.forecast !== null">
                  <div class="gauge-target">{{ t('monthlyAnalysis.forecastLabel') }}</div>
                  <div class="gauge-actual">{{ formatCurrency(outlook.forecast) }}</div>
                </template>
                <div v-if="outlook.target !== null" class="gauge-target">
                  {{ t('monthlyAnalysis.targetLabel', { amount: formatCurrency(outlook.target) }) }}
                </div>
                <div class="gauge-target">{{ t('monthlyAnalysis.forecastRemaining', { days: outlook.remainingDays }) }}</div>
              </div>
            </div>
          </div>
        </section>

        <section class="obsidian-card radar-bento" data-tour="monthly-highlights">
          <div class="bento-head dark-head">
            <div class="bento-title-group">
              <h3>{{ highlightsTitle }}</h3>
            </div>
            <button v-if="moreInsights.length" type="button" class="highlights-more" @click="showMoreInsights">
              {{ t('monthlyAnalysis.highlightsMore', { n: moreInsights.length }) }}
            </button>
          </div>
          <div v-if="keyInsights.length" class="radar-list highlights-list">
            <component
              :is="item.go ? 'button' : 'div'" v-for="(item, i) in keyInsights" :key="i"
              :type="item.go ? 'button' : undefined" class="radar-row" :class="[`tone-${item.tone}`, { 'is-static': !item.go }]"
              @click="item.go?.()"
            >
              <span class="radar-accent" aria-hidden="true" />
              <div class="radar-text">
                <div class="radar-row-title">{{ item.title }}</div>
                <div v-if="item.detail" class="radar-row-detail">{{ item.detail }}</div>
                <div v-if="item.note" class="radar-row-detail">{{ t('monthlyAnalysis.insightNote', { note: item.note }) }}</div>
              </div>
              <el-icon v-if="item.go" class="radar-arrow"><ArrowRight /></el-icon>
            </component>
          </div>
          <div v-else class="radar-all-clear">
            <el-icon :size="30" color="#34D399"><CircleCheck /></el-icon>
            <div class="clear-title">{{ t('monthlyAnalysis.allClear') }}</div>
          </div>
        </section>
      </div>

      <div class="analysis-pair">
        <section class="analytics-card">
          <div class="bento-head">
            <h3>{{ t('monthlyAnalysis.paymentMethodChart') }}</h3>
          </div>
          <PaymentMix :rows="paymentMethodRows" :fee-total="analysis.estimatedPaymentFees" />
        </section>

        <section class="analytics-card">
          <div class="bento-head">
            <div>
              <h3>{{ t('monthlyAnalysis.moneyFlowTitle') }}</h3>
              <span class="bento-sub">{{ t('monthlyAnalysis.disclaimer') }}</span>
            </div>
            <el-button v-if="viewMode === 'month' && !auth.isReadOnly" size="small" plain :icon="Wallet" @click="fixedExpensesOpen = true">
              {{ t('monthlyExpenses.manageBtn') }}
            </el-button>
          </div>
          <MoneyFlow :rows="moneyFlowRows" />
          <el-switch
            v-if="showWagesTotal"
            v-model="includeWagesInPnl"
            class="wages-switch"
            :active-text="t('monthlyAnalysis.includeWagesToggle')"
          />
        </section>
      </div>

      <section class="analytics-card">
        <div class="bento-head">
          <div>
            <h3>{{ viewMode === 'month' ? t('monthlyAnalysis.dailyTrendChart') : t('monthlyAnalysis.monthlyTrendChart') }}</h3>
            <span class="bento-sub">
              {{ t('monthlyAnalysis.trendSummary', { days: analysis.daysWithReports, amount: formatCurrency(analysis.dailyAverageRevenue) }) }}
            </span>
          </div>
        </div>
        <v-chart class="chart trend-chart" :option="trendOption" autoresize />
      </section>

      <div class="analysis-pair">
        <section v-if="viewMode === 'month'" class="analytics-card">
          <div class="bento-head"><h3>{{ t('monthlyAnalysis.weekdayAverageChart') }}</h3></div>
          <v-chart class="chart" :option="weekdayOption" autoresize />
        </section>
        <section class="analytics-card">
          <div class="bento-head"><h3>{{ t('monthlyAnalysis.supplierRankingChart') }}</h3></div>
          <div class="rank-list">
            <div v-for="s in supplierRows" :key="s.supplierId" class="rank-row">
              <div class="rank-meta">
                <span class="rank-name">{{ s.supplierName }}</span>
                <span class="rank-amount">{{ formatCurrency(s.amount) }} <small>{{ s.share.toFixed(1) }}%</small></span>
              </div>
              <div class="rank-track"><div class="rank-fill" :style="{ width: `${s.bar}%` }" /></div>
            </div>
            <p v-if="!supplierRows.length" class="empty-hint">{{ t('monthlyAnalysis.noData') }}</p>
          </div>
        </section>
      </div>

      <!-- Details, folded until someone wants them. -->
      <div class="fold-card">
        <div ref="moreInsightsAnchor">
          <FoldSection
            v-if="moreInsights.length" v-model="moreInsightsOpen" :title="t('monthlyAnalysis.moreInsightsTitle')"
            :hint="t('monthlyAnalysis.itemsCount', { n: moreInsights.length })"
          >
            <component
              :is="item.go ? 'button' : 'div'" v-for="(item, i) in moreInsights" :key="i"
              :type="item.go ? 'button' : undefined" class="more-row" :class="{ 'is-static': !item.go }" @click="item.go?.()"
            >
              <span class="more-dot" :class="`tone-${item.tone}`" aria-hidden="true" />
              <span class="more-text">
                <strong>{{ item.title }}</strong>
                <span v-if="item.detail">{{ item.detail }}</span>
                <span v-if="item.note">{{ t('monthlyAnalysis.insightNote', { note: item.note }) }}</span>
              </span>
              <el-icon v-if="item.go"><ArrowRight /></el-icon>
            </component>
          </FoldSection>
        </div>

        <FoldSection
          v-if="analysis.expenseByCategory.length" :title="t('monthlyAnalysis.expenseByCategoryTitle')"
          :hint="`${t('monthlyAnalysis.itemsCount', { n: analysis.expenseByCategory.length })} · ${formatCurrency(analysis.expenses + analysis.fixedExpenses)}`"
        >
          <div v-for="c in analysis.expenseByCategory" :key="c.category" class="split-row">
            <span class="split-name">{{ locale === 'ja' ? c.nameJa : c.nameZh }}</span>
            <span class="cat-split">
              <span v-if="c.dailyAmount > 0">{{ t('monthlyAnalysis.catDaily') }} {{ formatCurrency(c.dailyAmount) }}</span>
              <span v-if="c.fixedAmount > 0">{{ t('monthlyAnalysis.catFixed') }} {{ formatCurrency(c.fixedAmount) }}</span>
            </span>
            <span class="split-amount">{{ formatCurrency(c.totalAmount) }}</span>
          </div>
        </FoldSection>

        <FoldSection
          v-if="nonZeroTaxRows.length" :title="t('monthlyAnalysis.taxSummaryTitle')"
          :hint="t('monthlyAnalysis.itemsCount', { n: nonZeroTaxRows.length })"
        >
          <div v-for="tb in nonZeroTaxRows" :key="tb.taxRate" class="split-row">
            <span class="split-name">{{ t(`accounting.taxRates.${tb.taxRate}`) }}</span>
            <span class="cat-split">
              <span v-if="tb.purchasing !== 0">{{ t('monthlyAnalysis.purchasing') }} {{ formatCurrency(tb.purchasing) }}</span>
              <span v-if="tb.expenses !== 0">{{ t('monthlyAnalysis.expenses') }} {{ formatCurrency(tb.expenses) }}</span>
              <span v-if="tb.fixedExpenses !== 0">{{ t('monthlyAnalysis.fixedExpenses') }} {{ formatCurrency(tb.fixedExpenses) }}</span>
            </span>
            <span class="split-amount">{{ formatCurrency(tb.total) }}</span>
          </div>
        </FoldSection>

        <FoldSection
          v-if="viewMode === 'month' && monthlyAnalysis" :title="t('monthlyAnalysis.dailyDetailTitle')"
          :hint="t('monthlyAnalysis.rowsCount', { n: monthlyAnalysis.dailyDetail.length })"
        >
          <div class="table-scroll desktop-table">
            <el-table :data="monthlyAnalysis.dailyDetail" @row-click="(row: any) => goToDailyReport(row.date, row.branchId)" class="detail-table">
              <el-table-column :label="t('monthlyAnalysis.detailDateColumn')" prop="date" min-width="110" />
              <el-table-column v-if="isAdmin" :label="t('monthlyAnalysis.branch')" min-width="120">
                <template #default="{ row }">{{ branchName(row.branchId) }}</template>
              </el-table-column>
              <el-table-column :label="t('monthlyAnalysis.revenue')" min-width="120" align="right">
                <template #default="{ row }">{{ formatCurrency(row.revenue) }}</template>
              </el-table-column>
              <el-table-column :label="t('monthlyAnalysis.customers')" prop="customers" min-width="90" align="right" />
              <el-table-column :label="t('monthlyAnalysis.avgSpend')" min-width="100" align="right">
                <template #default="{ row }">{{ formatCurrency(row.avgSpend) }}</template>
              </el-table-column>
            </el-table>
          </div>
          <div class="mobile-cards">
            <div
              v-for="row in monthlyAnalysis.dailyDetail" :key="`${row.date}-${row.branchId}`"
              class="detail-card" @click="goToDailyReport(row.date, row.branchId)"
            >
              <div class="detail-card-head">
                <span>{{ row.date }}</span>
                <span v-if="isAdmin" class="detail-card-branch">{{ branchName(row.branchId) }}</span>
              </div>
              <div class="detail-card-revenue">{{ formatCurrency(row.revenue) }}</div>
              <div class="detail-card-row"><span>{{ t('monthlyAnalysis.customers') }}</span><span>{{ row.customers }}</span></div>
              <div class="detail-card-row"><span>{{ t('monthlyAnalysis.avgSpend') }}</span><span>{{ formatCurrency(row.avgSpend) }}</span></div>
            </div>
            <p v-if="!monthlyAnalysis.dailyDetail.length" class="empty-hint">{{ t('monthlyAnalysis.noData') }}</p>
          </div>
        </FoldSection>

        <FoldSection
          v-else-if="yearlyAnalysis" :title="t('monthlyAnalysis.monthlyDetailTitle')"
          :hint="t('monthlyAnalysis.rowsCount', { n: yearlyAnalysis.monthlyDetail.length })"
        >
          <div class="table-scroll desktop-table">
            <el-table :data="yearlyAnalysis.monthlyDetail" class="detail-table" @row-click="(row: any) => openMonth(row.month)">
              <el-table-column :label="t('monthlyAnalysis.detailMonthColumn')" prop="month" min-width="110" />
              <el-table-column :label="t('monthlyAnalysis.revenue')" min-width="120" align="right">
                <template #default="{ row }">{{ formatCurrency(row.revenue) }}</template>
              </el-table-column>
              <el-table-column :label="t('monthlyAnalysis.customers')" prop="customers" min-width="90" align="right" />
              <el-table-column :label="t('monthlyAnalysis.avgSpend')" min-width="100" align="right">
                <template #default="{ row }">{{ formatCurrency(row.avgSpend) }}</template>
              </el-table-column>
            </el-table>
          </div>
          <div class="mobile-cards">
            <div v-for="row in yearlyAnalysis.monthlyDetail" :key="row.month" class="detail-card" @click="openMonth(row.month)">
              <div class="detail-card-head"><span>{{ row.month }}</span></div>
              <div class="detail-card-revenue">{{ formatCurrency(row.revenue) }}</div>
              <div class="detail-card-row"><span>{{ t('monthlyAnalysis.customers') }}</span><span>{{ row.customers }}</span></div>
              <div class="detail-card-row"><span>{{ t('monthlyAnalysis.avgSpend') }}</span><span>{{ formatCurrency(row.avgSpend) }}</span></div>
            </div>
          </div>
        </FoldSection>
      </div>
    </template>

    <MonthlyExpensesDrawer
      v-model="fixedExpensesOpen"
      :month="selectedMonth"
      :branch-id="isAdmin ? selectedBranchId : (auth.branchId ?? '')"
      @changed="load"
    />

    <AccountingExportDialog
      v-model="accountingExportOpen"
      :month="selectedMonth"
      :branch-id="isAdmin ? selectedBranchId : (auth.branchId ?? '')"
      @closing-changed="(v) => (monthClosed = v)"
    />
  </div>
</template>

<style scoped src="@/assets/styles/bento.css"></style>

<style scoped>
.filter-controls {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.filter-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.filter-actions :deep(.el-button) {
  margin-left: 0;
}

/* Phone: the export actions share the full width as equal columns rather
   than wrapping unpredictably (two on one line, one orphaned on the next,
   which is what a long Japanese label used to cause). Each button keeps a
   44px tap target, and `min-width: 0` on the grid children is what actually
   lets them shrink inside the grid instead of overflowing it — Element Plus
   buttons have their own min-width. */
.filter-actions.is-mobile {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  width: 100%;
}

.filter-actions.is-mobile :deep(.el-button) {
  width: 100%;
  min-width: 0;
  height: 44px;
  padding-left: 6px;
  padding-right: 6px;
}

/* A label that can't fit beside its icon wraps onto a second line inside
   the button instead of being clipped — the button grows, the text stays
   readable. */
.filter-actions.is-mobile :deep(.el-button > span) {
  white-space: normal;
  line-height: 1.15;
  text-align: center;
}

/* --- Conclusions --- */
.bento-top {
  grid-template-columns: 1.15fr 1fr;
}

/* The card is as tall as the findings beside it: spread the figures over that
   height instead of leaving a gap above and below them. */
.hero-body {
  align-items: stretch;
}

.hero-main {
  justify-content: space-between;
  gap: 18px;
}

.hero-eyebrow {
  margin-bottom: 0;
}

.hero-kpi-row {
  flex: 1;
  align-content: center;
  margin-bottom: 0;
}

.hero-kpi-value {
  font-size: 44px;
}

.hero-gauge-col {
  justify-content: center;
}

.micro-val {
  font-size: 21px;
}

.micro-lbl,
.micro-delta {
  font-size: 12px;
}

.hero-progress {
  padding: 1px 8px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.1);
  font-size: 11.5px;
}

.hero-note {
  margin: 14px 0 0;
  font-size: 12px;
  color: rgba(226, 232, 240, 0.68);
}

/* These rows are sentences to read, not one-line labels: nothing is cut off
   with "…" and nothing scrolls inside the card. */
.highlights-list {
  max-height: none;
  overflow: visible;
}

.highlights-list .radar-row {
  align-items: flex-start;
}

.highlights-list .radar-row-title {
  display: block;
  line-height: 1.4;
}

.highlights-list .radar-row-detail {
  white-space: pre-line;
  overflow: visible;
  line-height: 1.5;
}

.highlights-list .radar-arrow {
  align-self: center;
}

.radar-row.is-static {
  cursor: default;
}

.radar-row.is-static:hover {
  background: rgba(255, 255, 255, 0.045);
  border-color: rgba(148, 163, 184, 0.14);
  transform: none;
}

.radar-row.tone-bad .radar-accent {
  background: #fb7185;
}

.radar-row.tone-info .radar-accent {
  background: #94a3b8;
}

.highlights-more {
  border: 1px solid rgba(148, 163, 184, 0.24);
  border-radius: 999px;
  padding: 4px 11px;
  background: transparent;
  color: rgba(226, 232, 240, 0.78);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}

.highlights-more:hover {
  border-color: rgba(94, 234, 212, 0.45);
  color: #5eead4;
}

/* --- Charts --- */
.analysis-pair {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 380px), 1fr));
  gap: 16px;
}

.chart {
  width: 100%;
  height: 230px;
  margin-top: 8px;
}

.trend-chart {
  height: 260px;
}

.wages-switch {
  margin-top: 8px;
}

.rank-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-top: 14px;
}

.rank-meta {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 5px;
  font-size: 13.5px;
  color: var(--text-primary);
}

.rank-name {
  min-width: 0;
  overflow-wrap: anywhere;
}

.rank-amount {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.rank-amount small {
  display: inline-block;
  min-width: 40px;
  font-size: 11.5px;
  font-weight: 400;
  color: var(--text-secondary);
  text-align: right;
}

.rank-track {
  height: 6px;
  border-radius: 3px;
  background: var(--border);
  overflow: hidden;
}

.rank-fill {
  height: 100%;
  border-radius: 3px;
  background: #0d9488;
}

/* --- Folded details --- */
.fold-card {
  overflow: hidden;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 18px;
  box-shadow: 0 6px 20px -14px rgba(15, 23, 42, 0.16);
}

.fold-card > * + * {
  border-top: 1px solid var(--border);
}

.fold-card > div:empty {
  display: none;
}

.more-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  padding: 10px 0;
  border: none;
  background: transparent;
  color: var(--text-primary);
  font-size: 13.5px;
  text-align: left;
  cursor: pointer;
}

.more-row + .more-row {
  border-top: 1px solid var(--border);
}

.more-row.is-static {
  cursor: default;
}

.more-dot {
  flex-shrink: 0;
  width: 8px;
  height: 8px;
  margin-top: 6px;
  border-radius: 50%;
  background: #94a3b8;
}

.more-dot.tone-bad {
  background: var(--danger);
}

.more-dot.tone-warn {
  background: var(--warning);
}

.more-dot.tone-good {
  background: #0d9488;
}

.more-text {
  flex: 1;
  min-width: 0;
}

.more-text strong {
  display: block;
  font-weight: 600;
}

.more-text span {
  display: block;
  white-space: pre-line;
  font-size: 12.5px;
  color: var(--text-secondary);
}

.split-row {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 12px;
  padding: 9px 0;
  font-size: 13.5px;
  color: var(--text-primary);
}

.split-row + .split-row {
  border-top: 1px solid var(--border);
}

.cat-split {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 12px;
  margin-left: auto;
  font-size: 12.5px;
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.split-amount {
  min-width: 96px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  text-align: right;
}

.empty-hint {
  color: var(--text-tertiary);
  font-size: 13px;
  text-align: center;
  padding: 12px 0;
}

.table-scroll {
  overflow-x: auto;
}

.detail-table :deep(.el-table__row) {
  cursor: pointer;
}

.mobile-cards {
  display: none;
}

.detail-card {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  margin-bottom: 8px;
}

.detail-card-head {
  display: flex;
  justify-content: space-between;
  font-size: 14px;
  color: var(--text-secondary);
  margin-bottom: 4px;
}

.detail-card-branch {
  color: var(--text-tertiary);
}

.detail-card-revenue {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 6px;
}

.detail-card-row {
  display: flex;
  justify-content: space-between;
  font-size: 14px;
  color: var(--text-secondary);
  padding: 2px 0;
}

.detail-card-row span:last-child {
  color: var(--text-primary);
}

@media (max-width: 1024px) {
  .bento-top {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 640px) {
  .desktop-table {
    display: none;
  }

  .mobile-cards {
    display: block;
  }

  .hero-command,
  .radar-bento,
  .analytics-card {
    padding: 18px 16px;
  }

  /* Three short figures fit side by side even on a phone. */
  .hero-micro-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 8px;
  }

  .micro-val {
    font-size: 16px;
  }

  .hero-kpi-value {
    font-size: 34px;
  }
}
</style>
