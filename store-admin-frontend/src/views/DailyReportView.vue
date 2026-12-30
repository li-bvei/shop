<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Download, Clock, Printer, Refresh, WarningFilled, Lock } from '@element-plus/icons-vue'
import { usePrintFit } from '@/composables/usePrintFit'
import { useIsMobile } from '@/composables/useIsMobile'
import { confirmDiscardChanges, useUnsavedChangesGuard } from '@/composables/useUnsavedChangesGuard'
import { useTodayJst } from '@/composables/useTodayJst'
import DailyReportMobileForm from '@/components/mobile/DailyReportMobileForm.vue'
import { fetchPaymentMethods, type PaymentMethodDef } from '@/api/masterData'
import { fetchStaffByBranch, type StaffMember } from '@/api/staff'
import { staffDisplayName } from '@/utils/staffNames'
import {
  fetchDailyReport,
  fetchPreviousDailyReport,
  saveDailyReport,
  saveDailyReportHistorySnapshot,
  fetchDailyReportHistory,
  type DailyReportHistoryEntry,
} from '@/api/dailyReport'
import { useAuthStore } from '@/stores/auth'
import { useBranchStore } from '@/stores/branches'
import { fetchCashRegisterDefaults, type CashRegisterDefaults } from '@/api/cashRegisterDefaults'
import { fetchOrganization, type OrganizationInfo } from '@/api/accounts'
import { verifyReportUnlockPassword } from '@/api/reportLock'
import { ApiError, apiErrorText } from '@/api/http'
import DailyReportForm, {
  CASH_REGISTER_DENOMINATIONS,
  CASH_REGISTER_EXPECTED_TOTAL,
  cashRegisterDenominationBreakdown,
  computeCashCarryover,
  computeCashRegisterTotal,
  computeDerived,
  normalizeDailyReportFormData,
  createEmptyCashRegisterCounts,
  createEmptyCashRegisterFloat,
  syncPaymentAmountKeysOn,
  type DailyReportFormData,
  type PreviousCashDay,
} from '@/components/DailyReportForm.vue'
import { dailyReportSnapshotKey } from '@/utils/dailyReportDirty'
import {
  formatCurrency, formatSignedCurrency, branchDisplayName, todayJst, formatDateKanji,
  formatAccountingCurrency, formatAccountingNumber, excelAmount, EXCEL_CURRENCY_FORMAT, EXCEL_COUNT_FORMAT,
} from '@/utils/format'
import type ExcelJS from 'exceljs'
import { downloadCustomExcel } from '@/utils/excelExport'
import {
  ECO_THEME_A, renderOffscreenToPdf, el, styleReportRoot, buildReportHeader, reportSectionTitle,
  reportAmountCell, buildApprovalStampBar, type DocumentIssuerMeta,
} from '@/utils/pdfExport'
import {
  saveDraft, getDraft, clearDraft, listDrafts, isNetworkFailure, type DailyReportDraft,
} from '@/utils/dailyReportDraft'

const { t, locale } = useI18n()
const route = useRoute()
const auth = useAuthStore()
const branchStore = useBranchStore()
const canSelectBranch = computed(() => auth.role === 'admin' || auth.role === 'accountant')

const staffList = ref<StaffMember[]>([])
const paymentMethods = ref<PaymentMethodDef[]>([])
const orgInfo = ref<OrganizationInfo | null>(null)
const cashRegisterExpectedTotal = ref(CASH_REGISTER_EXPECTED_TOTAL)
const branchId = ref(auth.branchId ?? '')

// The branch an admin last picked in the dropdown, kept per account so the
// next visit opens where they left off (a branch account has just the one).
const lastBranchKey = () => `daily_report_last_branch:${auth.account}`
function rememberBranch(id: string) {
  try {
    localStorage.setItem(lastBranchKey(), id)
  } catch {
    // Storage unavailable (private mode, quota) — it just isn't remembered.
  }
}
function rememberedBranch(): string | null {
  try {
    return localStorage.getItem(lastBranchKey())
  } catch {
    return null
  }
}
const reportDate = ref(todayJst())
const reportId = ref<number | null>(null)
// The previous calendar day's register snapshot (null when it has no report),
// shown on the form as the difference carried over from yesterday.
const previousCashDay = ref<PreviousCashDay | null | undefined>(undefined)
const submitting = ref(false)

const reportForm = reactive<DailyReportFormData>(normalizeDailyReportFormData({}))
// The form as last loaded / saved (JSON), so typed-in work is never thrown
// away silently by switching branch/date, leaving the page or reloading.
// '' until the first load finishes.
const savedFormJson = ref('')
const formDirty = computed(() => savedFormJson.value !== '' && dailyReportSnapshotKey(reportForm) !== savedFormJson.value)
function markFormSaved() { savedFormJson.value = dailyReportSnapshotKey(reportForm) }
useUnsavedChangesGuard(() => formDirty.value)
// True while a branch/date is being loaded: saving then would send the
// previous day's report id with the new date (and move that report).
const loadingReport = ref(false)
let reportLoadSeq = 0
// The report's server-side updated_at as of the last successful load/save —
// compared against the live server value at sync time to tell whether
// someone else saved a newer version while this device was offline.
const reportUpdatedAt = ref<string | null>(null)
// Whether the form currently on screen came from an unsynced local draft
// rather than the server (see loadReport) — shown so the user knows this
// day still needs to reach the server.
const viewingUnsyncedDraft = ref(false)
const pendingDrafts = ref<DailyReportDraft[]>([])
const syncingDrafts = ref(false)

function refreshPendingDrafts() {
  pendingDrafts.value = listDrafts()
}

// Whether the org has opted into locking past reports at all (an admin sets
// a shared unlock password in Settings) — orgs that never configure one
// behave exactly as before this feature existed. A report is locked once
// its date is before today AND this is true.
const reportLockEnabled = ref(false)
// Reactive today: past midnight the lock banner and its unlock button
// appear (they never did, and every save failed), and the notice below
// offers the new day. Also re-read when the server says a date is locked.
const { today, refresh: refreshToday } = useTodayJst()
// The date this page opened on by default. If the day changes while it is
// still showing that date, say so rather than silently filing a new entry
// under yesterday — or silently switching while yesterday's close is typed.
const defaultReportDate = todayJst()
const dayChangedSinceOpen = computed(() => today.value !== defaultReportDate && reportDate.value === defaultReportDate)
function isDateLocked(date: string) {
  return reportLockEnabled.value && date < today.value
}
// In-memory only (never persisted) — a page reload or navigating to a
// different date re-locks, matching "unlocked for this editing session
// only". Separate tokens because the main form and the history-edit dialog
// can be looking at two different dates at once.
const mainUnlockToken = ref<string | null>(null)
const historyEditUnlockToken = ref<string | null>(null)
const mainFormLocked = computed(() => isDateLocked(reportDate.value) && !mainUnlockToken.value)
const historyEditFormLocked = computed(
  () => !!historyEditDate.value && isDateLocked(historyEditDate.value) && !historyEditUnlockToken.value,
)

/** Prompts for the shared unlock password and verifies it against the
 * server; returns the short-lived unlock token on success, null if the
 * user cancelled or got it wrong (an error is already shown for the
 * latter). */
