<script lang="ts">
export interface ExpenseRow {
  itemName: string
  amount: number | null
  purpose: string
  category?: string
  taxRate?: string
}

export const CASH_REGISTER_DENOMINATIONS = [10000, 5000, 1000, 500, 100, 50, 10, 5, 1] as const
// The subset that behaves like a standing till float, stored on each report
// (cashRegisterFloat) — large bills and 1-yen coins move too much with
// actual business to have a float.
export const CASH_REGISTER_FLOAT_DENOMINATIONS = [500, 100, 50, 10, 5] as const
// Fallback only — a branch with no CashRegisterDefaults row yet (never
// fetched, or the fetch hasn't resolved) compares against this, matching
// what every branch used before the per-branch setting existed.
export const CASH_REGISTER_EXPECTED_TOTAL = 130000
export interface DailyReportFormData {
  personInCharge: string
  totalRevenue: number | null
  totalCustomers: number | null
  groupCount: number | null
  morningRevenue: number | null
  morningCustomers: number | null
  morningGroupCount: number | null
  paymentAmounts: Record<string, number | null>
  expenses: ExpenseRow[]
  cashRegisterCounts: Record<string, number | null>
  /** The register's standing change float (CASH_REGISTER_FLOAT_DENOMINATIONS)
   * as of this report — owned by the report itself, so replenishing it on one
   * day never rewrites another day's totals. A new day is pre-filled from the
   * previous report's float (see DailyReportView.vue). */
  cashRegisterFloat: Record<string, number | null>
  note?: string
}

export function createEmptyCashRegisterFloat(): Record<string, number | null> {
  return Object.fromEntries(CASH_REGISTER_FLOAT_DENOMINATIONS.map((denomination) => [String(denomination), null]))
}

export function createEmptyCashRegisterCounts(): Record<string, number | null> {
  return Object.fromEntries(CASH_REGISTER_DENOMINATIONS.map((denomination) => [String(denomination), null]))
}

/** Makes old history snapshots and pre-feature API responses safe to edit. */
export function normalizeDailyReportFormData(data: Partial<DailyReportFormData>): DailyReportFormData {
  return {
    personInCharge: data.personInCharge ?? '',
    totalRevenue: data.totalRevenue ?? null,
    totalCustomers: data.totalCustomers ?? null,
    groupCount: data.groupCount ?? null,
    morningRevenue: data.morningRevenue ?? null,
    morningCustomers: data.morningCustomers ?? null,
    morningGroupCount: data.morningGroupCount ?? null,
    paymentAmounts: { ...data.paymentAmounts },
    expenses: (data.expenses ?? []).map((row) => ({ ...row, amount: row.amount ?? null })),
    cashRegisterCounts: {
      ...createEmptyCashRegisterCounts(),
      ...data.cashRegisterCounts,
    },
    cashRegisterFloat: {
      ...createEmptyCashRegisterFloat(),
      ...data.cashRegisterFloat,
    },
    note: data.note ?? '',
  }
}

/**
 * Every value the save/export/history flows need but that isn't stored
 * directly on the form. `paymentMethods` is the source of truth for which
 * ids currently count as "non-cash" — summing over every key already in
 * `data.paymentAmounts` instead is wrong, because that record can carry
 * stale ids left over from a previous set of payment methods (e.g. after
 * renaming/re-seeding), which would get silently counted as non-cash and
 * drag the auto-calculated cash amount negative even though nothing on
 * screen shows where the money went.
 */
export function computeDerived(
  data: DailyReportFormData,
  paymentMethods: { id: number; protected: boolean }[],
) {
  const totalRevenue = data.totalRevenue ?? 0
  const morningRevenue = data.morningRevenue ?? 0
  const totalCustomers = data.totalCustomers ?? 0
  const morningCustomers = data.morningCustomers ?? 0
  const groupCount = data.groupCount ?? 0
  const morningGroupCount = data.morningGroupCount ?? 0
  const afternoonRevenue = totalRevenue - morningRevenue
  const afternoonCustomers = totalCustomers - morningCustomers
  const afternoonGroupCount = groupCount - morningGroupCount
  const expenseTotal = data.expenses.reduce((sum, row) => sum + (row.amount ?? 0), 0)
  const nonCashSum = paymentMethods.reduce(
    (sum, m) => (m.protected ? sum : sum + (data.paymentAmounts[String(m.id)] ?? 0)),
    0,
  )
  const cashAmount = totalRevenue - nonCashSum
  const cashRemaining = cashAmount - expenseTotal
  return { afternoonRevenue, afternoonCustomers, afternoonGroupCount, expenseTotal, cashAmount, cashRemaining }
}

// `cashRegisterFloat` (this report's own float, keyed by denomination string)
// is added on top of each counted quantity before multiplying — the count
// entered on the report is only what's counted beyond the standing float, so
// the float itself is added back in here rather than ever being written into
// the count field. It is stored on the report (not read from a branch-wide
// setting), so changing the float on one day never moves another day's total.
/**
 * Single source of truth for one denomination row's quantity/subtotal math
 * — used by the on-screen row, computeCashRegisterTotal below, and the PDF
 * export, so none of them can drift into showing a "数量" that doesn't
 * match what the "小计" was actually computed from.
 */
export function cashRegisterDenominationBreakdown(
  denomination: number,
  counts: Record<string, number | null | undefined>,
  cashRegisterFloat: Record<string, number | null | undefined> = {},
) {
  const key = String(denomination)
  const rawQuantity = Number(counts[key]) || 0
  const floatQuantity = Number(cashRegisterFloat[key]) || 0
  const totalQuantity = rawQuantity + floatQuantity
  return { rawQuantity, floatQuantity, totalQuantity, subtotal: denomination * totalQuantity }
}

export function computeCashRegisterTotal(
  counts: Record<string, number | null | undefined>,
  cashRegisterFloat: Record<string, number | null | undefined> = {},
) {
  return CASH_REGISTER_DENOMINATIONS.reduce(
    (sum, denomination) => sum + cashRegisterDenominationBreakdown(denomination, counts, cashRegisterFloat).subtotal,
    0,
  )
}

