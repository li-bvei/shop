<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Check, Close } from '@element-plus/icons-vue'
import { ApiError } from '@/api/http'
import {
  approvePlatformRegistration,
  fetchPlatformRegistrations,
  rejectPlatformRegistration,
  type PlatformOrg,
  type PlatformRegistration,
  type RegistrationStatus,
} from '@/api/platform'
import { useDelayedLoading } from '@/composables/useDelayedLoading'

const emit = defineEmits<{
  approved: [org: PlatformOrg]
  pendingCountChange: [count: number]
}>()

const { t, locale } = useI18n()
const { loading, run } = useDelayedLoading()

const ALL_FEATURES = [
  'products',
  'inventory',
  'purchasing',
  'suppliers',
  'billing',
  'scheduling',
  'wages',
  'promotions',
] as const

const statusFilter = ref<RegistrationStatus | 'all'>('pending')
const items = ref<PlatformRegistration[]>([])
const pendingCount = ref(0)

const approveDialogVisible = ref(false)
const approving = ref(false)
const activeReq = ref<PlatformRegistration | null>(null)
const approveForm = reactive({
  nameZh: '',
  nameJa: '',
  branchNameZh: '',
  branchNameJa: '',
  plan: 'starter',
  subscriptionStatus: 'trial',
  expiresAt: '',
  reviewNote: '',
  features: {} as Record<string, boolean>,
})

function resetApproveFeatures(requested?: Record<string, boolean>) {
  for (const key of ALL_FEATURES) {
    approveForm.features[key] = requested && key in requested ? Boolean(requested[key]) : true
  }
}

async function load() {
  await run(async () => {
    const res = await fetchPlatformRegistrations(statusFilter.value)
    items.value = res.results
    pendingCount.value = res.pendingCount
    emit('pendingCountChange', res.pendingCount)
  })
}

function handleFilterChange() {
  load()
}

function displayStoreName(r: PlatformRegistration) {
  const primary = locale.value === 'ja' ? r.storeNameJa : r.storeNameZh
  const alt = locale.value === 'ja' ? r.storeNameZh : r.storeNameJa
  return alt && alt !== primary ? `${primary}（${alt}）` : primary
}

function displayBranchName(r: PlatformRegistration) {
  const name = locale.value === 'ja' ? r.branchNameJa : r.branchNameZh
  return name || t('platformRegistrations.defaultBranchLabel')
}

function formatDateTime(iso: string | null) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function statusTagType(status: RegistrationStatus) {
  if (status === 'approved') return 'success'
  if (status === 'rejected') return 'danger'
  return 'warning'
}

function openApprove(req: PlatformRegistration) {
  activeReq.value = req
  approveForm.nameZh = req.storeNameZh
  approveForm.nameJa = req.storeNameJa
  approveForm.branchNameZh = req.branchNameZh || `${req.storeNameZh} 本店`
  approveForm.branchNameJa = req.branchNameJa || `${req.storeNameJa} 本店`
  approveForm.plan = 'starter'
  approveForm.subscriptionStatus = 'trial'
  const trialEnd = new Date(Date.now() + 30 * 24 * 60 * 60 * 1000)
  approveForm.expiresAt = trialEnd.toISOString().slice(0, 10)
  approveForm.reviewNote = ''
  resetApproveFeatures(req.requestedFeatures)
  approveDialogVisible.value = true
}

async function handleConfirmApprove() {
  if (!activeReq.value) return
  approving.value = true
  try {
    const { organization } = await approvePlatformRegistration(activeReq.value.id, {
      nameZh: approveForm.nameZh.trim(),
      nameJa: approveForm.nameJa.trim(),
      branchNameZh: approveForm.branchNameZh.trim(),
      branchNameJa: approveForm.branchNameJa.trim(),
      plan: approveForm.plan,
      subscriptionStatus: approveForm.subscriptionStatus,
      expiresAt: approveForm.expiresAt || null,
      features: { ...approveForm.features },
      reviewNote: approveForm.reviewNote.trim(),
    })
    ElMessage.success(t('platformRegistrations.approvedSuccess'))
    approveDialogVisible.value = false
    emit('approved', organization)
    await load()
  } catch (err) {
    if (err instanceof ApiError) {
      ElMessage.error(err.displayMessages().join(' / ') || t('common.saveFailed'))
    } else {
      ElMessage.error(t('common.saveFailed'))
    }
  } finally {
    approving.value = false
  }
}

