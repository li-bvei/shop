<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { Download, Tickets, Upload } from '@element-plus/icons-vue'
import { fetchOrganization, updateOrganization } from '@/api/accounts'
import { apiErrorText } from '@/api/http'
import { updateBranchConfig } from '@/api/masterData'
import {
  downloadTenantFullExportZip,
  fetchAuditLogs,
  type AuditLogEntry,
} from '@/api/v2'
import MoneyInput from '@/components/MoneyInput.vue'
import { useAuthStore } from '@/stores/auth'
import { useBranchStore } from '@/stores/branches'
import { branchDisplayName } from '@/utils/format'

const { t, locale } = useI18n()
const auth = useAuthStore()
const branchStore = useBranchStore()

const isAdmin = computed(() => auth.role === 'admin')

// ---- 1. Tenant-side module visibility (layer 2) -------------------------
const entitledFeatures = ref<string[]>([])
const moduleVisible = reactive<Record<string, boolean>>({})
const savingModules = ref(false)
const planLabel = ref('starter')
const subStatus = ref('active')
const expiresAt = ref<string | null>(null)

// ---- 1b. Business Issuer Profile (for PDFs & Qualified Invoices) --------
const savingIssuer = ref(false)
const issuerForm = reactive({
  postalCode: '',
  address: '',
  phone: '',
  invoiceNumber: '',
  representative: '',
  bankName: '',
  bankNameFurigana: '',
  branchName: '',
  branchNameFurigana: '',
  accountType: '普通',
  accountNumber: '',
  accountHolderFurigana: '',
  stampUrl: '',
})

async function loadOrgSettings() {
  if (!isAdmin.value) return
  try {
    const org = await fetchOrganization()
    entitledFeatures.value = org.entitledFeatures
    const hiddenSet = new Set(org.hiddenFeatures)
    for (const f of org.entitledFeatures) {
      moduleVisible[f] = !hiddenSet.has(f)
    }
    planLabel.value = org.plan
    subStatus.value = org.subscriptionStatus
    expiresAt.value = org.expiresAt
    issuerForm.postalCode = org.postalCode
    issuerForm.address = org.address
    issuerForm.phone = org.phone
    issuerForm.invoiceNumber = org.invoiceNumber
    issuerForm.representative = org.representative
    issuerForm.bankName = org.bankName
    issuerForm.bankNameFurigana = org.bankNameFurigana
    issuerForm.branchName = org.branchName
    issuerForm.branchNameFurigana = org.branchNameFurigana
    issuerForm.accountType = org.accountType || '普通'
    issuerForm.accountNumber = org.accountNumber
    issuerForm.accountHolderFurigana = org.accountHolderFurigana
    issuerForm.stampUrl = org.stampUrl
  } catch {
    // ignore
  }
}

async function onStampFile(file: File) {
  if (!file.type.startsWith('image/')) {
    ElMessage.error(t('settings.brandLogoNotImage'))
    return
  }
  const img = new Image()
  const url = URL.createObjectURL(file)
  img.onload = () => {
    const scale = Math.min(1, 200 / Math.max(img.width, img.height))
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(img.width * scale)
    canvas.height = Math.round(img.height * scale)
    canvas.getContext('2d')?.drawImage(img, 0, 0, canvas.width, canvas.height)
    issuerForm.stampUrl = canvas.toDataURL('image/png')
    URL.revokeObjectURL(url)
  }
  img.src = url
}

async function handleSaveIssuer() {
  savingIssuer.value = true
  try {
    await updateOrganization({ ...issuerForm })
    ElMessage.success(t('common.savedSuccess'))
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  } finally {
    savingIssuer.value = false
  }
}

async function handleSaveModules() {
  savingModules.value = true
  try {
    const hidden = entitledFeatures.value.filter((f) => !moduleVisible[f])
    await updateOrganization({ hiddenFeatures: hidden })
    await auth.loadMe()
    ElMessage.success(t('common.savedSuccess'))
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  } finally {
    savingModules.value = false
  }
}

// ---- 2. Per-branch bookkeeping form toggles & KPI targets ---------------
const selectedBranchId = ref('')
const savingBranchConfig = ref(false)
const branchCfg = reactive({
  enableMorningSplit: true,
  enableCashRegisterCount: true,
  enableTaxInvoice: true,
  enableReportNote: true,
  monthlyRevenueTarget: null as number | null,
  purchasingRatioAlertPct: null as number | null,
})