/** The register's fixed-amount comparison, shared by the desktop form and the
 * phone form. `status` is 'empty' until a count has been entered — an
 * uncounted register reads "please count" rather than a misleading
 * "short ¥130,000". */
export function computeCashRegisterStatus(
  counts: Record<string, number | null | undefined>,
  cashRegisterFloat: Record<string, number | null | undefined>,
  expectedTotal: number,
) {
  const actual = computeCashRegisterTotal(counts, cashRegisterFloat)
  const difference = actual - expectedTotal
  // Only a count means the register has been counted. The float alone is
  // pre-filled from the day before, so a new day used to open on a red
  // "short" before anyone had counted anything.
  const hasInput = CASH_REGISTER_DENOMINATIONS.some((denomination) => counts[String(denomination)] != null)
  return {
    actual,
    difference,
    status: !hasInput ? 'empty' : difference === 0 ? 'match' : difference > 0 ? 'over' : 'short',
  } as const
}

/** The day before's snapshot a report needs to split its cumulative
 * difference into "carried from yesterday" and "arising today". */
export interface PreviousCashDay {
  date: string
  cashRegisterCounts: Record<string, number | null | undefined>
  cashRegisterFloat: Record<string, number | null | undefined>
}

/** A shortage/surplus is cumulative: yesterday's mismatch stays in the drawer
 * and shows up again in today's actual total even when nothing new went wrong
 * today. Splits today's difference into yesterday's carried amount and
 * today's own change. Shared by the screen, the PDF and print so none of
 * them can attribute the whole cumulative shortage to today's shift. */
export function computeCashCarryover(difference: number, expectedTotal: number, previousDay: PreviousCashDay) {
  const previousActual = computeCashRegisterTotal(previousDay.cashRegisterCounts, previousDay.cashRegisterFloat)
  const previousDifference = previousActual - expectedTotal
  return { previousDifference, todayDifference: difference - previousDifference }
}

/** A deactivated ("deleted") payment method only stays in the entry list
 * while this report still has an amount recorded under it — see the
 * paymentmethods app's soft delete. Shared by the desktop form and the
 * phone form so both list exactly the same rows. */
export function visiblePaymentMethodsFor<T extends { id: number; active: boolean }>(
  methods: T[],
  paymentAmounts: Record<string, number | null>,
): T[] {
  return methods.filter((m) => m.active || !!paymentAmounts[String(m.id)])
}

/** Drops paymentAmounts keys that aren't one of the branch's method ids and
 * backfills null for new ones — keeps the record exactly matching what's on
 * screen, which is what computeDerived's non-cash sum relies on. Keyed by id
 * (not code) since code is only unique within one branch. */
export function syncPaymentAmountKeysOn(
  paymentAmounts: Record<string, number | null>,
  methods: { id: number }[],
) {
  const validKeys = new Set(methods.map((m) => String(m.id)))
  for (const key of Object.keys(paymentAmounts)) {
    if (!validKeys.has(key)) delete paymentAmounts[key]
  }
  for (const method of methods) {
    const key = String(method.id)
    if (!(key in paymentAmounts)) paymentAmounts[key] = null
  }
}
</script>

<script setup lang="ts">
import { apiErrorText } from '@/api/http'
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Plus, Close, Wallet, EditPen, User, CreditCard, Tickets,
  CircleCheckFilled, WarningFilled, CircleCloseFilled,
} from '@element-plus/icons-vue'
import {
  fetchPaymentMethods,
  renamePaymentMethod,
  deletePaymentMethod,
  addPaymentMethod,
  fetchExpenseSuggestions,
  type ExpenseSuggestion,
} from '@/api/masterData'
import { fetchStaffByBranch, type StaffMember } from '@/api/staff'
import { personInChargeChoices, staffDisplayName } from '@/utils/staffNames'
import type { PaymentMethodDef } from '@/api/masterData'
import { fetchCashRegisterDefaults, updateCashRegisterDefaults, type CashRegisterDefaults } from '@/api/cashRegisterDefaults'
import { EXPENSE_CATEGORIES, TAX_RATES } from '@/utils/accounting'
import { useAuthStore } from '@/stores/auth'
import { useBranchStore } from '@/stores/branches'
import { formatCurrency, formatSignedCurrency } from '@/utils/format'
import MoneyInput from '@/components/MoneyInput.vue'
import NumberInput from '@/components/NumberInput.vue'

const props = defineProps<{
  branchId: string
  /** Only the live "fill out today's report" screen lets staff edit the
   * branch-wide レジ固定金額 (expected total) — editing a past report (the
   * history dialog) must not change what every day is compared against.
   * The report's own float (data.cashRegisterFloat) is editable in both
   * places, since it belongs to the report being edited. */
  allowCashRegisterDefaultEdits?: boolean
  /** The day before this report (null when there's no report for it), used
   * to show how much of today's difference is carried over from yesterday.
   * Left undefined where that isn't known, which hides the block. */
  previousDay?: PreviousCashDay | null
  /** True while `reportDate` is locked and hasn't been unlocked this
   * editing session (see DailyReportView.vue) — cascades disabled to
   * every Element Plus input/select/etc. in the form via <el-form>. */
  readonly?: boolean
}>()
const data = defineModel<DailyReportFormData>('data', { required: true })

const { t } = useI18n()
const auth = useAuthStore()
const branchStore = useBranchStore()
const currentBranch = computed(() => branchStore.list.find((b) => b.id === props.branchId))
const showMorningSplit = computed(() => currentBranch.value?.enableMorningSplit ?? true)
const showCashRegister = computed(() => currentBranch.value?.enableCashRegisterCount ?? true)
const showTaxInvoice = computed(() => auth.hasFeature('tax'))
const showReportNote = computed(() => currentBranch.value?.enableReportNote ?? true)

interface SuggestionOption extends ExpenseSuggestion {
  value: string
}

const staffList = ref<StaffMember[]>([])
const paymentMethods = ref<PaymentMethodDef[]>([])
const topSuggestions = ref<SuggestionOption[]>([])
const cashRegisterDefaults = ref<CashRegisterDefaults>({
  denominationDefaults: {}, expectedTotal: CASH_REGISTER_EXPECTED_TOTAL,
})
const savingExpectedTotal = ref(false)

