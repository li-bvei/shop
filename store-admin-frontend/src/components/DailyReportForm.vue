<script lang="ts">
export interface ExpenseRow {
  itemName: string
  amount: number | null
  purpose: string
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
}

function applyQuickSuggestion(suggestion: SuggestionOption) {
  const emptyRow = data.value.expenses.find((r) => !r.itemName)
  const target = emptyRow ?? { itemName: '', amount: null, purpose: '' }
  target.itemName = suggestion.itemName
  target.purpose = suggestion.lastPurpose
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
    <section class="report-section">
      <div class="form-field standalone person-field">
        <label><el-icon class="field-icon"><User /></el-icon>{{ t('dailyReport.personInCharge') }}</label>
        <el-select
          v-model="data.personInCharge"
          style="width: 200px"
          :placeholder="t('dailyReport.personInChargePlaceholder')"
        >
          <el-option v-for="s in hallStaff" :key="s.id" :value="s.id" :label="staffDisplayName(hallStaff, s.id, t('staff.statusInactive'))" />
        </el-select>
      </div>

      <div class="stat-grid">
        <div class="stat-tile">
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

      <div class="section-title">{{ t('dailyReport.splitLabel') }}</div>
      <div class="stat-grid">
        <div class="stat-tile">
          <label>{{ t('dailyReport.morningRevenue') }}</label>
          <MoneyInput v-model="data.morningRevenue" />
        </div>
        <div class="stat-tile">
          <label>{{ t('dailyReport.morningCustomers') }}</label>
          <NumberInput v-model="data.morningCustomers" />
        </div>
        <div class="stat-tile">
          <label>{{ t('dailyReport.morningGroupCount') }}</label>
          <NumberInput v-model="data.morningGroupCount" />
        </div>
      </div>
      <div class="stat-grid">
        <div class="stat-tile auto" :class="{ 'is-negative': derived.afternoonRevenue < 0 }">
          <label>{{ t('dailyReport.afternoonRevenueAuto') }}</label>
          <el-input :model-value="formatCurrency(derived.afternoonRevenue)" disabled />
        </div>
        <div class="stat-tile auto" :class="{ 'is-negative': derived.afternoonCustomers < 0 }">
          <label>{{ t('dailyReport.afternoonCustomersAuto') }}</label>
          <el-input :model-value="derived.afternoonCustomers" disabled />
        </div>
        <div class="stat-tile auto" :class="{ 'is-negative': derived.afternoonGroupCount < 0 }">
          <label>{{ t('dailyReport.afternoonGroupCountAuto') }}</label>
          <el-input :model-value="derived.afternoonGroupCount" disabled />
        </div>
      </div>
      <p
        v-if="derived.afternoonRevenue < 0 || derived.afternoonCustomers < 0 || derived.afternoonGroupCount < 0"
        class="split-warning"
        role="alert"
      >
        {{ t('dailyReport.morningExceedsTotal') }}
      </p>
    </section>

    <div class="two-col-section">
      <section class="report-section col">
        <div class="section-title"><el-icon class="field-icon"><CreditCard /></el-icon>{{ t('dailyReport.paymentMethodsTitle') }}</div>
        <div class="list-rows">
          <div
            v-for="method in visiblePaymentMethods"
            :key="method.id"
            class="pm-row"
            :class="{ 'pm-zero-print-hide': !method.protected && !data.paymentAmounts[String(method.id)] }"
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
        <span v-if="!readonly" class="add-row-btn no-print" @click="handleAddPaymentMethod">
          <el-icon><Plus /></el-icon>{{ t('dailyReport.addPaymentMethod') }}
        </span>
      </section>

      <div class="cash-expense-col">
        <section class="report-section col expense-section">
          <div class="section-title expense-label-row">
            <span><el-icon class="field-icon"><Tickets /></el-icon>{{ t('dailyReport.expenseTitle') }}</span>
            <span class="expense-total">{{ t('dailyReport.expenseTotal') }} {{ formatCurrency(derived.expenseTotal) }}</span>
          </div>
          <div v-for="(row, index) in data.expenses" :key="index" class="expense-row">
            <div class="i1">
              <el-autocomplete
                v-model="row.itemName"
                :placeholder="t('dailyReport.itemNamePlaceholder')"
                :fetch-suggestions="querySuggestions"
                @select="(s: SuggestionOption) => handleSelectSuggestion(row, s)"
              />
            </div>
            <MoneyInput v-model="row.amount" class="i2" />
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

        <section class="report-section col cash-register-section">
          <div class="section-title">
            <el-icon class="field-icon"><Wallet /></el-icon>{{ t('dailyReport.cashRegisterTitle') }}
          </div>
          <p class="cash-register-hint">{{ t('dailyReport.cashRegisterHint') }}</p>
          <div class="cash-register-layout">
            <div class="cash-register-table has-defaults-column">
              <div class="cash-register-row cash-register-header">
                <span>{{ t('dailyReport.cashRegisterDenomination') }}</span>
                <span>{{ t('dailyReport.cashRegisterQuantity') }}</span>
                <span>{{ t('dailyReport.cashRegisterSubtotal') }}</span>
                <span>{{ t('dailyReport.cashRegisterDefaultQuantity') }}</span>
              </div>
              <div v-for="denomination in CASH_REGISTER_DENOMINATIONS" :key="denomination" class="cash-register-row">
                <strong>{{ formatCurrency(denomination) }}</strong>
                <NumberInput
                  v-model="data.cashRegisterCounts[String(denomination)]"
                  class="cash-register-quantity"
                />
                <span class="cash-register-subtotal">{{ formatCurrency(cashRegisterRowSubtotal(denomination)) }}</span>
                <NumberInput
                  v-if="(CASH_REGISTER_FLOAT_DENOMINATIONS as readonly number[]).includes(denomination)"
                  v-model="data.cashRegisterFloat[String(denomination)]"
                  class="cash-register-default"
                />
                <span v-else class="cash-register-default-empty" aria-hidden="true">—</span>
              </div>
            </div>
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
    </div>

    <div class="cash-stat">
      <div class="left">
        <el-icon :size="19"><Wallet /></el-icon>
        <span class="label">{{ t('dailyReport.cashRemaining') }}</span>
      </div>
      <span class="value">{{ formatCurrency(derived.cashRemaining) }}</span>
    </div>
  </div>
  </el-form>
</template>

<style scoped>
.top-fields {
  max-width: 620px;
}

.report-section {
  background: var(--surface);
  border-radius: var(--radius-md);
  padding: 20px 22px;
  box-shadow: var(--shadow-soft);
  margin-bottom: 16px;
}

.field-icon {
  color: var(--text-tertiary);
  margin-right: 5px;
  vertical-align: -2px;
}

.person-field {
  margin-bottom: 18px;
}

.person-field label {
  display: flex;
  align-items: center;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 8px;
}

.form-field.standalone {
  margin-bottom: 18px;
}

.stat-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
  margin-bottom: 6px;
}

