<script setup lang="ts">
import { apiErrorText } from '@/api/http'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox, type FormInstance, type FormRules } from 'element-plus'
import { Plus, Edit, Delete, EditPen, Download, Refresh, Upload } from '@element-plus/icons-vue'
import { downloadZenginkyoCsv } from '@/api/v2'
import CsvBulkImportDialog from '@/components/CsvBulkImportDialog.vue'
import {
  fetchSuppliers,
  createSupplier,
  updateSupplier,
  deleteSupplier,
  setSupplierPayableOverride,
  setSupplierPaymentStatus,
  type Supplier,
} from '@/api/suppliers'
import { TAX_RATES, type TaxRate } from '@/utils/accounting'
import { useBranchStore } from '@/stores/branches'
import { useAuthStore } from '@/stores/auth'
import { formatCurrency, currentMonthJst, todayJst, branchDisplayName } from '@/utils/format'
import { useDelayedLoading } from '@/composables/useDelayedLoading'
import { parseNumericText, sanitizeNumericText } from '@/utils/numericInput'
import { MONTH_PATTERN, queryText } from '@/utils/routeQuery'
import { fetchOrganization, type OrganizationInfo } from '@/api/accounts'
import {
  ECO_THEME_A,
  buildApprovalStampBar,
  buildReportContinuationHeader,
  buildReportHeader,
  el,
  estimateUnshrunkHeightPx,
  renderOffscreenPagesToPdf,
  type DocumentIssuerMeta,
} from '@/utils/pdfExport'

const { t, locale } = useI18n()
const route = useRoute()
const branchStore = useBranchStore()
const auth = useAuthStore()
const canSelectBranch = computed(() => auth.role === 'admin' || auth.role === 'accountant')
const showTax = computed(() => auth.hasFeature('tax'))
const bulkImportOpen = ref(false)
const downloadingZenginkyo = ref(false)

const suppliers = ref<Supplier[]>([])
const { loading, run } = useDelayedLoading()
const dialogVisible = ref(false)
const editingId = ref<string | null>(null)
const submitting = ref(false)
const formRef = ref<FormInstance>()

// 口座種類 is a fixed, small set of standard Japanese bank account types —
// a free-text field just invited spelling drift ("普通"/"普通預金"/"ふつう").
const ACCOUNT_TYPE_OPTIONS = ['普通', '当座', '貯蓄'] as const

const form = reactive({
  name: '',
  category: '',
  contact: '',
  phone: '',
  address: '',
  bankName: '',
  bankNameFurigana: '',
  branchName: '',
  branchNameFurigana: '',
  accountType: '',
  accountNumber: '',
  accountHolderFurigana: '',
  invoiceNumber: '',
  defaultTaxRate: '' as TaxRate,
  note: '',
})

const rules: FormRules = {
  name: [{ required: true, message: t('suppliers.validateName'), trigger: 'blur' }],
}

const currentMonth = currentMonthJst()
// Defaults to the current month; picking a different one re-fetches that
// month's purchases and switches the payable column to show its total.
const selectedMonth = ref(queryText(route, 'month', MONTH_PATTERN) || currentMonth)
const selectedBranchId = ref(canSelectBranch.value ? queryText(route, 'branch') : (auth.branchId ?? ''))

function payableFor(supplier: Supplier) {
  return supplier.payableOverride ?? supplier.monthlyPayable
}

/** Payment is recorded per branch, so in the all-branches view a supplier can
 * be settled by some branches and still owed by others. */
function paidAmountFor(supplier: Supplier) {
  if (supplier.paymentStatus.paid) return payableFor(supplier)
  if (!showBranchBreakdown.value) return 0
  return supplier.branchPayables.reduce((sum, bp) => sum + (bp.paid ? bp.amount : 0), 0)
}

function isManual(supplier: Supplier) {
  return supplier.payableOverride !== null
}

function bankSummary(supplier: Supplier) {
  const parts = [supplier.bankName, supplier.branchName, supplier.accountType, supplier.accountNumber].filter(Boolean)
  return parts.length ? parts.join(' ') : '—'
}

// Which store branches make up payableFor(supplier)'s total — only worth
// showing when that total isn't already scoped to one branch, i.e. admin
// viewing "全部分店". monthlyPayable's own aggregate stays the single source
// of truth for the amount; this is purely a read-only breakdown of it.
const showBranchBreakdown = computed(() => canSelectBranch.value && !selectedBranchId.value)
// A manual payable belongs to one branch, so it can only be set with a branch
// chosen (the server refuses one for "all branches" — it used to just fail).
// The all-branch total already includes each branch's manual figure.
const canEditPayable = computed(() => !auth.isReadOnly && (!canSelectBranch.value || !!selectedBranchId.value))

function storeBranchLabel(branchId: string) {
  return branchDisplayName(branchStore.list.find((b) => b.id === branchId), locale.value, branchId)
}