// Delegates to cashRegisterDenominationBreakdown so this on-screen subtotal
// can never drift from the PDF export's or computeCashRegisterTotal's.
function cashRegisterRowSubtotal(denomination: number) {
  return cashRegisterDenominationBreakdown(
    denomination, data.value.cashRegisterCounts, data.value.cashRegisterFloat,
  ).subtotal
}

const derived = computed(() => computeDerived(data.value, paymentMethods.value))
const liveAvgSpend = computed(() => {
  const rev = data.value.totalRevenue ?? 0
  const cust = data.value.totalCustomers ?? 0
  return cust > 0 ? Math.round(rev / cust) : 0
})
const nonCashTotal = computed(() => Math.max(0, (data.value.totalRevenue ?? 0) - derived.value.cashAmount))
const cashRegisterFloatTotal = computed(() => (
  CASH_REGISTER_FLOAT_DENOMINATIONS.reduce(
    (sum, denomination) => sum + denomination * (data.value.cashRegisterFloat[String(denomination)] ?? 0),
    0,
  )
))
const cashRegister = computed(() => computeCashRegisterStatus(
  data.value.cashRegisterCounts,
  data.value.cashRegisterFloat,
  cashRegisterDefaults.value.expectedTotal,
))
const cashCarryover = computed(() => (
  props.previousDay
    ? computeCashCarryover(cashRegister.value.difference, cashRegisterDefaults.value.expectedTotal, props.previousDay)
    : null
))

// Only hall (front-of-house) staff can be recorded as the person in charge
// of the daily report — kitchen staff aren't customer/cash-facing, so
// listing them here would just invite the wrong person being picked.
const hallStaff = computed(() => personInChargeChoices(staffList.value, data.value.personInCharge))

function paymentMethodLabel(method: PaymentMethodDef) {
  return method.customName || (method.i18nKey ? t(method.i18nKey) : '')
}

// `paymentMethods` itself keeps every row this branch has ever had (active
// or not) — syncPaymentAmountKeys below relies on that full list to avoid
// wiping a historical amount recorded under a since-"deleted" method. The
// entry list only needs to hide a deleted one once there's nothing left to
// show for it on this particular report.
const visiblePaymentMethods = computed(() => visiblePaymentMethodsFor(paymentMethods.value, data.value.paymentAmounts))

// Drop any paymentAmounts keys that aren't one of the branch's current
// method ids (e.g. left over from before a rename/re-seed) and backfill
// zeroes for newly-added methods — keeps the record exactly matching what's
// on screen, which is what computeDerived's non-cash sum relies on. Keyed
// by id (not code) since code is only unique within one branch.
function syncPaymentAmountKeys(methods: PaymentMethodDef[]) {
  syncPaymentAmountKeysOn(data.value.paymentAmounts, methods)
}

async function refreshPaymentMethods() {
  const methods = await fetchPaymentMethods(props.branchId)
  paymentMethods.value = methods
  syncPaymentAmountKeys(methods)
}

async function loadReferenceData() {
  const [methods, staff, suggestions, defaults] = await Promise.all([
    fetchPaymentMethods(props.branchId),
    fetchStaffByBranch(props.branchId, { includeInactive: true }),
    fetchExpenseSuggestions(props.branchId),
    fetchCashRegisterDefaults(props.branchId),
  ])
  paymentMethods.value = methods
  syncPaymentAmountKeys(methods)
  staffList.value = staff
  topSuggestions.value = suggestions.slice(0, 3).map((s) => ({ ...s, value: s.itemName }))
  cashRegisterDefaults.value = defaults
}

onMounted(loadReferenceData)
watch(() => props.branchId, loadReferenceData)

// An el-input[type=number] under v-model.number yields '' once cleared (and
// NaN-ish values for partial input) — the API only accepts non-negative
// integers, so anything else is normalised here instead of being sent as-is.
function toNonNegativeInt(raw: unknown): number | null {
  const n = Number(raw)
  if (raw === '' || raw === null || raw === undefined || !Number.isFinite(n) || n < 0) return null
  return Math.floor(n)
}

async function handleUpdateExpectedTotal() {
  savingExpectedTotal.value = true
  try {
    const expectedTotal = toNonNegativeInt(cashRegisterDefaults.value.expectedTotal)
    if (expectedTotal === null) {
      // No sensible fallback for a cleared fixed amount — restore the saved one.
      cashRegisterDefaults.value = await fetchCashRegisterDefaults(props.branchId)
      return
    }
    cashRegisterDefaults.value = await updateCashRegisterDefaults(props.branchId, { expectedTotal })
  } finally {
    savingExpectedTotal.value = false
  }
}

function addExpenseRow() {
  data.value.expenses.push({ itemName: '', amount: null, purpose: '' })
}

function removeExpenseRow(index: number) {
  data.value.expenses.splice(index, 1)
}

async function querySuggestions(queryString: string, cb: (results: SuggestionOption[]) => void) {
  const results = await fetchExpenseSuggestions(props.branchId, queryString)
  cb(results.map((s) => ({ ...s, value: s.itemName })))
}

// Only the item name (and purpose, which tends to repeat — "买菜"/"办公用品")
// come from history. The amount never does: two reimbursements for the same
// item are essentially never the same yen figure, so pre-filling it just
// invites submitting last time's number by mistake instead of this time's.
function handleSelectSuggestion(row: ExpenseRow, suggestion: SuggestionOption) {
  row.itemName = suggestion.itemName
  row.purpose = suggestion.lastPurpose
  if (suggestion.lastCategory) row.category = suggestion.lastCategory
  if (suggestion.lastTaxRate) row.taxRate = suggestion.lastTaxRate
}

function applyQuickSuggestion(suggestion: SuggestionOption) {
  const emptyRow = data.value.expenses.find((r) => !r.itemName)
  const target: ExpenseRow = emptyRow ?? { itemName: '', amount: null, purpose: '', category: '', taxRate: '' }
  target.itemName = suggestion.itemName
  target.purpose = suggestion.lastPurpose
  if (suggestion.lastCategory) target.category = suggestion.lastCategory
  if (suggestion.lastTaxRate) target.taxRate = suggestion.lastTaxRate
  if (!emptyRow) data.value.expenses.push(target)
}

