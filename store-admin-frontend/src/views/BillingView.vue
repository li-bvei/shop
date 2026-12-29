<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Check, Delete, Download, Edit, Plus, Tickets, Warning } from '@element-plus/icons-vue'
import { fetchOrganization, type OrganizationInfo } from '@/api/accounts'
import {
  createCreditCustomer,
  deleteCreditCustomer,
  deleteInvoice,
  fetchBillingReconciliation,
  fetchCreditCustomers,
  fetchInvoices,
  markInvoiceIssued,
  markInvoicePaid,
  saveInvoice,
  updateCreditCustomer,
  type BillingReconciliation,
  type CreditCustomer,
  type Invoice,
  type InvoiceLineInput,
} from '@/api/billing'
import { apiErrorText } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import { useBranchStore } from '@/stores/branches'
import { TAX_RATES, type TaxRate } from '@/utils/accounting'
import { branchDisplayName, currentMonthJst, formatCurrency, todayJst } from '@/utils/format'
import { downloadQualifiedInvoicePdf, downloadQualifiedReceiptPdf } from '@/utils/reports/invoicePdf'
import { useDelayedLoading } from '@/composables/useDelayedLoading'

const { t, locale } = useI18n()
const auth = useAuthStore()
const branchStore = useBranchStore()
const { loading, run } = useDelayedLoading()

const canSelectBranch = computed(() => auth.role === 'admin' || auth.role === 'accountant')
const showTax = computed(() => auth.hasFeature('tax'))
const activeTab = ref<'invoices' | 'customers'>('invoices')
const selectedMonth = ref(currentMonthJst())
const selectedBranchId = ref(canSelectBranch.value ? '' : (auth.branchId ?? ''))
const statusFilter = ref('')

const orgInfo = ref<OrganizationInfo | null>(null)
const customers = ref<CreditCustomer[]>([])
const invoices = ref<Invoice[]>([])
const reconciliation = ref<BillingReconciliation | null>(null)
const pdfBusyId = ref<number | null>(null)

function isOverdue(inv: Invoice) {
  return inv.status === 'issued' && inv.dueDate < todayJst()
}

function statusTagType(inv: Invoice): 'info' | 'warning' | 'danger' | 'success' {
  if (inv.status === 'paid') return 'success'
  if (isOverdue(inv)) return 'danger'
  if (inv.status === 'issued') return 'warning'
  return 'info'
}

function statusLabel(inv: Invoice) {
  if (isOverdue(inv)) return t('billing.statusOverdue')
  return t(`billing.status.${inv.status}`)
}

async function loadData() {
  await run(async () => {
    const branchId = canSelectBranch.value ? (selectedBranchId.value || undefined) : (auth.branchId ?? undefined)
    const [custList, invList, rec] = await Promise.all([
      fetchCreditCustomers(),
      fetchInvoices({
        month: selectedMonth.value || undefined,
        branchId,
        status: statusFilter.value || undefined,
      }),
      fetchBillingReconciliation(selectedMonth.value, branchId),
    ])
    customers.value = custList
    invoices.value = invList
    reconciliation.value = rec
  })
}

watch([selectedMonth, selectedBranchId, statusFilter], loadData)

onMounted(async () => {
  await branchStore.ensureLoaded()
  orgInfo.value = await fetchOrganization().catch(() => null)
  await loadData()
})

// ---- Invoice Create / Edit Dialog ---------------------------------------
const invDialogVisible = ref(false)
const invEditingId = ref<number | null>(null)
const invSubmitting = ref(false)

function defaultDueDate(issue: string) {
  const [y, m] = issue.split('-').map(Number)
  const d = new Date(Date.UTC(y ?? 2026, (m ?? 1) + 1, 0))
  return d.toISOString().slice(0, 10)
}

const invForm = reactive({
  branchId: '',
  customerId: null as number | null,
  invoiceNumber: '',
  subject: '',
  issueDate: todayJst(),
  dueDate: defaultDueDate(todayJst()),
  receiptPurpose: 'お食事代として',
  note: '',
  lines: [] as InvoiceLineInput[],
})