async function fetchData() {
  const [supplierList] = await Promise.all([
    fetchSuppliers({ month: selectedMonth.value, branchId: selectedBranchId.value || undefined }),
    branchStore.ensureLoaded(),
  ])
  suppliers.value = supplierList
}

async function load() {
  await run(fetchData)
}

watch(selectedMonth, load)
watch(selectedBranchId, load)

// After a single row's create/update/delete/payable edit the user just
// closed a dialog or clicked one icon — a full-table loading mask on top of
// that reads as flicker, not feedback, so these refreshes stay silent.
async function refreshSilently() {
  await fetchData()
}

const downloading = ref(false)
const orgInfo = ref<OrganizationInfo | null>(null)
const PDF_PAGE_WIDTH_PX = 794

function monthTitle(month: string) {
  const [year, monthNum] = month.split('-')
  return `${year}年${Number(monthNum)}月 ${t('suppliers.pdfTitleSuffix')}`
}

async function handleDownload() {
  downloading.value = true
  try {
    if (!orgInfo.value) {
      orgInfo.value = await fetchOrganization().catch(() => null)
    }
    // Suppliers with nothing owed this month just pad out the sheet.
    const rows = suppliers.value.filter((s) => payableFor(s) !== 0)
    const scopeBranch = selectedBranchId.value
      ? storeBranchLabel(selectedBranchId.value)
      : t('purchasing.allBranches')
    const org = orgInfo.value
    const issuer: DocumentIssuerMeta = {
      orgName: org ? (locale.value === 'ja' ? org.nameJa : org.nameZh) : '',
      branchName: scopeBranch,
      postalCode: org?.postalCode,
      address: org?.address,
      phone: org?.phone,
      invoiceNumber: showTax.value ? org?.invoiceNumber : undefined,
      representative: org?.representative || auth.displayName || auth.account,
      printedAt: todayJst(),
    }
    const titleText = monthTitle(selectedMonth.value)
    const docType = t('suppliers.pdfDocType')
    const threshold = estimateUnshrunkHeightPx(PDF_PAGE_WIDTH_PX)
    issuer.englishSubtitle = 'SUPPLIER PAYMENT SCHEDULE'
    issuer.periodText = selectedMonth.value

    const grandTotal = rows.reduce((sum, s) => sum + payableFor(s), 0)
    const paidTotal = rows.reduce((sum, s) => sum + paidAmountFor(s), 0)
    const unpaidTotal = grandTotal - paidTotal

    const buildSummaryCards = () => {
      const strip = el('div', {
        display: 'grid', gridTemplateColumns: '1.2fr 1.2fr 0.8fr', gap: '10px', marginBottom: '14px',
      })
      const makeCard = (label: string, val: string, sub: string, accent = false) => {
        const card = el('div', {
          border: accent ? `1.5px solid ${ECO_THEME_A.accent}` : `1px solid ${ECO_THEME_A.border}`,
          borderRadius: '8px', padding: '10px 12px', backgroundColor: '#FFFFFF',
        })
        card.appendChild(el('div', { fontSize: '10px', fontWeight: '700', color: ECO_THEME_A.muted, marginBottom: '3px', whiteSpace: 'nowrap' }, label))
        card.appendChild(el('div', {
          fontSize: '19px', fontWeight: '800', color: accent ? ECO_THEME_A.accent : ECO_THEME_A.ink,
          fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap',
        }, val))
        if (sub) card.appendChild(el('div', { fontSize: '10px', color: ECO_THEME_A.muted, marginTop: '2px', whiteSpace: 'nowrap' }, sub))
        return card
      }
      strip.appendChild(makeCard(t('suppliers.totalRow'), formatCurrency(grandTotal), '', true))
      strip.appendChild(makeCard(
        `${t('suppliers.unpaid')} / ${t('suppliers.paid')}`,
        formatCurrency(unpaidTotal),
        `${t('suppliers.paid')}：${formatCurrency(paidTotal)}`,
      ))
      strip.appendChild(makeCard(t('suppliers.name'), `${rows.length} 件`, `${rows.filter((s) => s.paymentStatus.paid).length} / ${rows.length} ${t('suppliers.paid')}`))
      return strip
    }

    const buildTableShell = () => {
      const table = el('table', {
        width: '100%', borderCollapse: 'collapse', fontSize: '11px',
        tableLayout: 'fixed', backgroundColor: '#FFFFFF',
      })
      const columns: [string, string, 'left' | 'right' | 'center'][] = [
        ['No.', '4%', 'center'],
        [t('suppliers.name'), '21%', 'left'],
        [t('suppliers.contactPhoneCol'), '15%', 'left'],
        [t('suppliers.bankAccount'), '37%', 'left'],
        [t('suppliers.paymentStatus'), '9%', 'center'],
        [t('suppliers.monthlyPayable'), '14%', 'right'],
      ]
      const thead = document.createElement('thead')
      const headRow = document.createElement('tr')
      for (const [label, width, align] of columns) {
        headRow.appendChild(el('th', {
          width, textAlign: align, padding: '7px 6px',
          borderTop: `1px solid ${ECO_THEME_A.border}`,
          borderBottom: `2px solid ${ECO_THEME_A.accent}`,
          backgroundColor: '#FFFFFF', fontWeight: '800', color: ECO_THEME_A.ink, whiteSpace: 'nowrap',
        }, label))
      }
      thead.appendChild(headRow)
      table.appendChild(thead)
      const tbody = document.createElement('tbody')
      table.appendChild(tbody)
      return { table, tbody }
    }

    const buildSupplierRow = (s: Supplier, index: number) => {
      const row = document.createElement('tr')
      const cellStyle: Partial<CSSStyleDeclaration> = {
        padding: '7px 6px', borderBottom: `1px solid ${ECO_THEME_A.hairline}`, verticalAlign: 'top',
        color: ECO_THEME_A.ink, wordBreak: 'break-word', backgroundColor: '#FFFFFF',
      }

      row.appendChild(el('td', { ...cellStyle, textAlign: 'center', color: ECO_THEME_A.muted, fontVariantNumeric: 'tabular-nums' }, String(index + 1)))

      const nameCell = el('td', cellStyle)
      nameCell.appendChild(el('div', { fontWeight: '800', fontSize: '11.5px', lineHeight: '1.35' }, s.name))
      if (showTax.value && s.invoiceNumber) {
        nameCell.appendChild(el('div', { fontSize: '9.5px', fontWeight: '600', color: ECO_THEME_A.muted, marginTop: '2px', whiteSpace: 'nowrap' }, `T番号: ${s.invoiceNumber}`))
      }
      row.appendChild(nameCell)

      const contactCell = el('td', cellStyle)
      if (s.contact) contactCell.appendChild(el('div', { fontWeight: '600' }, s.contact))
      if (s.phone) contactCell.appendChild(el('div', { fontSize: '10px', color: ECO_THEME_A.muted, marginTop: s.contact ? '2px' : '0', whiteSpace: 'nowrap' }, s.phone))
      if (!s.contact && !s.phone) contactCell.appendChild(el('div', { color: ECO_THEME_A.muted }, '—'))
      row.appendChild(contactCell)

      const bankCell = el('td', { ...cellStyle, lineHeight: '1.45' })
      const addBankLine = (lbl: string, val: string) => {
        if (!val) return
        const line = el('div', { display: 'flex', gap: '4px', fontSize: '10.5px' })
        line.appendChild(el('span', { fontWeight: '700', color: ECO_THEME_A.muted, flexShrink: '0', minWidth: '32px' }, lbl))
        line.appendChild(el('span', { fontWeight: '600', color: ECO_THEME_A.ink, wordBreak: 'break-all' }, val))
        bankCell.appendChild(line)
      }
      const bankVal = [s.bankName, s.bankNameFurigana ? `（${s.bankNameFurigana}）` : ''].filter(Boolean).join(' ')
      const branchVal = [s.branchName, s.branchNameFurigana ? `（${s.branchNameFurigana}）` : ''].filter(Boolean).join(' ')
      const accountVal = [s.accountType, s.accountNumber].filter(Boolean).join(' ')
      addBankLine(t('suppliers.pdfBankLbl'), bankVal)
      addBankLine(t('suppliers.pdfBranchLbl'), branchVal)
      addBankLine(t('suppliers.pdfAccountLbl'), accountVal)
      addBankLine(t('suppliers.pdfHolderLbl'), s.accountHolderFurigana)
      if (!bankCell.children.length) bankCell.appendChild(el('div', { color: ECO_THEME_A.muted }, '—'))
      row.appendChild(bankCell)

      const statusCell = el('td', { ...cellStyle, textAlign: 'center', whiteSpace: 'nowrap' })
      statusCell.appendChild(el('span', {
        display: 'inline-block',
        border: `1px solid ${s.paymentStatus.paid ? ECO_THEME_A.accent : ECO_THEME_A.border}`,
        borderRadius: '999px',
        padding: '1px 7px',
        fontSize: '10px',
        fontWeight: '700',
        color: s.paymentStatus.paid ? ECO_THEME_A.accent : ECO_THEME_A.muted,
        backgroundColor: '#FFFFFF',
      }, s.paymentStatus.paid ? t('suppliers.paid') : t('suppliers.unpaid')))
      if (s.paymentStatus.paid && s.paymentStatus.paidDate) {
        statusCell.appendChild(el('div', { fontSize: '9.5px', color: ECO_THEME_A.muted, marginTop: '2px' }, s.paymentStatus.paidDate.slice(5)))
      }
      row.appendChild(statusCell)

      row.appendChild(el('td', {
        ...cellStyle, textAlign: 'right', fontWeight: '800', fontSize: '12px',
        whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums',
      }, formatCurrency(payableFor(s))))
      return row
    }

    await renderOffscreenPagesToPdf(`${t('suppliers.pdfFilePrefix')}-${selectedMonth.value}`, PDF_PAGE_WIDTH_PX, (addPage) => {
      const continuationLabels: HTMLElement[] = []
      let page = addPage()
      let pageCount = 1
      page.appendChild(buildReportHeader(titleText, docType, issuer))
      page.appendChild(buildSummaryCards())
      let { table, tbody } = buildTableShell()
      page.appendChild(table)

      const startNextPage = () => {
        page = addPage()
        pageCount += 1
        const hdr = buildReportContinuationHeader(titleText, docType)
        continuationLabels.push(hdr.children[1] as HTMLElement)
        page.appendChild(hdr)
        ;({ table, tbody } = buildTableShell())
        page.appendChild(table)
      }

      rows.forEach((s, idx) => {
        const tr = buildSupplierRow(s, idx)
        tbody.appendChild(tr)
        if (page.scrollHeight > threshold && tbody.children.length > 1) {
          tbody.removeChild(tr)
          startNextPage()
          tbody.appendChild(tr)
        }
      })

      const totalRow = document.createElement('tr')
      const totalLabelCell = el('td', {
        padding: '9px 8px',
        borderTop: `2px solid ${ECO_THEME_A.accent}`,
        borderBottom: `2px solid ${ECO_THEME_A.accent}`,
        fontWeight: '800', fontSize: '11.5px', color: ECO_THEME_A.ink, backgroundColor: '#FFFFFF',
      }, `${t('suppliers.totalRow')}（${rows.length}件）　${t('suppliers.paid')}: ${formatCurrency(paidTotal)} ／ ${t('suppliers.unpaid')}: ${formatCurrency(unpaidTotal)}`)
      totalLabelCell.colSpan = 5
      totalRow.appendChild(totalLabelCell)
      totalRow.appendChild(el('td', {
        padding: '9px 8px',
        borderTop: `2px solid ${ECO_THEME_A.accent}`,
        borderBottom: `2px solid ${ECO_THEME_A.accent}`,
        textAlign: 'right', fontWeight: '800', fontSize: '13.5px', color: ECO_THEME_A.accent,
        whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums', backgroundColor: '#FFFFFF',
      }, formatCurrency(grandTotal)))
      tbody.appendChild(totalRow)

      const approval = buildApprovalStampBar(['承認', '確認', '担当'])
      page.appendChild(approval)
      if (page.scrollHeight > threshold) {
        // Keep totalRow + approval stamp bar (and last data row if available) together.
        page.removeChild(approval)
        tbody.removeChild(totalRow)
        const carryRow = tbody.children.length > 1 ? tbody.lastElementChild : null
        if (carryRow) tbody.removeChild(carryRow)
        startNextPage()
        if (carryRow) tbody.appendChild(carryRow)
        tbody.appendChild(totalRow)
        page.appendChild(approval)
      }

      continuationLabels.forEach((label, i) => {
        label.textContent = `${docType}　${i + 2}/${pageCount}`
      })
    }, { colorCrisp: true })
  } finally {
    downloading.value = false
  }
}

