<script setup lang="ts">
import { apiErrorText } from '@/api/http'
import NumberInput from '@/components/NumberInput.vue'
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox, type AutocompleteInstance } from 'element-plus'
import {
  Edit, Delete, Close, MoreFilled, TrendCharts, Refresh, CircleCheckFilled, MagicStick, Download,
} from '@element-plus/icons-vue'
import { fetchOrganization } from '@/api/accounts'
import {
  ECO_THEME_A, buildApprovalStampBar, buildReportContinuationHeader, buildReportHeader,
  el, estimateUnshrunkHeightPx, renderOffscreenPagesToPdf, type DocumentIssuerMeta,
} from '@/utils/pdfExport'
import { fetchSuppliers, type Supplier } from '@/api/suppliers'
import {
  fetchPurchases,
  fetchPurchaseMonthTotal,
  createPurchase,
  updatePurchase,
  deletePurchase,
  fetchPurchaseItemSuggestions,
  fetchPriceHistory,
  fetchSupplierPriceComparison,
  bulkReplacePurchases,
  type PurchaseItemSuggestion,
  type PurchaseRecord,
  type PurchaseRecordType,
  type PriceHistoryEntry,
  type SupplierPriceComparisonEntry,
  type BulkReplacePreviewRow,
  type BulkReplaceMatch,
  type BulkReplaceWith,
} from '@/api/purchasing'
import { TAX_RATES, type TaxRate } from '@/utils/accounting'
import { useAuthStore } from '@/stores/auth'
import { useBranchStore } from '@/stores/branches'
import { formatCurrency, branchDisplayName, todayJst, currentMonthJst, formatMonthKanji } from '@/utils/format'
import { useTodayJst } from '@/composables/useTodayJst'
import { useDelayedLoading } from '@/composables/useDelayedLoading'
import { useIsMobile } from '@/composables/useIsMobile'
import PurchasingMobileEntry from '@/components/mobile/PurchasingMobileEntry.vue'
import { MONTH_PATTERN, queryText } from '@/utils/routeQuery'
import { buildPurchasePayload, purchaseAmountPreview, validatePurchaseRow } from '@/utils/purchaseEntry'

const { t, locale } = useI18n()
const route = useRoute()
const auth = useAuthStore()
const branchStore = useBranchStore()

const isAdmin = computed(() => auth.role === 'admin')
const canSelectBranch = computed(() => auth.role === 'admin' || auth.role === 'accountant')
const showTax = computed(() => auth.hasFeature('tax'))

const suppliers = ref<Supplier[]>([])
const purchases = ref<PurchaseRecord[]>([])
const totalCount = ref(0)
const monthTotal = ref(0)
const { loading, run } = useDelayedLoading()
const editingId = ref<string | null>(null)

const itemNameInput = ref<AutocompleteInstance>()
const savedPulse = ref(false)
let savedPulseTimer: ReturnType<typeof setTimeout> | undefined

interface SuggestionOption extends PurchaseItemSuggestion {
  value: string
}

const row = reactive({
  date: todayJst(),
  branchId: auth.branchId ?? '',
  supplierId: '',
  recordType: 'purchase' as PurchaseRecordType,
  taxRate: '' as TaxRate,
  itemName: '',
  quantity: 1,
  unitPrice: 0,
  note: '',
})

// The entry date follows the calendar on a page left open past midnight —
// unless someone picked a date on purpose (or is editing a saved row).
useTodayJst((previous, next) => {
  if (!editingId.value && row.date === previous) row.date = next
})

const amountPreview = computed(() => purchaseAmountPreview(row))

// ---- Filters + server-side pagination ------------------------------------

// 月度经营 opens this page on one supplier's purchases of one month
// (`month=all` for a whole year's view); without that, the current month.
const filters = reactive({
  month: (route.query.month === 'all' ? null : queryText(route, 'month', MONTH_PATTERN) || currentMonthJst()) as string | null,
  branchId: canSelectBranch.value ? queryText(route, 'branch') : (auth.branchId ?? ''),
  supplierId: queryText(route, 'supplier', /^\d+$/),
  itemName: '',
  priceChange: '' as '' | 'up' | 'down',
  ordering: '-date',
})
const currentPage = ref(1)
const pageSize = 20

function branchName(branchId: string) {
  return branchDisplayName(branchStore.list.find((b) => b.id === branchId), locale.value, branchId)
}

function supplierName(supplierId: string) {
  return suppliers.value.find((s) => s.id === supplierId)?.name ?? supplierId
}

// The filters the total above the table was summed under — its label says
// which month it covers and whether it is narrowed (it always said 今月).
const totalScope = ref<{ month: string | null; narrowed: boolean }>({ month: '', narrowed: false })
const totalLabel = computed(() => {
  const { month, narrowed } = totalScope.value
  const period = !month
    ? t('purchasing.allPeriods')
    : month === currentMonthJst() ? t('purchasing.thisMonth') : formatMonthKanji(month)
  return t(narrowed ? 'purchasing.periodTotalFiltered' : 'purchasing.periodTotal', { period })
})

// Filters and pages can change faster than the server answers; only the
// newest request may fill the table, or a slow older one landing last
// showed another month's rows under the current filters.
let fetchSeq = 0

async function fetchData() {
  const seq = ++fetchSeq
  const scope = {
    month: filters.month,
    narrowed: !!(filters.supplierId || filters.itemName || filters.priceChange || (isAdmin.value && filters.branchId)),
  }
  const [page, total] = await Promise.all([
    fetchPurchases({
      branchId: filters.branchId || undefined,
      supplierId: filters.supplierId || undefined,
      month: filters.month || undefined,
      itemName: filters.itemName || undefined,
      priceChange: filters.priceChange || undefined,
      ordering: filters.ordering,
      page: currentPage.value,
      pageSize,
    }),
    // Summed DB-side — this used to mean paging through every matching
    // record client-side just to add up a total (the main cost behind the
    // multi-second filter/page delay this page used to have).
    fetchPurchaseMonthTotal({
      branchId: filters.branchId || undefined,
      supplierId: filters.supplierId || undefined,
      month: filters.month || undefined,
      itemName: filters.itemName || undefined,
      priceChange: filters.priceChange || undefined,
    }),
  ])
  if (seq !== fetchSeq) return
  purchases.value = page.results
  totalCount.value = page.count
  monthTotal.value = total
  totalScope.value = scope
}

async function load() {
  await run(fetchData)
}

