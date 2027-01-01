<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Calendar, Clock, Download } from '@element-plus/icons-vue'
import { fetchShifts, type ShiftRecord } from '@/api/scheduling'
import { useAuthStore } from '@/stores/auth'
import { currentMonthJst, todayJst } from '@/utils/format'
import { formatHours, paidMinutes } from '@/utils/shiftTime'

const { t } = useI18n()
const auth = useAuthStore()

const shifts = ref<ShiftRecord[]>([])
const loading = ref(false)
const month = ref(currentMonthJst())
const today = todayJst()

const weekdayShort = computed(() => t('common.weekdayShort').split(','))

function hhmm(value: string | null) {
  return value ? value.slice(0, 5) : '—'
}

function shiftMinutes(s: ShiftRecord) {
  return paidMinutes({
    start: hhmm(s.plannedStart),
    end: hhmm(s.plannedEnd),
    breakMinutes: s.plannedBreakMinutes,
    crossesMidnight: s.crossesMidnight,
  })
}

function weekdayFor(dateStr: string) {
  const [y, m, d] = dateStr.split('-').map(Number)
  return weekdayShort.value[new Date(Date.UTC(y ?? 2026, (m ?? 1) - 1, d ?? 1)).getUTCDay()] ?? ''
}

const monthShifts = computed(() => shifts.value
  .filter((s) => s.workDate.startsWith(month.value))
  .sort((a, b) => a.workDate.localeCompare(b.workDate)))

const nextShift = computed(() => shifts.value
  .filter((s) => s.workDate >= today)
  .sort((a, b) => a.workDate.localeCompare(b.workDate))[0] ?? null)

const totalMonthMinutes = computed(() => monthShifts.value.reduce((acc, s) => acc + shiftMinutes(s), 0))

const shiftByDate = computed(() => {
  const map = new Map<string, ShiftRecord>()
  for (const s of monthShifts.value) map.set(s.workDate, s)
  return map
})

// Mon–Sun calendar grid cells
const calendarCells = computed(() => {
  const [yStr, mStr] = month.value.split('-')
  const y = Number(yStr) || 2026
  const m = Number(mStr) || 1
  const firstDow = new Date(Date.UTC(y, m - 1, 1)).getUTCDay()
  const mondayOffset = (firstDow + 6) % 7
  const daysInMonth = new Date(Date.UTC(y, m, 0)).getUTCDate()
  const cells: { key: string; day: number | null; date: string; shift: ShiftRecord | null }[] = []
  for (let i = 0; i < mondayOffset; i += 1) {
    cells.push({ key: `pad-${i}`, day: null, date: '', shift: null })
  }
  for (let d = 1; d <= daysInMonth; d += 1) {
    const dateStr = `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`
    cells.push({ key: dateStr, day: d, date: dateStr, shift: shiftByDate.value.get(dateStr) ?? null })
  }
  return cells
})

const mondayFirstHeaders = computed(() => {
  const w = weekdayShort.value
  return [w[1], w[2], w[3], w[4], w[5], w[6], w[0]]
})