onMounted(load)

function resetForm() {
  form.name = ''
  form.category = ''
  form.contact = ''
  form.phone = ''
  form.address = ''
  form.bankName = ''
  form.bankNameFurigana = ''
  form.branchName = ''
  form.branchNameFurigana = ''
  form.accountType = ''
  form.accountNumber = ''
  form.accountHolderFurigana = ''
  form.invoiceNumber = ''
  form.defaultTaxRate = ''
  form.note = ''
}

function openCreate() {
  editingId.value = null
  resetForm()
  dialogVisible.value = true
}

function openEdit(row: Supplier) {
  editingId.value = row.id
  form.name = row.name
  form.category = row.category
  form.contact = row.contact
  form.phone = row.phone
  form.address = row.address
  form.bankName = row.bankName
  form.bankNameFurigana = row.bankNameFurigana
  form.branchName = row.branchName
  form.branchNameFurigana = row.branchNameFurigana
  form.accountType = row.accountType
  form.accountNumber = row.accountNumber
  form.accountHolderFurigana = row.accountHolderFurigana
  form.invoiceNumber = row.invoiceNumber
  form.defaultTaxRate = row.defaultTaxRate
  form.note = row.note
  dialogVisible.value = true
}

async function handleSubmit() {
  if (!formRef.value) return
  await formRef.value.validate(async (valid) => {
    if (!valid) return
    submitting.value = true
    try {
      if (editingId.value) {
        const existing = suppliers.value.find((s) => s.id === editingId.value)
        await updateSupplier(editingId.value, { ...form, payableOverride: existing?.payableOverride ?? null })
      } else {
        await createSupplier({ ...form, payableOverride: null })
      }
      ElMessage.success(t('common.savedSuccess'))
      dialogVisible.value = false
      await refreshSilently()
    } finally {
      submitting.value = false
    }
  })
}