// After adding/deleting a single row the user's attention is still on the
// entry form (often mid rapid-Enter data entry), not the table below — a
// full-table loading mask on every one of these background refreshes reads
// as flicker, not feedback, so these never toggle the loading flag at all.
async function refreshSilently() {
  await fetchData()
}

function applyFilters() {
  currentPage.value = 1
  load()
}

function resetFilters() {
  filters.month = currentMonthJst()
  filters.branchId = isAdmin.value ? '' : (auth.branchId ?? '')
  filters.supplierId = ''
  filters.itemName = ''
  filters.priceChange = ''
  filters.ordering = '-date'
  applyFilters()
}

watch(() => filters.month, (month) => {
  if (!month) filters.priceChange = ''
})

watch(currentPage, load)

// On a phone PurchasingMobileEntry owns its own data, so this view's
// desktop loading only runs (now, or once the window grows past the phone
// breakpoint) while the desktop layout is actually showing.
const isMobile = useIsMobile()
let desktopLoaded = false
async function loadDesktop() {
  if (desktopLoaded) return
  desktopLoaded = true
  await branchStore.ensureLoaded()
  suppliers.value = await fetchSuppliers()
  await load()
}
onMounted(() => { if (!isMobile.value) void loadDesktop() })
watch(isMobile, (mobile) => { if (!mobile) void loadDesktop() })

function focusItemName() {
  nextTick(() => itemNameInput.value?.focus())
}

// Used only right after a row is submitted, when the field auto-refocuses
// empty for rapid successive entry. A plain focus() here would trigger
// el-autocomplete's own trigger-on-focus behavior and pop the full recent-
// items list open the instant the row is submitted — not something the
// user asked for, just a side effect of the field regaining focus. Forcing
// `activated` back off right after cancels that specific auto-open without
// touching trigger-on-focus itself, so a genuine click into the field
// afterward still opens the browse dropdown normally (that click's own
// focus event sets `activated` true again on its own).
function focusItemNameSilently() {
  nextTick(() => {
    itemNameInput.value?.focus()
    if (itemNameInput.value) itemNameInput.value.activated = false
  })
}

function resetRow() {
  // Date, branch and supplier stay put — a single delivery usually adds
  // several lines for the same branch/supplier, so re-picking them every
  // row would defeat the point of a spreadsheet-style entry.
  row.recordType = 'purchase'
  row.itemName = ''
  row.quantity = 1
  row.unitPrice = 0
  row.note = ''
  focusItemNameSilently()
}

// Date / branch / supplier the entry row had before 編集 loaded an old
// record into it — put back when that edit ends, so the next new line is
// not silently booked on the old record's date, branch or supplier.
let beforeEdit: { date: string; branchId: string; supplierId: string } | null = null

function endEdit() {
  editingId.value = null
  if (beforeEdit) {
    row.date = beforeEdit.date
    row.branchId = beforeEdit.branchId
    row.supplierId = beforeEdit.supplierId
    beforeEdit = null
  }
}

function cancelEdit() {
  endEdit()
  resetRow()
}

function startEdit(record: PurchaseRecord) {
  if (!editingId.value) beforeEdit = { date: row.date, branchId: row.branchId, supplierId: row.supplierId }
  editingId.value = record.id
  row.date = record.date
  row.branchId = record.branchId
  row.supplierId = record.supplierId
  row.recordType = record.recordType
  row.taxRate = record.taxRate
  row.itemName = record.itemName
  row.quantity = record.quantity
  row.unitPrice = record.unitPrice
  row.note = record.note
  focusItemName()
}

// Item names this supplier has actually been paid for before, for one
// specific purpose: telling the "新商品" hint apart from an ordinary known
// item while typing (see isNewItem below). Populated from the same
// suggestion query, not a separate request.
const knownItemNames = ref<Set<string>>(new Set())

async function querySuggestions(queryString: string, cb: (results: SuggestionOption[]) => void) {
  if (!row.supplierId) {
    cb([])
    return
  }
  const results = await fetchPurchaseItemSuggestions(row.supplierId, queryString, row.branchId)
  if (!queryString) knownItemNames.value = new Set(results.map((s) => s.itemName))
  cb(results.map((s) => ({ ...s, value: s.itemName })))
}

watch(() => row.supplierId, async (supplierId) => {
  if (!editingId.value && supplierId && showTax.value) {
    const sup = suppliers.value.find((s) => s.id === supplierId)
    row.taxRate = (sup?.defaultTaxRate || '') as TaxRate
  }
  knownItemNames.value = supplierId
    ? new Set((await fetchPurchaseItemSuggestions(supplierId, '', row.branchId)).map((s) => s.itemName))
    : new Set()
})

const isNewItem = computed(() => {
  const name = row.itemName.trim()
  return !!name && !knownItemNames.value.has(name)
})

function handleSelectSuggestion(suggestion: SuggestionOption) {
  row.itemName = suggestion.itemName
  row.unitPrice = suggestion.lastUnitPrice
}

// IME input methods (Japanese/Chinese) use Enter to confirm kanji/character
// conversion, not to submit — without this guard, confirming a candidate
// mid-composition also fires our row-submit handler and commits a half-typed
// item name. `isComposing` is only reliable at keydown (by keyup it has
// often already flipped false), so this must bind to @keydown, not @keyup.
// The lastCompositionEndAt check is a second layer for browsers where the
// very keydown that ends composition can still report isComposing:false —
// a real, separate Enter press essentially never lands inside that window.
const lastCompositionEndAt = ref(0)
function handleCompositionEnd() {
  lastCompositionEndAt.value = Date.now()
}
function handleRowEnter(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  if (Date.now() - lastCompositionEndAt.value < 80) return
  commitRow()
}

// One save at a time: a double / held Enter (or a slow network) otherwise
// registered the same line twice.
const committing = ref(false)

async function commitRow() {
  if (committing.value) return
  committing.value = true
  try {
    await commitRowOnce()
  } finally {
    committing.value = false
  }
}

async function commitRowOnce() {
  const problem = validatePurchaseRow(row)
  if (problem) {
    ElMessage.warning(t(problem.key))
    if (problem.field === 'itemName') focusItemName()
    return
  }

  const payload = buildPurchasePayload(row)

  if (editingId.value) {
    await updatePurchase(editingId.value, payload)
    endEdit()
  } else {
    await createPurchase(payload)
    // A brand-new item name just got added to this supplier's history —
    // refresh the known-names set so isNewItem doesn't still flag it as
    // new on the very next row (resetRow's focus deliberately suppresses
    // el-autocomplete's own fetch, so nothing else would do this).
    if (isNewItem.value) {
      knownItemNames.value = new Set([...knownItemNames.value, payload.itemName])
    }
  }
  triggerSavedPulse()
  resetRow()
  await refreshSilently()
}