const liveTotals = computed(() => {
  let s10 = 0
  let s8 = 0
  let s0 = 0
  let total = 0
  for (const l of invForm.lines) {
    const amt = Math.round((Number(l.quantity) || 0) * (Number(l.unitPrice) || 0))
    total += amt
    if (l.taxRate === '10') s10 += amt
    else if (l.taxRate === '8') s8 += amt
    else if (l.taxRate === '0') s0 += amt
  }
  const t10 = Math.floor((s10 * 10) / 110)
  const t8 = Math.floor((s8 * 8) / 108)
  return { s10, t10, s8, t8, s0, total }
})

function openCreateInvoice() {
  invEditingId.value = null
  const today = todayJst()
  invForm.branchId = selectedBranchId.value || auth.branchId || branchStore.list[0]?.id || ''
  invForm.customerId = customers.value[0]?.id ?? null
  invForm.invoiceNumber = ''
  invForm.subject = `${selectedMonth.value} ご飲食代`
  invForm.issueDate = today
  invForm.dueDate = defaultDueDate(today)
  invForm.receiptPurpose = 'お食事代として'
  invForm.note = ''
  invForm.lines = [
    { serviceDate: today, description: '', quantity: 1, unit: '式', unitPrice: 0, taxRate: '' },
  ]
  invDialogVisible.value = true
}

function openEditInvoice(inv: Invoice) {
  invEditingId.value = inv.id
  invForm.branchId = inv.branchId
  invForm.customerId = inv.customerId
  invForm.invoiceNumber = inv.invoiceNumber
  invForm.subject = inv.subject
  invForm.issueDate = inv.issueDate
  invForm.dueDate = inv.dueDate
  invForm.receiptPurpose = inv.receiptPurpose || 'お食事代として'
  invForm.note = inv.note
  invForm.lines = inv.lines.map((l) => ({
    serviceDate: l.serviceDate,
    description: l.description,
    quantity: l.quantity,
    unit: l.unit,
    unitPrice: l.unitPrice,
    taxRate: l.taxRate as TaxRate,
  }))
  invDialogVisible.value = true
}

function addInvoiceLine() {
  invForm.lines.push({
    serviceDate: todayJst(),
    description: '',
    quantity: 1,
    unit: '式',
    unitPrice: 0,
    taxRate: '',
  })
}

function removeInvoiceLine(index: number) {
  invForm.lines.splice(index, 1)
}

async function handleSaveInvoice() {
  if (!invForm.customerId) {
    ElMessage.warning(t('billing.validateCustomer'))
    return
  }
  const cleanLines = invForm.lines.filter((l) => l.description.trim())
  if (!cleanLines.length) {
    ElMessage.warning(t('billing.validateLines'))
    return
  }
  invSubmitting.value = true
  try {
    await saveInvoice(invEditingId.value, {
      branchId: invForm.branchId,
      customerId: invForm.customerId,
      invoiceNumber: invForm.invoiceNumber.trim(),
      subject: invForm.subject.trim(),
      issueDate: invForm.issueDate,
      dueDate: invForm.dueDate,
      receiptPurpose: invForm.receiptPurpose.trim(),
      note: invForm.note.trim(),
      lines: cleanLines,
    })
    ElMessage.success(t('common.savedSuccess'))
    invDialogVisible.value = false
    await loadData()
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  } finally {
    invSubmitting.value = false
  }
}

async function handleMarkIssued(inv: Invoice) {
  try {
    await markInvoiceIssued(inv.id)
    ElMessage.success(t('billing.markedIssued'))
    await loadData()
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  }
}

async function handleMarkPaid(inv: Invoice) {
  try {
    await markInvoicePaid(inv.id, todayJst())
    ElMessage.success(t('billing.markedPaid'))
    await loadData()
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  }
}

async function handleUndoPaid(inv: Invoice) {
  try {
    await ElMessageBox.confirm(t('billing.undoPaidConfirm', { no: inv.invoiceNumber }), t('common.confirm'), {
      type: 'warning', confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel'),
    })
    await markInvoiceIssued(inv.id)
    ElMessage.success(t('common.savedSuccess'))
    await loadData()
  } catch (err) {
    if (err !== 'cancel' && err !== 'close') ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  }
}

async function handleDeleteInvoice(inv: Invoice) {
  try {
    await ElMessageBox.confirm(t('billing.deleteInvoiceConfirm', { no: inv.invoiceNumber }), t('common.confirm'), {
      type: 'warning', confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel'),
    })
    await deleteInvoice(inv.id)
    ElMessage.success(t('common.deletedSuccess'))
    await loadData()
  } catch (err) {
    if (err !== 'cancel' && err !== 'close') ElMessage.error(apiErrorText(err, 'common.deleteFailed'))
  }
}