.stat-tile {
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 10px 12px 12px;
}

.stat-tile.auto {
  background: var(--track-bg);
}

.stat-tile label {
  font-size: 12px;
  color: var(--text-secondary);
  display: block;
  margin-bottom: 6px;
}

.stat-tile :deep(.el-input__wrapper) {
  border-radius: var(--radius-sm);
  background: var(--surface);
  box-shadow: none;
}

.stat-tile.auto :deep(.el-input__wrapper) {
  background: transparent;
}

/* 午後 = 合計 − 午前 went negative: the morning figure is larger than the
 * day's total, almost always a typo in one of the two. */
.stat-tile.is-negative {
  border-color: var(--el-color-danger);
}

.stat-tile.is-negative :deep(.el-input__inner) {
  color: var(--el-color-danger);
  -webkit-text-fill-color: var(--el-color-danger);
}

.split-warning {
  margin: 8px 0 0;
  font-size: 13px;
  color: var(--el-color-danger);
}

.section-title {
  display: flex;
  align-items: center;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 20px 0 12px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
}

.report-section > .section-title:first-child {
  margin-top: 0;
  padding-top: 0;
  border-top: none;
}

.two-col-section {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
  align-items: start;
}

.cash-expense-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

.cash-expense-col > .report-section {
  margin-bottom: 0;
}