// Brief inline confirmation next to the entry row — a full ElMessage toast
// would be overkill for something the user does dozens of times per
// delivery, and stealing focus for it would break the rapid Enter-to-add
// flow, so this just fades a small badge in and back out on its own.
function triggerSavedPulse() {
  savedPulse.value = false
  nextTick(() => {
    savedPulse.value = true
    clearTimeout(savedPulseTimer)
    savedPulseTimer = setTimeout(() => { savedPulse.value = false }, 1400)
  })
}

async function handleDelete(record: PurchaseRecord) {
  try {
    await ElMessageBox.confirm(t('purchasing.deleteConfirm'), t('common.confirm'), {
      type: 'warning',
      confirmButtonText: t('common.confirm'),
      cancelButtonText: t('common.cancel'),
    })
  } catch {
    return // cancelled
  }
  try {
    await deletePurchase(record.id)
  } catch (err) {
    // Still referenced elsewhere (PROTECT) or the request failed — say so
    // instead of looking as if the click did nothing.
    ElMessage.error(apiErrorText(err, 'common.deleteFailed'))
    return
  }
  ElMessage.success(t('common.deletedSuccess'))
    if (editingId.value === record.id) cancelEdit()
  await refreshSilently()
}

// ---- Batch find-and-replace (fixing one repeated wrong date/supplier) ----
// Match conditions combine (AND) so a specific bad delivery — "everything
// on 2026-08-15 from supplier X" — can be pinned down precisely; date alone
// or supplier alone usually matches far more rows than intended.

const bulkReplaceDialogVisible = ref(false)
const bulkReplaceSubmitting = ref(false)
const bulkReplaceForm = reactive({
  matchDate: '',
  matchDateFrom: '',
  matchDateTo: '',
  matchSupplierId: '',
  matchItemName: '',
  newDate: '',
  newSupplierId: '',
})
const bulkReplacePreview = ref<BulkReplacePreviewRow[] | null>(null)
const bulkReplaceMatchedCount = ref<number | null>(null)

function openBulkReplace() {
  bulkReplaceForm.matchDate = ''
  bulkReplaceForm.matchDateFrom = ''
  bulkReplaceForm.matchDateTo = ''
  bulkReplaceForm.matchSupplierId = ''
  bulkReplaceForm.matchItemName = ''
  bulkReplaceForm.newDate = ''
  bulkReplaceForm.newSupplierId = ''
  bulkReplacePreview.value = null
  bulkReplaceMatchedCount.value = null
  bulkReplaceDialogVisible.value = true
}

// Re-preview (never auto-apply) whenever any condition changes, so the
// match count on screen never silently goes stale relative to what
// "confirm" would actually act on.
watch(
  () => Object.values(bulkReplaceForm),
  () => {
    bulkReplacePreview.value = null
    bulkReplaceMatchedCount.value = null
  },
)

function bulkReplaceMatch(): BulkReplaceMatch {
  return {
    date: bulkReplaceForm.matchDate || undefined,
    dateFrom: bulkReplaceForm.matchDateFrom || undefined,
    dateTo: bulkReplaceForm.matchDateTo || undefined,
    supplierId: bulkReplaceForm.matchSupplierId || undefined,
    itemName: bulkReplaceForm.matchItemName || undefined,
  }
}

function bulkReplaceWith(): BulkReplaceWith {
  return { date: bulkReplaceForm.newDate || undefined, supplierId: bulkReplaceForm.newSupplierId || undefined }
}

const bulkReplaceHasMatch = computed(() => Object.values(bulkReplaceMatch()).some(Boolean))
const bulkReplaceHasReplacement = computed(() => Object.values(bulkReplaceWith()).some(Boolean))

async function handleBulkReplacePreview() {
  if (!bulkReplaceHasMatch.value) {
    ElMessage.warning(t('purchasing.bulkReplaceNeedMatch'))
    return
  }
  if (!bulkReplaceHasReplacement.value) {
    ElMessage.warning(t('purchasing.bulkReplaceNeedReplacement'))
    return
  }
  bulkReplaceSubmitting.value = true
  try {
    const result = await bulkReplacePurchases({ match: bulkReplaceMatch(), replace: bulkReplaceWith(), confirm: false })
    if ('preview' in result) {
      bulkReplacePreview.value = result.preview
      bulkReplaceMatchedCount.value = result.matchedCount
    }
  } finally {
    bulkReplaceSubmitting.value = false
  }
}

async function handleBulkReplaceConfirm() {
  bulkReplaceSubmitting.value = true
  try {
    const result = await bulkReplacePurchases({ match: bulkReplaceMatch(), replace: bulkReplaceWith(), confirm: true })
    if ('replacedCount' in result) {
      ElMessage.success(t('purchasing.bulkReplaceSuccess', { count: result.replacedCount }))
      bulkReplaceDialogVisible.value = false
      await refreshSilently()
    }
  } finally {
    bulkReplaceSubmitting.value = false
  }
}

// ---- Price history + cross-supplier comparison drawer --------------------

const historyDrawerVisible = ref(false)
const { loading: historyLoading, run: runHistoryLoad } = useDelayedLoading()
const historyTarget = ref<PurchaseRecord | null>(null)
const historyEntries = ref<PriceHistoryEntry[]>([])
const comparisonEntries = ref<SupplierPriceComparisonEntry[]>([])
// Opening the drawer defaults to just last+this month — enough to see the
// current month-over-month trend at a glance, which is what this is for.
// The full (up to 100-row) history fetched underneath is still right there
// client-side, so "show all" is a free toggle, not a second request.
const showFullHistory = ref(false)

const recentHistoryEntries = computed(() => {
  const [yearStr, monthStr] = todayJst().split('-')
  const year = Number(yearStr)
  const month = Number(monthStr)
  const prevYear = month === 1 ? year - 1 : year
  const prevMonth = month === 1 ? 12 : month - 1
  return historyEntries.value.filter((e) => {
    const [y, m] = e.date.split('-').map(Number)
    return (y === year && m === month) || (y === prevYear && m === prevMonth)
  })
})