async function handleDownloadInvoicePdf(inv: Invoice) {
  pdfBusyId.value = inv.id
  try {
    if (!orgInfo.value) orgInfo.value = await fetchOrganization().catch(() => null)
    await downloadQualifiedInvoicePdf(inv, orgInfo.value, { showTax: showTax.value })
  } finally {
    pdfBusyId.value = null
  }
}

async function handleDownloadReceiptPdf(inv: Invoice) {
  pdfBusyId.value = inv.id
  try {
    if (!orgInfo.value) orgInfo.value = await fetchOrganization().catch(() => null)
    await downloadQualifiedReceiptPdf(inv, orgInfo.value, { showTax: showTax.value })
  } finally {
    pdfBusyId.value = null
  }
}

// ---- Customer CRUD Dialog -----------------------------------------------
const custDialogVisible = ref(false)
const custEditingId = ref<number | null>(null)
const custSubmitting = ref(false)
const custForm = reactive({
  name: '',
  honorific: '御中' as '御中' | '様',
  contactName: '',
  phone: '',
  email: '',
  postalCode: '',
  address: '',
  paymentTerms: '月末締め・翌月末払い',
  note: '',
  active: true,
})

function openCreateCustomer() {
  custEditingId.value = null
  Object.assign(custForm, {
    name: '', honorific: '御中', contactName: '', phone: '', email: '',
    postalCode: '', address: '', paymentTerms: '月末締め・翌月末払い', note: '', active: true,
  })
  custDialogVisible.value = true
}

function openEditCustomer(c: CreditCustomer) {
  custEditingId.value = c.id
  Object.assign(custForm, {
    name: c.name, honorific: c.honorific, contactName: c.contactName, phone: c.phone,
    email: c.email, postalCode: c.postalCode, address: c.address,
    paymentTerms: c.paymentTerms, note: c.note, active: c.active,
  })
  custDialogVisible.value = true
}

async function handleSaveCustomer() {
  if (!custForm.name.trim()) {
    ElMessage.warning(t('billing.validateCustomerName'))
    return
  }
  custSubmitting.value = true
  try {
    if (custEditingId.value) {
      await updateCreditCustomer(custEditingId.value, { ...custForm })
    } else {
      await createCreditCustomer({ ...custForm })
    }
    ElMessage.success(t('common.savedSuccess'))
    custDialogVisible.value = false
    await loadData()
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  } finally {
    custSubmitting.value = false
  }
}

async function handleDeleteCustomer(c: CreditCustomer) {
  try {
    await ElMessageBox.confirm(t('billing.deleteCustomerConfirm', { name: c.name }), t('common.confirm'), {
      type: 'warning', confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel'),
    })
    await deleteCreditCustomer(c.id)
    ElMessage.success(t('common.deletedSuccess'))
    await loadData()
  } catch (err) {
    if (err !== 'cancel' && err !== 'close') ElMessage.error(apiErrorText(err, 'common.deleteFailed'))
  }
}
</script>