function exportIcs() {
  const lines = [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//ShopAdmin//MyShifts//JP',
  ]
  for (const s of monthShifts.value) {
    const startCompact = `${s.workDate.replace(/-/g, '')}T${hhmm(s.plannedStart).replace(':', '')}00`
    let endDateStr = s.workDate
    if (s.crossesMidnight) {
      const [y, m, d] = s.workDate.split('-').map(Number)
      endDateStr = new Date(Date.UTC(y ?? 2026, (m ?? 1) - 1, (d ?? 1) + 1)).toISOString().slice(0, 10)
    }
    const endCompact = `${endDateStr.replace(/-/g, '')}T${hhmm(s.plannedEnd).replace(':', '')}00`
    lines.push(
      'BEGIN:VEVENT',
      `UID:shift-${s.id}@shop-admin`,
      `DTSTART;TZID=Asia/Tokyo:${startCompact}`,
      `DTEND;TZID=Asia/Tokyo:${endCompact}`,
      `SUMMARY:${t('nav.myShifts')} (${hhmm(s.plannedStart)}-${hhmm(s.plannedEnd)})`,
      `DESCRIPTION:${s.position || ''} ${s.note || ''}`.trim(),
      'END:VEVENT',
    )
  }
  lines.push('END:VCALENDAR')
  const blob = new Blob([lines.join('\r\n')], { type: 'text/calendar;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `shifts-${month.value}.ics`
  a.click()
  URL.revokeObjectURL(url)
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
  <div class="my-shifts-view" v-loading="loading">
    <!-- Next Shift Hero Banner -->
    <section class="next-hero" data-tour="next-shift">
      <div class="next-eyebrow">
        <el-icon><Clock /></el-icon>
        <span>{{ t('myShifts.nextShiftTitle') }}</span>
      </div>
      <template v-if="nextShift">
        <div class="next-main">
          <div class="next-date">
            {{ nextShift.workDate.slice(5).replace('-', '/') }}（{{ weekdayFor(nextShift.workDate) }}）
            <span v-if="nextShift.workDate === today" class="today-pill">{{ t('myShifts.todayTag') }}</span>
          </div>
          <div class="next-time">
            {{ hhmm(nextShift.plannedStart) }} – {{ nextShift.crossesMidnight ? t('scheduling.nextDayPrefix') : '' }}{{ hhmm(nextShift.plannedEnd) }}
          </div>
        </div>
        <div class="next-meta">
          <span>{{ formatHours(shiftMinutes(nextShift)) }}</span>
          <span v-if="nextShift.plannedBreakMinutes">· {{ t('scheduling.breakShort', { minutes: nextShift.plannedBreakMinutes }) }}</span>
          <span v-if="nextShift.position">· {{ nextShift.position }}</span>
        </div>
      </template>
      <div v-else class="next-empty">{{ t('myShifts.noUpcoming') }}</div>
    </section>

    <!-- Month Controls & Summary -->
    <div class="card">
      <div class="toolbar">
        <el-date-picker v-model="month" type="month" value-format="YYYY-MM" :clearable="false" style="width: 145px" />
        <div class="summary-pills">
          <span class="s-pill"><strong>{{ monthShifts.length }}</strong> {{ t('myShifts.daysUnit') }}</span>
          <span class="s-pill"><strong>{{ formatHours(totalMonthMinutes) }}</strong></span>
        </div>
        <el-button v-if="monthShifts.length" size="small" :icon="Download" @click="exportIcs">
          {{ t('myShifts.exportIcs') }}
        </el-button>
      </div>

      <!-- Visual Month Calendar -->
      <div class="cal-grid">
        <div v-for="(lbl, i) in mondayFirstHeaders" :key="i" class="cal-dow" :class="{ sat: i === 5, sun: i === 6 }">
          {{ lbl }}
        </div>
        <div
          v-for="cell in calendarCells"
          :key="cell.key"
          class="cal-cell"
          :class="{
            empty: cell.day === null,
            today: cell.date === today,
            working: !!cell.shift,
          }"
        >
          <template v-if="cell.day !== null">
            <span class="cal-day">{{ cell.day }}</span>
            <span v-if="cell.shift" class="cal-shift-badge">
              {{ hhmm(cell.shift.plannedStart) }}<br>{{ hhmm(cell.shift.plannedEnd) }}
            </span>
            <span v-else class="cal-off">{{ t('scheduling.cellOff') }}</span>
          </template>
        </div>
      </div>

      <!-- Clean Chronological Shift Cards -->
      <div class="shift-list-head">
        <el-icon><Calendar /></el-icon>
        <span>{{ t('myShifts.listTitle') }}</span>
      </div>
      <div v-if="monthShifts.length" class="shift-cards">
        <div
          v-for="s in monthShifts"
          :key="s.id"
          class="shift-card"
          :class="{ 'is-today': s.workDate === today, 'is-past': s.workDate < today }"
        >
          <div class="sc-date">
            <strong>{{ s.workDate.slice(5).replace('-', '/') }}</strong>
            <span>{{ weekdayFor(s.workDate) }}</span>
          </div>
          <div class="sc-body">
            <div class="sc-time">
              {{ hhmm(s.plannedStart) }} – {{ s.crossesMidnight ? t('scheduling.nextDayPrefix') : '' }}{{ hhmm(s.plannedEnd) }}
            </div>
            <div class="sc-meta">
              <span>{{ formatHours(shiftMinutes(s)) }}</span>
              <span v-if="s.plannedBreakMinutes">· {{ t('scheduling.breakShort', { minutes: s.plannedBreakMinutes }) }}</span>
              <span v-if="s.position">· {{ s.position }}</span>
              <span v-if="s.note">· {{ s.note }}</span>
            </div>
          </div>
        </div>
      </div>
      <el-empty v-else :image-size="56" :description="t('scheduling.noShiftsThisMonth')" />
    </div>
  </div>
</template>

<style scoped>
.my-shifts-view {
  display: flex;
  flex-direction: column;
  gap: 14px;
  max-width: 760px;
}

.next-hero {
  border-radius: 16px;
  padding: 20px 22px;
  background: linear-gradient(135deg, #0f172a 0%, #1e293b 65%, #1d4ed8 100%);
  color: #f8fafc;
}

.next-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  opacity: 0.78;
  margin-bottom: 8px;
}

.next-main {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.next-date {
  font-size: 18px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.today-pill {
  font-size: 11px;
  font-weight: 700;
  background: #34d399;
  color: #064e3b;
  padding: 2px 8px;
  border-radius: 999px;
}

.next-time {
  font-size: 26px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
}

.next-meta {
  margin-top: 6px;
  font-size: 12.5px;
  opacity: 0.8;
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.next-empty {
  font-size: 14px;
  opacity: 0.8;
}

.toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 14px;
}

.summary-pills {
  display: inline-flex;
  gap: 8px;
  margin-right: auto;
}

.s-pill {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 4px 12px;
  font-size: 12.5px;
  color: var(--text-secondary);
}

.s-pill strong {
  color: var(--text-primary);
}

.cal-grid {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 4px;
  margin-bottom: 18px;
}

.cal-dow {
  text-align: center;
  font-size: 11.5px;
  font-weight: 700;
  color: var(--text-secondary);
  padding: 4px 0;
}

.cal-dow.sat { color: #2563eb; }
.cal-dow.sun { color: #dc2626; }

.cal-cell {
  min-height: 58px;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 4px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: space-between;
  background: var(--surface);
}

.cal-cell.empty {
  border-color: transparent;
  background: transparent;
}

.cal-cell.today {
  border: 2px solid var(--accent);
}

.cal-cell.working {
  background: var(--accent-soft);
}

.cal-day {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--text-primary);
}

.cal-shift-badge {
  font-size: 10px;
  font-weight: 700;
  line-height: 1.15;
  text-align: center;
  color: var(--accent);
  font-variant-numeric: tabular-nums;
}

.cal-off {
  font-size: 10px;
  color: var(--text-tertiary);
}

.shift-list-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text-primary);
  margin-bottom: 10px;
}

.shift-cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.shift-card {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 10px 14px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--bg);
}

.shift-card.is-today {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.shift-card.is-past {
  opacity: 0.65;
}

.sc-date {
  width: 56px;
  text-align: center;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
}

.sc-date strong {
  font-size: 14px;
  font-variant-numeric: tabular-nums;
}

.sc-date span {
  font-size: 11.5px;
  color: var(--text-secondary);
}

.sc-time {
  font-size: 15px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  color: var(--text-primary);
}

.sc-meta {
  font-size: 12px;
  color: var(--text-secondary);
  margin-top: 2px;
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
}
</style>