async function handleDelete(row: Supplier) {
  try {
    await ElMessageBox.confirm(t('suppliers.deleteConfirm'), t('common.confirm'), {
      type: 'warning',
      confirmButtonText: t('common.confirm'),
      cancelButtonText: t('common.cancel'),
    })
  } catch {
    return // cancelled
  }
  try {
    await deleteSupplier(row.id)
  } catch (err) {
    // Still referenced elsewhere (PROTECT) or the request failed — say so
    // instead of looking as if the click did nothing.
    ElMessage.error(apiErrorText(err, 'common.deleteFailed'))
    return
  }
  ElMessage.success(t('common.deletedSuccess'))
  await refreshSilently()
}

async function handleEditPayable(row: Supplier) {
  try {
    const { value } = await ElMessageBox.prompt(t('suppliers.payableOverridePlaceholder'), t('suppliers.editPayable'), {
      inputValue: row.payableOverride !== null ? String(row.payableOverride) : String(row.monthlyPayable),
      confirmButtonText: t('common.confirm'),
      cancelButtonText: t('common.cancel'),
      // Full-width digits and "12,000" are fine; anything that is not a
      // non-negative whole number is refused (not silently reshaped).
      inputValidator: (value: string) => !value.trim() || /^\d+$/.test(sanitizeNumericText(value, { decimal: true, negative: true })),
    })
    const amount = parseNumericText(sanitizeNumericText(value))
    // OK without changing the figure: leave it automatic. Saving it would
    // have pinned today's total as a manual figure, so later purchases
    // stopped counting.
    if (row.payableOverride === null && amount === Number(row.monthlyPayable)) return
    await setSupplierPayableOverride(
      row.id, amount, selectedMonth.value, selectedBranchId.value || undefined,
    )
    await refreshSilently()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(apiErrorText(error, 'common.saveFailed'))
  }
}