async function handleRenamePaymentMethod(method: PaymentMethodDef) {
  try {
    const { value } = await ElMessageBox.prompt(
      t('dailyReport.renamePaymentMethodHint'),
      t('dailyReport.renamePaymentMethod'),
      {
        inputValue: paymentMethodLabel(method),
        confirmButtonText: t('common.confirm'),
        cancelButtonText: t('common.cancel'),
        inputValidator: (value: string) => !!value?.trim(),
      },
    )
    await renamePaymentMethod(method.id, value.trim())
    await refreshPaymentMethods()
  } catch (err) {
    // 'cancel' / 'close' = the dialog was dismissed; anything else failed.
    if (err !== 'cancel' && err !== 'close') ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  }
}

async function handleDeletePaymentMethod(method: PaymentMethodDef) {
  try {
    await ElMessageBox.confirm(t('dailyReport.deletePaymentMethodConfirm', { name: paymentMethodLabel(method) }), t('common.confirm'), {
      type: 'warning',
      confirmButtonText: t('common.delete'),
      confirmButtonClass: 'el-button--danger',
      cancelButtonText: t('common.cancel'),
    })
    await deletePaymentMethod(method.id)
    await refreshPaymentMethods()
  } catch (err) {
    // 'cancel' / 'close' = the dialog was dismissed; anything else failed.
    if (err !== 'cancel' && err !== 'close') ElMessage.error(apiErrorText(err, 'common.deleteFailed'))
  }
}

async function handleAddPaymentMethod() {
  try {
    const { value } = await ElMessageBox.prompt(
      t('dailyReport.addPaymentMethodPlaceholder'),
      t('dailyReport.addPaymentMethod'),
      {
        confirmButtonText: t('common.confirm'),
        cancelButtonText: t('common.cancel'),
        inputValidator: (value: string) => !!value?.trim(),
      },
    )
    await addPaymentMethod(props.branchId, value.trim())
    await refreshPaymentMethods()
  } catch (err) {
    // 'cancel' / 'close' = the dialog was dismissed; anything else failed.
    if (err !== 'cancel' && err !== 'close') ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  }
}
</script>