function syncBranchForm(branchId: string) {
  const b = branchStore.list.find((item) => item.id === branchId)
  if (!b) return
  branchCfg.enableMorningSplit = b.enableMorningSplit
  branchCfg.enableCashRegisterCount = b.enableCashRegisterCount
  branchCfg.enableTaxInvoice = b.enableTaxInvoice
  branchCfg.enableReportNote = b.enableReportNote
  branchCfg.monthlyRevenueTarget = b.monthlyRevenueTarget
  branchCfg.purchasingRatioAlertPct = b.purchasingRatioAlertPct
}

watch(selectedBranchId, syncBranchForm)

async function handleSaveBranchConfig() {
  if (!selectedBranchId.value) return
  savingBranchConfig.value = true
  try {
    const updated = await updateBranchConfig(selectedBranchId.value, {
      enableMorningSplit: branchCfg.enableMorningSplit,
      enableCashRegisterCount: branchCfg.enableCashRegisterCount,
      enableTaxInvoice: branchCfg.enableTaxInvoice,
      enableReportNote: branchCfg.enableReportNote,
      monthlyRevenueTarget: branchCfg.monthlyRevenueTarget,
      purchasingRatioAlertPct: branchCfg.purchasingRatioAlertPct,
    })
    const idx = branchStore.list.findIndex((b) => b.id === updated.id)
    if (idx !== -1) branchStore.list[idx] = updated
    ElMessage.success(t('common.savedSuccess'))
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  } finally {
    savingBranchConfig.value = false
  }
}

// ---- 3. Full Tenant Export & Audit Logs ---------------------------------
const exportingZip = ref(false)
const auditDrawerOpen = ref(false)
const auditLoading = ref(false)
const auditLogs = ref<AuditLogEntry[]>([])

async function handleFullExport() {
  exportingZip.value = true
  try {
    await downloadTenantFullExportZip()
    ElMessage.success(t('settingsV2.exportSuccess'))
  } catch (err) {
    ElMessage.error(apiErrorText(err))
  } finally {
    exportingZip.value = false
  }
}

async function openAuditLogs() {
  auditDrawerOpen.value = true
  auditLoading.value = true
  try {
    auditLogs.value = await fetchAuditLogs()
  } catch (err) {
    ElMessage.error(apiErrorText(err))
  } finally {
    auditLoading.value = false
  }
}

onMounted(async () => {
  if (!isAdmin.value) return
  await branchStore.ensureLoaded()
  if (branchStore.list.length) {
    selectedBranchId.value = branchStore.list[0]!.id
    syncBranchForm(selectedBranchId.value)
  }
  await loadOrgSettings()
})
</script>

