<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { fetchShifts, type ShiftRecord } from '@/api/scheduling'
import { useAuthStore } from '@/stores/auth'
import { currentMonthJst } from '@/utils/format'

const { t } = useI18n()
const auth = useAuthStore()

const shifts = ref<ShiftRecord[]>([])
const loading = ref(false)
// One month at a time, this month first: every shift ever used to be listed
// oldest first, so today's sat at the very bottom.
const month = ref(currentMonthJst())
const monthShifts = computed(() => shifts.value
  .filter((s) => s.workDate.startsWith(month.value))
  .sort((a, b) => a.workDate.localeCompare(b.workDate)))

function hhmm(value: string | null) {
  return value ? value.slice(0, 5) : '—'
}

async function load() {
  if (!auth.staffMemberId) return
  loading.value = true
  try {
    shifts.value = await fetchShifts({ employeeId: auth.staffMemberId })
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="my-shifts-view">
    <div class="card">
      <h3>{{ t('nav.myShifts') }}</h3>
      <p class="section-hint">{{ t('scheduling.myShiftsHint') }}</p>
      <el-date-picker v-model="month" type="month" value-format="YYYY-MM" :clearable="false" class="month-picker" />

      <el-table :data="monthShifts" v-loading="loading" :empty-text="t('scheduling.noShiftsThisMonth')">
        <el-table-column :label="t('scheduling.workDate')" prop="workDate" width="120" />
        <el-table-column :label="t('scheduling.plannedStart')" width="110">
          <template #default="{ row }">{{ hhmm(row.plannedStart) }}</template>
        </el-table-column>
        <el-table-column :label="t('scheduling.plannedEnd')" width="110">
          <template #default="{ row }">
            {{ row.crossesMidnight && row.plannedEnd ? t('scheduling.nextDayPrefix') : '' }}{{ hhmm(row.plannedEnd) }}
          </template>
        </el-table-column>
        <el-table-column :label="t('scheduling.plannedBreakMinutes')" width="120">
          <template #default="{ row }">{{ row.plannedBreakMinutes }}{{ t('common.minutes') }}</template>
        </el-table-column>
        <el-table-column :label="t('scheduling.position')" prop="position" min-width="120" />
        <el-table-column :label="t('common.note')" prop="note" min-width="160" />
      </el-table>
    </div>
  </div>
</template>

<style scoped>
.card h3 {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0 0 4px;
}

.section-hint {
  font-size: 12.5px;
  color: var(--text-tertiary);
  margin: 0 0 12px;
}

.month-picker {
  margin-bottom: 12px;
}
</style>