<template>
  <el-form :disabled="readonly">
  <div class="daily-report-form">
    <!-- Top Live 4-KPI Summary Strip (Plan 2: instant visibility, zero tabs) -->
    <div class="live-kpi-strip no-print" :class="{ 'cols-3': !showCashRegister }">
      <div class="live-kpi-card">
        <span class="lk-label">{{ t('dailyReport.totalRevenue') }}</span>
        <strong class="lk-value">{{ formatCurrency(data.totalRevenue ?? 0) }}</strong>
        <span class="lk-sub">
          {{ data.totalCustomers ?? 0 }}{{ t('dashboard.personUnit') }} · {{ t('dailyReport.liveAvgSpend', { amount: formatCurrency(liveAvgSpend) }) }}
        </span>
      </div>
      <div class="live-kpi-card">
        <span class="lk-label">{{ t('dailyReport.cashSalesAutoLabel') }}</span>
        <strong class="lk-value">{{ formatCurrency(derived.cashAmount) }}</strong>
        <span class="lk-sub">{{ t('dailyReport.nonCashTotalLabel', { amount: formatCurrency(nonCashTotal) }) }}</span>
      </div>
      <div class="live-kpi-card is-accent">
        <span class="lk-label">{{ t('dailyReport.cashRemaining') }}</span>
        <strong class="lk-value">{{ formatCurrency(derived.cashRemaining) }}</strong>
        <span class="lk-sub">{{ t('dailyReport.expenseTotal') }} {{ formatCurrency(derived.expenseTotal) }}</span>
      </div>
      <div v-if="showCashRegister" class="live-kpi-card">
        <span class="lk-label">{{ t('dailyReport.cashRegisterActual') }}</span>
        <strong class="lk-value">{{ formatCurrency(cashRegister.actual) }}</strong>
        <span class="lk-status-pill" :class="`is-${cashRegister.status}`">
          <template v-if="cashRegister.status === 'match'">{{ t('dailyReport.cashRegisterMatch') }}</template>
          <template v-else-if="cashRegister.status === 'over'">{{ t('dailyReport.cashRegisterOver', { amount: formatCurrency(cashRegister.difference) }) }}</template>
          <template v-else-if="cashRegister.status === 'short'">{{ t('dailyReport.cashRegisterShort', { amount: formatCurrency(Math.abs(cashRegister.difference)) }) }}</template>
          <template v-else>{{ t('dailyReport.cashRegisterEmpty') }}</template>
        </span>
      </div>
    </div>

    <!-- Section 1: Person in Charge + Decluttered Sales & AM/PM Split -->
    <section class="report-section">
      <div class="sales-section-head">
        <div class="person-inline">
          <label><el-icon class="field-icon"><User /></el-icon>{{ t('dailyReport.personInCharge') }}</label>
          <el-select
            v-model="data.personInCharge"
            style="width: 200px"
            :placeholder="t('dailyReport.personInChargePlaceholder')"
          >
            <el-option v-for="s in hallStaff" :key="s.id" :value="s.id" :label="staffDisplayName(hallStaff, s.id, t('staff.statusInactive'))" />
          </el-select>
        </div>
      </div>

      <div class="stat-grid primary-sales-grid" data-tour="daily-sales">
        <div class="stat-tile is-hero">
          <label>{{ t('dailyReport.totalRevenue') }}</label>
          <MoneyInput v-model="data.totalRevenue" />
        </div>
        <div class="stat-tile">
          <label>{{ t('dailyReport.totalCustomers') }}</label>
          <NumberInput v-model="data.totalCustomers" />
        </div>
        <div class="stat-tile">
          <label>{{ t('dailyReport.groupCount') }}</label>
          <NumberInput v-model="data.groupCount" />
        </div>
      </div>

      <template v-if="showMorningSplit">
        <div class="split-block">
          <div class="split-block-label">{{ t('dailyReport.splitLabel') }}</div>
          <div class="stat-grid split-input-grid">
            <div class="stat-tile subtle">
              <label>{{ t('dailyReport.morningRevenue') }}</label>
              <MoneyInput v-model="data.morningRevenue" />
            </div>
            <div class="stat-tile subtle">
              <label>{{ t('dailyReport.morningCustomers') }}</label>
              <NumberInput v-model="data.morningCustomers" />
            </div>
            <div class="stat-tile subtle">
              <label>{{ t('dailyReport.morningGroupCount') }}</label>
              <NumberInput v-model="data.morningGroupCount" />
            </div>
          </div>
          <div class="afternoon-strip">
            <div class="af-item" :class="{ 'is-negative': derived.afternoonRevenue < 0 }">
              <span>{{ t('dailyReport.afternoonRevenueAuto') }}</span>
              <strong>{{ formatCurrency(derived.afternoonRevenue) }}</strong>
            </div>
            <div class="af-item" :class="{ 'is-negative': derived.afternoonCustomers < 0 }">
              <span>{{ t('dailyReport.afternoonCustomersAuto') }}</span>
              <strong>{{ derived.afternoonCustomers }}</strong>
            </div>
            <div class="af-item" :class="{ 'is-negative': derived.afternoonGroupCount < 0 }">
              <span>{{ t('dailyReport.afternoonGroupCountAuto') }}</span>
              <strong>{{ derived.afternoonGroupCount }}</strong>
            </div>
          </div>
          <p
            v-if="derived.afternoonRevenue < 0 || derived.afternoonCustomers < 0 || derived.afternoonGroupCount < 0"
            class="split-warning"
            role="alert"
          >
            {{ t('dailyReport.morningExceedsTotal') }}
          </p>
        </div>
      </template>
    </section>

    <!-- Section 2: Balanced Cash Reconciliation Pair (Payments Left | Cash Register Right) -->
    <div class="two-col-section" :class="{ 'single-col': !showCashRegister }">
      <section class="report-section col pm-section">
        <div class="section-title">
          <span><el-icon class="field-icon"><CreditCard /></el-icon>{{ t('dailyReport.paymentMethodsTitle') }}</span>
        </div>
        <div class="list-rows">
          <div
            v-for="method in visiblePaymentMethods"
            :key="method.id"
            class="pm-row"
            :class="{
              'pm-zero-print-hide': !method.protected && !data.paymentAmounts[String(method.id)],
              'pm-is-cash': method.protected,
            }"
          >
            <span class="pm-name"><span class="pm-dot" />{{ paymentMethodLabel(method) }}</span>
            <div class="pm-controls">
              <el-input
                v-if="method.protected"
                :model-value="formatCurrency(derived.cashAmount)"
                class="pm-input auto"
                disabled
              />
              <MoneyInput
                v-else
                v-model="data.paymentAmounts[String(method.id)]"
                class="pm-input"
              />
              <div class="pm-actions no-print" :class="{ 'is-hidden': method.protected }">
                <!-- tabindex -1: Tab goes amount → amount. These two change the
                     branch's master list, also reachable in Settings. -->
                <el-button circle text :icon="EditPen" size="small" tabindex="-1" :aria-label="t('dailyReport.renamePaymentMethod')" @click="handleRenamePaymentMethod(method)" />
                <el-button circle text :icon="Close" size="small" tabindex="-1" :aria-label="t('dailyReport.deletePaymentMethod')" @click="handleDeletePaymentMethod(method)" />
              </div>
            </div>
          </div>
        </div>
        <span v-if="!readonly" class="add-row-btn pm-add-btn no-print" @click="handleAddPaymentMethod">
          <el-icon><Plus /></el-icon>{{ t('dailyReport.addPaymentMethod') }}
        </span>
      </section>

      <section v-if="showCashRegister" class="report-section col cash-register-section">
        <div class="section-title">
          <span><el-icon class="field-icon"><Wallet /></el-icon>{{ t('dailyReport.cashRegisterTitle') }}</span>
        </div>
        <div class="cash-register-layout">
          <div class="cash-register-table has-defaults-column">
            <div class="cash-register-row cash-register-header">
              <span>{{ t('dailyReport.cashRegisterDenomination') }}</span>
              <span class="text-right">{{ t('dailyReport.cashRegisterQuantity') }}</span>
              <span class="text-right">{{ t('dailyReport.cashRegisterSubtotal') }}</span>
              <span class="text-right">{{ t('dailyReport.cashRegisterDefaultQuantity') }}</span>
            </div>
            <div
              v-for="denomination in CASH_REGISTER_DENOMINATIONS"
              :key="denomination"
              class="cash-register-row"
              :class="{ 'is-coin-start': denomination === 500 }"
            >
              <strong class="denom-label">{{ formatCurrency(denomination) }}</strong>
              <NumberInput
                v-model="data.cashRegisterCounts[String(denomination)]"
                class="cash-register-quantity"
              />
              <span class="cash-register-subtotal">{{ formatCurrency(cashRegisterRowSubtotal(denomination)) }}</span>
              <div
                v-if="(CASH_REGISTER_FLOAT_DENOMINATIONS as readonly number[]).includes(denomination)"
                class="cash-register-default-cell"
              >
                <NumberInput
                  v-model="data.cashRegisterFloat[String(denomination)]"
                  class="cash-register-default"
                />
                <span
                  v-if="(data.cashRegisterFloat[String(denomination)] ?? 0) > 0"
                  class="cash-register-float-amt"
                >
                  {{ formatCurrency(denomination * (data.cashRegisterFloat[String(denomination)] ?? 0)) }}
                </span>
              </div>
              <span v-else class="cash-register-default-empty" aria-hidden="true">—</span>
            </div>
          </div>

          <!-- Full Cash Register Summary: Expected Total, Float Subtotal, Actual Total, Match/Diff & Previous-Day Carryover -->
          <div class="cash-register-summary">
            <div class="cash-register-summary-row">
              <span>{{ t('dailyReport.cashRegisterExpected') }}</span>
              <NumberInput
                v-if="allowCashRegisterDefaultEdits"
                v-model="cashRegisterDefaults.expectedTotal"
                size="small"
                prefix="¥"
                class="cash-register-expected-input"
                :disabled="savingExpectedTotal"
                @change="handleUpdateExpectedTotal"
              />
              <strong v-else>{{ formatCurrency(cashRegisterDefaults.expectedTotal) }}</strong>
            </div>
            <div class="cash-register-summary-row">
              <span>{{ t('dailyReport.cashRegisterFloatTotal') }}</span>
              <strong>{{ formatCurrency(cashRegisterFloatTotal) }}</strong>
            </div>
            <div class="cash-register-summary-row actual">
              <span>{{ t('dailyReport.cashRegisterActual') }}</span>
              <strong>{{ formatCurrency(cashRegister.actual) }}</strong>
            </div>
            <div class="cash-register-status" :class="`is-${cashRegister.status}`">
              <el-icon v-if="cashRegister.status === 'match'"><CircleCheckFilled /></el-icon>
              <el-icon v-else-if="cashRegister.status === 'over'"><WarningFilled /></el-icon>
              <el-icon v-else-if="cashRegister.status === 'short'"><CircleCloseFilled /></el-icon>
              <el-icon v-else><Wallet /></el-icon>
              <span v-if="cashRegister.status === 'match'">{{ t('dailyReport.cashRegisterMatch') }}</span>
              <span v-else-if="cashRegister.status === 'over'">{{ t('dailyReport.cashRegisterOver', { amount: formatCurrency(cashRegister.difference) }) }}</span>
              <span v-else-if="cashRegister.status === 'short'">{{ t('dailyReport.cashRegisterShort', { amount: formatCurrency(Math.abs(cashRegister.difference)) }) }}</span>
              <span v-else>{{ t('dailyReport.cashRegisterEmpty') }}</span>
            </div>
            <div v-if="previousDay !== undefined" class="cash-register-carryover">
              <template v-if="cashCarryover">
                <div class="cash-register-summary-row">
                  <span>{{ t('dailyReport.cashRegisterPreviousCarryover') }}</span>
                  <strong>{{ formatSignedCurrency(cashCarryover.previousDifference) }}</strong>
                </div>
                <div class="cash-register-summary-row actual">
                  <span>{{ t('dailyReport.cashRegisterTodayDifference') }}</span>
                  <strong>{{ formatSignedCurrency(cashCarryover.todayDifference) }}</strong>
                </div>
              </template>
              <p v-else class="cash-register-carryover-note">{{ t('dailyReport.cashRegisterPreviousDayUnavailable') }}</p>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- Section 3: Full-Width Single-Line Expenses Card (zero jagged wrapping!) -->
    <section class="report-section expense-section">
      <div class="section-title expense-label-row">
        <span><el-icon class="field-icon"><Tickets /></el-icon>{{ t('dailyReport.expenseTitle') }}</span>
        <span class="expense-total">{{ t('dailyReport.expenseTotal') }} {{ formatCurrency(derived.expenseTotal) }}</span>
      </div>

      <div v-if="data.expenses.length" class="expense-table-head no-print" :class="{ 'no-tax': !showTaxInvoice }">
        <span>{{ t('dailyReport.expenseItemCol') }}</span>
        <span>{{ t('purchasing.amountAuto') }}</span>
        <span>{{ t('accounting.categoryPlaceholder') }}</span>
        <span v-if="showTaxInvoice">{{ t('accounting.taxRate') }}</span>
        <span>{{ t('dailyReport.expensePurposeCol') }}</span>
        <span />
      </div>

      <div v-for="(row, index) in data.expenses" :key="index" class="expense-row" :class="{ 'no-tax': !showTaxInvoice }">
        <div class="i1">
          <el-autocomplete
            v-model="row.itemName"
            :placeholder="t('dailyReport.itemNamePlaceholder')"
            :fetch-suggestions="querySuggestions"
            @select="(s: SuggestionOption) => handleSelectSuggestion(row, s)"
          />
        </div>
        <MoneyInput v-model="row.amount" class="i2" />
        <el-select
          v-model="row.category"
          clearable
          size="default"
          class="i-cat"
          :placeholder="t('accounting.categoryPlaceholder')"
        >
          <el-option
            v-for="cat in EXPENSE_CATEGORIES"
            :key="cat"
            :value="cat"
            :label="t(`accounting.categories.${cat}`)"
          />
        </el-select>
        <el-select
          v-if="showTaxInvoice"
          v-model="row.taxRate"
          clearable
          size="default"
          class="i-tax"
          :placeholder="t('accounting.taxRate')"
        >
          <el-option
            v-for="rate in TAX_RATES"
            :key="rate"
            :value="rate"
            :label="t(`accounting.taxRates.${rate}`)"
          />
        </el-select>
        <el-input v-model="row.purpose" class="i3" :placeholder="t('dailyReport.purposePlaceholder')" />
        <el-button circle text :icon="Close" class="remove-row-btn no-print" @click="removeExpenseRow(index)" />
      </div>

      <div v-if="!readonly" class="expense-actions no-print">
        <span class="add-row-btn" @click="addExpenseRow"><el-icon><Plus /></el-icon>{{ t('dailyReport.addExpenseRow') }}</span>
        <span
          v-for="s in topSuggestions"
          :key="s.itemName"
          class="suggest-tag"
          @click="applyQuickSuggestion(s)"
        >{{ s.itemName }}</span>
      </div>
    </section>

    <section v-if="showReportNote" class="report-section">
      <div class="section-title">{{ t('dailyReport.noteTitle') }}</div>
      <el-input
        v-model="data.note"
        type="textarea"
        :rows="2"
        maxlength="2000"
        :placeholder="t('dailyReport.notePlaceholder')"
      />
    </section>

    <!-- Bottom Obsidian Settlement Strip (echoes Bento Dashboard!) -->
    <div class="cash-stat">
      <div class="left">
        <el-icon :size="20"><Wallet /></el-icon>
        <div class="cash-stat-text">
          <span class="label">{{ t('dailyReport.cashRemaining') }}</span>
          <span class="formula">
            {{ t('dailyReport.cashFormulaHint', { cash: formatCurrency(derived.cashAmount), expense: formatCurrency(derived.expenseTotal) }) }}
          </span>
        </div>
      </div>
      <span class="value">{{ formatCurrency(derived.cashRemaining) }}</span>
    </div>
  </div>
  </el-form>
