<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage, ElMessageBox } from 'element-plus'
import { CopyDocument, Delete, Edit, Plus } from '@element-plus/icons-vue'
import { apiErrorText } from '@/api/http'
import {
  copyPreviousMonthlyExpenses,
  createMonthlyExpense,
  deleteMonthlyExpense,
  fetchMonthlyExpenses,
  updateMonthlyExpense,
  type MonthlyExpense,
} from '@/api/monthlyExpenses'
import MoneyInput from '@/components/MoneyInput.vue'
import { useAuthStore } from '@/stores/auth'
import { useBranchStore } from '@/stores/branches'
import { EXPENSE_CATEGORIES, TAX_RATES, type ExpenseCategory, type TaxRate } from '@/utils/accounting'
import { branchDisplayName, formatCurrency } from '@/utils/format'

const props = defineProps<{
  modelValue: boolean
  month: string
  branchId: string
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  changed: []
}>()

const { t, locale } = useI18n()
const auth = useAuthStore()
const branchStore = useBranchStore()
const isAdmin = computed(() => auth.role === 'admin')
const showTax = computed(() => auth.hasFeature('tax'))

const loading = ref(false)
const copying = ref(false)
const items = ref<MonthlyExpense[]>([])
const totalAmount = computed(() => items.value.reduce((sum, r) => sum + r.amount, 0))

const dialogVisible = ref(false)
const submitting = ref(false)
const editingId = ref<string | null>(null)
const form = reactive<{
  branchId: string
  category: ExpenseCategory
  name: string
  amount: number | null
  taxRate: TaxRate
  isRecurring: boolean
  note: string
}>({
  branchId: '',
  category: 'rent',
  name: '',
  amount: null,
  taxRate: '',
  isRecurring: true,
  note: '',
})

function branchLabel(id: string) {
  return branchDisplayName(branchStore.list.find((b) => b.id === id), locale.value, id)
}

async function load() {
  if (!props.modelValue) return
  loading.value = true
  try {
    items.value = await fetchMonthlyExpenses({
      month: props.month,
      branchId: isAdmin.value ? (props.branchId || undefined) : (auth.branchId ?? undefined),
    })
  } catch (err) {
    ElMessage.error(apiErrorText(err))
  } finally {
    loading.value = false
  }
}

watch(() => [props.modelValue, props.month, props.branchId], () => {
  if (props.modelValue) load()
})

function openAdd() {
  editingId.value = null
  form.branchId = props.branchId || (isAdmin.value ? (branchStore.list[0]?.id ?? '') : (auth.branchId ?? ''))
  form.category = 'rent'
  form.name = ''
  form.amount = null
  form.taxRate = ''
  form.isRecurring = true
  form.note = ''
  dialogVisible.value = true
}

function openEdit(row: MonthlyExpense) {
  editingId.value = row.id
  form.branchId = row.branchId
  form.category = row.category
  form.name = row.name
  form.amount = row.amount
  form.taxRate = row.taxRate
  form.isRecurring = row.isRecurring
  form.note = row.note
  dialogVisible.value = true
}

async function handleSave() {
  if (!form.name.trim()) {
    ElMessage.warning(t('monthlyExpenses.validateName'))
    return
  }
  if (form.amount === null || form.amount < 0) {
    ElMessage.warning(t('monthlyExpenses.validateAmount'))
    return
  }
  if (isAdmin.value && !editingId.value && !form.branchId) {
    ElMessage.warning(t('monthlyExpenses.validateBranch'))
    return
  }
  submitting.value = true
  try {
    if (editingId.value) {
      await updateMonthlyExpense(editingId.value, {
        category: form.category,
        name: form.name.trim(),
        amount: form.amount,
        taxRate: form.taxRate,
        isRecurring: form.isRecurring,
        note: form.note.trim(),
      })
    } else {
      await createMonthlyExpense({
        branchId: isAdmin.value ? form.branchId : undefined,
        month: props.month,
        category: form.category,
        name: form.name.trim(),
        amount: form.amount,
        taxRate: form.taxRate,
        isRecurring: form.isRecurring,
        note: form.note.trim(),
      })
    }
    ElMessage.success(t('common.savedSuccess'))
    dialogVisible.value = false
    await load()
    emit('changed')
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  } finally {
    submitting.value = false
  }
}