async function handleRestoreAutomatic(row: Supplier) {
  try {
    await setSupplierPayableOverride(row.id, null, selectedMonth.value, selectedBranchId.value || undefined)
    await refreshSilently()
  } catch (error) {
    ElMessage.error(apiErrorText(error, 'common.saveFailed'))
  }
}

async function handleDownloadZenginkyo() {
  downloadingZenginkyo.value = true
  try {
    const res = await downloadZenginkyoCsv({
      month: selectedMonth.value,
      branchId: selectedBranchId.value || undefined,
      unpaidOnly: true,
    })
    if (res.lossyEncoding) {
      ElMessage.warning(t('accountingExport.lossyEncodingWarning'))
    }
  } catch (error) {
    ElMessage.error(apiErrorText(error, 'common.unexpectedError'))
  } finally {
    downloadingZenginkyo.value = false
  }
}

// `${supplierId}:${branchId}` of the branch row being saved, so a double tap
// can't mark it paid and straight back to unpaid.
const savingBranchPayment = ref('')

async function handleToggleBranchPaid(row: Supplier, branch: Supplier['branchPayables'][number]) {
  if (savingBranchPayment.value) return
  savingBranchPayment.value = `${row.id}:${branch.branchId}`
  const nextPaid = !branch.paid
  try {
    await setSupplierPaymentStatus(
      row.id,
      { paid: nextPaid, paidDate: nextPaid ? todayJst() : null },
      selectedMonth.value,
      branch.branchId,
    )
    const label = nextPaid ? t('suppliers.markedPaid') : t('suppliers.markedUnpaid')
    ElMessage.success(`${storeBranchLabel(branch.branchId)}：${label}`)
    await refreshSilently()
  } catch (error) {
    ElMessage.error(apiErrorText(error, 'common.saveFailed'))
  } finally {
    savingBranchPayment.value = ''
  }
}

async function handleTogglePaid(row: Supplier) {
  const nextPaid = !row.paymentStatus.paid
  try {
    await setSupplierPaymentStatus(
      row.id,
      { paid: nextPaid, paidDate: nextPaid ? todayJst() : null, note: row.paymentStatus.note },
      selectedMonth.value,
      selectedBranchId.value || undefined,
    )
    ElMessage.success(nextPaid ? t('suppliers.markedPaid') : t('suppliers.markedUnpaid'))
    await refreshSilently()
  } catch (error) {
    ElMessage.error(apiErrorText(error, 'common.saveFailed'))
  }
}
</script>