</template>

<style scoped>
/* --- Top Live 4-KPI Summary Strip --- */
.live-kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}

.live-kpi-strip.cols-3 {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.live-kpi-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 13px 15px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  box-shadow: var(--shadow-soft);
}

.live-kpi-card.is-accent {
  border: 1.5px solid #0d9488;
  background: linear-gradient(180deg, rgba(13, 148, 136, 0.05) 0%, var(--surface) 100%);
}

.lk-label {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--text-tertiary);
}

.live-kpi-card.is-accent .lk-label {
  color: #0d9488;
}

.lk-value {
  font-size: 20px;
  font-weight: 800;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}

.live-kpi-card.is-accent .lk-value {
  color: #0d9488;
}

.lk-sub {
  font-size: 11.5px;
  color: var(--text-tertiary);
  font-variant-numeric: tabular-nums;
}

.lk-status-pill {
  display: inline-flex;
  align-items: center;
  width: fit-content;
  font-size: 11.5px;
  font-weight: 700;
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--surface-alt);
  color: var(--text-secondary);
}

.lk-status-pill.is-match {
  background: rgba(16, 185, 129, 0.14);
  color: #059669;
}

.lk-status-pill.is-over {
  background: rgba(245, 158, 11, 0.16);
  color: #b45309;
}