const visibleHistoryEntries = computed(() => (
  showFullHistory.value ? historyEntries.value : recentHistoryEntries.value
))

async function openPriceHistory(record: PurchaseRecord) {
  historyTarget.value = record
  historyDrawerVisible.value = true
  showFullHistory.value = false
  await runHistoryLoad(async () => {
    const [history, comparison] = await Promise.all([
      fetchPriceHistory(record.branchId, record.supplierId, record.itemName),
      fetchSupplierPriceComparison(record.branchId, record.itemName),
    ])
    historyEntries.value = history
    comparisonEntries.value = comparison
  })
}

const downloadingStatement = ref(false)

async function handleDownloadStatementPdf() {
  downloadingStatement.value = true
  try {
    const [org, firstPage] = await Promise.all([
      fetchOrganization().catch(() => null),
      fetchPurchases({
        month: filters.month || undefined,
        branchId: filters.branchId || undefined,
        supplierId: filters.supplierId || undefined,
        itemName: filters.itemName.trim() || undefined,
        ordering: 'date',
        page: 1,
        pageSize: 500,
      }),
    ])
    const rows = firstPage.results
    const scopeBranch = filters.branchId ? branchName(filters.branchId) : t('purchasing.allBranches')
    const scopeSupplier = filters.supplierId ? supplierName(filters.supplierId) : t('purchasing.allSuppliers')
    const periodText = filters.month ? formatMonthKanji(filters.month) : t('purchasing.allPeriods')
    const titleText = `${periodText} ${t('purchasing.statementTitle')}（${scopeSupplier}）`
    const docType = t('purchasing.statementDocType')
    const issuer: DocumentIssuerMeta = {
      orgName: org ? (locale.value === 'ja' ? org.nameJa : org.nameZh) : '',
      branchName: scopeBranch,
      postalCode: org?.postalCode,
      address: org?.address,
      phone: org?.phone,
      invoiceNumber: showTax.value ? org?.invoiceNumber : undefined,
      representative: org?.representative || auth.displayName || auth.account,
      printedAt: todayJst(),
      englishSubtitle: 'PURCHASING STATEMENT',
      periodText,
    }
    const widthPx = 794
    const threshold = estimateUnshrunkHeightPx(widthPx)
    const grandTotal = rows.reduce((s, r) => s + r.amount, 0)
    const total10 = rows.filter((r) => r.taxRate === '10').reduce((s, r) => s + r.amount, 0)
    const total8 = rows.filter((r) => r.taxRate === '8').reduce((s, r) => s + r.amount, 0)
    const taxOn = showTax.value

    const buildSummaryCards = () => {
      const strip = el('div', {
        display: 'grid',
        gridTemplateColumns: taxOn ? '1.15fr 1.25fr 0.75fr' : '1.3fr 1fr',
        gap: '10px',
        marginBottom: '14px',
      })
      const makeCard = (label: string, val: string, sub: string, accent = false) => {
        const card = el('div', {
          border: accent ? `1.5px solid ${ECO_THEME_A.accent}` : `1px solid ${ECO_THEME_A.border}`,
          borderRadius: '8px', padding: '9px 12px', backgroundColor: '#FFFFFF',
        })
        card.appendChild(el('div', { fontSize: '10px', fontWeight: '700', color: ECO_THEME_A.muted, marginBottom: '3px', whiteSpace: 'nowrap' }, label))
        card.appendChild(el('div', {
          fontSize: '18px', fontWeight: '800', color: accent ? ECO_THEME_A.accent : ECO_THEME_A.ink,
          fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap',
        }, val))
        if (sub) card.appendChild(el('div', { fontSize: '10px', color: ECO_THEME_A.muted, marginTop: '2px', whiteSpace: 'nowrap' }, sub))
        return card
      }
      strip.appendChild(makeCard(t('suppliers.totalRow'), formatCurrency(grandTotal), '', true))
      if (taxOn) {
        strip.appendChild(makeCard('10% / 8% 内訳', `10%: ${formatCurrency(total10)}`, `8%軽減: ${formatCurrency(total8)}`))
      }
      strip.appendChild(makeCard(t('purchasing.itemName'), `${rows.length} 件`, scopeSupplier))
      return strip
    }

    const buildShell = () => {
      const table = el('table', {
        width: '100%', borderCollapse: 'collapse', fontSize: '11px',
        tableLayout: 'fixed', backgroundColor: '#FFFFFF',
      })
      const cols: [string, string, 'left' | 'right' | 'center'][] = taxOn
        ? [
          [t('purchasing.date'), '13%', 'left'],
          [t('purchasing.supplier'), '20%', 'left'],
          [t('purchasing.itemName'), '27%', 'left'],
          [t('accounting.taxRate'), '8%', 'center'],
          [t('purchasing.quantity'), '8%', 'right'],
          [t('purchasing.unitPrice'), '11%', 'right'],
          [t('purchasing.amountAuto'), '13%', 'right'],
        ]
        : [
          [t('purchasing.date'), '14%', 'left'],
          [t('purchasing.supplier'), '22%', 'left'],
          [t('purchasing.itemName'), '31%', 'left'],
          [t('purchasing.quantity'), '8%', 'right'],
          [t('purchasing.unitPrice'), '12%', 'right'],
          [t('purchasing.amountAuto'), '13%', 'right'],
        ]
      const thead = document.createElement('thead')
      const hr = document.createElement('tr')
      for (const [label, width, align] of cols) {
        hr.appendChild(el('th', {
          width, textAlign: align, padding: '6px 6px',
          borderTop: `1px solid ${ECO_THEME_A.border}`,
          borderBottom: `2px solid ${ECO_THEME_A.accent}`,
          backgroundColor: '#FFFFFF', fontWeight: '800', color: ECO_THEME_A.ink, whiteSpace: 'nowrap',
        }, label))
      }
      thead.appendChild(hr)
      table.appendChild(thead)
      const tbody = document.createElement('tbody')
      table.appendChild(tbody)
      return { table, tbody }
    }

    await renderOffscreenPagesToPdf(`purchasing-${filters.month || 'all'}`, widthPx, (addPage) => {
      const continuationLabels: HTMLElement[] = []
      let page = addPage()
      let pageCount = 1
      page.appendChild(buildReportHeader(titleText, docType, issuer))
      page.appendChild(buildSummaryCards())
      let { table, tbody } = buildShell()
      page.appendChild(table)

      const startNext = () => {
        page = addPage()
        pageCount += 1
        const hdr = buildReportContinuationHeader(titleText, docType)
        continuationLabels.push(hdr.children[1] as HTMLElement)
        page.appendChild(hdr)
        ;({ table, tbody } = buildShell())
        page.appendChild(table)
      }

      const cellStyle: Partial<CSSStyleDeclaration> = {
        padding: '6px 6px', borderBottom: `1px solid ${ECO_THEME_A.hairline}`,
        color: ECO_THEME_A.ink, wordBreak: 'break-word', backgroundColor: '#FFFFFF',
      }
      rows.forEach((r) => {
        const tr = document.createElement('tr')
        const nameTxt = r.recordType === 'return' ? `【${t('purchasing.typeReturn')}】${r.itemName}` : r.itemName
        tr.appendChild(el('td', { ...cellStyle, whiteSpace: 'nowrap', color: ECO_THEME_A.muted }, r.date))
        tr.appendChild(el('td', cellStyle, supplierName(r.supplierId)))
        tr.appendChild(el('td', { ...cellStyle, fontWeight: '600' }, nameTxt))
        if (taxOn) {
          tr.appendChild(el('td', {
            ...cellStyle, textAlign: 'center', whiteSpace: 'nowrap',
            color: r.taxRate === '8' ? ECO_THEME_A.accent : ECO_THEME_A.muted, fontWeight: '700',
          }, r.taxRate ? `${r.taxRate}%` : '—'))
        }
        tr.appendChild(el('td', { ...cellStyle, textAlign: 'right', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }, String(r.quantity)))
        tr.appendChild(el('td', { ...cellStyle, textAlign: 'right', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }, formatCurrency(r.unitPrice)))
        tr.appendChild(el('td', { ...cellStyle, textAlign: 'right', fontWeight: '800', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }, formatCurrency(r.amount)))
        tbody.appendChild(tr)
        if (page.scrollHeight > threshold && tbody.children.length > 1) {
          tbody.removeChild(tr)
          startNext()
          tbody.appendChild(tr)
        }
      })

      const totalRow = document.createElement('tr')
      const lbl = el('td', {
        padding: '8px 8px',
        borderTop: `2px solid ${ECO_THEME_A.accent}`,
        borderBottom: `2px solid ${ECO_THEME_A.accent}`,
        fontWeight: '800', color: ECO_THEME_A.ink, backgroundColor: '#FFFFFF',
      }, `${t('suppliers.totalRow')}（${rows.length}件）`)
      lbl.colSpan = taxOn ? 6 : 5
      totalRow.appendChild(lbl)
      totalRow.appendChild(el('td', {
        padding: '8px 8px',
        borderTop: `2px solid ${ECO_THEME_A.accent}`,
        borderBottom: `2px solid ${ECO_THEME_A.accent}`,
        textAlign: 'right', fontWeight: '800', fontSize: '13px', color: ECO_THEME_A.accent,
        whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums', backgroundColor: '#FFFFFF',
      }, formatCurrency(grandTotal)))
      tbody.appendChild(totalRow)

      const approval = buildApprovalStampBar(['承認', '確認', '担当'])
      page.appendChild(approval)
      if (page.scrollHeight > threshold) {
        // Keep totalRow + approval stamp bar (and last data row if available) together so the stamp bar never orphans alone.
        page.removeChild(approval)
        tbody.removeChild(totalRow)
        const carryRow = tbody.children.length > 1 ? tbody.lastElementChild : null
        if (carryRow) tbody.removeChild(carryRow)
        startNext()
        if (carryRow) tbody.appendChild(carryRow)
        tbody.appendChild(totalRow)
        page.appendChild(approval)
      }
      continuationLabels.forEach((l, i) => { l.textContent = `${docType}　${i + 2}/${pageCount}` })
    }, { colorCrisp: true })
  } finally {
    downloadingStatement.value = false
  }
}