<template>
  <template v-if="isAdmin">
    <div class="card">
      <div class="panel-head">
        <div>
          <h3>{{ t('settingsV2.modulesTitle') }}</h3>
          <p class="section-hint">{{ t('settingsV2.modulesHint') }}</p>
        </div>
        <div class="plan-meta">
          <el-tag size="small" effect="plain">{{ planLabel }}</el-tag>
          <el-tag size="small" :type="subStatus === 'readonly_expired' ? 'danger' : 'success'" round>
            {{ t(`settingsV2.subStatus.${subStatus}`) }}
          </el-tag>
          <span v-if="expiresAt" class="exp-date">{{ t('settingsV2.expiresAt', { date: expiresAt }) }}</span>
        </div>
      </div>
      <div class="module-grid">
        <label v-for="f in entitledFeatures" :key="f" class="module-item">
          <span>{{ t(`featureUnavailable.modules.${f}`) }}</span>
          <el-switch v-model="moduleVisible[f]" :disabled="auth.isReadOnly" />
        </label>
      </div>
      <el-alert
        v-if="entitledFeatures.includes('attendance') && entitledFeatures.includes('wages') && !moduleVisible.attendance && moduleVisible.wages"
        type="warning"
        :closable="false"
        show-icon
        style="margin-top: 12px"
      >
        {{ t('settingsV2.attendanceOffWagesWarning') }}
      </el-alert>
      <div class="panel-actions">
        <el-button type="primary" :loading="savingModules" :disabled="auth.isReadOnly" @click="handleSaveModules">
          {{ t('common.save') }}
        </el-button>
      </div>
    </div>

    <div class="card">
      <h3>{{ t('settingsV2.branchConfigTitle') }}</h3>
      <p class="section-hint">{{ t('settingsV2.branchConfigHint') }}</p>
      <el-select v-model="selectedBranchId" style="width: 220px; margin-bottom: 14px">
        <el-option v-for="b in branchStore.list" :key="b.id" :value="b.id" :label="branchDisplayName(b, locale)" />
      </el-select>

      <div class="toggle-grid">
        <label class="toggle-row">
          <span>{{ t('settingsV2.enableMorningSplit') }}</span>
          <el-switch v-model="branchCfg.enableMorningSplit" :disabled="auth.isReadOnly" />
        </label>
        <label class="toggle-row">
          <span>{{ t('settingsV2.enableCashRegisterCount') }}</span>
          <el-switch v-model="branchCfg.enableCashRegisterCount" :disabled="auth.isReadOnly" />
        </label>
        <label class="toggle-row">
          <span>{{ t('settingsV2.enableReportNote') }}</span>
          <el-switch v-model="branchCfg.enableReportNote" :disabled="auth.isReadOnly" />
        </label>
      </div>

      <div class="target-grid">
        <div>
          <label class="field-lbl">{{ t('settingsV2.monthlyRevenueTarget') }}</label>
          <MoneyInput v-model="branchCfg.monthlyRevenueTarget" :disabled="auth.isReadOnly" />
        </div>
        <div>
          <label class="field-lbl">{{ t('settingsV2.purchasingAlertPct') }}</label>
          <el-input-number
            v-model="branchCfg.purchasingRatioAlertPct"
            :min="1"
            :max="100"
            :precision="1"
            :step="1"
            :disabled="auth.isReadOnly"
            style="width: 100%"
          />
        </div>
      </div>

      <div class="panel-actions">
        <el-button type="primary" :loading="savingBranchConfig" :disabled="auth.isReadOnly" @click="handleSaveBranchConfig">
          {{ t('common.save') }}
        </el-button>
      </div>
    </div>

    <div class="card">
      <h3>{{ t('settingsV2.issuerTitle') }}</h3>
      <p class="section-hint">{{ t('settingsV2.issuerHint') }}</p>
      <div class="target-grid">
        <div>
          <label class="field-lbl">{{ t('settingsV2.postalCode') }}</label>
          <el-input v-model="issuerForm.postalCode" placeholder="542-0085" :disabled="auth.isReadOnly" />
        </div>
        <div>
          <label class="field-lbl">{{ t('settingsV2.phone') }}</label>
          <el-input v-model="issuerForm.phone" placeholder="06-6211-xxxx" :disabled="auth.isReadOnly" />
        </div>
      </div>
      <div style="margin-top: 10px">
        <label class="field-lbl">{{ t('settingsV2.address') }}</label>
        <el-input v-model="issuerForm.address" placeholder="大阪府大阪市中央区心斎橋筋1-2-3" :disabled="auth.isReadOnly" />
      </div>
      <div class="target-grid">
        <div v-if="auth.hasFeature('tax')">
          <label class="field-lbl">{{ t('settingsV2.issuerInvoiceNumber') }}</label>
          <el-input v-model="issuerForm.invoiceNumber" placeholder="T1234567890123" maxlength="14" :disabled="auth.isReadOnly" />
        </div>
        <div>
          <label class="field-lbl">{{ t('settingsV2.representative') }}</label>
          <el-input v-model="issuerForm.representative" :disabled="auth.isReadOnly" />
        </div>
      </div>
      <div class="target-grid">
        <div>
          <label class="field-lbl">{{ t('suppliers.bankName') }}</label>
          <el-input v-model="issuerForm.bankName" :disabled="auth.isReadOnly" />
        </div>
        <div>
          <label class="field-lbl">{{ t('suppliers.bankNameFurigana') }}</label>
          <el-input v-model="issuerForm.bankNameFurigana" :disabled="auth.isReadOnly" />
        </div>
      </div>
      <div class="target-grid">
        <div>
          <label class="field-lbl">{{ t('suppliers.branchName') }}</label>
          <el-input v-model="issuerForm.branchName" :disabled="auth.isReadOnly" />
        </div>
        <div>
          <label class="field-lbl">{{ t('suppliers.branchNameFurigana') }}</label>
          <el-input v-model="issuerForm.branchNameFurigana" :disabled="auth.isReadOnly" />
        </div>
      </div>
      <div class="target-grid">
        <div>
          <label class="field-lbl">{{ t('suppliers.accountType') }} / {{ t('suppliers.accountNumber') }}</label>
          <div style="display: flex; gap: 6px">
            <el-select v-model="issuerForm.accountType" style="width: 96px" :disabled="auth.isReadOnly">
              <el-option value="普通" label="普通" />
              <el-option value="当座" label="当座" />
              <el-option value="貯蓄" label="貯蓄" />
            </el-select>
            <el-input v-model="issuerForm.accountNumber" :disabled="auth.isReadOnly" />
          </div>
        </div>
        <div>
          <label class="field-lbl">{{ t('suppliers.accountHolderFurigana') }}</label>
          <el-input v-model="issuerForm.accountHolderFurigana" :disabled="auth.isReadOnly" />
        </div>
      </div>
      <div style="display: flex; align-items: center; gap: 12px; margin-top: 12px">
        <img v-if="issuerForm.stampUrl" :src="issuerForm.stampUrl" alt="" style="width: 48px; height: 48px; object-fit: contain; border: 1px solid var(--border); border-radius: 4px" />
        <el-upload
          :auto-upload="false"
          :show-file-list="false"
          accept="image/*"
          :disabled="auth.isReadOnly"
          :on-change="(f: { raw?: File }) => f.raw && onStampFile(f.raw)"
        >
          <el-button size="small" :icon="Upload" :disabled="auth.isReadOnly">{{ t('settingsV2.uploadStamp') }}</el-button>
        </el-upload>
        <el-button v-if="issuerForm.stampUrl && !auth.isReadOnly" size="small" text type="danger" @click="issuerForm.stampUrl = ''">
          {{ t('settings.brandLogoRemove') }}
        </el-button>
      </div>
      <div class="panel-actions">
        <el-button type="primary" :loading="savingIssuer" :disabled="auth.isReadOnly" @click="handleSaveIssuer">
          {{ t('common.save') }}
        </el-button>
      </div>
    </div>

    <div class="card">
      <h3>{{ t('settingsV2.dataTrustTitle') }}</h3>
      <p class="section-hint">{{ t('settingsV2.dataTrustHint') }}</p>
      <div class="trust-actions">
        <el-button :icon="Download" :loading="exportingZip" @click="handleFullExport">
          {{ t('settingsV2.exportAllZip') }}
        </el-button>
        <el-button :icon="Tickets" @click="openAuditLogs">
          {{ t('settingsV2.viewAuditLogs') }}
        </el-button>
      </div>
    </div>

    <el-drawer
      v-model="auditDrawerOpen"
      :title="t('settingsV2.auditLogsTitle')"
      size="min(620px, 95vw)"
    >
      <el-table v-loading="auditLoading" :data="auditLogs" size="small" :empty-text="t('monthlyAnalysis.noData')">
        <el-table-column :label="t('settingsV2.auditTime')" width="150">
          <template #default="{ row }">{{ row.created_at.slice(0, 16).replace('T', ' ') }}</template>
        </el-table-column>
        <el-table-column prop="actor" :label="t('settingsV2.auditActor')" width="110" />
        <el-table-column prop="action" :label="t('settingsV2.auditAction')" width="150" />
        <el-table-column prop="summary" :label="t('settingsV2.auditSummary')" min-width="180" />
      </el-table>
    </el-drawer>
  </template>
</template>

<style scoped>
.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.plan-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.exp-date {
  font-size: 12px;
  color: var(--text-tertiary);
}

.module-grid,
.toggle-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 8px 14px;
  margin-top: 10px;
}

.module-item,
.toggle-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
}

.target-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px 16px;
  margin-top: 14px;
}

.field-lbl {
  display: block;
  font-size: 12px;
  color: var(--text-secondary);
  margin-bottom: 6px;
}

.panel-actions {
  margin-top: 14px;
}

.trust-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
</style>