.lk-status-pill.is-short {
  background: rgba(239, 68, 68, 0.14);
  color: #dc2626;
}

.report-section {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 18px 20px;
  box-shadow: var(--shadow-soft);
  margin-bottom: 16px;
}

.field-icon {
  color: #0d9488;
  margin-right: 6px;
  vertical-align: -2px;
}

.sales-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding-bottom: 14px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--border);
}

.person-inline {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.person-inline label {
  display: inline-flex;
  align-items: center;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text-primary);
}

.stat-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
}

.stat-tile {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 10px 12px 12px;
  transition: border-color 0.15s;
}

.stat-tile:focus-within {
  border-color: #0d9488;
}

.stat-tile.is-hero {
  border: 1.5px solid #0d9488;
  background: rgba(13, 148, 136, 0.04);
}

.stat-tile.is-hero label {
  color: #0d9488;
  font-weight: 700;
}

.stat-tile.subtle {
  background: transparent;
  border-radius: 10px;
  padding: 8px 10px 10px;
}

.stat-tile label {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
  display: block;
  margin-bottom: 6px;
}

.stat-tile :deep(.el-input__wrapper) {
  border-radius: 8px;
  background: var(--surface);
  box-shadow: 0 0 0 1px var(--border) inset;
}

.stat-tile.is-hero :deep(.el-input__inner) {
  font-size: 17px;
  font-weight: 800;
}

.split-block {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px dashed var(--border);
}

.split-block-label {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--text-secondary);
  margin-bottom: 10px;
}

.afternoon-strip {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
  margin-top: 10px;
  padding: 9px 12px;
  border-radius: 10px;
  background: var(--surface-alt);
}

.af-item {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 12.5px;
  color: var(--text-secondary);
}

.af-item strong {
  font-size: 14px;
  font-weight: 800;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.af-item.is-negative strong {
  color: var(--el-color-danger);
}

.split-warning {
  margin: 8px 0 0;
  font-size: 13px;
  color: var(--el-color-danger);
}

.section-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 14.5px;
  font-weight: 800;
  color: var(--text-primary);
  margin: 0 0 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border);
}

.two-col-section {
  display: grid;
  grid-template-columns: 1fr 1.15fr;
  gap: 16px;
  align-items: stretch;
  margin-bottom: 16px;
}

.two-col-section.single-col {
  grid-template-columns: 1fr;
}

.two-col-section > .report-section {
  margin-bottom: 0;
  display: flex;
  flex-direction: column;
}

@media (max-width: 960px) {
  .live-kpi-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .two-col-section {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 560px) {
  .stat-grid,
  .afternoon-strip {
    grid-template-columns: 1fr;
  }
}

.list-rows {
  flex: 1;
}

.pm-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  padding: 9px 4px;
  border-bottom: 1px solid var(--border);
  gap: 6px 10px;
}

.pm-row.pm-is-cash {
  background: rgba(13, 148, 136, 0.05);
  border-radius: 8px;
  padding: 10px 8px;
  margin-bottom: 4px;
  border-bottom: 1px solid rgba(13, 148, 136, 0.25);
}

.pm-row.pm-is-cash .pm-name {
  color: #0d9488;
  font-weight: 800;
}

.pm-row.pm-is-cash .pm-dot {
  background: #0d9488;
}

.pm-name {
  font-size: 13.5px;
  font-weight: 500;
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-primary);
  white-space: nowrap;
}

.pm-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--text-tertiary);
  flex-shrink: 0;
}

.pm-controls {
  display: flex;
  align-items: center;
  gap: 2px;
  flex-shrink: 0;
  margin-left: auto;
}

.pm-input {
  width: 122px;
}

.pm-input :deep(.el-input__inner) {
  text-align: right;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.pm-input.auto :deep(.el-input__wrapper) {
  background: transparent;
  box-shadow: none;
}

.pm-input.auto :deep(.el-input__inner) {
  color: #0d9488;
  -webkit-text-fill-color: #0d9488;
  font-size: 15px;
  font-weight: 800;
}

.pm-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  width: 56px;
  flex-shrink: 0;
}

.pm-actions.is-hidden {
  visibility: hidden;
  pointer-events: none;
}

.pm-add-btn {
  margin-top: 12px;
}

/* --- Full-Width Single-Line Expenses Card --- */
.expense-total {
  font-size: 13px;
  color: #0d9488;
  font-weight: 800;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.expense-table-head,
.expense-row {
  display: grid;
  grid-template-columns: minmax(150px, 1.5fr) 124px 136px 96px minmax(140px, 1.4fr) 34px;
  align-items: center;
  gap: 10px;
}

.expense-table-head.no-tax,
.expense-row.no-tax {
  grid-template-columns: minmax(160px, 1.6fr) 130px 146px minmax(150px, 1.5fr) 34px;
}

.expense-table-head {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--text-tertiary);
  padding: 0 2px 6px;
  border-bottom: 1px solid var(--border);
}