async function handleReject(req: PlatformRegistration) {
  try {
    const { value } = await ElMessageBox.prompt(
      t('platformRegistrations.rejectPrompt', { store: displayStoreName(req) }),
      t('platformRegistrations.rejectTitle'),
      {
        confirmButtonText: t('platformRegistrations.reject'),
        cancelButtonText: t('common.cancel'),
        inputPlaceholder: t('platformRegistrations.rejectNotePlaceholder'),
      },
    )
    await rejectPlatformRegistration(req.id, (value || '').trim())
    ElMessage.success(t('platformRegistrations.rejectedSuccess'))
    await load()
  } catch (err) {
    if (err instanceof ApiError) {
      ElMessage.error(err.displayMessages().join(' / ') || t('common.saveFailed'))
    }
  }
}

onMounted(load)
</script>

<template>
  <div class="registrations-panel" v-loading="loading">
    <div class="filter-bar">
      <el-radio-group v-model="statusFilter" @change="handleFilterChange">
        <el-radio-button value="pending">
          {{ t('platformRegistrations.status.pending') }}
          <span v-if="pendingCount > 0" class="count-pill">{{ pendingCount }}</span>
        </el-radio-button>
        <el-radio-button value="approved">{{ t('platformRegistrations.status.approved') }}</el-radio-button>
        <el-radio-button value="rejected">{{ t('platformRegistrations.status.rejected') }}</el-radio-button>
        <el-radio-button value="all">{{ t('platformRegistrations.status.all') }}</el-radio-button>
      </el-radio-group>
    </div>

    <div v-if="items.length === 0 && !loading" class="card empty-card">
      {{ t('platformRegistrations.empty') }}
    </div>

    <div v-for="req in items" :key="req.id" class="card reg-card">
      <div class="reg-head">
        <div class="reg-title-wrap">
          <span class="reg-store">{{ displayStoreName(req) }}</span>
          <el-tag size="small" effect="plain">
            {{ t(`register.businessTypes.${req.businessType || 'other'}`) }}
          </el-tag>
          <el-tag size="small" :type="statusTagType(req.status)" round>
            {{ t(`platformRegistrations.status.${req.status}`) }}
          </el-tag>
        </div>
        <span class="reg-time">{{ formatDateTime(req.createdAt) }}</span>
      </div>

      <div class="reg-grid">
        <div class="reg-field">
          <span class="reg-label">{{ t('register.requestedAccount') }}</span>
          <span class="reg-val mono">{{ req.requestedAccount }}</span>
        </div>
        <div class="reg-field">
          <span class="reg-label">{{ t('register.firstBranch') }}</span>
          <span class="reg-val">{{ displayBranchName(req) }}</span>
        </div>
        <div class="reg-field">
          <span class="reg-label">{{ t('register.contactName') }}</span>
          <span class="reg-val">{{ req.contactName }}</span>
        </div>
        <div class="reg-field">
          <span class="reg-label">{{ t('platformRegistrations.contactInfo') }}</span>
          <span class="reg-val">
            {{ [req.contactPhone, req.contactEmail].filter(Boolean).join(' / ') || '—' }}
          </span>
        </div>
      </div>

      <p v-if="req.note" class="reg-note">{{ req.note }}</p>

      <div v-if="req.status !== 'pending'" class="reg-review-meta">
        <span>
          {{ t('platformRegistrations.reviewedMeta', { by: req.reviewedBy || '—', at: formatDateTime(req.reviewedAt) }) }}
        </span>
        <span v-if="req.organizationCode" class="mono">· {{ req.organizationCode }}</span>
        <span v-if="req.reviewNote">· {{ req.reviewNote }}</span>
      </div>

      <div v-if="req.status === 'pending'" class="reg-actions">
        <el-button type="primary" size="small" :icon="Check" @click="openApprove(req)">
          {{ t('platformRegistrations.approve') }}
        </el-button>
        <el-button type="danger" plain size="small" :icon="Close" @click="handleReject(req)">
          {{ t('platformRegistrations.reject') }}
        </el-button>
      </div>
    </div>

    <el-dialog
      v-model="approveDialogVisible"
      :title="t('platformRegistrations.approveDialogTitle')"
      width="500px"
      destroy-on-close
    >
      <p class="dialog-hint">{{ t('platformRegistrations.approveDialogHint') }}</p>
      <el-form label-position="top">
        <div class="dialog-row-2">
          <el-form-item :label="t('platformFeatures.renameOrgZhPlaceholder')">
            <el-input v-model="approveForm.nameZh" />
          </el-form-item>
          <el-form-item :label="t('platformFeatures.renameOrgJaPlaceholder')">
            <el-input v-model="approveForm.nameJa" />
          </el-form-item>
        </div>
        <div class="dialog-row-2">
          <el-form-item :label="t('platformFeatures.newBranchNameZh')">
            <el-input v-model="approveForm.branchNameZh" />
          </el-form-item>
          <el-form-item :label="t('platformFeatures.newBranchNameJa')">
            <el-input v-model="approveForm.branchNameJa" />
          </el-form-item>
        </div>
        <div class="dialog-row-2">
          <el-form-item :label="t('platformRegistrations.planLabel')">
            <el-select v-model="approveForm.plan" style="width: 100%">
              <el-option value="starter" label="Starter" />
              <el-option value="growth" label="Growth" />
              <el-option value="multi_store" label="Multi-store" />
              <el-option value="custom" label="Custom" />
            </el-select>
          </el-form-item>
          <el-form-item :label="t('platformRegistrations.expiresAtLabel')">
            <el-date-picker
              v-model="approveForm.expiresAt"
              type="date"
              value-format="YYYY-MM-DD"
              clearable
              style="width: 100%"
            />
          </el-form-item>
        </div>
        <el-form-item :label="t('platformRegistrations.enableModules')">
          <div class="module-grid">
            <label v-for="key in ALL_FEATURES" :key="key" class="module-item">
              <span>{{ t(`featureUnavailable.modules.${key}`) }}</span>
              <el-switch v-model="approveForm.features[key]" />
            </label>
          </div>
        </el-form-item>
        <el-form-item :label="t('platformRegistrations.reviewNote')">
          <el-input v-model="approveForm.reviewNote" :placeholder="t('platformRegistrations.reviewNotePlaceholder')" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="approveDialogVisible = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="approving" @click="handleConfirmApprove">
          {{ t('platformRegistrations.confirmApprove') }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.filter-bar {
  margin-bottom: 14px;
}

.count-pill {
  display: inline-block;
  margin-left: 4px;
  padding: 0 6px;
  border-radius: 10px;
  font-size: 11px;
  background: var(--el-color-danger);
  color: #fff;
  line-height: 16px;
}

.empty-card {
  text-align: center;
  color: var(--text-tertiary);
  font-size: 13px;
  padding: 28px 16px;
}

.reg-card {
  margin-bottom: 12px;
}

.reg-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.reg-title-wrap {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.reg-store {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
}

.reg-time {
  font-size: 12px;
  color: var(--text-tertiary);
}

.reg-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 8px 16px;
}

.reg-field {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.reg-label {
  font-size: 11.5px;
  color: var(--text-tertiary);
}

.reg-val {
  font-size: 13px;
  color: var(--text-primary);
  word-break: break-word;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.reg-note {
  margin: 10px 0 0;
  padding: 8px 10px;
  background: var(--bg);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  color: var(--text-secondary);
  white-space: pre-wrap;
}

.reg-review-meta {
  margin-top: 10px;
  font-size: 12px;
  color: var(--text-tertiary);
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.reg-actions {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--border);
  display: flex;
  gap: 8px;
}

.dialog-hint {
  font-size: 12.5px;
  color: var(--text-secondary);
  margin: 0 0 14px;
}

.dialog-row-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 12px;
}

.module-grid {
  width: 100%;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px 14px;
}

.module-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
}

@media (max-width: 560px) {
  .dialog-row-2,
  .module-grid {
    grid-template-columns: 1fr;
  }
}
</style>