</script>

<template>
  <PurchasingMobileEntry v-if="isMobile" />
  <div v-else class="purchasing-view">
    <div class="card">
      <div class="page-header">
        <div>
          <h3>{{ t('purchasing.pageTitle') }}</h3>
          <span class="month-total">{{ totalLabel }} {{ formatCurrency(monthTotal) }}</span>
        </div>
        <span v-if="editingId" class="cancel-edit" @click="cancelEdit">
          <el-icon><Close /></el-icon>{{ t('common.cancel') }}
        </span>
      </div>

      <div v-if="!isAdmin && !auth.isReadOnly" class="entry-table">
        <div class="entry-head">
          <span class="c-date">{{ t('purchasing.date') }}</span>
          <span class="c-supplier">{{ t('purchasing.supplier') }}</span>
          <span class="c-item">{{ t('purchasing.itemName') }}</span>
          <span class="c-qty">{{ t('purchasing.quantity') }}</span>
          <span class="c-price">{{ t('purchasing.unitPrice') }}</span>
          <span class="c-amount">{{ t('purchasing.amountAuto') }}</span>
          <span class="c-note">{{ t('purchasing.note') }}</span>
        </div>
        <div class="entry-row">
          <div class="c-date">
            <el-date-picker
              v-model="row.date"
              type="date"
              :clearable="false"
              value-format="YYYY-MM-DD"
            />
          </div>
          <el-select v-model="row.supplierId" :placeholder="t('purchasing.supplierPlaceholder')" class="c-supplier" @change="focusItemName">
            <el-option v-for="s in suppliers" :key="s.id" :value="s.id" :label="s.name" />
          </el-select>
          <div class="c-item">
            <el-autocomplete
              ref="itemNameInput"
              v-model="row.itemName"
              :placeholder="t('purchasing.itemNamePlaceholder')"
              :fetch-suggestions="querySuggestions"
              @select="handleSelectSuggestion"
              @keydown.enter="handleRowEnter"
              @compositionend="handleCompositionEnd"
            >
              <template #default="{ item }">
                <div class="suggestion-item">
                  <span>{{ item.itemName }}</span>
                  <span class="suggestion-meta">{{ formatCurrency(item.lastUnitPrice) }}</span>
                </div>
              </template>
            </el-autocomplete>
            <span v-if="isNewItem" class="new-item-hint">
              <el-icon><MagicStick /></el-icon>{{ t('purchasing.newItemHint') }}
            </span>
          </div>
          <NumberInput
            v-model="row.quantity" decimal class="c-qty"
            :placeholder="t('purchasing.quantity')" @keydown.enter="handleRowEnter"
          />
          <NumberInput
            v-model="row.unitPrice" prefix="¥" class="c-price"
            :placeholder="t('purchasing.unitPrice')" @keydown.enter="handleRowEnter"
          />
          <el-input :model-value="amountPreview.toLocaleString('ja-JP')" disabled class="c-amount">
            <template #prefix>¥</template>
          </el-input>
          <el-input
            v-model="row.note" class="c-note"
            :placeholder="t('purchasing.note')" @keydown.enter="handleRowEnter"
          />
        </div>
        <div class="entry-hint" style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px">
          <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
            <el-radio-group v-model="row.recordType" size="small">
              <el-radio-button value="purchase">{{ t('purchasing.typePurchase') }}</el-radio-button>
              <el-radio-button value="return">{{ t('purchasing.typeReturn') }}</el-radio-button>
            </el-radio-group>
            <el-select v-if="showTax" v-model="row.taxRate" clearable :placeholder="t('accounting.taxRateOptional')" size="small" style="width: 120px">
              <el-option
                v-for="rate in TAX_RATES"
                :key="rate"
                :value="rate"
                :label="t(`accounting.taxRates.${rate}`)"
              />
            </el-select>
            <span>{{ t('purchasing.enterHint') }}</span>
          </div>
          <transition name="saved-pulse">
            <span v-if="savedPulse" class="saved-pulse-badge">
              <el-icon><CircleCheckFilled /></el-icon>{{ t('purchasing.savedPulse') }}
            </span>
          </transition>
        </div>
      </div>

      <div class="filter-bar">
        <el-date-picker
          v-model="filters.month"
          type="month"
          value-format="YYYY-MM"
          clearable
          :placeholder="t('purchasing.filterMonth')"
          class="f-month"
          @change="applyFilters"
        />
        <el-select v-if="canSelectBranch" v-model="filters.branchId" clearable :placeholder="t('purchasing.allBranches')" class="f-branch" @change="applyFilters">
          <el-option v-for="b in branchStore.list" :key="b.id" :value="b.id" :label="branchDisplayName(b, locale)" />
        </el-select>
        <el-select v-model="filters.supplierId" clearable :placeholder="t('purchasing.allSuppliers')" class="f-supplier" @change="applyFilters">
          <el-option v-for="s in suppliers" :key="s.id" :value="s.id" :label="s.name" />
        </el-select>
        <el-input
          v-model="filters.itemName"
          :placeholder="t('purchasing.filterItemNamePlaceholder')"
          clearable
          class="f-item"
          @keydown.enter="applyFilters"
          @clear="applyFilters"
        />
        <el-select
          v-model="filters.priceChange"
          :disabled="!filters.month"
          :placeholder="t('purchasing.priceChangeAny')"
          class="f-price-change"
          @change="applyFilters"
        >
          <el-option value="" :label="t('purchasing.priceChangeAny')" />
          <el-option value="up" :label="t('purchasing.priceChangeUp')" />
          <el-option value="down" :label="t('purchasing.priceChangeDown')" />
        </el-select>
        <el-select v-model="filters.ordering" class="f-sort" @change="applyFilters">
          <el-option value="-date" :label="t('purchasing.sortDateDesc')" />
          <el-option value="date" :label="t('purchasing.sortDateAsc')" />
          <el-option value="-unit_price" :label="t('purchasing.sortPriceDesc')" />
          <el-option value="unit_price" :label="t('purchasing.sortPriceAsc')" />
        </el-select>
        <el-button :icon="Refresh" @click="resetFilters">{{ t('common.reset') }}</el-button>
        <el-button :icon="Download" :loading="downloadingStatement" @click="handleDownloadStatementPdf">
          {{ t('purchasing.statementPdfBtn') }}
        </el-button>
        <el-button v-if="!isAdmin && !auth.isReadOnly" :icon="Edit" @click="openBulkReplace">{{ t('purchasing.bulkReplace') }}</el-button>
      </div>

      <el-table :data="purchases" v-loading="loading" :empty-text="t(isAdmin ? 'purchasing.emptyAdmin' : 'purchasing.empty')" class="purchase-table">
        <el-table-column prop="date" :label="t('purchasing.date')" width="120" />
        <el-table-column v-if="isAdmin" :label="t('purchasing.branch')" width="110">
          <template #default="{ row: r }">{{ branchName(r.branchId) }}</template>
        </el-table-column>
        <el-table-column :label="t('purchasing.supplier')" min-width="140">
          <template #default="{ row: r }">{{ supplierName(r.supplierId) }}</template>
        </el-table-column>
        <el-table-column :label="t('purchasing.itemName')" min-width="180">
          <template #default="{ row: r }">
            <span class="item-name-link" @click="openPriceHistory(r)">{{ r.itemName }}</span>
            <el-tag v-if="r.recordType === 'return'" size="small" type="danger" style="margin-left: 6px">
              {{ t('purchasing.typeReturn') }}
            </el-tag>
            <el-tag v-if="showTax && r.taxRate" size="small" type="info" effect="plain" style="margin-left: 4px">
              {{ t(`accounting.taxRates.${r.taxRate}`) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="quantity" :label="t('purchasing.quantity')" width="90" align="right" />
        <el-table-column :label="t('purchasing.unitPrice')" width="130">
          <template #default="{ row: r }">
            <div>{{ formatCurrency(r.unitPrice) }}</div>
            <div v-if="r.priorPurchaseDirection && r.priorPurchaseDeltaAmount !== null" class="price-change-detail" :class="r.priorPurchaseDirection">
              {{ t('purchasing.comparedWithLastPurchase') }}
              {{ r.priorPurchaseDeltaAmount >= 0 ? '+' : '−' }}{{ formatCurrency(Math.round(Math.abs(r.priorPurchaseDeltaAmount))) }}
              <span v-if="r.priorPurchaseDeltaPercent !== null">（{{ r.priorPurchaseDeltaPercent >= 0 ? '+' : '' }}{{ r.priorPurchaseDeltaPercent.toFixed(1) }}%）</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column :label="t('purchasing.amountAuto')" width="120" align="right">
          <template #default="{ row: r }">{{ formatCurrency(r.amount) }}</template>
        </el-table-column>
        <el-table-column type="expand" width="42">
          <template #default="{ row: r }">
            <div class="record-note-detail"><strong>{{ t('purchasing.note') }}：</strong>{{ r.note || '—' }}</div>
          </template>
        </el-table-column>
        <el-table-column :label="t('common.actions')" width="88" fixed="right">
          <template #default="{ row: r }">
            <el-button circle text :icon="TrendCharts" size="small" @click="openPriceHistory(r)" />
            <el-dropdown v-if="!isAdmin" trigger="click">
              <el-button circle text :icon="MoreFilled" size="small" @click.stop />
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item :icon="Edit" @click="startEdit(r)">{{ t('common.edit') }}</el-dropdown-item>
                  <el-dropdown-item :icon="Delete" @click="handleDelete(r)">{{ t('common.delete') }}</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-row">
        <el-pagination
          v-model:current-page="currentPage"
          :page-size="pageSize"
          :total="totalCount"
          layout="prev, pager, next, total"
          background
        />
      </div>
    </div>

    <el-drawer v-model="historyDrawerVisible" :title="t('purchasing.priceHistoryTitle')" size="420px">
      <div v-loading="historyLoading">
        <template v-if="historyTarget">
          <p class="drawer-subject">
            {{ historyTarget.itemName }}　·　{{ supplierName(historyTarget.supplierId) }}　·　{{ branchName(historyTarget.branchId) }}
          </p>

          <div class="drawer-section-title history-title-row">
            <h4>{{ t('purchasing.priceHistoryTitle') }}</h4>
            <span class="history-scope-toggle" @click="showFullHistory = !showFullHistory">
              {{ showFullHistory ? t('purchasing.priceHistoryShowRecentOnly') : t('purchasing.priceHistoryShowAll') }}
            </span>
          </div>
          <p v-if="!showFullHistory" class="drawer-subject history-scope-hint">{{ t('purchasing.priceHistoryRecentHint') }}</p>
          <el-table :data="visibleHistoryEntries" size="small" :empty-text="t('purchasing.noHistory')">
            <el-table-column prop="date" :label="t('purchasing.date')" width="110" />
            <el-table-column prop="quantity" :label="t('purchasing.quantity')" width="80" align="right" />
            <el-table-column :label="t('purchasing.unitPrice')" width="100" align="right">
              <template #default="{ row: h }">{{ formatCurrency(h.unitPrice) }}</template>
            </el-table-column>
          </el-table>

          <h4 class="drawer-section-title">{{ t('purchasing.supplierComparisonTitle') }}</h4>
          <el-table :data="comparisonEntries" size="small" :empty-text="t('purchasing.noHistory')">
            <el-table-column prop="supplierName" :label="t('purchasing.supplier')" min-width="120" />
            <el-table-column :label="t('purchasing.latestPrice')" width="100" align="right">
              <template #default="{ row: c }">{{ c.latestUnitPrice !== null ? formatCurrency(c.latestUnitPrice) : '—' }}</template>
            </el-table-column>
            <el-table-column :label="t('purchasing.avgPrice')" width="100" align="right">
              <template #default="{ row: c }">{{ c.avgUnitPrice !== null ? formatCurrency(Math.round(c.avgUnitPrice)) : '—' }}</template>
            </el-table-column>
            <el-table-column prop="recordCount" :label="t('purchasing.recordCount')" width="70" align="right" />
          </el-table>
        </template>
      </div>
    </el-drawer>

    <el-dialog v-model="bulkReplaceDialogVisible" :close-on-click-modal="false" :title="t('purchasing.bulkReplaceTitle')" width="520px">
      <p class="bulk-replace-hint">{{ t('purchasing.bulkReplaceScopeHint') }}</p>

      <div class="bulk-replace-section-title">{{ t('purchasing.bulkReplaceMatchSection') }}</div>
      <p class="bulk-replace-hint">{{ t('purchasing.bulkReplaceMatchHint') }}</p>
      <div class="bulk-replace-grid">
        <div class="bulk-replace-field-row">
          <span class="bulk-replace-label">{{ t('purchasing.bulkReplaceMatchDate') }}</span>
          <el-date-picker v-model="bulkReplaceForm.matchDate" type="date" value-format="YYYY-MM-DD" clearable style="width: 100%" />
        </div>
        <div class="bulk-replace-field-row">
          <span class="bulk-replace-label">{{ t('purchasing.bulkReplaceMatchSupplier') }}</span>
          <el-select v-model="bulkReplaceForm.matchSupplierId" :placeholder="t('purchasing.allSuppliers')" clearable style="width: 100%">
            <el-option v-for="s in suppliers" :key="s.id" :value="s.id" :label="s.name" />
          </el-select>
        </div>
        <div class="bulk-replace-field-row">
          <span class="bulk-replace-label">{{ t('purchasing.bulkReplaceMatchDateFrom') }}</span>
          <el-date-picker v-model="bulkReplaceForm.matchDateFrom" type="date" value-format="YYYY-MM-DD" clearable style="width: 100%" />
        </div>
        <div class="bulk-replace-field-row">
          <span class="bulk-replace-label">{{ t('purchasing.bulkReplaceMatchDateTo') }}</span>
          <el-date-picker v-model="bulkReplaceForm.matchDateTo" type="date" value-format="YYYY-MM-DD" clearable style="width: 100%" />
        </div>
        <div class="bulk-replace-field-row bulk-replace-span-2">
          <span class="bulk-replace-label">{{ t('purchasing.bulkReplaceMatchItemName') }}</span>
          <el-input v-model="bulkReplaceForm.matchItemName" :placeholder="t('purchasing.filterItemNamePlaceholder')" clearable />
        </div>
      </div>

      <div class="bulk-replace-section-title">{{ t('purchasing.bulkReplaceReplaceSection') }}</div>
      <div class="bulk-replace-grid">
        <div class="bulk-replace-field-row">
          <span class="bulk-replace-label">{{ t('purchasing.bulkReplaceNewDate') }}</span>
          <el-date-picker v-model="bulkReplaceForm.newDate" type="date" value-format="YYYY-MM-DD" clearable style="width: 100%" />
        </div>
        <div class="bulk-replace-field-row">
          <span class="bulk-replace-label">{{ t('purchasing.bulkReplaceNewSupplier') }}</span>
          <el-select v-model="bulkReplaceForm.newSupplierId" :placeholder="t('purchasing.allSuppliers')" clearable style="width: 100%">
            <el-option v-for="s in suppliers" :key="s.id" :value="s.id" :label="s.name" />
          </el-select>
        </div>
      </div>

      <el-button :loading="bulkReplaceSubmitting" @click="handleBulkReplacePreview">
        {{ t('purchasing.bulkReplacePreview') }}
      </el-button>

      <div v-if="bulkReplaceMatchedCount !== null" class="bulk-replace-preview">
        <p v-if="bulkReplaceMatchedCount === 0" class="bulk-replace-no-match">{{ t('purchasing.bulkReplaceNoMatch') }}</p>
        <template v-else>
          <p class="bulk-replace-matched-count">{{ t('purchasing.bulkReplaceMatchedCount', { count: bulkReplaceMatchedCount }) }}</p>
          <el-table :data="bulkReplacePreview ?? []" size="small" max-height="220">
            <el-table-column prop="date" :label="t('purchasing.date')" width="100" />
            <el-table-column :label="t('purchasing.supplier')" min-width="100">
              <template #default="{ row: p }">{{ p.supplierName }}</template>
            </el-table-column>
            <el-table-column prop="itemName" :label="t('purchasing.itemName')" min-width="100" />
          </el-table>
        </template>
      </div>

      <template #footer>
        <el-button @click="bulkReplaceDialogVisible = false">{{ t('common.cancel') }}</el-button>
        <el-button
          type="primary"
          :loading="bulkReplaceSubmitting"
          :disabled="!bulkReplaceMatchedCount"
          @click="handleBulkReplaceConfirm"
        >
          {{ t('purchasing.bulkReplaceConfirm') }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
}

.page-header h3 {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0 0 4px;
}

.month-total {
  font-size: 12px;
  color: var(--text-tertiary);
}

.cancel-edit {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12.5px;
  color: var(--text-secondary);
  cursor: pointer;
  transition: color 120ms ease;
}

.cancel-edit:hover {
  color: var(--text-primary);
}

.entry-table {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface-alt);
  padding: 10px 12px 6px;
  margin-bottom: 20px;
}

.entry-head,
.entry-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.entry-head {
  padding: 0 2px 6px;
}

.entry-head span {
  font-size: 11.5px;
  color: var(--text-tertiary);
}

.entry-hint {
  font-size: 11.5px;
  color: var(--text-tertiary);
  padding: 6px 2px 2px;
  display: flex;
  align-items: center;
  gap: 10px;
}

.saved-pulse-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--success);
  background: var(--success-light);
  padding: 2px 9px;
  border-radius: 20px;
}