<template>
  <div class="suppliers-view">
    <div class="card">
      <div class="page-header">
        <h3>{{ t('suppliers.pageTitle') }}</h3>
        <div class="header-actions">
          <el-date-picker
            v-model="selectedMonth" type="month" value-format="YYYY-MM" :clearable="false"
            :placeholder="t('purchasing.filterMonth')"
          />
          <el-select
            v-if="canSelectBranch" v-model="selectedBranchId" clearable
            :placeholder="t('purchasing.allBranches')" style="width: 150px"
          >
            <el-option
              v-for="branch in branchStore.list" :key="branch.id" :value="branch.id"
              :label="branch.nameJa || branch.nameZh"
            />
          </el-select>
          <el-button :icon="Download" :loading="downloading" @click="handleDownload">{{ t('common.downloadPdf') }}</el-button>
          <el-button :icon="Download" :loading="downloadingZenginkyo" @click="handleDownloadZenginkyo">{{ t('suppliers.zenginkyoBtn') }}</el-button>
          <el-button v-if="!auth.isReadOnly" :icon="Upload" @click="bulkImportOpen = true">{{ t('suppliers.bulkImportBtn') }}</el-button>
          <el-button v-if="!auth.isReadOnly" type="primary" :icon="Plus" @click="openCreate">{{ t('suppliers.add') }}</el-button>
        </div>
      </div>

      <el-table v-loading="loading" class="desktop-table" :data="suppliers" :empty-text="t('suppliers.empty')">
        <el-table-column :label="t('suppliers.name')" min-width="150">
          <template #default="{ row }">
            <div>{{ row.name }}</div>
            <div v-if="showTax && row.invoiceNumber" style="font-size: 11px; color: var(--text-tertiary)">
              {{ row.invoiceNumber }}
            </div>
          </template>
        </el-table-column>
        <el-table-column v-if="showBranchBreakdown" :label="t('suppliers.branchBreakdown')" min-width="215">
          <template #default="{ row }">
            <div v-if="row.branchPayables.length" class="branch-payable-list">
              <div v-for="bp in row.branchPayables" :key="bp.branchId" class="branch-payable-row">
                <span class="branch-payable-name">{{ storeBranchLabel(bp.branchId) }}</span>
                <span class="branch-payable-amount">{{ formatCurrency(bp.amount) }}</span>
                <el-button
                  class="branch-paid-btn"
                  size="small"
                  round
                  :type="bp.paid ? 'success' : 'info'"
                  :plain="!bp.paid"
                  :disabled="auth.isReadOnly"
                  :loading="savingBranchPayment === `${row.id}:${bp.branchId}`"
                  :aria-label="`${storeBranchLabel(bp.branchId)} ${bp.paid ? t('suppliers.paid') : t('suppliers.unpaid')}`"
                  @click="handleToggleBranchPaid(row, bp)"
                >
                  {{ bp.paid ? t('suppliers.paid') : t('suppliers.unpaid') }}
                </el-button>
              </div>
            </div>
            <span v-else>—</span>
          </template>
        </el-table-column>
        <el-table-column prop="contact" :label="t('suppliers.contact')" width="100" />
        <el-table-column prop="phone" :label="t('suppliers.phone')" width="122" />
        <el-table-column :label="t('suppliers.bankAccount')" min-width="120" show-overflow-tooltip>
          <template #default="{ row }">{{ bankSummary(row) }}</template>
        </el-table-column>
        <el-table-column :label="t('suppliers.monthlyPayable')" :width="showBranchBreakdown ? 135 : 180">
          <template #default="{ row }">
            <div class="payable-cell">
              <span class="payable-amount">{{ formatCurrency(payableFor(row)) }}</span>
              <el-tag v-if="canEditPayable" size="small" :type="isManual(row) ? 'warning' : 'info'" round>
                {{ isManual(row) ? t('suppliers.monthlyPayableManual') : t('suppliers.monthlyPayableAuto') }}
              </el-tag>
              <el-button
              circle text :icon="EditPen" size="small" :disabled="!canEditPayable"
              :title="canEditPayable ? t('suppliers.editPayable') : t('suppliers.pickBranchToEditPayable')"
              @click="handleEditPayable(row)"
            />
              <el-button
                v-if="isManual(row)" circle text :icon="Refresh" size="small"
                :title="t('suppliers.restoreAutomatic')" @click="handleRestoreAutomatic(row)"
              />
            </div>
          </template>
        </el-table-column>
        <el-table-column :label="t('suppliers.paymentStatus')" width="135">
          <template #default="{ row }">
            <el-button
              size="small"
              :type="row.paymentStatus.paid ? 'success' : 'info'"
              :plain="!row.paymentStatus.paid"
              :disabled="auth.isReadOnly"
              round
              @click="handleTogglePaid(row)"
            >
              {{ row.paymentStatus.paid ? t('suppliers.paid') : t('suppliers.unpaid') }}
            </el-button>
            <div v-if="row.paymentStatus.paid && row.paymentStatus.paidDate" style="font-size: 11px; color: var(--text-tertiary); margin-top: 2px">
              {{ row.paymentStatus.paidDate }}
            </div>
            <div v-else-if="paidAmountFor(row) > 0" class="partly-paid">
              {{ t('suppliers.remaining', { amount: formatCurrency(payableFor(row) - paidAmountFor(row)) }) }}
            </div>
          </template>
        </el-table-column>
        <el-table-column v-if="!auth.isReadOnly" :label="t('common.actions')" width="96">
          <template #default="{ row }">
            <el-button circle text :icon="Edit" size="small" @click="openEdit(row)" />
            <el-button circle text :icon="Delete" size="small" @click="handleDelete(row)" />
          </template>
        </el-table-column>
      </el-table>

      <!-- Narrow-viewport alternative to the table above (toggled purely by
           CSS media query, see .desktop-table/.mobile-cards below) — the
           table's 7 columns get clipped off-screen on a phone with no
           visible scroll affordance, so the numbers that matter (未払金額)
           end up invisible. A stacked card keeps every field readable. -->
      <div v-loading="loading" class="mobile-cards">
        <p v-if="!loading && !suppliers.length" class="empty-hint">{{ t('suppliers.empty') }}</p>
        <div v-for="row in suppliers" :key="row.id" class="supplier-card">
          <div class="supplier-card-head">
            <span class="supplier-card-name">{{ row.name }}</span>
            <span class="supplier-card-actions">
              <el-button circle text :icon="Edit" size="small" @click="openEdit(row)" />
              <el-button circle text :icon="Delete" size="small" @click="handleDelete(row)" />
            </span>
          </div>
          <div class="supplier-card-payable">
            <span class="payable-amount">{{ formatCurrency(payableFor(row)) }}</span>
            <el-tag v-if="canEditPayable" size="small" :type="isManual(row) ? 'warning' : 'info'" round>
              {{ isManual(row) ? t('suppliers.monthlyPayableManual') : t('suppliers.monthlyPayableAuto') }}
            </el-tag>
            <el-button
              circle text :icon="EditPen" size="small" :disabled="!canEditPayable"
              :title="canEditPayable ? t('suppliers.editPayable') : t('suppliers.pickBranchToEditPayable')"
              @click="handleEditPayable(row)"
            />
            <el-button
              v-if="isManual(row)" circle text :icon="Refresh" size="small"
              :title="t('suppliers.restoreAutomatic')" @click="handleRestoreAutomatic(row)"
            />
            <el-button
              size="small"
              :type="row.paymentStatus.paid ? 'success' : 'info'"
              :plain="!row.paymentStatus.paid"
              round
              style="margin-left: auto"
              @click="handleTogglePaid(row)"
            >
              {{ row.paymentStatus.paid ? t('suppliers.paid') : t('suppliers.unpaid') }}
            </el-button>
          </div>
          <div v-if="!row.paymentStatus.paid && paidAmountFor(row) > 0" class="supplier-card-row">
            <span>{{ t('suppliers.unpaid') }}</span>
            <span class="partly-paid">{{ t('suppliers.remaining', { amount: formatCurrency(payableFor(row) - paidAmountFor(row)) }) }}</span>
          </div>
          <div v-if="showBranchBreakdown" class="supplier-card-branches">
            <span class="supplier-card-branches-label">{{ t('suppliers.branchBreakdown') }}</span>
            <div v-if="row.branchPayables.length" class="branch-payable-list">
              <div v-for="bp in row.branchPayables" :key="bp.branchId" class="branch-payable-row">
                <span class="branch-payable-name">{{ storeBranchLabel(bp.branchId) }}</span>
                <span class="branch-payable-amount">{{ formatCurrency(bp.amount) }}</span>
                <el-button
                  class="branch-paid-btn"
                  size="small"
                  round
                  :type="bp.paid ? 'success' : 'info'"
                  :plain="!bp.paid"
                  :disabled="auth.isReadOnly"
                  :loading="savingBranchPayment === `${row.id}:${bp.branchId}`"
                  :aria-label="`${storeBranchLabel(bp.branchId)} ${bp.paid ? t('suppliers.paid') : t('suppliers.unpaid')}`"
                  @click="handleToggleBranchPaid(row, bp)"
                >
                  {{ bp.paid ? t('suppliers.paid') : t('suppliers.unpaid') }}
                </el-button>
              </div>
            </div>
            <span v-else>—</span>
          </div>
          <div class="supplier-card-row">
            <span>{{ t('suppliers.contact') }}</span><span>{{ row.contact || '—' }}</span>
          </div>
          <div class="supplier-card-row">
            <span>{{ t('suppliers.phone') }}</span><span>{{ row.phone || '—' }}</span>
          </div>
          <div class="supplier-card-row">
            <span>{{ t('suppliers.bankAccount') }}</span><span>{{ bankSummary(row) }}</span>
          </div>
        </div>
      </div>
    </div>

    <el-dialog @closed="formRef?.clearValidate()"
      v-model="dialogVisible"
      :close-on-click-modal="false"
      :title="editingId ? t('suppliers.edit') : t('suppliers.add')"
      width="480px"
    >
      <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
        <el-form-item :label="t('suppliers.name')" prop="name">
          <el-input v-model="form.name" :placeholder="t('suppliers.namePlaceholder')" />
        </el-form-item>
        <el-form-item :label="t('suppliers.category')">
          <el-input v-model="form.category" :placeholder="t('suppliers.categoryPlaceholder')" />
        </el-form-item>
        <el-form-item :label="t('suppliers.contact')">
          <el-input v-model="form.contact" />
        </el-form-item>
        <el-form-item :label="t('suppliers.phone')" prop="phone">
          <el-input v-model="form.phone" />
        </el-form-item>
        <el-form-item :label="t('suppliers.address')">
          <el-input v-model="form.address" />
        </el-form-item>
        <div class="field-pair">
          <el-form-item :label="t('suppliers.bankName')">
            <el-input v-model="form.bankName" :placeholder="t('suppliers.bankNamePlaceholder')" />
          </el-form-item>
          <el-form-item :label="t('suppliers.bankNameFurigana')">
            <el-input v-model="form.bankNameFurigana" :placeholder="t('suppliers.bankNameFuriganaPlaceholder')" />
          </el-form-item>
        </div>
        <div class="field-pair">
          <el-form-item :label="t('suppliers.branchName')">
            <el-input v-model="form.branchName" :placeholder="t('suppliers.branchNamePlaceholder')" />
          </el-form-item>
          <el-form-item :label="t('suppliers.branchNameFurigana')">
            <el-input v-model="form.branchNameFurigana" :placeholder="t('suppliers.branchNameFuriganaPlaceholder')" />
          </el-form-item>
        </div>
        <div class="field-pair">
          <el-form-item :label="t('suppliers.accountType')">
            <el-select v-model="form.accountType" clearable :placeholder="t('suppliers.accountTypePlaceholder')">
              <el-option v-for="opt in ACCOUNT_TYPE_OPTIONS" :key="opt" :value="opt" :label="opt" />
            </el-select>
          </el-form-item>
          <el-form-item :label="t('suppliers.accountNumber')">
            <el-input v-model="form.accountNumber" />
          </el-form-item>
        </div>
        <el-form-item :label="t('suppliers.accountHolderFurigana')">
          <el-input v-model="form.accountHolderFurigana" :placeholder="t('suppliers.accountHolderFuriganaPlaceholder')" />
        </el-form-item>
        <div v-if="showTax" class="field-pair">
          <el-form-item :label="t('suppliers.invoiceNumber')">
            <el-input v-model="form.invoiceNumber" placeholder="T1234567890123" maxlength="14" />
          </el-form-item>
          <el-form-item :label="t('suppliers.defaultTaxRate')">
            <el-select v-model="form.defaultTaxRate" clearable :placeholder="t('accounting.taxRateOptional')" style="width: 100%">
              <el-option
                v-for="rate in TAX_RATES"
                :key="rate"
                :value="rate"
                :label="t(`accounting.taxRates.${rate}`)"
              />
            </el-select>
          </el-form-item>
        </div>
        <el-form-item :label="t('suppliers.note')">
          <el-input v-model="form.note" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="submitting" @click="handleSubmit">{{ t('common.confirm') }}</el-button>
      </template>
    </el-dialog>
    <CsvBulkImportDialog v-model="bulkImportOpen" kind="suppliers" @imported="refreshSilently" />
  </div>