@media (max-width: 760px) {
  .two-col-section {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 480px) {
  /* 3 columns force short labels like "营业额（总）" to wrap onto two
     lines at phone width — 2 columns gives each tile enough room. */
  .stat-grid {
    grid-template-columns: repeat(2, 1fr);
  }
}

.list-rows {
  border-top: 1px solid var(--border);
}

.pm-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  padding: 11px 2px;
  border-bottom: 1px solid var(--border);
  gap: 6px 10px;
}

/* A name never breaks mid-word ("クレジットカー/ド"): when it does not fit
   beside the amount, the amount moves to its own line, still right-aligned
   in the same column as every other row's. */
.pm-name {
  font-size: 13.5px;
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
  width: 110px;
}

.pm-input :deep(.el-input__inner) {
  text-align: right;
}

.pm-input.auto :deep(.el-input__wrapper) {
  background: var(--track-bg);
}

.pm-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  /* Reserved even when empty so every row's amount input lines up in the
     same column — the protected cash row has no rename/delete actions,
     but hiding them via visibility (not v-if) keeps their width in the
     layout instead of letting the row narrow and shift left. */
  width: 56px;
  flex-shrink: 0;
}

.pm-actions.is-hidden {
  visibility: hidden;
  pointer-events: none;
}

.expense-label-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.expense-total {
  font-size: 12px;
  color: var(--text-secondary);
  font-weight: 600;
  white-space: nowrap;
}

.expense-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 10px;
}

/* Each field gets a real floor (not 0) so a narrower row — browser zoom
   shrinks the effective viewport the same way a narrower window would —
   wraps the row onto a second line once it runs out of space, instead of
   squeezing every input below a legible/tappable size. The amount field in
   particular used to be the first to go: it had the smallest flex-grow of
   the three, so it always lost the fight for space first. */
.expense-row .i1 {
  flex: 1.4 1.4 160px;
  min-width: 140px;
}

.expense-row .i1 :deep(.el-autocomplete),
.expense-row .i1 :deep(.el-input) {
  width: 100%;
}

.expense-row .i2 {
  flex: 0.8 0.8 110px;
  min-width: 100px;
}

.expense-row .i3 {
  flex: 1.6 1.6 160px;
  min-width: 130px;
}

.expense-row .remove-row-btn {
  flex: 0 0 32px;
  width: 32px;
  height: 32px;
}

.expense-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 14px;
}

.add-row-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--accent);
  cursor: pointer;
  font-weight: 600;
  transition: transform 120ms ease-out;
}

.add-row-btn:active {
  transform: scale(0.97);
}

.suggest-tag {
  display: inline-flex;
  align-items: center;
  font-size: 11.5px;
  color: var(--accent);
  background: var(--accent-light);
  padding: 4px 10px;
  border-radius: 20px;
  cursor: pointer;
  transition: transform 120ms ease-out;
}

.suggest-tag:active {
  transform: scale(0.95);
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

.cash-stat {
  display: flex;
  align-items: center;
  justify-content: space-between;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 14px 18px;
  margin-top: 20px;
}

.cash-stat .left {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--text-secondary);
}

.cash-stat .label {
  font-size: 13px;
}

.cash-stat .value {
  font-size: 20px;
  font-weight: 600;
  color: var(--text-primary);
}

.cash-register-hint {
  margin: -2px 0 8px;
  color: var(--text-secondary);
  font-size: 11px;
}

.cash-register-section {
  padding: 14px 16px;
  min-width: 0;
  overflow: hidden;
}

.cash-register-section .section-title {
  margin-bottom: 8px;
}

.cash-register-layout {
  display: block;
}