.expense-row {
  padding: 8px 0;
  border-bottom: 1px solid var(--border);
}

.expense-row .i1 :deep(.el-autocomplete),
.expense-row .i1 :deep(.el-input),
.expense-row .i2,
.expense-row .i-cat,
.expense-row .i-tax,
.expense-row .i3 {
  width: 100%;
}

.expense-row .remove-row-btn {
  width: 32px;
  height: 32px;
}

.expense-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}

.add-row-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: #0d9488;
  cursor: pointer;
  font-weight: 700;
}

.suggest-tag {
  display: inline-flex;
  align-items: center;
  font-size: 11.5px;
  font-weight: 600;
  color: #0d9488;
  background: rgba(13, 148, 136, 0.1);
  padding: 4px 10px;
  border-radius: 20px;
  cursor: pointer;
}

.suggest-tag:hover {
  background: rgba(13, 148, 136, 0.18);
}

/* --- Cash Register Denomination Table (Crisp 13px + Bill/Coin Divider + Float Amount) --- */
.cash-register-section {
  min-width: 0;
  overflow: hidden;
}

.cash-register-table {
  border-top: 1px solid var(--border);
}

.cash-register-row {
  display: grid;
  grid-template-columns: 82px 86px minmax(0, 1fr) 92px;
  align-items: center;
  gap: 8px;
  min-height: 38px;
  padding: 3px 0;
  border-bottom: 1px solid var(--border);
  color: var(--text-primary);
  font-size: 13px;
}

.cash-register-row.is-coin-start {
  border-top: 2px dashed var(--border);
}

.cash-register-header {
  min-height: 28px;
  color: var(--text-tertiary);
  font-size: 11.5px;
  font-weight: 700;
}

.text-right {
  text-align: right;
}

.denom-label {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.cash-register-subtotal {
  color: var(--text-secondary);
  white-space: nowrap;
  text-align: right;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.cash-register-quantity {
  width: 86px;
}

.cash-register-quantity :deep(.el-input__inner),
.cash-register-default :deep(.el-input__inner) {
  text-align: right;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.cash-register-default-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 1px;
}

.cash-register-default {
  width: 78px;
}

.cash-register-float-amt {
  font-size: 10.5px;
  font-weight: 700;
  color: #0d9488;
  font-variant-numeric: tabular-nums;
  line-height: 1.1;
}

.cash-register-default-empty {
  color: var(--text-tertiary);
  text-align: right;
  padding-right: 10px;
}

.cash-register-expected-input {
  width: 118px;
}

.cash-register-expected-input :deep(.el-input__inner) {
  text-align: right;
  font-weight: 700;
}

.cash-register-summary {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px 14px;
  margin-top: 12px;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 10px 14px;
}

.cash-register-summary-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 8px;
  padding: 4px 0;
  color: var(--text-secondary);
  font-size: 12.5px;
}

.cash-register-summary-row > span {
  white-space: nowrap;
}

.cash-register-summary-row > :last-child {
  margin-left: auto;
}

.cash-register-summary-row strong {
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.cash-register-summary-row.actual {
  grid-column: 1 / -1;
}

.cash-register-summary-row.actual strong {
  font-size: 16px;
  font-weight: 800;
}

.cash-register-status {
  grid-column: 1 / -1;
  display: flex;
  align-items: center;
  gap: 7px;
  margin-top: 4px;
  padding-top: 8px;
  border-top: 1px solid var(--border);
  font-size: 13px;
  font-weight: 700;
}

.cash-register-status.is-match {
  color: #059669;
}

.cash-register-status.is-over {
  color: #b45309;
}

.cash-register-status.is-short {
  color: #dc2626;
}

.cash-register-status.is-empty {
  color: var(--text-secondary);
}

.cash-register-carryover {
  grid-column: 1 / -1;
  margin-top: 4px;
  padding-top: 6px;
  border-top: 1px dashed var(--border);
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 14px;
}

.cash-register-carryover .cash-register-summary-row.actual {
  grid-column: auto;
}

.cash-register-carryover-note {
  grid-column: 1 / -1;
  margin: 2px 0 0;
  color: var(--text-tertiary);
  font-size: 12px;
}

/* --- Bottom Obsidian Settlement Strip --- */
.cash-stat {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  background: linear-gradient(135deg, #0b1220 0%, #111c2e 68%, #0e222e 100%);
  border: 1px solid rgba(148, 163, 184, 0.22);
  border-radius: 16px;
  padding: 16px 22px;
  margin-top: 16px;
  color: #f8fafc;
}

.cash-stat .left {
  display: flex;
  align-items: center;
  gap: 12px;
  color: #5eead4;
}

.cash-stat-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.cash-stat .label {
  font-size: 14px;
  font-weight: 800;
  color: #f8fafc;
}

.cash-stat .formula {
  font-size: 12px;
  color: rgba(226, 232, 240, 0.72);
  font-variant-numeric: tabular-nums;
}

.cash-stat .value {
  font-size: 26px;
  font-weight: 800;
  color: #2dd4bf;
  font-variant-numeric: tabular-nums;
}

@media (max-width: 760px) {
  .expense-table-head {
    display: none;
  }

  .expense-row,
  .expense-row.no-tax {
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }

  .expense-row .i1,
  .expense-row .i3 {
    grid-column: 1 / -1;
  }

  .cash-register-row {
    grid-template-columns: minmax(56px, 1fr) 72px minmax(56px, 1fr) 72px;
  }

  .cash-register-quantity,
  .cash-register-default {
    width: 70px;
  }

  .cash-register-summary,
  .cash-register-carryover {
    grid-template-columns: 1fr;
  }
}

@media print {
  .report-section,
  .cash-stat {
    box-shadow: none;
    border: 1px solid #ccc;
    background: #fff !important;
    color: #111 !important;
  }

  .cash-stat .label,
  .cash-stat .formula,
  .cash-stat .value {
    color: #111 !important;
  }

  .pm-zero-print-hide {
    display: none;
  }
}
</style>