async function promptForUnlockToken(): Promise<string | null> {
  let password: string
  try {
    const result = await ElMessageBox.prompt(
      t('dailyReport.reportLockPasswordPrompt'),
      t('dailyReport.reportLockTitle'),
      { confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel'), inputType: 'password' },
    )
    password = result.value
  } catch {
    return null // cancelled
  }
  try {
    const { token } = await verifyReportUnlockPassword(password)
    return token
  } catch (err) {
    // Only a rejected password is "wrong password": after too many tries
    // the server refuses even the right one, which must be said as such.
    const codes = err instanceof ApiError ? err.messages() : []
    if (codes.includes('incorrect-password')) ElMessage.error(t('dailyReport.reportLockWrongPassword'))
    else if (codes.includes('too-many-attempts')) ElMessage.error(t('login.tooManyAttempts'))
    else ElMessage.error(apiErrorText(err))
    return null
  }
}

async function handleUnlockMainForm() {
  const token = await promptForUnlockToken()
  if (token) mainUnlockToken.value = token
}

async function handleUnlockHistoryEdit() {
  const token = await promptForUnlockToken()
  if (token) historyEditUnlockToken.value = token
}

const isMobile = useIsMobile()
// Both the PDF download and the print button need this element built off the
// live-editing DOM entirely — target of `fitAndPrint` is reassigned to a
// throwaway node per print (see handlePrint), never the on-screen form.
const printRoot = ref<HTMLElement>()
// minScale: 0 — the daily report must always be exactly one page, so it's
// allowed to shrink as far as needed (see usePrintFit's doc comment; the
// old default of 1 here is exactly what caused printing to never shrink).
const { fitAndPrint } = usePrintFit(printRoot, { marginMm: 10, minScale: 0 })

const pdfDownloading = ref(false)

// e.g. "2026年9月18日_心斎橋店_日報" — a distinct naming convention from
// exportFileName above (underscore-separated, full branch name incl. 店,
// kanji date), asked for specifically for the PDF download.
const pdfFileName = computed(() => {
  const branch = branchStore.list.find((b) => b.id === branchId.value)
  const branchName = branchDisplayName(branch, locale.value, branchId.value)
  return `${formatDateKanji(reportDate.value)}_${branchName}_${t('dailyReport.pdfSuffix')}`
})

/** Formats the report's business date without letting the browser timezone
 * move it to the previous/next day. The weekday follows the active UI
 * language: e.g. 2026年9月22日（星期二） / 2026年9月22日（火曜日）. */
function reportDateWithWeekday(dateStr: string) {
  const [year = 1970, month = 1, day = 1] = dateStr.split('-').map(Number)
  const date = new Date(Date.UTC(year, month - 1, day))
  const weekday = new Intl.DateTimeFormat(locale.value === 'ja' ? 'ja-JP' : 'zh-CN', {
    weekday: 'long', timeZone: 'UTC',
  }).format(date)
  return `${formatDateKanji(dateStr)}（${weekday}）`
}

/** Calendar-day arithmetic for report dates. UTC is deliberate: these are
 * date-only business keys, not instants, so DST/browser timezone must not
 * change which date is considered "the previous day". */
function shiftReportDate(dateStr: string, days: number) {
  const [year = 1970, month = 1, day = 1] = dateStr.split('-').map(Number)
  const date = new Date(Date.UTC(year, month - 1, day + days))
  return date.toISOString().slice(0, 10)
}

// A4 at 96dpi is ~794px wide — same convention as the supplier/monthly-
// analysis PDFs (renderOffscreenToPdf scales this down to fit one page,
// never up, so 1px here stays close to 1 printed px to reason about).
const PDF_PAGE_WIDTH_PX = 794

/** One 面额 row's <tr> for the PDF's cash-register table — quantity always
 * shows the actual total the subtotal was computed from (the entered count
 * plus this report's own float), with the breakdown in small text underneath
 * whenever a float contributed, so "数量" can never look inconsistent with
 * "小计". */
function buildCashRegisterRow(
  denomination: number,
  counts: DailyReportFormData['cashRegisterCounts'],
  cashRegisterFloat: DailyReportFormData['cashRegisterFloat'],
) {
  const breakdown = cashRegisterDenominationBreakdown(denomination, counts, cashRegisterFloat)
  const tr = document.createElement('tr')
  const cellStyle: Partial<CSSStyleDeclaration> = {
    padding: '4px 6px',
    borderBottom: `1px solid ${ECO_THEME_A.hairline}`,
    color: ECO_THEME_A.ink,
    backgroundColor: '#FFFFFF',
  }
  tr.appendChild(el('td', { ...cellStyle, fontWeight: '700', whiteSpace: 'nowrap' }, formatAccountingCurrency(denomination)))
  const qtyCell = el('td', { ...cellStyle, textAlign: 'center', whiteSpace: 'nowrap' })
  qtyCell.appendChild(el('div', { fontWeight: '700' }, formatAccountingNumber(breakdown.totalQuantity)))
  if (breakdown.floatQuantity) {
    qtyCell.appendChild(el('div', { fontSize: '9.5px', color: ECO_THEME_A.muted }, `(${breakdown.rawQuantity}+${breakdown.floatQuantity})`))
  }
  tr.appendChild(qtyCell)
  tr.appendChild(el('td', {
    ...cellStyle, textAlign: 'right', fontWeight: '700', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums',
  }, formatAccountingCurrency(breakdown.subtotal)))
  return tr
}

function buildCashRegisterTable(
  denominations: readonly number[],
  counts: DailyReportFormData['cashRegisterCounts'],
  cashRegisterFloat: DailyReportFormData['cashRegisterFloat'],
) {
  const table = el('table', {
    width: '100%', borderCollapse: 'collapse', fontSize: '11.5px', backgroundColor: '#FFFFFF',
  })
  const headRow = document.createElement('tr')
  const headStyle: Partial<CSSStyleDeclaration> = {
    padding: '5px 6px',
    borderTop: `1px solid ${ECO_THEME_A.border}`,
    borderBottom: `2px solid ${ECO_THEME_A.accent}`,
    backgroundColor: '#FFFFFF',
    fontWeight: '800',
    fontSize: '11px',
    color: ECO_THEME_A.ink,
    whiteSpace: 'nowrap',
  }
  headRow.appendChild(el('th', { ...headStyle, textAlign: 'left' }, t('dailyReport.cashRegisterDenomination')))
  headRow.appendChild(el('th', { ...headStyle, textAlign: 'center' }, t('dailyReport.cashRegisterQuantity')))
  headRow.appendChild(el('th', { ...headStyle, textAlign: 'right' }, t('dailyReport.cashRegisterSubtotal')))
  table.appendChild(headRow)
  for (const denomination of denominations) {
    table.appendChild(buildCashRegisterRow(denomination, counts, cashRegisterFloat))
  }
  return table
}

/**
 * Builds a compact, purpose-made one-page print document — not a
 * screenshot of the live editable form (that approach kept causing
 * problems: theme-dependent colors, disabled-input styling that read as
 * unreadable "black boxes" in dark mode, and forcing a tall interactive
 * layout to shrink-to-fit made every font tiny). Every color here is a
 * literal black/white/gray, independent of the app's light/dark theme or
 * any Element Plus component, so none of that can recur. Always reads
 * fresh payment-method and cash-register-default master data (passed in
 * by the caller) rather than this view's own page-load-time copies, since
 * DailyReportForm lets staff edit both without leaving this page.
 */
function buildDailyReportPdf(
  root: HTMLElement,
  branchName: string,
  freshMethods: PaymentMethodDef[],
  freshCashDefaults: CashRegisterDefaults,
  previousDay: PreviousCashDay | null,
) {
  const derived = computeDerived(reportForm, freshMethods)
  const branchObj = branchStore.list.find((b) => b.id === branchId.value)
  const showMorningSplit = branchObj?.enableMorningSplit ?? true
  const showCashRegister = branchObj?.enableCashRegisterCount ?? true
  const showTaxInvoice = auth.hasFeature('tax')
  const showReportNote = branchObj?.enableReportNote ?? true

  styleReportRoot(root)

  // 1. Eco-Print Theme A Header — branch title on left, non-wrapping full date+weekday on right!
  const issuer: DocumentIssuerMeta = {
    orgName: orgInfo.value ? (locale.value === 'ja' ? orgInfo.value.nameJa : orgInfo.value.nameZh) : '',
    branchName,
    postalCode: orgInfo.value?.postalCode,
    address: orgInfo.value?.address,
    phone: orgInfo.value?.phone,
    invoiceNumber: showTaxInvoice ? orgInfo.value?.invoiceNumber : undefined,
    representative: staffName(reportForm.personInCharge) || orgInfo.value?.representative || '—',
    printedAt: todayJst(),
    englishSubtitle: 'DAILY SALES REPORT',
    periodText: reportDateWithWeekday(reportDate.value),
  }
  root.appendChild(buildReportHeader(`${branchName}　${t('dailyReport.pdfSuffix')}`, t('dailyReport.pdfSuffix'), issuer))

  // 2. Core KPI Cards (Pure-white Eco-Print rounded cards; Revenue highlighted with Teal border)
  const totalRev = reportForm.totalRevenue ?? 0
  const totalCust = reportForm.totalCustomers ?? 0
  const avgSpendVal = totalCust > 0 ? Math.round(totalRev / totalCust) : 0
  const heroRow = el('div', { display: 'grid', gridTemplateColumns: '1.3fr 0.9fr 0.9fr 1fr', gap: '10px', marginBottom: '12px' })
  const heroItems: { label: string; value: string; accent?: boolean }[] = [
    { label: t('dailyReport.totalRevenue'), value: formatAccountingCurrency(totalRev), accent: true },
    { label: t('dailyReport.totalCustomers'), value: formatAccountingNumber(totalCust) },
    { label: t('dailyReport.groupCount'), value: formatAccountingNumber(reportForm.groupCount ?? 0) },
    { label: t('dashboard.avgSpend'), value: formatAccountingCurrency(avgSpendVal) },
  ]
  for (const item of heroItems) {
    const box = el('div', {
      border: item.accent ? `1.5px solid ${ECO_THEME_A.accent}` : `1px solid ${ECO_THEME_A.border}`,
      borderRadius: '8px',
      padding: '10px 12px',
      backgroundColor: '#FFFFFF',
    })
    box.appendChild(el('div', { fontSize: '10.5px', fontWeight: '700', color: ECO_THEME_A.muted, marginBottom: '4px', whiteSpace: 'nowrap' }, item.label))
    box.appendChild(el('div', {
      fontSize: item.accent ? '22px' : '18px',
      fontWeight: '800',
      color: item.accent ? ECO_THEME_A.accent : ECO_THEME_A.ink,
      fontVariantNumeric: 'tabular-nums',
      whiteSpace: 'nowrap',
    }, item.value))
    heroRow.appendChild(box)
  }
  root.appendChild(heroRow)

  // 3. AM/PM split (only if enabled on this branch)
  if (showMorningSplit) {
    const splitGrid = el('div', { display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: '6px', marginBottom: '14px' })
    const splitItems: [string, string][] = [
      [t('dailyReport.morningRevenue'), formatAccountingCurrency(reportForm.morningRevenue ?? 0)],
      [t('dailyReport.morningCustomers'), formatAccountingNumber(reportForm.morningCustomers ?? 0)],
      [t('dailyReport.morningGroupCount'), formatAccountingNumber(reportForm.morningGroupCount ?? 0)],
      [t('dailyReport.afternoonRevenueAuto'), formatAccountingCurrency(derived.afternoonRevenue)],
      [t('dailyReport.afternoonCustomersAuto'), formatAccountingNumber(derived.afternoonCustomers)],
      [t('dailyReport.afternoonGroupCountAuto'), formatAccountingNumber(derived.afternoonGroupCount)],
    ]
    for (const [label, value] of splitItems) {
      const box = el('div', {
        border: `1px solid ${ECO_THEME_A.hairline}`, borderRadius: '6px', padding: '6px 10px', backgroundColor: '#FFFFFF',
      })
      box.appendChild(el('div', { fontSize: '10px', fontWeight: '600', color: ECO_THEME_A.muted, marginBottom: '2px', whiteSpace: 'nowrap' }, label))
      box.appendChild(el('div', { fontSize: '13.5px', fontWeight: '800', color: ECO_THEME_A.ink, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }, value))
      splitGrid.appendChild(box)
    }
    root.appendChild(splitGrid)
  }

  // 4. Payment methods
  const pmSection = el('div', { marginBottom: '14px' })
  pmSection.appendChild(reportSectionTitle(t('dailyReport.paymentMethodsTitle')))
  const pmTable = el('table', { width: '100%', borderCollapse: 'collapse', fontSize: '12px', backgroundColor: '#FFFFFF' })
  for (const method of freshMethods) {
    const amount = paymentMethodAmount(method, derived)
    if (!method.protected && !amount) continue
    const row = document.createElement('tr')
    row.appendChild(el('td', {
      padding: '5px 8px', borderBottom: `1px solid ${ECO_THEME_A.hairline}`, fontWeight: '600', color: ECO_THEME_A.ink,
    }, paymentMethodLabel(method)))
    row.appendChild(reportAmountCell(formatAccountingCurrency(amount), { bold: true }))
    pmTable.appendChild(row)
  }
  pmSection.appendChild(pmTable)
  root.appendChild(pmSection)

  // 5. Cash register (only if enabled on this branch)
  if (showCashRegister) {
    const crSection = el('div', { marginBottom: '14px' })
    crSection.appendChild(reportSectionTitle(t('dailyReport.cashRegisterTitle')))
    const crGrid = el('div', { display: 'flex', gap: '16px', marginBottom: '8px' })
    crGrid.appendChild(buildCashRegisterTable(
      CASH_REGISTER_DENOMINATIONS.slice(0, 5), reportForm.cashRegisterCounts, reportForm.cashRegisterFloat,
    ))
    crGrid.appendChild(buildCashRegisterTable(
      CASH_REGISTER_DENOMINATIONS.slice(5), reportForm.cashRegisterCounts, reportForm.cashRegisterFloat,
    ))
    crSection.appendChild(crGrid)

    const actualTotal = computeCashRegisterTotal(reportForm.cashRegisterCounts, reportForm.cashRegisterFloat)
    const expectedTotal = freshCashDefaults.expectedTotal
    const diff = actualTotal - expectedTotal
    const diffText = diff === 0
      ? t('dailyReport.cashRegisterMatch')
      : diff > 0
        ? t('dailyReport.cashRegisterOver', { amount: formatCurrency(diff) })
        : t('dailyReport.cashRegisterShort', { amount: formatCurrency(Math.abs(diff)) })

    const crSummary = el('div', {
      display: 'flex', justifyContent: 'space-between', fontSize: '12px', fontWeight: '700',
      color: ECO_THEME_A.ink, paddingTop: '4px',
    })
    crSummary.appendChild(el('div', { whiteSpace: 'nowrap' }, `${t('dailyReport.cashRegisterExpected')}：${formatAccountingCurrency(expectedTotal)}`))
    crSummary.appendChild(el('div', { whiteSpace: 'nowrap' }, `${t('dailyReport.cashRegisterActual')}：${formatAccountingCurrency(actualTotal)}`))
    crSummary.appendChild(el('div', { whiteSpace: 'nowrap', color: diff === 0 ? ECO_THEME_A.accent : ECO_THEME_A.danger }, `${t('dailyReport.cashRegisterDifference')}：${diffText}`))
    crSection.appendChild(crSummary)

    const carryoverBox = el('div', {
      marginTop: '6px', padding: '7px 12px', border: `1px solid ${ECO_THEME_A.border}`, borderRadius: '6px',
      backgroundColor: '#FFFFFF', fontSize: '11.5px', fontWeight: '600', color: ECO_THEME_A.ink,
    })
    if (previousDay) {
      const { previousDifference, todayDifference } = computeCashCarryover(diff, expectedTotal, previousDay)
      const reconciliation = el('div', { display: 'flex', justifyContent: 'space-between', gap: '16px' })
      reconciliation.appendChild(el(
        'div', { whiteSpace: 'nowrap', color: ECO_THEME_A.muted },
        `${t('dailyReport.cashRegisterPreviousCarryover')}（${formatDateKanji(previousDay.date)}）：${formatSignedCurrency(previousDifference)}`,
      ))
      reconciliation.appendChild(el(
        'div', { fontWeight: '800', whiteSpace: 'nowrap' },
        `${t('dailyReport.cashRegisterTodayDifference')}：${formatSignedCurrency(todayDifference)}`,
      ))
      carryoverBox.appendChild(reconciliation)
    } else {
      carryoverBox.appendChild(el('div', { color: ECO_THEME_A.muted }, t('dailyReport.cashRegisterPreviousDayUnavailable')))
    }
    crSection.appendChild(carryoverBox)
    root.appendChild(crSection)
  }

  // 6. Expenses — Eco-Print Theme A
  const expenseSection = el('div', { marginBottom: '14px' })
  const expenseHeader = el('div', {
    display: 'flex', justifyContent: 'space-between', alignItems: 'baseline',
    fontSize: '13.5px', fontWeight: '800', marginBottom: '8px',
    borderLeft: `3px solid ${ECO_THEME_A.accent}`, paddingLeft: '9px', color: ECO_THEME_A.ink,
  })
  expenseHeader.appendChild(el('span', {}, t('dailyReport.expenseTitle')))
  expenseHeader.appendChild(el('span', { color: ECO_THEME_A.accent, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }, `${t('dailyReport.expenseTotal')}：${formatCurrency(derived.expenseTotal)}`))
  expenseSection.appendChild(expenseHeader)

  const nonEmptyExpenses = reportForm.expenses.filter((row) => row.itemName.trim() || row.amount || row.purpose.trim())
  if (nonEmptyExpenses.length) {
    const expTable = el('table', { width: '100%', borderCollapse: 'collapse', fontSize: '11.5px', tableLayout: 'fixed', backgroundColor: '#FFFFFF' })
    const headRow = document.createElement('tr')
    const expCols: [string, string, 'left' | 'right' | 'center'][] = showTaxInvoice
      ? [
        [t('dailyReport.expenseItemCol'), '26%', 'left'],
        [t('accounting.categoryPlaceholder'), '16%', 'left'],
        [t('accounting.taxRate'), '11%', 'center'],
        [t('purchasing.amountAuto'), '16%', 'right'],
        [t('dailyReport.expensePurposeCol'), '31%', 'left'],
      ]
      : [
        [t('dailyReport.expenseItemCol'), '30%', 'left'],
        [t('accounting.categoryPlaceholder'), '18%', 'left'],
        [t('purchasing.amountAuto'), '18%', 'right'],
        [t('dailyReport.expensePurposeCol'), '34%', 'left'],
      ]
    for (const [label, width, align] of expCols) {
      headRow.appendChild(el('th', {
        width, padding: '6px 6px',
        borderTop: `1px solid ${ECO_THEME_A.border}`,
        borderBottom: `2px solid ${ECO_THEME_A.accent}`,
        backgroundColor: '#FFFFFF', textAlign: align, fontWeight: '800', fontSize: '11px',
        color: ECO_THEME_A.ink, whiteSpace: 'nowrap',
      }, label))
    }
    expTable.appendChild(headRow)
    for (const expense of nonEmptyExpenses) {
      const row = document.createElement('tr')
      const wrapStyle: Partial<CSSStyleDeclaration> = {
        padding: '6px 6px', borderBottom: `1px solid ${ECO_THEME_A.hairline}`,
        wordBreak: 'break-word', color: ECO_THEME_A.ink, backgroundColor: '#FFFFFF',
      }
      const catLabel = expense.category ? t(`accounting.categories.${expense.category}`) : '—'
      const taxLabel = expense.taxRate ? t(`accounting.taxRates.${expense.taxRate}`) : '—'
      row.appendChild(el('td', { ...wrapStyle, fontWeight: '700' }, expense.itemName))
      row.appendChild(el('td', { ...wrapStyle, color: ECO_THEME_A.muted }, catLabel))
      if (showTaxInvoice) {
        row.appendChild(el('td', { ...wrapStyle, textAlign: 'center', fontWeight: '600', whiteSpace: 'nowrap', color: ECO_THEME_A.muted }, taxLabel))
      }
      row.appendChild(el('td', { ...wrapStyle, textAlign: 'right', fontWeight: '800', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }, formatAccountingCurrency(expense.amount ?? 0)))
      row.appendChild(el('td', { ...wrapStyle, color: ECO_THEME_A.muted }, expense.purpose))
      expTable.appendChild(row)
    }
    expenseSection.appendChild(expTable)
  }
  root.appendChild(expenseSection)

  // 6b. Daily report note
  if (showReportNote && reportForm.note?.trim()) {
    const noteSection = el('div', { marginBottom: '14px' })
    noteSection.appendChild(reportSectionTitle(t('dailyReport.noteTitle')))
    noteSection.appendChild(el('div', {
      border: `1px solid ${ECO_THEME_A.border}`, borderRadius: '8px', padding: '8px 12px',
      fontSize: '12px', lineHeight: '1.55', whiteSpace: 'pre-wrap', color: ECO_THEME_A.ink, backgroundColor: '#FFFFFF',
    }, reportForm.note.trim()))
    root.appendChild(noteSection)
  }

  // 7. Cash remaining — Eco-Print Teal-bordered pure white card + approval seals
  const remainingBox = el('div', {
    border: `2px solid ${ECO_THEME_A.accent}`, borderRadius: '10px', padding: '11px 16px',
    backgroundColor: '#FFFFFF', display: 'flex', justifyContent: 'space-between', alignItems: 'center',
  })
  remainingBox.appendChild(el('div', { fontSize: '14px', fontWeight: '800', color: ECO_THEME_A.ink }, t('dailyReport.cashRemaining')))
  remainingBox.appendChild(el('div', {
    fontSize: '23px', fontWeight: '800', color: ECO_THEME_A.accent, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap',
  }, formatAccountingCurrency(derived.cashRemaining)))
  root.appendChild(remainingBox)
  root.appendChild(buildApprovalStampBar(['承認', '確認', '担当']))
}

/** True when a float record actually holds a recorded value — a report
 * saved before floats existed (or a brand-new branch) comes back all-null. */
function floatIsRecorded(cashRegisterFloat: DailyReportFormData['cashRegisterFloat'] | undefined) {
  return !!cashRegisterFloat && Object.values(cashRegisterFloat).some((v) => v != null)
}

/**
 * What the report for `date` needs from the days before it:
 *  - `carryDay`: strictly the previous calendar day, to split today's
 *    cumulative register difference into "carried from yesterday" and
 *    "arising today" — null when there is no report for that day (the split
 *    can't be known then, and we say so rather than blame today for it).
 *  - `prefillFloat`: the float a not-yet-saved report starts from — the
 *    latest earlier report's own float (so a closed day in between doesn't
 *    break the chain), or null when no earlier report recorded one.
 * A locally saved previous-day draft is newer than the server copy and wins
 * for its own day, matching loadReport's draft-wins rule.
 */
async function loadPreviousCashDay(branch: string, date: string) {
  const previousDate = shiftReportDate(date, -1)
  const prior = await fetchPreviousDailyReport(branch, date)
  const draft = getDraft(branch, previousDate)
  const priorIsYesterday = prior?.date === previousDate
  let carryDay: PreviousCashDay | null = null
  let prefillFloat: DailyReportFormData['cashRegisterFloat'] | null = floatIsRecorded(prior?.cashRegisterFloat)
    ? prior!.cashRegisterFloat
    : null
  if (draft) {
    // A draft saved before floats existed has none — keep the server's.
    const draftFloat = floatIsRecorded(draft.data.cashRegisterFloat)
      ? draft.data.cashRegisterFloat
      : (priorIsYesterday ? prior!.cashRegisterFloat : {})
    carryDay = { date: previousDate, cashRegisterCounts: draft.data.cashRegisterCounts, cashRegisterFloat: draftFloat }
    if (floatIsRecorded(draftFloat)) prefillFloat = draftFloat
  } else if (priorIsYesterday) {
    carryDay = { date: previousDate, cashRegisterCounts: prior!.cashRegisterCounts, cashRegisterFloat: prior!.cashRegisterFloat }
  }
  // 本日の現金残高 of the day before, for the auto 昨日不足分 row of an unsaved
  // report: the local draft when there is one (it's newer than the server),
  // otherwise the server's own figure for the latest earlier report.
  function previousCashRemaining(methods: PaymentMethodDef[]): number | null {
    if (draft) return computeDerived(normalizeDailyReportFormData(draft.data), methods).cashRemaining
    return prior ? prior.cashRemaining : null
  }
  return { carryDay, prefillFloat, previousCashRemaining }
}

/**
 * Fresh, not this view's page-load-time paymentMethods/cashRegister* refs —
 * DailyReportForm lets staff rename/add/delete payment methods and edit the
 * register defaults/expected total without leaving this page, and a
 * PDF/print requested right after such a change must reflect it. Shared by
 * both handleDownloadPdf and handlePrint so they always build the exact same
 * document from the exact same data.
 */
async function loadPrintableSnapshot() {
  const [freshMethods, freshCashDefaults, { carryDay: previousDay }] = await Promise.all([
    fetchPaymentMethods(branchId.value),
    fetchCashRegisterDefaults(branchId.value),
    loadPreviousCashDay(branchId.value, reportDate.value),
  ])
  const branch = branchStore.list.find((b) => b.id === branchId.value)
  const branchName = branchDisplayName(branch, locale.value, branchId.value)
  return { freshMethods, freshCashDefaults, previousDay, branchName }
}

async function handleDownloadPdf() {
  pdfDownloading.value = true
  try {
    const { freshMethods, freshCashDefaults, previousDay, branchName } = await loadPrintableSnapshot()
    await renderOffscreenToPdf(
      pdfFileName.value,
      PDF_PAGE_WIDTH_PX,
      (root) => buildDailyReportPdf(root, branchName, freshMethods, freshCashDefaults, previousDay),
    )
  } finally {
    pdfDownloading.value = false
  }
}

const printing = ref(false)

/**
 * Prints the same compact one-page document buildDailyReportPdf produces for
 * the PDF download — not the live editable form (that used to be the print
 * target via a plain zoom-to-fit, which is what left this at two pages: the
 * editing layout is simply taller than one A4 page). The document is built
 * into a throwaway node (see .print-only-document in global.css) rather than
 * the on-screen form, then handed to the same fitAndPrint shrink-to-fit used
 * everywhere else in the app.
 */
async function handlePrint() {
  printing.value = true
  const originalTitle = document.title
  const root = document.createElement('div')
  root.className = 'print-only-document'
  root.style.width = `${PDF_PAGE_WIDTH_PX}px`
  document.body.appendChild(root)
  // Must go on <body>, not scoped CSS — #app has to disappear entirely for
  // the print pass, and a component's `scoped` styles can't reach either
  // <body> or #app (see the .is-printing-report rule in global.css).
  document.body.classList.add('is-printing-report')
  try {
    const { freshMethods, freshCashDefaults, previousDay, branchName } = await loadPrintableSnapshot()
    buildDailyReportPdf(root, branchName, freshMethods, freshCashDefaults, previousDay)
    printRoot.value = root
    document.title = exportFileName.value
    // Waits for the browser's `afterprint` — not just for window.print() to
    // return — so this doesn't tear the print node down (below) while the
    // browser is still paginating from it. See usePrintFit's own doc
    // comment for why that race was exactly what left printing at two pages.
    await fitAndPrint()
  } finally {
    // originalTitle/is-printing-report/printRoot/root/printing must all be
    // restored even if loadPrintableSnapshot, buildDailyReportPdf, or
    // fitAndPrint itself throws — never left mid-print on an error.
    document.title = originalTitle
    printRoot.value = undefined
    document.body.classList.remove('is-printing-report')
    if (root.isConnected) root.remove()
    printing.value = false
  }
}

const historyDialogVisible = ref(false)
const historyLoading = ref(false)
const historyEntries = ref<DailyReportHistoryEntry[]>([])
// Browsing history by business date (independent of whatever date the main
// form happens to have loaded) — otherwise a day edited many times just
// shows as an undifferentiated pile of timestamps with no way to jump to
// a different date without leaving the dialog.
const historyFilterDate = ref('')
const historyEditDialogVisible = ref(false)
const historyEditSubmitting = ref(false)
const historyEditForm = ref<DailyReportFormData | null>(null)
const historyEditDate = ref('')

function staffName(id: string) {
  return staffDisplayName(staffList.value, id, t('staff.statusInactive'))
}

function branchLabel(id: string) {
  return branchDisplayName(branchStore.list.find((b) => b.id === id), locale.value, id)
}

function formatDateTime(iso: string) {
  const date = new Date(iso)
  return date.toLocaleString(undefined, {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

async function loadReport() {
  // A chain with no branch yet has no report to load.
  if (!branchId.value) return
  // Only the latest request may fill the form: switching date twice quickly
  // must not let the slower, older response land last.
  const seq = ++reportLoadSeq
  loadingReport.value = true
  try {
    await fillReport(seq)
  } finally {
    if (seq === reportLoadSeq) loadingReport.value = false
  }
}

async function fillReport(seq: number) {
  const [staff, methods, seed, cashRegisterDefaults, previous] = await Promise.all([
    fetchStaffByBranch(branchId.value, { includeInactive: true }),
    fetchPaymentMethods(branchId.value),
    fetchDailyReport(branchId.value, reportDate.value),
    fetchCashRegisterDefaults(branchId.value),
    loadPreviousCashDay(branchId.value, reportDate.value),
  ])
  if (seq !== reportLoadSeq) return
  previousCashDay.value = previous.carryDay

  staffList.value = staff
  paymentMethods.value = methods
  // Only used for the Excel export — DailyReportForm.vue fetches and owns
  // its own copy for the on-screen comparison/editing.
  cashRegisterExpectedTotal.value = cashRegisterDefaults.expectedTotal

  reportId.value = seed.id
  reportUpdatedAt.value = seed.updatedAt

  // An unsynced local draft for this exact branch+date wins over whatever
  // the server just returned — that server copy predates the offline edit
  // (or the report doesn't exist there yet), so showing it instead would
  // make the user think their earlier work was lost.
  const draft = getDraft(branchId.value, reportDate.value)
  viewingUnsyncedDraft.value = !!draft
  const source = draft ? draft.data : seed

  reportForm.personInCharge = source.personInCharge
  reportForm.totalRevenue = source.totalRevenue
  reportForm.totalCustomers = source.totalCustomers
  reportForm.groupCount = source.groupCount
  reportForm.morningRevenue = source.morningRevenue
  reportForm.morningCustomers = source.morningCustomers
  reportForm.morningGroupCount = source.morningGroupCount
  reportForm.paymentAmounts = { ...source.paymentAmounts }
  reportForm.expenses = source.expenses.map((e) => ({ ...e }))
  reportForm.cashRegisterCounts = {
    ...createEmptyCashRegisterCounts(),
    ...source.cashRegisterCounts,
  }
  reportForm.note = source.note ?? ''
  // The float belongs to the report. A saved report (or a draft that has
  // one) keeps its own; a day nobody has saved yet starts from the previous
  // report's float, falling back to the branch's old default only when there
  // is nothing earlier to read (first report of a branch).
  // 昨日不足分 (the auto payment row) of a day nobody has saved yet is the
  // previous day's shortfall; a saved report keeps what the server stored.
  const autoMethod = methods.find((m) => m.autoSource && m.active)
  if (autoMethod && seed.id === null && !draft) {
    const remaining = previous.previousCashRemaining(methods)
    reportForm.paymentAmounts[String(autoMethod.id)] = remaining !== null && remaining < 0 ? -remaining : 0
  }
  // Sync payment method keys right here before snapshotting so child forms'
  // own async loadReferenceData() never mutates paymentAmounts into a false dirty state.
  syncPaymentAmountKeysOn(reportForm.paymentAmounts, methods)

  const ownFloat = floatIsRecorded(source.cashRegisterFloat) ? source.cashRegisterFloat : null
  const savedFloat = seed.id !== null ? seed.cashRegisterFloat : null
  reportForm.cashRegisterFloat = {
    ...createEmptyCashRegisterFloat(),
    ...(ownFloat ?? savedFloat ?? previous.prefillFloat ?? cashRegisterDefaults.denominationDefaults),
  }
  await nextTick()
  markFormSaved()
}

let mountedReady = false

onMounted(async () => {
  await branchStore.ensureLoaded()
  if (!canSelectBranch.value) {
    branchId.value = auth.branchId ?? branchId.value
  } else if (typeof route.query.branch === 'string' && route.query.branch) {
    branchId.value = route.query.branch
  } else {
    const remembered = rememberedBranch()
    branchId.value = branchStore.list.find((b) => b.id === remembered)?.id ?? branchStore.list[0]?.id ?? ''
  }
  if (typeof route.query.date === 'string' && route.query.date) {
    reportDate.value = route.query.date
  }
  mountedReady = true
  await loadReport()
  fetchOrganization().then((org) => {
    orgInfo.value = org
    reportLockEnabled.value = org.reportUnlockPasswordSet
  }).catch(() => {})
  refreshPendingDrafts()
  // Best-effort: try once at page load (in case connectivity came back while
  // the tab was closed) and again whenever the browser reports the network
  // coming back up. Both are silent unless there's actually a conflict to
  // ask the user about — see syncAllDrafts.
  void syncAllDrafts()
  window.addEventListener('online', syncAllDrafts)
})

onBeforeUnmount(() => {
  window.removeEventListener('online', syncAllDrafts)
})

// Set while a refused switch puts the old branch/date back, so that
// restoring them does not load (or ask) again.
let revertingSwitch = false
watch([branchId, reportDate], async (_next, [oldBranch, oldDate]) => {
  if (!mountedReady) return
  if (revertingSwitch) { revertingSwitch = false; return }
  if (formDirty.value && !(await confirmDiscardChanges())) {
    revertingSwitch = true
    branchId.value = oldBranch
    reportDate.value = oldDate
    return
  }
  mainUnlockToken.value = null
  loadReport()
})

/** The server's validation reason for a rejected save. Without this a 400
 * only reached the generic "unexpected error" toast, so nothing told the user
 * the amounts had NOT been saved (and why) — it just looked like the edit
 * silently didn't stick after a refresh. */
function saveRejectedText(err: ApiError) {
  const reasons = err.displayMessages()
  return reasons.length ? `${t('dailyReport.saveRejected')}${reasons.join(' / ')}` : t('common.unexpectedError')
}

async function handleSubmit() {
  if (loadingReport.value || submitting.value) return
  submitting.value = true
  try {
    const derived = computeDerived(reportForm, paymentMethods.value)
    const snapshot = JSON.parse(JSON.stringify(reportForm))
    try {
      reportId.value = await saveDailyReport(
        reportId.value, branchId.value, reportDate.value, snapshot, mainUnlockToken.value ?? undefined,
      )
      await saveDailyReportHistorySnapshot({
        branchId: branchId.value,
        date: reportDate.value,
        cashRemaining: derived.cashRemaining,
        data: snapshot,
      })
      clearDraft(branchId.value, reportDate.value)
      refreshPendingDrafts()
      viewingUnsyncedDraft.value = false
      savedFormJson.value = dailyReportSnapshotKey(snapshot)
      const fresh = await fetchDailyReport(branchId.value, reportDate.value)
      reportUpdatedAt.value = fresh.updatedAt
      ElMessage.success(t('dailyReport.savedSuccess'))
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        // The unlock token expired (or was never obtained) between opening
        // the report and hitting save — re-lock so the button reappears
        // instead of silently retrying as if it were a network blip.
        mainUnlockToken.value = null
        refreshToday()
        ElMessage.error(t('dailyReport.reportLockExpired'))
        return
      }
      if (err instanceof ApiError && err.status === 400) {
        ElMessage.error(saveRejectedText(err))
        return
      }
      if (!isNetworkFailure(err)) throw err
      // Offline (or the server is unreachable) — keep the entry instead of
      // losing it. `reportUpdatedAt` is the last version we know the server
      // actually has, so syncAllDrafts can tell later whether someone else
      // also saved this day while we were offline.
      saveDraft({
        branchId: branchId.value, date: reportDate.value, data: snapshot,
        baseUpdatedAt: reportUpdatedAt.value, savedLocallyAt: new Date().toISOString(),
      })
      refreshPendingDrafts()
      viewingUnsyncedDraft.value = true
      // Kept on this device as a draft, so leaving now loses nothing.
      savedFormJson.value = dailyReportSnapshotKey(snapshot)
      ElMessage({ type: 'warning', message: t('dailyReport.savedLocallyOffline'), duration: 5000 })
    }
  } finally {
    submitting.value = false
  }
}

/** Pushes one offline draft to the server. Returns whether it synced clean,
 * hit a conflict (the server has a newer save than the draft was based on),
 * or simply failed again (still offline) — the last two both leave the
 * draft in place for a later retry. A real validation error (not a network
 * failure) is left to propagate — silently discarding a draft over that
 * would lose real data instead of protecting it. */
async function syncOneDraft(draft: DailyReportDraft): Promise<'synced' | 'conflict' | 'still-offline'> {
  const current = await fetchDailyReport(draft.branchId, draft.date)
  // Any save the draft did not start from is a conflict — including the day
  // having been created elsewhere after this draft was made offline (no
  // base): pushing the draft then silently replaced that newer save.
  if ((current.updatedAt ?? null) !== (draft.baseUpdatedAt ?? null)) {
    return 'conflict'
  }
  const methods = await fetchPaymentMethods(draft.branchId)
  const derived = computeDerived(draft.data, methods)
  await saveDailyReport(current.id, draft.branchId, draft.date, draft.data)
  await saveDailyReportHistorySnapshot({
    branchId: draft.branchId, date: draft.date, cashRemaining: derived.cashRemaining, data: draft.data,
  })
  clearDraft(draft.branchId, draft.date)
  return 'synced'
}

async function syncAllDrafts() {
  if (syncingDrafts.value) return
  syncingDrafts.value = true
  try {
    const drafts = listDrafts()
    let syncedAny = false
    // Drafts the server refuses stay on this device (nothing is lost) and
    // are named once, instead of the first refusal aborting the whole sync.
    const lockedDates: string[] = []
    const rejectedDates: string[] = []
    for (const draft of drafts) {
      let outcome: 'synced' | 'conflict' | 'still-offline' | 'locked' | 'rejected'
      try {
        outcome = await syncOneDraft(draft)
      } catch (err) {
        if (isNetworkFailure(err)) outcome = 'still-offline'
        else if (err instanceof ApiError && err.status === 403) outcome = 'locked'
        else if (err instanceof ApiError && err.status === 400) outcome = 'rejected'
        else throw err
      }
      if (outcome === 'synced') syncedAny = true
      else if (outcome === 'conflict') await resolveDraftConflict(draft)
      else if (outcome === 'locked') lockedDates.push(draft.date)
      else if (outcome === 'rejected') rejectedDates.push(draft.date)
    }
    refreshPendingDrafts()
    if (lockedDates.length) {
      ElMessage({ type: 'warning', duration: 8000, message: t('dailyReport.draftLockedNotSynced', { dates: lockedDates.join('、') }) })
    }
    if (rejectedDates.length) {
      ElMessage({ type: 'warning', duration: 8000, message: t('dailyReport.draftRejectedNotSynced', { dates: rejectedDates.join('、') }) })
    }
    if (syncedAny) {
      ElMessage.success(t('dailyReport.draftSyncSuccess'))
      // Never reload over what the user is typing right now.
      if (!getDraft(branchId.value, reportDate.value) && !formDirty.value) await loadReport()
    }
  } finally {
    syncingDrafts.value = false
  }
}

/** The server has a save newer than what this draft was based on — ask
 * which one should win rather than guessing. "Use local" force-pushes the
 * draft over it; "use server" just discards the draft. Leaving the dialog
 * without choosing (Escape/backdrop) keeps the draft pending — it'll be
 * asked about again on the next sync attempt, nothing is lost either way. */
async function resolveDraftConflict(draft: DailyReportDraft) {
  try {
    await ElMessageBox.confirm(
      t('dailyReport.draftConflictMessage', { date: draft.date }),
      t('dailyReport.draftConflictTitle'),
      {
        type: 'warning',
        confirmButtonText: t('dailyReport.draftConflictUseLocal'),
        cancelButtonText: t('dailyReport.draftConflictUseServer'),
        distinguishCancelAndClose: true,
      },
    )
    const current = await fetchDailyReport(draft.branchId, draft.date)
    const methods = await fetchPaymentMethods(draft.branchId)
    const derived = computeDerived(draft.data, methods)
    await saveDailyReport(current.id, draft.branchId, draft.date, draft.data)
    await saveDailyReportHistorySnapshot({
      branchId: draft.branchId, date: draft.date, cashRemaining: derived.cashRemaining, data: draft.data,
    })
    clearDraft(draft.branchId, draft.date)
  } catch (action) {
    if (action === 'cancel') clearDraft(draft.branchId, draft.date)
    // 'close' (Escape/backdrop): leave the draft pending, decide next time.
  }
}

async function refreshHistoryList() {
  historyLoading.value = true
  try {
    historyEntries.value = await fetchDailyReportHistory(branchId.value, historyFilterDate.value)
  } finally {
    historyLoading.value = false
  }
}

async function openHistory() {
  historyFilterDate.value = reportDate.value
  historyDialogVisible.value = true
  await refreshHistoryList()
}

watch(historyFilterDate, () => {
  if (historyDialogVisible.value) refreshHistoryList()
})

// Same "carried from yesterday" split as the main form, for the day being
// edited in the history dialog (undefined until loaded → block hidden).
const historyEditPreviousDay = ref<PreviousCashDay | null | undefined>(undefined)

async function openHistoryEdit(entry: DailyReportHistoryEntry) {
  const form = JSON.parse(JSON.stringify(entry.data)) as DailyReportFormData
  historyEditPreviousDay.value = undefined
  historyEditDate.value = entry.date
  historyEditUnlockToken.value = null
  const [live, previous] = await Promise.all([
    // A snapshot saved before reports carried a float only has zeros there;
    // resaving it would wipe the float the live report holds, so start from
    // the live report's instead.
    entry.legacyFloat ? fetchDailyReport(branchId.value, entry.date) : Promise.resolve(null),
    loadPreviousCashDay(branchId.value, entry.date),
  ])
  if (live?.id) form.cashRegisterFloat = { ...live.cashRegisterFloat }
  historyEditForm.value = form
  historyEditPreviousDay.value = previous.carryDay
  historyEditDialogVisible.value = true
}

async function handleSaveHistoryEdit() {
  if (!historyEditForm.value) return
  historyEditSubmitting.value = true
  try {
    const derived = computeDerived(historyEditForm.value, paymentMethods.value)
    const snapshot = JSON.parse(JSON.stringify(historyEditForm.value))
    // Always the snapshot's own business date — historyFilterDate can
    // differ from the main form's reportDate, and saving under the wrong
    // one would silently file the edit under the wrong day. Re-fetch to
    // find whether a live report already exists for that date so we
    // update it instead of violating the branch+date unique constraint.
    const existing = await fetchDailyReport(branchId.value, historyEditDate.value)
    let savedId: number
    try {
      savedId = await saveDailyReport(
        existing.id, branchId.value, historyEditDate.value, snapshot, historyEditUnlockToken.value ?? undefined,
      )
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        historyEditUnlockToken.value = null
        ElMessage.error(t('dailyReport.reportLockExpired'))
        return
      }
      if (err instanceof ApiError && err.status === 400) {
        ElMessage.error(saveRejectedText(err))
        return
      }
      throw err
    }
    if (historyEditDate.value === reportDate.value) reportId.value = savedId
    await saveDailyReportHistorySnapshot({
      branchId: branchId.value,
      date: historyEditDate.value,
      cashRemaining: derived.cashRemaining,
      data: snapshot,
    })
    ElMessage.success(t('dailyReport.savedSuccess'))
    historyEditDialogVisible.value = false
    await refreshHistoryList()
    if (historyEditDate.value === reportDate.value) await loadReport()
  } finally {
    historyEditSubmitting.value = false
  }
}

// e.g. "心斋桥-20260816-日报表" — trailing 店/店 dropped per the naming
// convention asked for, so it reads as a short branch name, not "XX店店".
const exportFileName = computed(() => {
  const branch = branchStore.list.find((b) => b.id === branchId.value)
  const shortName = branchDisplayName(branch, locale.value, branchId.value).replace(/店$/, '')
  const compactDate = reportDate.value.replace(/-/g, '')
  return `${shortName}-${compactDate}-${t('dailyReport.exportFileSuffix')}`
})

function paymentMethodLabel(method: PaymentMethodDef) {
  return method.customName || (method.i18nKey ? t(method.i18nKey) : '')
}

function paymentMethodAmount(method: PaymentMethodDef, derived: ReturnType<typeof computeDerived>) {
  return method.protected ? derived.cashAmount : (reportForm.paymentAmounts[String(method.id)] ?? 0)
}

/**
 * Applies the shared accounting display format to the numeric cells of a row
 * the caller has just added, leaving the values themselves untouched.
 * `kinds` lines up with the row's columns: 'money', 'count', or null for a
 * text column. Without this the workbook's amounts came out as bare digit
 * runs ("9847231") — a real number, so summable, but reading nothing like
 * the same amount in the PDF, on screen, or in the monthly workbook.
 */
function formatExcelRow(row: ExcelJS.Row, kinds: ('money' | 'count' | null)[]) {
  kinds.forEach((kind, index) => {
    if (!kind) return
    const cell = row.getCell(index + 1)
    cell.numFmt = kind === 'money' ? EXCEL_CURRENCY_FORMAT : EXCEL_COUNT_FORMAT
    cell.alignment = { horizontal: 'right' }
  })
}

async function handleDownload() {
  const derived = computeDerived(reportForm, paymentMethods.value)
  await downloadCustomExcel(exportFileName.value, t('dailyReport.pageTitle'), (ws) => {
    ws.addRow([branchLabel(branchId.value), reportDate.value, t('dailyReport.personInCharge'), staffName(reportForm.personInCharge)])
    ws.getRow(1).font = { bold: true }
    ws.addRow([])

    const statKinds: ('money' | 'count' | null)[] = ['money', 'count', 'count']
    ws.addRow([t('dailyReport.totalRevenue'), t('dailyReport.totalCustomers'), t('dailyReport.groupCount')]).font = { bold: true }
    formatExcelRow(
      ws.addRow([excelAmount(reportForm.totalRevenue), excelAmount(reportForm.totalCustomers), excelAmount(reportForm.groupCount)]),
      statKinds,
    )
    ws.addRow([t('dailyReport.morningRevenue'), t('dailyReport.morningCustomers'), t('dailyReport.morningGroupCount')]).font = { bold: true }
    formatExcelRow(
      ws.addRow([excelAmount(reportForm.morningRevenue), excelAmount(reportForm.morningCustomers), excelAmount(reportForm.morningGroupCount)]),
      statKinds,
    )
    ws.addRow([t('dailyReport.afternoonRevenueAuto'), t('dailyReport.afternoonCustomersAuto'), t('dailyReport.afternoonGroupCountAuto')]).font = { bold: true }
    formatExcelRow(
      ws.addRow([excelAmount(derived.afternoonRevenue), excelAmount(derived.afternoonCustomers), excelAmount(derived.afternoonGroupCount)]),
      statKinds,
    )
    ws.addRow([])

    ws.addRow([t('dailyReport.paymentMethodsTitle')]).font = { bold: true }
    for (const method of paymentMethods.value) {
      formatExcelRow(ws.addRow([paymentMethodLabel(method), excelAmount(paymentMethodAmount(method, derived))]), [null, 'money'])
    }
    ws.addRow([])

    // The expense total gets its own numeric cell rather than being
    // interpolated into the heading's text, where it was neither summable
    // nor formatted like every other amount in the sheet.
    const expenseHeadingRow = ws.addRow([t('dailyReport.expenseTitle'), null, null, t('dailyReport.expenseTotal'), excelAmount(derived.expenseTotal)])
    expenseHeadingRow.font = { bold: true }
    formatExcelRow(expenseHeadingRow, [null, null, null, null, 'money'])
    for (const expense of reportForm.expenses) {
      formatExcelRow(ws.addRow([expense.itemName, excelAmount(expense.amount), expense.purpose]), [null, 'money', null])
    }
    ws.addRow([])

    const remainingRow = ws.addRow([t('dailyReport.cashRemaining'), excelAmount(derived.cashRemaining)])
    remainingRow.font = { bold: true }
    formatExcelRow(remainingRow, [null, 'money'])
    ws.addRow([])
    ws.addRow([t('dailyReport.cashRegisterTitle')]).font = { bold: true }
    ws.addRow([
      t('dailyReport.cashRegisterDenomination'),
      t('dailyReport.cashRegisterQuantity'),
      t('dailyReport.cashRegisterSubtotal'),
    ]).font = { bold: true }
    for (const denomination of CASH_REGISTER_DENOMINATIONS) {
      const { rawQuantity, subtotal } = cashRegisterDenominationBreakdown(
        denomination, reportForm.cashRegisterCounts, reportForm.cashRegisterFloat,
      )
      formatExcelRow(ws.addRow([denomination, rawQuantity, subtotal]), ['money', 'count', 'money'])
    }
    const cashRegisterTotal = computeCashRegisterTotal(reportForm.cashRegisterCounts, reportForm.cashRegisterFloat)
    formatExcelRow(ws.addRow([t('dailyReport.cashRegisterExpected'), cashRegisterExpectedTotal.value]), [null, 'money'])
    formatExcelRow(ws.addRow([t('dailyReport.cashRegisterActual'), cashRegisterTotal]), [null, 'money'])
    formatExcelRow(ws.addRow([t('dailyReport.cashRegisterDifference'), cashRegisterTotal - cashRegisterExpectedTotal.value]), [null, 'money'])
    ws.columns.forEach((col) => { col.width = 18 })
  })
}
</script>

<template>
  <div class="daily-report-view">
    <div class="card form-card" :class="{ 'is-mobile': isMobile }">
      <div class="form-header">
        <div class="form-header-controls">
          <el-date-picker v-model="reportDate" type="date" size="default" :clearable="false" value-format="YYYY-MM-DD" />
          <el-select v-if="canSelectBranch" v-model="branchId" size="default" style="width: 140px" @change="rememberBranch">
            <el-option v-for="b in branchStore.list" :key="b.id" :value="b.id" :label="branchDisplayName(b, locale)" />
          </el-select>
          <span v-else class="branch-badge">{{ branchLabel(branchId) }}</span>
        </div>
        <div class="no-print form-header-actions">
          <el-button v-if="!isMobile" :icon="Printer" :loading="printing" @click="handlePrint">{{ t('common.print') }}</el-button>
          <el-button :icon="Download" @click="handleDownload">{{ t('common.downloadExcel') }}</el-button>
          <el-button :icon="Download" :loading="pdfDownloading" @click="handleDownloadPdf">{{ t('common.downloadPdf') }}</el-button>
        </div>
      </div>

      <div v-if="dayChangedSinceOpen" class="no-print draft-banner" role="status">
        <el-icon><WarningFilled /></el-icon>
        <span>{{ t('dailyReport.dayChangedNotice', { date: reportDate }) }}</span>
        <el-button size="small" @click="reportDate = today">{{ t('dailyReport.switchToToday') }}</el-button>
      </div>

      <div v-if="pendingDrafts.length" class="no-print draft-banner">
        <el-icon><WarningFilled /></el-icon>
        <span>
          {{ viewingUnsyncedDraft ? t('dailyReport.viewingUnsyncedDraft') : '' }}
          {{ t('dailyReport.pendingDraftsCount', { count: pendingDrafts.length }) }}
        </span>
        <el-button size="small" :icon="Refresh" :loading="syncingDrafts" @click="syncAllDrafts">
          {{ t('dailyReport.syncNow') }}
        </el-button>
      </div>

      <div v-if="mainFormLocked" class="no-print report-lock-banner">
        <el-icon><Lock /></el-icon>
        <span>{{ t('dailyReport.reportLockedHint') }}</span>
        <el-button size="small" type="primary" @click="handleUnlockMainForm">
          {{ t('dailyReport.reportLockUnlock') }}
        </el-button>
      </div>

      <DailyReportMobileForm
        v-if="isMobile && branchId"
        v-model:data="reportForm" :branch-id="branchId" :previous-day="previousCashDay"
        :readonly="mainFormLocked || auth.isReadOnly" :saving="submitting" :loading="loadingReport" allow-cash-register-default-edits
        @save="handleSubmit" @history="openHistory"
      />
      <div v-else>
        <DailyReportForm
          v-if="branchId"
          v-model:data="reportForm" :branch-id="branchId" :previous-day="previousCashDay"
          :readonly="mainFormLocked || auth.isReadOnly" allow-cash-register-default-edits
        />
      </div>

      <div v-if="!isMobile" class="submit-row no-print">
        <el-button :icon="Clock" @click="openHistory">{{ t('dailyReport.viewHistory') }}</el-button>
        <el-button
          v-if="!auth.isReadOnly"
          type="primary"
          :loading="submitting"
          :disabled="mainFormLocked || loadingReport"
          @click="handleSubmit"
        >
          {{ t('dailyReport.submit') }}
        </el-button>
      </div>
    </div>

    <el-dialog v-model="historyDialogVisible" :title="t('dailyReport.historyTitle')" width="640px">
      <div class="history-filter">
        <el-date-picker v-model="historyFilterDate" type="date" :clearable="false" value-format="YYYY-MM-DD" />
        <span class="history-count-hint" :class="{ 'is-empty': !historyEntries.length }">
          {{
            historyEntries.length
              ? t('dailyReport.historyCountHint', { date: historyFilterDate, count: historyEntries.length })
              : t('dailyReport.historyCountEmpty', { date: historyFilterDate })
          }}
        </span>
      </div>
      <el-table
        :data="historyEntries"
        v-loading="historyLoading"
        :empty-text="t('dailyReport.historyEmpty')"
        class="history-table"
        @row-click="openHistoryEdit"
      >
        <el-table-column :label="t('dailyReport.historySavedAt')" min-width="150">
          <template #default="{ row }">{{ formatDateTime(row.savedAt) }}</template>
        </el-table-column>
        <el-table-column :label="t('dailyReport.historyEditedBy')" width="100">
          <template #default="{ row }">{{ row.editedBy }}</template>
        </el-table-column>
        <el-table-column :label="t('dailyReport.personInCharge')" width="100">
          <template #default="{ row }">{{ staffName(row.personInCharge) }}</template>
        </el-table-column>
        <el-table-column :label="t('dailyReport.totalRevenue')" width="110" align="right">
          <template #default="{ row }">{{ formatCurrency(row.totalRevenue) }}</template>
        </el-table-column>
        <el-table-column :label="t('dailyReport.cashRemaining')" min-width="110" align="right">
          <template #default="{ row }">{{ formatCurrency(row.cashRemaining) }}</template>
        </el-table-column>
      </el-table>
      <p v-if="historyEntries.length" class="history-hint">{{ t('dailyReport.historyRowHint') }}</p>
    </el-dialog>

    <el-dialog
      v-model="historyEditDialogVisible"
      :title="t('dailyReport.editHistoryTitle')"
      width="960px"
      class="history-edit-dialog"
      append-to-body
      :close-on-click-modal="false"
    >
      <div v-if="historyEditFormLocked" class="no-print report-lock-banner">
        <el-icon><Lock /></el-icon>
        <span>{{ t('dailyReport.reportLockedHint') }}</span>
        <el-button size="small" type="primary" @click="handleUnlockHistoryEdit">
          {{ t('dailyReport.reportLockUnlock') }}
        </el-button>
      </div>
      <DailyReportForm
        v-if="historyEditForm" v-model:data="historyEditForm" :branch-id="branchId"
        :previous-day="historyEditPreviousDay" :readonly="historyEditFormLocked"
      />
      <template #footer>
        <el-button @click="historyEditDialogVisible = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="historyEditSubmitting" :disabled="historyEditFormLocked" @click="handleSaveHistoryEdit">
          {{ t('common.save') }}
        </el-button>
      </template>
    </el-dialog>

  </div>
</template>

<style scoped>
.daily-report-view {
  display: flex;
}

.form-card {
  width: 100%;
  max-width: 960px;
  background: var(--surface);
  border-radius: var(--radius-md);
  padding: 20px 22px;
  box-shadow: var(--shadow-soft);
}

.form-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 18px;
}

.form-header-controls {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.form-header-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.draft-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  background: var(--warning-light, #fdf3e2);
  border: 1px solid var(--warning, #b7791f);
  color: var(--warning, #b7791f);
  border-radius: var(--radius-sm);
  padding: 8px 14px;
  margin-bottom: 16px;
  font-size: 12.5px;
}

.draft-banner span {
  flex: 1;
}

.report-lock-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  color: var(--text-secondary);
  border-radius: var(--radius-sm);
  padding: 8px 14px;
  margin-bottom: 16px;
  font-size: 12.5px;
}

.report-lock-banner span {
  flex: 1;
}

@media print {
  @page {
    size: A4 portrait;
    margin: 10mm;
  }
}

.branch-badge {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0 14px;
  height: 32px;
  display: inline-flex;
  align-items: center;
}

@media (max-width: 768px) {
  /* The phone form draws its own cards, so the outer card just gets out of the way. */
  .form-card.is-mobile { padding: 0; background: transparent; box-shadow: none; border-radius: 0; }
  .form-header-controls, .form-header-actions { width: 100%; flex-wrap: wrap; }
  .form-header-actions :deep(.el-button + .el-button) { margin-left: 0; }
  .form-header-controls > * { flex: 1 1 140px; }
  .form-header-controls :deep(.el-input__wrapper),
  .form-header-controls :deep(.el-select__wrapper) { min-height: 52px; font-size: 16px; }
  .form-header-controls :deep(.el-date-editor.el-input),
  .form-header-controls :deep(.el-select) { --el-component-size: 52px; height: 52px; }
  .form-header-controls :deep(.el-input__inner) { font-size: 16px; }
  .form-header-actions :deep(.el-button) { flex: 1 1 140px; min-height: 52px; font-size: 16px; }
  .branch-badge { height: 52px; font-size: 16px; }
  .draft-banner, .report-lock-banner { font-size: 15px; }
  .draft-banner :deep(.el-button), .report-lock-banner :deep(.el-button) { min-height: 48px; font-size: 15px; }
}

.submit-row {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 20px;
}

.history-table :deep(.el-table__row) {
  cursor: pointer;
}

.history-hint {
  font-size: 12px;
  color: var(--text-tertiary);
  margin: 10px 2px 0;
}

.history-filter {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 14px;
}

.history-count-hint {
  font-size: 13px;
  font-weight: 600;
  color: var(--accent);
}

.history-count-hint.is-empty {
  font-weight: 400;
  color: var(--text-tertiary);
}

</style>