.saved-pulse-enter-active {
  transition: opacity 0.18s ease-out, transform 0.18s ease-out;
}

.saved-pulse-leave-active {
  transition: opacity 0.28s ease-out;
}

.saved-pulse-enter-from {
  opacity: 0;
  transform: translateY(-2px) scale(0.92);
}

.saved-pulse-leave-to {
  opacity: 0;
}

.c-date {
  flex: 1.3 1.3 0;
  min-width: 0;
}

.c-branch {
  flex: 1 1 0;
  min-width: 0;
}

.c-supplier {
  flex: 1.4 1.4 0;
  min-width: 0;
}

.c-item {
  flex: 1.6 1.6 0;
  min-width: 0;
}

.c-qty {
  flex: 0.7 0.7 0;
  min-width: 0;
}

.c-price {
  flex: 1 1 0;
  min-width: 0;
}

.c-amount {
  flex: 1 1 0;
  min-width: 0;
}

.c-note {
  flex: 0.8 0.8 0;
  min-width: 0;
}

.price-change-detail {
  margin-top: 2px;
  font-size: 11px;
  line-height: 1.25;
  color: var(--text-tertiary);
}

.price-change-detail.up {
  color: var(--danger);
}

.price-change-detail.down {
  color: var(--success);
}

.record-note-detail {
  padding: 8px 18px;
  color: var(--text-secondary);
  font-size: 12px;
}