async function handleDelete(row: MonthlyExpense) {
  try {
    await ElMessageBox.confirm(
      t('monthlyExpenses.deleteConfirm', { name: row.name }),
      t('common.confirm'),
      { type: 'warning', confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel') },
    )
  } catch {
    return
  }
  try {
    await deleteMonthlyExpense(row.id)
    ElMessage.success(t('common.deletedSuccess'))
    await load()
    emit('changed')
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.deleteFailed'))
  }
}

async function handleCopyPrevious() {
  copying.value = true
  try {
    const count = await copyPreviousMonthlyExpenses(
      props.month,
      isAdmin.value ? (props.branchId || undefined) : undefined,
    )
    if (count > 0) {
      ElMessage.success(t('monthlyExpenses.copiedSuccess', { n: count }))
      await load()
      emit('changed')
    } else {
      ElMessage.info(t('monthlyExpenses.copiedNone'))
    }
  } catch (err) {
    ElMessage.error(apiErrorText(err))
  } finally {
    copying.value = false
  }
}
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    :title="`${t('monthlyExpenses.title')}（${month}）`"
    size="min(540px, 95vw)"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-loading="loading" class="drawer-body">
      <div class="drawer-toolbar">
        <div class="total-badge">
          <span>{{ t('monthlyExpenses.total') }}</span>
          <strong>{{ formatCurrency(totalAmount) }}</strong>
        </div>
        <div class="toolbar-btns">
          <el-button size="small" :icon="CopyDocument" :loading="copying" @click="handleCopyPrevious">
            {{ t('monthlyExpenses.copyPrevious') }}
          </el-button>
          <el-button size="small" type="primary" :icon="Plus" @click="openAdd">
            {{ t('monthlyExpenses.add') }}
          </el-button>
        </div>
      </div>
      <p class="drawer-hint">{{ t('monthlyExpenses.hint') }}</p>

      <div v-if="!items.length && !loading" class="empty-box">{{ t('monthlyExpenses.empty') }}</div>

      <div v-for="row in items" :key="row.id" class="expense-item">
        <div class="item-main">
          <div class="item-top">
            <el-tag size="small" effect="plain">{{ t(`accounting.categories.${row.category}`) }}</el-tag>
            <span class="item-name">{{ row.name }}</span>
            <el-tag v-if="row.isRecurring" size="small" type="success" round>{{ t('monthlyExpenses.recurring') }}</el-tag>
            <el-tag v-if="showTax && row.taxRate" size="small" type="info">{{ t(`accounting.taxRates.${row.taxRate}`) }}</el-tag>
          </div>
          <div class="item-meta">
            <span v-if="isAdmin && !branchId">{{ branchLabel(row.branchId) }} · </span>
            <span>{{ row.note || '—' }}</span>
          </div>
        </div>
        <div class="item-right">
          <span class="item-amount">{{ formatCurrency(row.amount) }}</span>
          <el-button circle text size="small" :icon="Edit" @click="openEdit(row)" />
          <el-button circle text size="small" :icon="Delete" @click="handleDelete(row)" />
        </div>
      </div>
    </div>

    <el-dialog
      v-model="dialogVisible"
      :title="editingId ? t('monthlyExpenses.edit') : t('monthlyExpenses.add')"
      width="440px"
      append-to-body
    >
      <el-form label-position="top">
        <el-form-item v-if="isAdmin && !editingId" :label="t('monthlyAnalysis.branch')">
          <el-select v-model="form.branchId" style="width: 100%">
            <el-option v-for="b in branchStore.list" :key="b.id" :value="b.id" :label="branchDisplayName(b, locale)" />
          </el-select>
        </el-form-item>
        <div :class="showTax ? 'row-2' : undefined">
          <el-form-item :label="t('monthlyExpenses.category')">
            <el-select v-model="form.category" style="width: 100%">
              <el-option
                v-for="cat in EXPENSE_CATEGORIES"
                :key="cat"
                :value="cat"
                :label="t(`accounting.categories.${cat}`)"
              />
            </el-select>
          </el-form-item>
          <el-form-item v-if="showTax" :label="t('accounting.taxRate')">
            <el-select v-model="form.taxRate" clearable :placeholder="t('accounting.taxRateOptional')" style="width: 100%">
              <el-option
                v-for="rate in TAX_RATES"
                :key="rate"
                :value="rate"
                :label="t(`accounting.taxRates.${rate}`)"
              />
            </el-select>
          </el-form-item>
        </div>
        <el-form-item :label="t('monthlyExpenses.name')">
          <el-input v-model="form.name" :placeholder="t('monthlyExpenses.namePlaceholder')" />
        </el-form-item>
        <el-form-item :label="t('monthlyExpenses.amount')">
          <MoneyInput v-model="form.amount" />
        </el-form-item>
        <el-form-item>
          <el-checkbox v-model="form.isRecurring">{{ t('monthlyExpenses.recurringLabel') }}</el-checkbox>
        </el-form-item>
        <el-form-item :label="t('monthlyExpenses.note')">
          <el-input v-model="form.note" :placeholder="t('monthlyExpenses.notePlaceholder')" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="submitting" @click="handleSave">{{ t('common.confirm') }}</el-button>
      </template>
    </el-dialog>
  </el-drawer>
</template>

<style scoped>
.drawer-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 8px;
}

.total-badge {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 13px;
  color: var(--text-secondary);
}

.total-badge strong {
  font-size: 18px;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.toolbar-btns {
  display: flex;
  gap: 8px;
}

.drawer-hint {
  font-size: 12px;
  color: var(--text-tertiary);
  margin: 0 0 14px;
}

.empty-box {
  text-align: center;
  color: var(--text-tertiary);
  font-size: 13px;
  padding: 28px 12px;
  border: 1px dashed var(--border);
  border-radius: var(--radius-md);
}

.expense-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  margin-bottom: 8px;
}

.item-main {
  min-width: 0;
  flex: 1;
}

.item-top {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.item-name {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-primary);
}

.item-meta {
  margin-top: 4px;
  font-size: 12px;
  color: var(--text-tertiary);
}

.item-right {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.item-amount {
  font-size: 14px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  margin-right: 4px;
}

.row-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 12px;
}
</style>