.cash-register-table {
  border-top: 1px solid var(--border);
}

.cash-register-row {
  display: grid;
  grid-template-columns: 82px 84px minmax(0, 1fr);
  align-items: center;
  gap: 8px;
  min-height: 34px;
  border-bottom: 1px solid var(--border);
  color: var(--text-primary);
  font-size: 12px;
}

.cash-register-table.has-defaults-column .cash-register-row {
  grid-template-columns: 82px 84px minmax(0, 1fr) 76px;
}

.cash-register-header {
  min-height: 26px;
  color: var(--text-tertiary);
  font-size: 10px;
}

.cash-register-row > * {
  min-width: 0;
}

.cash-register-subtotal {
  color: var(--text-secondary);
  white-space: nowrap;
  text-align: right;
}

.cash-register-quantity {
  width: 84px;
}

.cash-register-quantity :deep(.el-input__inner) {
  text-align: right;
}

.cash-register-default,
.cash-register-default-empty {
  width: 76px;
}

.cash-register-default-empty {
  color: var(--text-tertiary);
  text-align: center;
}

.cash-register-default :deep(.el-input__inner) {
  text-align: right;
}

.cash-register-expected-input {
  width: 110px;
}

.cash-register-expected-input :deep(.el-input__inner) {
  text-align: right;
  font-weight: 600;
}

.cash-register-summary {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 10px;
  margin-top: 10px;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 7px 10px;
}

.cash-register-summary-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 8px;
  padding: 4px 0;
  color: var(--text-secondary);
  font-size: 11px;
}

.cash-register-summary-row > span {
  white-space: nowrap;
}

.cash-register-summary-row > :last-child {
  margin-left: auto;
}

.cash-register-summary-row strong {
  color: var(--text-primary);
}

.cash-register-summary-row.actual strong {
  font-size: 14px;
}

.cash-register-status {
  grid-column: 1 / -1;
  display: flex;
  align-items: center;
  gap: 7px;
  margin-top: 4px;
  padding-top: 6px;
  border-top: 1px solid var(--border);
  font-size: 12px;
  font-weight: 600;
}

.cash-register-status.is-match {
  color: var(--success, #26966f);
}

.cash-register-status.is-over {
  color: var(--warning, #b7791f);
}

.cash-register-status.is-short {
  color: var(--danger, #d14f5a);
}

.cash-register-status.is-empty {
  color: var(--text-secondary);
}

.cash-register-carryover {
  grid-column: 1 / -1;
  margin-top: 4px;
  padding-top: 4px;
  border-top: 1px solid var(--border);
}

.cash-register-carryover-note {
  margin: 2px 0 0;
  color: var(--text-secondary);
  font-size: 11px;
}

@media (max-width: 680px) {
  .cash-register-row {
    grid-template-columns: minmax(58px, 1fr) 76px minmax(60px, 1fr);
  }

  .cash-register-table.has-defaults-column .cash-register-row {
    grid-template-columns: minmax(50px, 1fr) 64px minmax(50px, 1fr) 64px;
  }

  .cash-register-quantity {
    width: 76px;
  }

  .cash-register-default,
  .cash-register-default-empty {
    width: 64px;
  }
}

@media (max-width: 520px) {
  .expense-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 34px;
    gap: 8px;
  }

  .expense-row .i1,
  .expense-row .i2,
  .expense-row .i3 {
    grid-column: 1 / -1;
  }

  .expense-row > .no-print {
    grid-column: 2;
    grid-row: 2 / span 2;
    align-self: center;
  }
}

@media print {
  .report-section,
  .cash-stat {
    box-shadow: none;
    border: 1px solid #ccc;
  }

  .stat-tile {
    background: none;
  }

  :deep(.el-input.is-disabled .el-input__wrapper) {
    background: none;
  }

  /* Every payment method still prints on screen (so it's there to fill in),
     but a method nobody used today is just blank noise on paper — cash
     stays regardless, it's the reconciliation anchor. */
  .pm-zero-print-hide {
    display: none;
  }
}
</style>