.entry-row :deep(.el-input__wrapper),
.entry-row :deep(.el-select) {
  width: 100%;
}

.c-date :deep(.el-date-editor),
.c-item :deep(.el-autocomplete) {
  width: 100%;
}

/* The entry row is a spreadsheet-style single line by design (fast
 * keyboard-driven data entry) — 7 columns of that on a phone-width screen
 * squeezes every field down to an unusable sliver. Below this width it
 * becomes a 2-up grid instead: item name and note (the two free-text,
 * variable-length fields) get their own full-width row, everything else
 * pairs up two per row in DOM order (date+supplier, qty+price, amount is
 * left to pair with note). The column labels above the row are dropped
 * here since they no longer line up with a wrapped grid — each field's
 * own placeholder/label carries that context instead. */
@media (max-width: 640px) {
  .entry-head {
    display: none;
  }

  .entry-row {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
  }

  .c-item,
  .c-note {
    grid-column: 1 / -1;
  }
}

.suggestion-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.suggestion-meta {
  color: var(--text-tertiary);
  font-size: 12px;
}

.new-item-hint {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  margin-top: 4px;
  font-size: 11px;
  color: var(--accent);
}

.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 14px;
}

.f-month {
  width: 140px;
}

.f-branch,
.f-supplier {
  width: 140px;
}

