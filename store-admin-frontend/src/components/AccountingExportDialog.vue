<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElMessage, ElMessageBox } from 'element-plus'
import { CircleCheck, Download, Lock, Unlock, Warning } from '@element-plus/icons-vue'
import { apiErrorText } from '@/api/http'
import {
  downloadAccountingCsv,
  type AccountingExportEncoding,
  type AccountingExportFormat,
} from '@/api/monthlyExpenses'
import {
  downloadAccountantPackZip,
  fetchMonthlyChecklist,
  fetchMonthlyClosing,
  updateMonthlyClosing,
  type MonthlyChecklist,
  type MonthlyClosingResponse,
} from '@/api/v2'
import { useAuthStore } from '@/stores/auth'
import { formatCurrency } from '@/utils/format'

const props = defineProps<{
  modelValue: boolean
  month: string
  branchId: string
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  'closing-changed': [allClosed: boolean]
}>()

const { t } = useI18n()
const router = useRouter()
const auth = useAuthStore()
const isAdmin = computed(() => auth.role === 'admin' && !auth.isReadOnly)
const showTax = computed(() => auth.hasFeature('tax'))

const format = ref<AccountingExportFormat>('freee')
const encoding = ref<AccountingExportEncoding>('utf8')
const downloading = ref(false)
const downloadingZip = ref(false)

const loadingClosing = ref(false)
const savingClosing = ref(false)
const closing = ref<MonthlyClosingResponse | null>(null)
const checklist = ref<MonthlyChecklist | null>(null)
const noteDraft = ref('')

watch(format, (next) => {
  encoding.value = next === 'yayoi' ? 'sjis' : 'utf8'
})

const issueCount = computed(() => {
  const c = checklist.value
  if (!c) return 0
  return (
    (c.missingReportDatesCount > 0 ? 1 : 0)
    + (showTax.value && c.suppliersMissingInvoiceCount > 0 ? 1 : 0)
    + (c.uncategorizedExpenseCount > 0 ? 1 : 0)
    + (c.cashDiscrepancyCount > 0 ? 1 : 0)
    + (c.unpaidSuppliersCount > 0 ? 1 : 0)
  )
})

async function loadClosingData() {
  if (!props.month) return
  loadingClosing.value = true
  try {
    const [cl, chk] = await Promise.all([
      fetchMonthlyClosing(props.month, props.branchId || undefined),
      fetchMonthlyChecklist(props.month, props.branchId || undefined),
    ])
    closing.value = cl
    checklist.value = chk
    noteDraft.value = cl.items.find((i) => i.accountantNote)?.accountantNote ?? ''
    emit('closing-changed', cl.allClosed)
  } catch {
    // non-fatal
  } finally {
    loadingClosing.value = false
  }
}

watch(
  () => [props.modelValue, props.month, props.branchId] as const,
  ([open]) => {
    if (open) void loadClosingData()
  },
)

async function handleSaveNote() {
  savingClosing.value = true
  try {
    closing.value = await updateMonthlyClosing({
      month: props.month,
      branchId: props.branchId || undefined,
      action: 'note',
      accountantNote: noteDraft.value,
    })
    ElMessage.success(t('common.savedSuccess'))
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  } finally {
    savingClosing.value = false
  }
}

async function handleCloseMonth() {
  try {
    await ElMessageBox.confirm(
      t('monthlyClosing.closeConfirm', { month: props.month }),
      t('monthlyClosing.closeTitle'),
      { type: 'warning', confirmButtonText: t('monthlyClosing.closeBtn'), cancelButtonText: t('common.cancel') },
    )
  } catch {
    return
  }
  savingClosing.value = true
  try {
    closing.value = await updateMonthlyClosing({
      month: props.month,
      branchId: props.branchId || undefined,
      action: 'close',
      accountantNote: noteDraft.value,
    })
    emit('closing-changed', closing.value.allClosed)
    ElMessage.success(t('monthlyClosing.closedSuccess'))
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  } finally {
    savingClosing.value = false
  }
}

async function handleReopenMonth() {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      t('monthlyClosing.reopenPrompt', { month: props.month }),
      t('monthlyClosing.reopenTitle'),
      {
        confirmButtonText: t('monthlyClosing.reopenBtn'),
        cancelButtonText: t('common.cancel'),
        inputValidator: (v: string) => !!v?.trim(),
        inputErrorMessage: t('apiErrors.reason-required'),
      },
    )
    reason = res.value.trim()
  } catch {
    return
  }
  savingClosing.value = true
  try {
    closing.value = await updateMonthlyClosing({
      month: props.month,
      branchId: props.branchId || undefined,
      action: 'reopen',
      reason,
    })
    emit('closing-changed', closing.value.allClosed)
    ElMessage.success(t('monthlyClosing.reopenedSuccess'))
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  } finally {
    savingClosing.value = false
  }
}