</template>

<style scoped>
.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 18px;
}

.page-header h3 {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0;
}

.header-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.partly-paid {
  font-size: 11px;
  color: var(--text-tertiary);
  margin-top: 2px;
  white-space: nowrap;
}
.payable-cell {
  display: flex;
  align-items: center;
  gap: 6px;
}

.mobile-cards {
  display: none;
}

.supplier-card {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 12px 14px;
  margin-bottom: 10px;
}

.supplier-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.supplier-card-name {
  font-weight: 600;
  color: var(--text-primary);
  font-size: 14px;
}

.supplier-card-payable {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border);
}

.supplier-card-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
  color: var(--text-secondary);
  padding: 3px 0;
}

.branch-payable-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.branch-payable-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  white-space: nowrap;
}

.branch-payable-name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
}

.branch-payable-amount {
  font-weight: 600;
  color: var(--text-primary);
}

.branch-paid-btn {
  min-width: 46px;
  height: 22px;
  padding: 0 8px;
}

.supplier-card-branches {
  padding: 3px 0;
  font-size: 13px;
  color: var(--text-secondary);
}

.supplier-card-branches-label {
  display: block;
  margin-bottom: 3px;
}

.supplier-card-branches .branch-payable-row {
  font-size: 13px;
}

/* Phone: finger-sized, and far enough apart not to hit the wrong branch. */
.supplier-card-branches .branch-payable-list {
  gap: 8px;
}

.supplier-card-branches .branch-paid-btn {
  min-width: 60px;
  height: 34px;
}

.supplier-card-row span:last-child {
  color: var(--text-primary);
  text-align: right;
  word-break: break-word;
}

.empty-hint {
  color: var(--text-tertiary);
  font-size: 13px;
  text-align: center;
  padding: 20px 0;
}

@media (max-width: 640px) {
  .page-header {
    flex-direction: column;
    align-items: stretch;
  }

  .desktop-table {
    display: none;
  }

  .mobile-cards {
    display: block;
  }
}

.field-pair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 12px;
}

@media (max-width: 480px) {
  .field-pair {
    grid-template-columns: 1fr;
    gap: 0;
  }
}

.payable-amount {
  font-weight: 600;
  color: var(--text-primary);
}
</style>