.f-item {
  width: 180px;
}

.f-price-change,
.f-sort {
  width: 130px;
}

.item-name-link {
  cursor: pointer;
}

.item-name-link:hover {
  text-decoration: underline;
}

.purchase-table {
  margin-top: 4px;
}

.pagination-row {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}

.drawer-subject {
  font-size: 13px;
  color: var(--text-secondary);
  margin: 0 0 16px;
}

.drawer-section-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 18px 0 8px;
}

.history-title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.history-title-row h4 {
  margin: 0;
  font-size: inherit;
  font-weight: inherit;
  color: inherit;
}

.history-scope-toggle {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--accent);
  cursor: pointer;
  white-space: nowrap;
}

.history-scope-hint {
  margin: -4px 0 10px;
  font-size: 11.5px;
}

.bulk-replace-hint {
  font-size: 12px;
  color: var(--text-tertiary);
  margin: 0 0 16px;
}

.bulk-replace-section-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 4px 0 4px;
}

.bulk-replace-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 14px;
}

.bulk-replace-span-2 {
  grid-column: 1 / -1;
}

.bulk-replace-field-row {
  margin-bottom: 14px;
}

.bulk-replace-label {
  display: block;
  font-size: 12.5px;
  color: var(--text-secondary);
  margin-bottom: 6px;
}

.bulk-replace-preview {
  margin-top: 14px;
}

.bulk-replace-matched-count {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0 0 8px;
}

.bulk-replace-no-match {
  font-size: 12.5px;
  color: var(--text-tertiary);
}
</style>