function goFix(path: string) {
  emit('update:modelValue', false)
  router.push(path)
}

async function handleDownload() {
  downloading.value = true
  try {
    const res = await downloadAccountingCsv({
      month: props.month,
      branchId: props.branchId || undefined,
      format: format.value,
      encoding: encoding.value,
    })
    if (res.lossyEncoding) {
      ElMessage.warning(t('accountingExport.lossyEncodingWarning'))
    } else {
      ElMessage.success(t('accountingExport.downloadSuccess'))
    }
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'accountingExport.downloadFailed'))
  } finally {
    downloading.value = false
  }
}

async function handleDownloadZip() {
  downloadingZip.value = true
  try {
    await downloadAccountantPackZip({
      month: props.month,
      branchId: props.branchId || undefined,
      format: format.value,
      encoding: encoding.value,
    })
    ElMessage.success(t('accountingExport.zipDownloadSuccess'))
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'accountingExport.downloadFailed'))
  } finally {
    downloadingZip.value = false
  }
}
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    :title="`${t('accountingExport.drawerTitle')}（${month}）`"
    size="min(520px, 95vw)"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-loading="loadingClosing" class="drawer-stack">
      <!-- Section 1: Pre-Close Self-Check -->
      <section v-if="checklist" class="drawer-section">
        <div class="sec-head">
          <span class="sec-num">1</span>
          <h4>{{ t('accountingExport.stepCheck') }}</h4>
          <el-tag :type="issueCount > 0 ? 'warning' : 'success'" size="small" round>
            <el-icon style="vertical-align: -2px; margin-right: 3px">
              <Warning v-if="issueCount > 0" />
              <CircleCheck v-else />
            </el-icon>
            {{ issueCount > 0 ? t('monthlyClosing.checklistIssues', { n: issueCount }) : t('monthlyClosing.checklistClean') }}
          </el-tag>
        </div>

        <div class="check-list">
          <div class="check-row" :class="{ warn: checklist.missingReportDatesCount > 0 }">
            <span>{{ t('monthlyClosing.checkMissingReports', { n: checklist.missingReportDatesCount }) }}</span>
            <el-button v-if="checklist.missingReportDatesCount > 0" link size="small" type="primary" @click="goFix('/daily-report')">
              {{ t('monthlyClosing.goFix') }}
            </el-button>
          </div>
          <div v-if="showTax" class="check-row" :class="{ warn: checklist.suppliersMissingInvoiceCount > 0 }">
            <span>
              {{ t('monthlyClosing.checkMissingInvoice', { n: checklist.suppliersMissingInvoiceCount }) }}
              <small v-if="checklist.suppliersMissingInvoice.length" class="check-detail">
                （{{ checklist.suppliersMissingInvoice.slice(0, 3).map((s) => s.supplierName).join('、') }}）
              </small>
            </span>
            <el-button v-if="checklist.suppliersMissingInvoiceCount > 0" link size="small" type="primary" @click="goFix('/suppliers')">
              {{ t('monthlyClosing.goFix') }}
            </el-button>
          </div>
          <div class="check-row" :class="{ warn: checklist.uncategorizedExpenseCount > 0 }">
            <span>
              {{ t('monthlyClosing.checkUncategorized', {
                n: checklist.uncategorizedExpenseCount,
                amount: formatCurrency(Number(checklist.uncategorizedExpenseAmount)),
              }) }}
            </span>
          </div>
          <div class="check-row" :class="{ warn: checklist.cashDiscrepancyCount > 0 }">
            <span>{{ t('monthlyClosing.checkCashDiscrepancy', { n: checklist.cashDiscrepancyCount }) }}</span>
          </div>
          <div class="check-row" :class="{ warn: checklist.unpaidSuppliersCount > 0 }">
            <span>
              {{ t('monthlyClosing.checkUnpaidSuppliers', {
                n: checklist.unpaidSuppliersCount,
                amount: formatCurrency(Number(checklist.unpaidSuppliersAmount)),
              }) }}
            </span>
            <el-button v-if="checklist.unpaidSuppliersCount > 0" link size="small" type="primary" @click="goFix('/suppliers')">
              {{ t('monthlyClosing.goFix') }}
            </el-button>
          </div>
        </div>
      </section>

      <!-- Section 2: Accounting Export & Handoff Note -->
      <section class="drawer-section">
        <div class="sec-head">
          <span class="sec-num">2</span>
          <h4>{{ t('accountingExport.stepExport') }}</h4>
        </div>
        <p class="hint">{{ t('accountingExport.desc') }}</p>

        <el-form label-position="top">
          <el-form-item :label="t('accountingExport.softwareLabel')">
            <el-radio-group v-model="format" class="format-list">
              <el-radio value="freee" border>
                <strong>freee 会計</strong>
                <span class="sub">（{{ t('accountingExport.formatFreeeHint') }}）</span>
              </el-radio>
              <el-radio value="mf" border>
                <strong>Money Forward クラウド</strong>
                <span class="sub">（{{ t('accountingExport.formatMfHint') }}）</span>
              </el-radio>
              <el-radio value="yayoi" border>
                <strong>弥生会計</strong>
                <span class="sub">（{{ t('accountingExport.formatYayoiHint') }}）</span>
              </el-radio>
            </el-radio-group>
          </el-form-item>

          <el-form-item :label="t('accountingExport.encodingLabel')">
            <el-radio-group v-model="encoding" size="small">
              <el-radio-button value="utf8">UTF-8 (BOM)</el-radio-button>
              <el-radio-button value="sjis">Shift-JIS (CP932)</el-radio-button>
            </el-radio-group>
          </el-form-item>
        </el-form>

        <div class="note-box">
          <el-input
            v-model="noteDraft"
            type="textarea"
            :rows="2"
            :disabled="!isAdmin"
            :placeholder="t('monthlyClosing.notePlaceholder')"
          />
          <el-button v-if="isAdmin" size="small" :loading="savingClosing" @click="handleSaveNote">
            {{ t('monthlyClosing.saveNote') }}
          </el-button>
        </div>

        <div class="export-btns">
          <el-button :icon="Download" :loading="downloading" @click="handleDownload">
            {{ t('accountingExport.downloadBtn') }}
          </el-button>
          <el-button type="primary" :icon="Download" :loading="downloadingZip" @click="handleDownloadZip">
            {{ t('accountingExport.downloadZipBtn') }}
          </el-button>
        </div>
      </section>

      <!-- Section 3: Month-End Lock (月次締め) -->
      <section v-if="closing" class="drawer-section closing-section">
        <div class="sec-head">
          <span class="sec-num">3</span>
          <h4>{{ t('accountingExport.stepLock') }}</h4>
          <el-tag :type="closing.allClosed ? 'success' : 'info'" size="small" round>
            <el-icon style="vertical-align: -2px; margin-right: 3px">
              <Lock v-if="closing.allClosed" />
              <Unlock v-else />
            </el-icon>
            {{ closing.allClosed ? t('monthlyClosing.statusClosed') : t('monthlyClosing.statusOpen') }}
          </el-tag>
        </div>
        <p class="hint">{{ t('accountingExport.lockDesc') }}</p>
        <div v-if="isAdmin">
          <el-button
            v-if="!closing.allClosed"
            type="primary"
            plain
            :icon="Lock"
            :loading="savingClosing"
            @click="handleCloseMonth"
          >
            {{ t('monthlyClosing.closeBtn') }}
          </el-button>
          <el-button
            v-else
            type="warning"
            plain
            :icon="Unlock"
            :loading="savingClosing"
            @click="handleReopenMonth"
          >
            {{ t('monthlyClosing.reopenBtn') }}
          </el-button>
        </div>
      </section>
    </div>
  </el-drawer>
</template>

<style scoped>
.drawer-stack {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.drawer-section {
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 14px 16px;
  background: var(--surface);
}

.sec-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.sec-num {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: var(--accent);
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.sec-head h4 {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  color: var(--text-primary);
  margin-right: auto;
}

.hint {
  font-size: 12.5px;
  color: var(--text-secondary);
  margin: 0 0 12px;
  line-height: 1.55;
}

.check-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.check-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12.5px;
  color: var(--text-secondary);
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  background: var(--bg);
}

.check-row.warn {
  color: var(--el-color-warning-dark-2);
  background: var(--el-color-warning-light-9);
}

.check-detail {
  color: var(--text-tertiary);
}

.format-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
}

.format-list :deep(.el-radio) {
  width: 100%;
  margin-right: 0;
  height: auto;
  padding: 9px 12px;
}

.sub {
  font-size: 11.5px;
  color: var(--text-tertiary);
}

.note-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: flex-end;
  margin-bottom: 12px;
}

.export-btns {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
</style>