<template>
  <div class="billing-view" v-loading="loading">
    <!-- Reconciliation & Receivable KPI Strip -->
    <div v-if="reconciliation" class="rec-strip">
      <div class="rec-card">
        <span class="rec-lbl">{{ t('billing.recInvoiced') }}</span>
        <strong>{{ formatCurrency(reconciliation.invoicedTotal) }}</strong>
      </div>
      <div class="rec-card">
        <span class="rec-lbl">{{ t('billing.recOnCredit') }}</span>
        <strong>{{ formatCurrency(reconciliation.dailyReportOnCreditTotal) }}</strong>
        <small v-if="reconciliation.difference !== 0" class="rec-diff">
          {{ t('billing.recDiff', { diff: formatCurrency(reconciliation.difference) }) }}
        </small>
      </div>
      <div class="rec-card">
        <span class="rec-lbl">{{ t('billing.recPaid') }}</span>
        <strong class="text-ok">{{ formatCurrency(reconciliation.paidTotal) }}</strong>
      </div>
      <div class="rec-card" :class="{ overdue: reconciliation.overdueCount > 0 }">
        <span class="rec-lbl">{{ t('billing.recUnpaid') }}</span>
        <strong>{{ formatCurrency(reconciliation.unpaidTotal) }}</strong>
        <small v-if="reconciliation.overdueCount > 0" class="rec-overdue">
          <el-icon><Warning /></el-icon>
          {{ t('billing.recOverdue', { n: reconciliation.overdueCount, amount: formatCurrency(reconciliation.overdueAmount) }) }}
        </small>
      </div>
    </div>

    <div class="card">
      <div class="page-head">
        <el-tabs v-model="activeTab" class="compact-tabs">
          <el-tab-pane :label="t('billing.tabInvoices')" name="invoices" />
          <el-tab-pane :label="t('billing.tabCustomers')" name="customers" />
        </el-tabs>
        <div class="head-actions">
          <template v-if="activeTab === 'invoices'">
            <el-date-picker
              v-model="selectedMonth" type="month" value-format="YYYY-MM"
              :clearable="false" style="width: 140px"
            />
            <el-select v-if="canSelectBranch" v-model="selectedBranchId" clearable :placeholder="t('purchasing.allBranches')" style="width: 150px">
              <el-option v-for="b in branchStore.list" :key="b.id" :value="b.id" :label="branchDisplayName(b, locale)" />
            </el-select>
            <el-select v-model="statusFilter" clearable :placeholder="t('billing.allStatuses')" style="width: 120px">
              <el-option value="draft" :label="t('billing.status.draft')" />
              <el-option value="issued" :label="t('billing.status.issued')" />
              <el-option value="paid" :label="t('billing.status.paid')" />
            </el-select>
            <el-button v-if="!auth.isReadOnly" type="primary" :icon="Plus" @click="openCreateInvoice">
              {{ t('billing.newInvoice') }}
            </el-button>
          </template>
          <el-button v-else-if="!auth.isReadOnly" type="primary" :icon="Plus" @click="openCreateCustomer">
            {{ t('billing.newCustomer') }}
          </el-button>
        </div>
      </div>

      <!-- Tab 1: Invoices -->
      <el-table v-if="activeTab === 'invoices'" :data="invoices" :empty-text="t('billing.emptyInvoices')">
        <el-table-column prop="invoiceNumber" :label="t('billing.invoiceNo')" width="148" />
        <el-table-column :label="t('billing.customer')" min-width="170">
          <template #default="{ row }">
            <div style="font-weight: 600">{{ row.customerName }} {{ row.customerHonorific }}</div>
            <div style="font-size: 11.5px; color: var(--text-tertiary)">{{ row.subject }}</div>
          </template>
        </el-table-column>
        <el-table-column v-if="canSelectBranch" :label="t('purchasing.branch')" width="110">
          <template #default="{ row }">{{ locale === 'ja' ? row.branchNameJa : row.branchNameZh }}</template>
        </el-table-column>
        <el-table-column prop="issueDate" :label="t('billing.issueDate')" width="100" />
        <el-table-column prop="dueDate" :label="t('billing.dueDate')" width="100" />
        <el-table-column :label="t('billing.totalAmount')" width="126" align="right">
          <template #default="{ row }">
            <strong>{{ formatCurrency(row.totalAmount) }}</strong>
          </template>
        </el-table-column>
        <el-table-column :label="t('common.status')" width="91">
          <template #default="{ row }">
            <el-tag size="small" :type="statusTagType(row)" round>{{ statusLabel(row) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('common.actions')" min-width="235">
          <template #default="{ row }">
            <el-button size="small" text :icon="Download" :loading="pdfBusyId === row.id" @click="handleDownloadInvoicePdf(row)">
              {{ t('billing.invoicePdf') }}
            </el-button>
            <el-button
              v-if="row.status === 'paid'"
              size="small" text type="success" :icon="Tickets"
              :loading="pdfBusyId === row.id"
              @click="handleDownloadReceiptPdf(row)"
            >
              {{ t('billing.receiptPdf') }}
            </el-button>
            <template v-if="!auth.isReadOnly">
              <el-button v-if="row.status === 'draft'" size="small" text type="primary" @click="handleMarkIssued(row)">
                {{ t('billing.markIssued') }}
              </el-button>
              <el-button v-if="row.status !== 'paid'" size="small" text type="success" :icon="Check" @click="handleMarkPaid(row)">
                {{ t('billing.markPaid') }}
              </el-button>
              <el-button v-if="row.status === 'paid'" size="small" text type="warning" @click="handleUndoPaid(row)">
                {{ t('billing.undoPaid') }}
              </el-button>
              <el-button v-if="row.status !== 'paid'" circle text :icon="Edit" size="small" @click="openEditInvoice(row)" />
              <el-button v-if="row.status === 'draft'" circle text :icon="Delete" size="small" @click="handleDeleteInvoice(row)" />
            </template>
          </template>
        </el-table-column>
      </el-table>

      <!-- Tab 2: Credit Customers -->
      <el-table v-else :data="customers" :empty-text="t('billing.emptyCustomers')">
        <el-table-column :label="t('billing.customerName')" min-width="180">
          <template #default="{ row }">
            <strong>{{ row.name }}</strong> <span style="color: var(--text-tertiary)">{{ row.honorific }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="contactName" :label="t('suppliers.contact')" width="120" />
        <el-table-column prop="phone" :label="t('suppliers.phone')" width="130" />
        <el-table-column prop="paymentTerms" :label="t('billing.paymentTerms')" min-width="160" />
        <el-table-column prop="address" :label="t('suppliers.address')" min-width="180" show-overflow-tooltip />
        <el-table-column v-if="!auth.isReadOnly" :label="t('common.actions')" width="96">
          <template #default="{ row }">
            <el-button circle text :icon="Edit" size="small" @click="openEditCustomer(row)" />
            <el-button circle text :icon="Delete" size="small" @click="handleDeleteCustomer(row)" />
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- Invoice Editor Dialog -->
    <el-dialog
      v-model="invDialogVisible"
      :title="invEditingId ? t('billing.editInvoice') : t('billing.newInvoice')"
      width="min(760px, 96vw)"
      :close-on-click-modal="false"
    >
      <el-form label-position="top">
        <div class="grid-3">
          <el-form-item :label="t('billing.customer')">
            <el-select v-model="invForm.customerId" style="width: 100%" filterable>
              <el-option v-for="c in customers" :key="c.id" :value="c.id" :label="`${c.name} ${c.honorific}`" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="canSelectBranch" :label="t('purchasing.branch')">
            <el-select v-model="invForm.branchId" style="width: 100%">
              <el-option v-for="b in branchStore.list" :key="b.id" :value="b.id" :label="branchDisplayName(b, locale)" />
            </el-select>
          </el-form-item>
          <el-form-item :label="t('billing.invoiceNo')">
            <el-input v-model="invForm.invoiceNumber" :placeholder="t('billing.invoiceNoAuto')" />
          </el-form-item>
        </div>

        <div class="grid-3">
          <el-form-item :label="t('billing.subject')">
            <el-input v-model="invForm.subject" />
          </el-form-item>
          <el-form-item :label="t('billing.issueDate')">
            <el-date-picker v-model="invForm.issueDate" type="date" value-format="YYYY-MM-DD" style="width: 100%" :clearable="false" />
          </el-form-item>
          <el-form-item :label="t('billing.dueDate')">
            <el-date-picker v-model="invForm.dueDate" type="date" value-format="YYYY-MM-DD" style="width: 100%" :clearable="false" />
          </el-form-item>
        </div>

        <div class="lines-header">
          <span>{{ t('billing.linesTitle') }}</span>
          <el-button size="small" :icon="Plus" @click="addInvoiceLine">{{ t('billing.addLine') }}</el-button>
        </div>
        <div v-for="(line, idx) in invForm.lines" :key="idx" class="line-row">
          <el-date-picker v-model="line.serviceDate" type="date" value-format="YYYY-MM-DD" style="width: 132px" :placeholder="t('purchasing.date')" />
          <el-input v-model="line.description" :placeholder="t('billing.lineDescPlaceholder')" style="flex: 2" />
          <el-input-number v-model="line.quantity" :min="0.01" :step="1" :controls="false" style="width: 68px" />
          <el-input v-model="line.unit" style="width: 52px" />
          <el-input-number v-model="line.unitPrice" :min="0" :step="100" :controls="false" style="width: 100px" />
          <el-select v-if="showTax" v-model="line.taxRate" clearable :placeholder="t('accounting.taxRateOptional')" style="width: 108px">
            <el-option v-for="rate in TAX_RATES" :key="rate" :value="rate" :label="t(`accounting.taxRates.${rate}`)" />
          </el-select>
          <el-button circle text :icon="Delete" size="small" :disabled="invForm.lines.length <= 1" @click="removeInvoiceLine(idx)" />
        </div>

        <div class="live-tax-box">
          <template v-if="showTax">
            <span v-if="liveTotals.s10">10%: {{ formatCurrency(liveTotals.s10) }}（税 {{ formatCurrency(liveTotals.t10) }}）</span>
            <span v-if="liveTotals.s8">8%: {{ formatCurrency(liveTotals.s8) }}（税 {{ formatCurrency(liveTotals.t8) }}）</span>
          </template>
          <strong class="live-total">{{ t('billing.totalAmount') }}: {{ formatCurrency(liveTotals.total) }}</strong>
        </div>

        <div class="grid-2" style="margin-top: 12px">
          <el-form-item :label="t('billing.receiptPurpose')">
            <el-input v-model="invForm.receiptPurpose" />
          </el-form-item>
          <el-form-item :label="t('common.note')">
            <el-input v-model="invForm.note" />
          </el-form-item>
        </div>
      </el-form>
      <template #footer>
        <el-button @click="invDialogVisible = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="invSubmitting" @click="handleSaveInvoice">{{ t('common.save') }}</el-button>
      </template>
    </el-dialog>

    <!-- Credit Customer Dialog -->
    <el-dialog
      v-model="custDialogVisible"
      :title="custEditingId ? t('billing.editCustomer') : t('billing.newCustomer')"
      width="500px"
      :close-on-click-modal="false"
    >
      <el-form label-position="top">
        <div class="grid-2">
          <el-form-item :label="t('billing.customerName')">
            <el-input v-model="custForm.name" placeholder="株式会社大阪商事" />
          </el-form-item>
          <el-form-item :label="t('billing.honorific')">
            <el-radio-group v-model="custForm.honorific">
              <el-radio-button value="御中">御中</el-radio-button>
              <el-radio-button value="様">様</el-radio-button>
            </el-radio-group>
          </el-form-item>
        </div>
        <div class="grid-2">
          <el-form-item :label="t('suppliers.contact')">
            <el-input v-model="custForm.contactName" />
          </el-form-item>
          <el-form-item :label="t('suppliers.phone')">
            <el-input v-model="custForm.phone" />
          </el-form-item>
        </div>
        <div class="grid-2">
          <el-form-item :label="t('settingsV2.postalCode')">
            <el-input v-model="custForm.postalCode" placeholder="542-0085" />
          </el-form-item>
          <el-form-item :label="t('billing.paymentTerms')">
            <el-input v-model="custForm.paymentTerms" />
          </el-form-item>
        </div>
        <el-form-item :label="t('suppliers.address')">
          <el-input v-model="custForm.address" />
        </el-form-item>
        <el-form-item :label="t('common.note')">
          <el-input v-model="custForm.note" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="custDialogVisible = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="custSubmitting" @click="handleSaveCustomer">{{ t('common.save') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.rec-strip {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px;
  margin-bottom: 14px;
}

@media (max-width: 900px) {
  .rec-strip {
    grid-template-columns: repeat(2, 1fr);
  }
}

.rec-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.rec-card.overdue {
  border-color: var(--el-color-danger-light-5);
  background: var(--el-color-danger-light-9);
}

.rec-lbl {
  font-size: 12px;
  color: var(--text-secondary);
}

.rec-card strong {
  font-size: 20px;
  font-variant-numeric: tabular-nums;
}

.text-ok {
  color: var(--el-color-success);
}

.rec-diff {
  font-size: 11.5px;
  color: var(--text-tertiary);
}

.rec-overdue {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  color: var(--el-color-danger);
  font-weight: 600;
}

.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 14px;
}

.compact-tabs :deep(.el-tabs__header) {
  margin-bottom: 0;
}

.head-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.grid-3 {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 0 12px;
}

.grid-2 {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 0 12px;
}

.lines-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  font-weight: 700;
  margin: 4px 0 8px;
}

.line-row {
  display: flex;
  gap: 6px;
  align-items: center;
  margin-bottom: 8px;
  flex-wrap: wrap;
}

.live-tax-box {
  display: flex;
  justify-content: flex-end;
  align-items: baseline;
  gap: 14px;
  padding: 10px 14px;
  background: var(--bg);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  color: var(--text-secondary);
  margin-top: 8px;
}

.live-total {
  font-size: 16px;
  color: var(--text-primary);
}
</style>
