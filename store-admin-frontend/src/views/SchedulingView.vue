<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowLeft, ArrowRight, Delete, Edit, Printer, Download, Plus, Search, Clock } from '@element-plus/icons-vue'
import {
  fetchSchedulePeriods,
  createSchedulePeriod,
  publishSchedulePeriod,
  generateActualRecords,
  fetchShifts,
  createShift,
  updateShift,
  deleteShift,
  ShiftOverrideRequiredError,
  fetchAvailabilityRequests,
  fetchBranchScheduleSetting,
  updateBranchScheduleSetting,
  fetchShiftTemplates,
  createShiftTemplate,
  updateShiftTemplate,
  deleteShiftTemplate,
  SHIFT_TEMPLATE_COLORS,
  type SchedulePeriod,
  type ShiftRecord,
  type AvailabilityRequestRecord,
  type BranchScheduleSetting,
  type ShiftTemplate,
  type ShiftTemplateInput,
} from '@/api/scheduling'
import { fetchOrganization } from '@/api/accounts'
import { fetchStaffByBranch, type StaffMember } from '@/api/staff'
import { ApiError, apiErrorText } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import { useBranchStore } from '@/stores/branches'
import { branchDisplayName, currentMonthJst, formatMonthKanji, todayJst } from '@/utils/format'
import { reconcileScheduleSave, type ScheduleSaveOutcome } from '@/utils/scheduleSaveResults'
import { useDelayedLoading } from '@/composables/useDelayedLoading'
import { usePrintFit } from '@/composables/usePrintFit'
import { confirmDiscardChanges, useUnsavedChangesGuard } from '@/composables/useUnsavedChangesGuard'
import {
  ECO_THEME_B, buildApprovalStampBar, buildReportContinuationHeader, el,
  estimateUnshrunkHeightPx, renderOffscreenPagesToPdf,
} from '@/utils/pdfExport'
import { endsNextDay, formatHours, paidMinutes, shiftTimesError, type ShiftTimes } from '@/utils/shiftTime'

const { t, locale } = useI18n()
const auth = useAuthStore()
const branchStore = useBranchStore()
const isAdmin = computed(() => auth.role === 'admin')

const activeBranchId = ref(auth.branchId ?? '')
const activeTab = ref('grid')
const staffList = ref<StaffMember[]>([])

function branchLabel(id: string) {
  return branchDisplayName(branchStore.list.find((b) => b.id === id), locale.value, id)
}

function employeeName(id: string) {
  return staffList.value.find((s) => s.id === id)?.name ?? id
}

// Month and branch can change faster than the server answers. Each loader
// keeps a counter and drops an answer that is no longer the newest; a slow
// older one landing last used to show another month's (or store's) shifts.
let staffLoadSeq = 0
let gridLoadSeq = 0

async function loadStaff() {
  if (!activeBranchId.value) return
  const seq = ++staffLoadSeq
  const rows = await fetchStaffByBranch(activeBranchId.value)
  if (seq === staffLoadSeq) staffList.value = rows
}

async function handleGenerateActualRecords(period: SchedulePeriod) {
  const result = await generateActualRecords(period.id)
  ElMessage.success(t('scheduling.generateActualRecordsResult', { created: result.created, total: result.totalShifts }))
}

// ---- Monthly grid ----------------------------------------------------------
//
// Time-based: a cell holds a real shift time — start, end, break — not one
// of a fixed set of slots. Templates only fill those times in quickly; the
// shift keeps its own copy (see ShiftTemplate on the backend), so retiming a
// template never moves a day that is already planned.

interface CellShift extends ShiftTimes {
  templateId: string | null
}
interface GridCell {
  shift: CellShift | null
  shiftId: string | null
  dirty: boolean
}
interface GridDay {
  date: string
  day: number
  weekdayIdx: number
}

const gridMonth = ref(currentMonthJst())
const { loading: gridLoading, run: runGridLoad } = useDelayedLoading()
const gridSaving = ref(false)
const gridPeriod = ref<SchedulePeriod | null>(null)
const gridDays = ref<GridDay[]>([])
const gridAvailability = ref<AvailabilityRequestRecord[]>([])
const scheduleSetting = ref<BranchScheduleSetting | null>(null)
const templates = ref<ShiftTemplate[]>([])
const activeTemplates = computed(() => templates.value.filter((tpl) => tpl.active))
const templateById = computed(() => new Map(templates.value.map((tpl) => [tpl.id, tpl])))
const grid = reactive<Record<string, Record<string, GridCell>>>({})
const weekdayShortNames = computed(() => t('common.weekdayShort').split(','))

function monthFirstDay(monthStr: string) {
  return `${monthStr}-01`
}

function parseYearMonth(monthStr: string): [number, number] {
  const parts = monthStr.split('-')
  return [Number(parts[0]), Number(parts[1])]
}

function shiftMonth(monthStr: string, delta: number): string {
  const [y, m] = parseYearMonth(monthStr)
  const d = new Date(y, m - 1 + delta, 1)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
}

function buildDays(monthStr: string): GridDay[] {
  const [y, m] = parseYearMonth(monthStr)
  const count = new Date(y, m, 0).getDate()
  const result: GridDay[] = []
  for (let day = 1; day <= count; day++) {
    const date = new Date(y, m - 1, day)
    result.push({
      date: `${y}-${String(m).padStart(2, '0')}-${String(day).padStart(2, '0')}`,
      day, weekdayIdx: date.getDay(),
    })
  }
  return result
}

function timeRangeLabel(start: string, end: string, crossesMidnight: boolean) {
  return `${start}–${crossesMidnight ? t('scheduling.nextDayPrefix') : ''}${end}`
}

function templateLabel(tpl: ShiftTemplate) {
  return tpl.name || timeRangeLabel(tpl.startTime, tpl.endTime, tpl.crossesMidnight)
}

function shiftFromTemplate(tpl: ShiftTemplate): CellShift {
  return {
    start: tpl.startTime, end: tpl.endTime, breakMinutes: tpl.breakMinutes,
    crossesMidnight: tpl.crossesMidnight, templateId: tpl.id,
  }
}

function shiftFromRecord(s: ShiftRecord): CellShift {
  return {
    start: s.plannedStart.slice(0, 5), end: s.plannedEnd.slice(0, 5), breakMinutes: s.plannedBreakMinutes,
    crossesMidnight: s.crossesMidnight, templateId: s.templateId,
  }
}

function sameShift(a: CellShift | null, b: CellShift | null) {
  if (!a || !b) return a === b
  return a.start === b.start && a.end === b.end && a.breakMinutes === b.breakMinutes
    && a.crossesMidnight === b.crossesMidnight && a.templateId === b.templateId
}

let suppressMonthWatch = false

function getCell(employeeId: string, date: string): GridCell {
  return grid[employeeId]?.[date] ?? { shift: null, shiftId: null, dirty: false }
}

function setCell(employeeId: string, date: string, shift: CellShift | null) {
  const row = grid[employeeId]
  if (!row) return
  const existing = row[date]
  row[date] = { shift, shiftId: existing?.shiftId ?? null, dirty: true }
}

function cellTemplate(cell: GridCell): ShiftTemplate | null {
  const id = cell.shift?.templateId
  return id ? templateById.value.get(id) ?? null : null
}

// The cell's main line: a named template shows its name, anything else its
// times. The times are always reachable — as the second line under a name,
// and in the tooltip.
function cellLabel(cell: GridCell) {
  if (!cell.shift) return t('scheduling.cellOff')
  const tpl = cellTemplate(cell)
  return tpl?.name || timeRangeLabel(cell.shift.start, cell.shift.end, cell.shift.crossesMidnight)
}

function cellSubLabel(cell: GridCell) {
  if (!cell.shift || !cellTemplate(cell)?.name) return ''
  return timeRangeLabel(cell.shift.start, cell.shift.end, cell.shift.crossesMidnight)
}

function cellClass(cell: GridCell) {
  if (!cell.shift) return 'cell-off'
  const tpl = cellTemplate(cell)
  return tpl ? `cell-color-${tpl.color}` : 'cell-custom'
}

function cellTooltip(employeeId: string, date: string) {
  const cell = getCell(employeeId, date)
  const parts: string[] = []
  if (cell.shift) {
    parts.push(timeRangeLabel(cell.shift.start, cell.shift.end, cell.shift.crossesMidnight))
    parts.push(t('scheduling.breakShort', { minutes: cell.shift.breakMinutes }))
    parts.push(formatHours(paidMinutes(cell.shift)))
  }
  if (hasAvailabilityConflict(employeeId, date)) parts.push(t('scheduling.availabilityConflictHint'))
  return parts.join(' · ') || t('scheduling.cellClickHint')
}

async function loadGrid() {
  if (!activeBranchId.value) return
  const seq = ++gridLoadSeq
  const stale = () => seq !== gridLoadSeq
  await runGridLoad(async () => {
    const [setting, branchTemplates] = await Promise.all([
      fetchBranchScheduleSetting(activeBranchId.value),
      fetchShiftTemplates(activeBranchId.value),
    ])
    if (stale()) return
    scheduleSetting.value = setting
    templates.value = branchTemplates
    if (brush.value !== 'edit' && brush.value !== 'off' && !templateById.value.get(brush.value)?.active) {
      brush.value = 'edit'
    }
    const monthStart = monthFirstDay(gridMonth.value)
    const allPeriods = await fetchSchedulePeriods({ branchId: activeBranchId.value })
    if (stale()) return
    gridPeriod.value = allPeriods.find((p) => p.month === monthStart) ?? null
    gridDays.value = buildDays(gridMonth.value)

    for (const emp of staffList.value) {
      const row: Record<string, GridCell> = {}
      for (const d of gridDays.value) row[d.date] = { shift: null, shiftId: null, dirty: false }
      grid[emp.id] = row
    }

    if (gridPeriod.value) {
      const periodId = gridPeriod.value.id
      const [shifts, availability] = await Promise.all([
        fetchShifts({ periodId }),
        fetchAvailabilityRequests({ periodId }),
      ])
      if (stale()) return
      gridAvailability.value = availability
      for (const s of shifts) {
        const row = grid[s.employeeId]
        if (!row) continue
        row[s.workDate] = { shift: shiftFromRecord(s), shiftId: s.id, dirty: false }
      }
    } else {
      gridAvailability.value = []
    }
  })
}

watch(gridMonth, async (_newVal, oldVal) => {
  if (suppressMonthWatch) { suppressMonthWatch = false; return }
  if (dirtyCount.value > 0) {
    try {
      await ElMessageBox.confirm(t('scheduling.switchMonthConfirm'), t('common.confirm'), {
        type: 'warning', confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel'),
      })
    } catch {
      suppressMonthWatch = true
      gridMonth.value = oldVal
      return
    }
  }
  await loadGrid()
})

const dirtyCount = computed(() => {
  let n = 0
  for (const emp of staffList.value) {
    const row = grid[emp.id]
    if (!row) continue
    for (const d of gridDays.value) if (row[d.date]?.dirty) n++
  }
  return n
})
useUnsavedChangesGuard(() => dirtyCount.value > 0)

// What a click on a cell does. 'edit' opens the editor, where any time can
// be typed; a template id or 'off' paints that straight onto the cell, so
// filling in a month is still one click per day.
type Brush = 'edit' | 'off' | string
const brush = ref<Brush>('edit')

function handleCellClick(employeeId: string, date: string) {
  if (brush.value === 'edit') {
    openCellEditor(employeeId, date)
    return
  }
  if (brush.value === 'off') {
    setCell(employeeId, date, null)
    return
  }
  const tpl = templateById.value.get(brush.value)
  if (tpl) setCell(employeeId, date, shiftFromTemplate(tpl))
}

// Drag-to-paint: hold mouse button and sweep horizontally across days to paint
// a full week in one gesture (active whenever a shift template or 'off' brush is selected).
const isPainting = ref(false)
function stopPainting() { isPainting.value = false }

function handleCellMouseDown(employeeId: string, date: string) {
  if (brush.value === 'edit') {
    openCellEditor(employeeId, date)
    return
  }
  isPainting.value = true
  handleCellClick(employeeId, date)
}

function handleCellMouseEnter(employeeId: string, date: string) {
  if (!isPainting.value || brush.value === 'edit') return
  handleCellClick(employeeId, date)
}

// ---- Large-team filters, Week / Half-Month / Month range & Gantt ----------

type ViewRange = 'week' | 'firstHalf' | 'secondHalf' | 'month'
const todayDayNum = Number(todayJst().slice(8, 10)) || 1
const viewRange = ref<ViewRange>(todayDayNum <= 15 ? 'firstHalf' : 'secondHalf')
const weekIndex = ref(0)
const areaFilter = ref<'all' | 'hall' | 'kitchen'>('all')
const staffKeyword = ref('')

const monthWeeks = computed(() => {
  const weeks: GridDay[][] = []
  let current: GridDay[] = []
  for (const d of gridDays.value) {
    // Split on Monday (weekdayIdx === 1) if current already has days
    if (d.weekdayIdx === 1 && current.length) {
      weeks.push(current)
      current = []
    }
    current.push(d)
  }
  if (current.length) weeks.push(current)
  return weeks
})

watch(gridDays, () => {
  if (weekIndex.value >= monthWeeks.value.length) weekIndex.value = 0
})

const visibleDays = computed<GridDay[]>(() => {
  if (viewRange.value === 'firstHalf') return gridDays.value.filter((d) => d.day <= 15)
  if (viewRange.value === 'secondHalf') return gridDays.value.filter((d) => d.day >= 16)
  if (viewRange.value === 'week') return monthWeeks.value[weekIndex.value] ?? gridDays.value.slice(0, 7)
  return gridDays.value
})

const filteredStaff = computed(() => {
  const kw = staffKeyword.value.trim().toLowerCase()
  return staffList.value.filter((s) => {
    if (areaFilter.value !== 'all' && s.workArea !== areaFilter.value) return false
    if (kw && !s.name.toLowerCase().includes(kw) && !s.role.toLowerCase().includes(kw)) return false
    return true
  })
})

function availabilityFor(employeeId: string, date: string): AvailabilityRequestRecord | undefined {
  return gridAvailability.value.find((a) => a.employeeId === employeeId && a.workDate === date)
}

function shiftCoversHour(shift: CellShift, hour: number): boolean {
  const startM = Number(shift.start.slice(0, 2)) * 60 + Number(shift.start.slice(3, 5))
  let endM = Number(shift.end.slice(0, 2)) * 60 + Number(shift.end.slice(3, 5))
  if (shift.crossesMidnight || endM <= startM) endM += 24 * 60
  const slotStart = hour * 60
  return startM < slotStart + 60 && endM > slotStart
}

function dayCoverageSummary(date: string) {
  let total = 0
  let lunch = 0
  let dinner = 0
  for (const emp of filteredStaff.value) {
    const shift = getCell(emp.id, date).shift
    if (!shift) continue
    total += 1
    if (shiftCoversHour(shift, 12) || shiftCoversHour(shift, 13)) lunch += 1
    if (shiftCoversHour(shift, 18) || shiftCoversHour(shift, 19) || shiftCoversHour(shift, 20)) dinner += 1
  }
  return { total, lunch, dinner }
}

function employeeVisibleMinutes(employeeId: string) {
  let minutes = 0
  for (const d of visibleDays.value) {
    const shift = getCell(employeeId, d.date).shift
    if (shift) minutes += paidMinutes(shift)
  }
  return minutes
}

// Weekly hours limit check (e.g. 28h cap for international students in Japan)
function employeeMaxWeekHours(employeeId: string): number {
  let maxH = 0
  for (const wk of monthWeeks.value) {
    let mins = 0
    for (const d of wk) {
      const sh = getCell(employeeId, d.date).shift
      if (sh) mins += paidMinutes(sh)
    }
    maxH = Math.max(maxH, mins / 60)
  }
  return Math.round(maxH * 10) / 10
}

function exceedsWeeklyLimit(emp: StaffMember): boolean {
  if (!emp.weeklyHoursLimit) return false
  return employeeMaxWeekHours(emp.id) > emp.weeklyHoursLimit
}

function copyPreviousWeek() {
  if (viewRange.value !== 'week' || weekIndex.value <= 0) return
  const prevWeek = monthWeeks.value[weekIndex.value - 1] ?? []
  const curWeek = monthWeeks.value[weekIndex.value] ?? []
  const byDow = new Map<number, string>()
  for (const d of prevWeek) byDow.set(d.weekdayIdx, d.date)
  let changed = 0
  for (const emp of filteredStaff.value) {
    for (const d of curWeek) {
      const srcDate = byDow.get(d.weekdayIdx)
      if (!srcDate) continue
      const srcShift = getCell(emp.id, srcDate).shift
      const next = srcShift ? { ...srcShift } : null
      if (!sameShift(getCell(emp.id, d.date).shift, next)) {
        setCell(emp.id, d.date, next)
        changed += 1
      }
    }
  }
  ElMessage.success(changed ? t('scheduling.appliedNotSaved') : t('scheduling.noChangesCopied'))
}

function adoptAvailability() {
  const defaultTpl = activeTemplates.value[0]
  if (!defaultTpl) {
    ElMessage.warning(t('scheduling.noTemplatesYet'))
    return
  }
  let filled = 0
  for (const emp of filteredStaff.value) {
    for (const d of visibleDays.value) {
      if (getCell(emp.id, d.date).shift) continue
      const av = availabilityFor(emp.id, d.date)
      if (av && av.availability === 'available') {
        setCell(emp.id, d.date, shiftFromTemplate(defaultTpl))
        filled += 1
      }
    }
  }
  ElMessage.success(t('scheduling.adoptedAvailability', { n: filled }))
}

// Single-day 24h Gantt Timeline Drawer
const timelineDate = ref<string | null>(null)
const TIMELINE_HOURS = Array.from({ length: 18 }, (_, i) => i + 8) // 08:00..25:00

const timelineRows = computed(() => {
  if (!timelineDate.value) return []
  const dateStr = timelineDate.value
  return filteredStaff.value
    .map((emp) => ({ emp, shift: getCell(emp.id, dateStr).shift }))
    .filter((item): item is { emp: StaffMember; shift: CellShift } => !!item.shift)
})

function timelineBarStyle(shift: CellShift) {
  const startM = Number(shift.start.slice(0, 2)) * 60 + Number(shift.start.slice(3, 5))
  let endM = Number(shift.end.slice(0, 2)) * 60 + Number(shift.end.slice(3, 5))
  if (shift.crossesMidnight || endM <= startM) endM += 24 * 60
  const minM = 8 * 60
  const spanM = 18 * 60
  const left = Math.max(0, ((startM - minM) / spanM) * 100)
  const width = Math.min(100 - left, Math.max(3, ((endM - startM) / spanM) * 100))
  return { left: `${left}%`, width: `${width}%` }
}

function timelineHourlyCount(hour: number) {
  return timelineRows.value.filter((r) => shiftCoversHour(r.shift, hour)).length
}

const todayDateStr = todayJst()
const gridMonthLabel = computed(() => formatMonthKanji(gridMonth.value))
const gridMonthNumber = computed(() => Number(gridMonth.value.split('-')[1]) || 1)

function stepGridMonth(delta: number) {
  gridMonth.value = shiftMonth(gridMonth.value, delta)
}

const currentWeekSpanLabel = computed(() => {
  const days = monthWeeks.value[weekIndex.value] ?? []
  if (!days.length) return ''
  const first = days[0]!
  const last = days[days.length - 1]!
  const m = gridMonthNumber.value
  return `${m}/${first.day}(${weekdayShortNames.value[first.weekdayIdx]}) ～ ${m}/${last.day}(${weekdayShortNames.value[last.weekdayIdx]})`
})

const areaCounts = computed(() => ({
  all: staffList.value.length,
  hall: staffList.value.filter((s) => s.workArea === 'hall').length,
  kitchen: staffList.value.filter((s) => s.workArea === 'kitchen').length,
}))

const activeBrushGuide = computed(() => {
  if (brush.value === 'edit') return t('scheduling.guideModeEdit')
  if (brush.value === 'off') return t('scheduling.guideModeOff')
  const tpl = templateById.value.get(brush.value)
  if (!tpl) return t('scheduling.guideModeEdit')
  return t('scheduling.guideModeTemplate', {
    name: templateLabel(tpl),
    time: timeRangeLabel(tpl.startTime, tpl.endTime, tpl.crossesMidnight),
  })
})

function employeeVisibleDays(employeeId: string) {
  let count = 0
  for (const d of visibleDays.value) {
    if (getCell(employeeId, d.date).shift) count += 1
  }
  return count
}

function employeeMonthDays(employeeId: string) {
  let count = 0
  for (const d of gridDays.value) {
    if (getCell(employeeId, d.date).shift) count += 1
  }
  return count
}

const averageDailyHeadcount = computed(() => {
  const days = visibleDays.value
  if (!days.length) return '0.0'
  const sum = days.reduce((acc, d) => acc + dayCoverageSummary(d.date).total, 0)
  return (sum / days.length).toFixed(1)
})

const pdfExporting = ref(false)
async function handleDownloadSchedulePdf() {
  pdfExporting.value = true
  try {
    const org = await fetchOrganization().catch(() => null)
    const days = visibleDays.value
    const staff = filteredStaff.value
    const branchText = branchLabel(activeBranchId.value)
    const periodText = viewRange.value === 'week' && currentWeekSpanLabel.value
      ? `${gridMonthLabel.value} ${currentWeekSpanLabel.value}`
      : viewRange.value === 'firstHalf'
        ? `${gridMonthLabel.value} 1日〜15日`
        : viewRange.value === 'secondHalf'
          ? `${gridMonthLabel.value} 16日〜月末`
          : gridMonthLabel.value
    const docTitle = `${periodText}　${t('scheduling.shiftsTab')}`
    const isLandscape = days.length > 10
    const orientation = isLandscape ? 'landscape' : 'portrait'
    const widthPx = isLandscape ? 1120 : 794
    const threshold = estimateUnshrunkHeightPx(widthPx, orientation)

    // Minimal pure-line SVG corner botanical ornament (stroke only, zero fill = 100% Eco-Print)
    const makeCornerSvg = (flipX = false) => {
      const wrap = el('div', {
        width: '34px', height: '34px', flexShrink: '0',
        transform: flipX ? 'scaleX(-1)' : 'none',
      })
      wrap.innerHTML = `<svg viewBox="0 0 36 36" width="34" height="34" fill="none" xmlns="http://www.w3.org/2000/svg">
        <path d="M4 30 C4 14 14 4 30 4" stroke="${ECO_THEME_B.secondary}" stroke-width="1.3" stroke-linecap="round"/>
        <path d="M10 22 C10 15 16 11 22 11 C21 17 16 22 10 22 Z" stroke="${ECO_THEME_B.accent}" stroke-width="1.2" fill="none"/>
        <path d="M18 14 C21 10 25 8 29 8" stroke="${ECO_THEME_B.secondary}" stroke-width="1" stroke-linecap="round"/>
      </svg>`
      return wrap
    }

    const buildThemeBHeader = () => {
      const container = el('div', { marginBottom: '12px' })

      // Centered Warm Hospitality Title Banner with double Olive rules & line-art corners
      const banner = el('div', {
        display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '12px',
        paddingBottom: '8px', marginBottom: '10px',
        borderBottom: `3px double ${ECO_THEME_B.secondary}`,
      })
      banner.appendChild(makeCornerSvg(false))
      const center = el('div', { textAlign: 'center', flex: '1' })
      center.appendChild(el('div', {
        fontSize: '9.5px', fontWeight: '700', letterSpacing: '0.22em',
        color: ECO_THEME_B.secondary, marginBottom: '2px',
      }, 'STAFF SHIFT SCHEDULE'))
      center.appendChild(el('div', {
        fontSize: '20px', fontWeight: '800', letterSpacing: '0.16em',
        color: ECO_THEME_B.accent, whiteSpace: 'nowrap',
      }, docTitle))
      banner.appendChild(center)
      banner.appendChild(makeCornerSvg(true))
      container.appendChild(banner)

      // Two rounded pure-white info cards (店舗・会社情報 | 責任者・対象期間)
      const infoGrid = el('div', {
        display: 'grid', gridTemplateColumns: '1.25fr 1fr', gap: '12px', marginBottom: '10px',
      })

      const leftCard = el('div', {
        border: `1px solid ${ECO_THEME_B.border}`, borderRadius: '8px',
        padding: '8px 12px', backgroundColor: '#FFFFFF', fontSize: '10.5px', lineHeight: '1.5',
      })
      leftCard.appendChild(el('div', {
        fontSize: '9.5px', fontWeight: '800', color: ECO_THEME_B.secondary,
        letterSpacing: '0.08em', marginBottom: '3px',
      }, '店舗・会社情報'))
      const orgName = org ? (locale.value === 'ja' ? org.nameJa : org.nameZh) : ''
      leftCard.appendChild(el('div', {
        fontSize: '12px', fontWeight: '800', color: ECO_THEME_B.accent,
      }, [orgName, branchText].filter(Boolean).join('　')))
      const addrLine = [org?.postalCode ? `〒${org.postalCode}` : '', org?.address || ''].filter(Boolean).join(' ')
      const contactLine = [addrLine, org?.phone ? `TEL: ${org.phone}` : ''].filter(Boolean).join('　')
      if (contactLine) leftCard.appendChild(el('div', { color: ECO_THEME_B.muted }, contactLine))

      const rightCard = el('div', {
        border: `1px solid ${ECO_THEME_B.border}`, borderRadius: '8px',
        padding: '8px 12px', backgroundColor: '#FFFFFF', fontSize: '10.5px', lineHeight: '1.5',
      })
      rightCard.appendChild(el('div', {
        fontSize: '9.5px', fontWeight: '800', color: ECO_THEME_B.secondary,
        letterSpacing: '0.08em', marginBottom: '3px',
      }, '責任者・担当者 / 対象期間'))
      rightCard.appendChild(el('div', {
        fontWeight: '700', color: ECO_THEME_B.ink, whiteSpace: 'nowrap',
      }, `責任者：${org?.representative || auth.displayName || auth.account}　｜　作成日：${todayJst()}`))
      rightCard.appendChild(el('div', {
        color: ECO_THEME_B.muted, whiteSpace: 'nowrap',
      }, `対象期間：${periodText}（対象スタッフ ${staff.length} 名）`))

      infoGrid.appendChild(leftCard)
      infoGrid.appendChild(rightCard)
      container.appendChild(infoGrid)
      return container
    }

    const compactCellText = (cell: GridCell) => {
      if (!cell.shift) return '休'
      const tpl = cellTemplate(cell)
      if (days.length > 16) {
        // Dense full-month landscape grid: crisp compact short name or 10-15
        if (tpl?.name) return tpl.name.slice(0, 4)
        return `${cell.shift.start.slice(0, 2)}-${cell.shift.end.slice(0, 2)}`
      }
      return tpl?.name
        ? `${tpl.name}\n${cell.shift.start}-${cell.shift.end}`
        : `${cell.shift.start}\n${cell.shift.end}`
    }

    const buildShell = () => {
      const table = el('table', {
        width: '100%', borderCollapse: 'collapse',
        fontSize: days.length > 16 ? '8.5px' : '10px',
        tableLayout: 'fixed', backgroundColor: '#FFFFFF',
      })
      const thead = document.createElement('thead')
      const hr = document.createElement('tr')
      hr.appendChild(el('th', {
        width: days.length > 16 ? '118px' : '136px',
        padding: '6px 6px',
        border: `1px solid ${ECO_THEME_B.border}`,
        borderBottom: `2px solid ${ECO_THEME_B.accent}`,
        backgroundColor: '#FFFFFF',
        textAlign: 'left', fontWeight: '800', color: ECO_THEME_B.accent, whiteSpace: 'nowrap',
      }, `${t('staff.name')} / ${t('staff.role')}`))
      for (const d of days) {
        const isSun = d.weekdayIdx === 0
        const isSat = d.weekdayIdx === 6
        const th = el('th', {
          padding: '4px 1px',
          border: `1px solid ${ECO_THEME_B.border}`,
          borderBottom: `2px solid ${ECO_THEME_B.accent}`,
          backgroundColor: '#FFFFFF',
          textAlign: 'center', fontWeight: '800',
          color: isSun ? ECO_THEME_B.weekend : isSat ? ECO_THEME_B.secondary : ECO_THEME_B.accent,
        })
        th.appendChild(el('div', { fontSize: days.length > 16 ? '9px' : '10.5px', whiteSpace: 'nowrap' }, String(d.day)))
        th.appendChild(el('div', { fontSize: '8.5px', fontWeight: '700', whiteSpace: 'nowrap' }, weekdayShortNames.value[d.weekdayIdx] ?? ''))
        hr.appendChild(th)
      }
      hr.appendChild(el('th', {
        width: '54px', padding: '4px 3px',
        border: `1px solid ${ECO_THEME_B.border}`,
        borderBottom: `2px solid ${ECO_THEME_B.accent}`,
        backgroundColor: '#FFFFFF',
        textAlign: 'center', fontWeight: '800', color: ECO_THEME_B.accent, whiteSpace: 'nowrap',
      }, t('scheduling.pdfDaysCol')))
      hr.appendChild(el('th', {
        width: '56px', padding: '4px 3px',
        border: `1px solid ${ECO_THEME_B.border}`,
        borderBottom: `2px solid ${ECO_THEME_B.accent}`,
        backgroundColor: '#FFFFFF',
        textAlign: 'right', fontWeight: '800', color: ECO_THEME_B.accent, whiteSpace: 'nowrap',
      }, t('scheduling.pdfHoursCol')))
      thead.appendChild(hr)
      table.appendChild(thead)
      const tbody = document.createElement('tbody')
      table.appendChild(tbody)
      return { table, tbody }
    }

    const buildLegendAndNotes = () => {
      const footerWrap = el('div', {
        display: 'grid', gridTemplateColumns: '1.35fr 1fr auto', gap: '12px',
        alignItems: 'stretch', marginTop: '12px',
      })

      const legendCard = el('div', {
        border: `1px solid ${ECO_THEME_B.border}`, borderRadius: '8px',
        padding: '8px 10px', backgroundColor: '#FFFFFF', fontSize: '9.5px', lineHeight: '1.55',
      })
      legendCard.appendChild(el('div', {
        fontWeight: '800', color: ECO_THEME_B.secondary, marginBottom: '4px', fontSize: '10px',
      }, 'シフト記号・凡例'))
      const legendItems = el('div', { display: 'flex', flexWrap: 'wrap', gap: '5px 12px', color: ECO_THEME_B.ink })
      for (const tpl of activeTemplates.value) {
        const chip = el('span', { whiteSpace: 'nowrap' })
        chip.appendChild(el('strong', { color: ECO_THEME_B.accent }, `${templateLabel(tpl)}：`))
        chip.appendChild(document.createTextNode(timeRangeLabel(tpl.startTime, tpl.endTime, tpl.crossesMidnight)))
        legendItems.appendChild(chip)
      }
      const offChip = el('span', { whiteSpace: 'nowrap' })
      offChip.appendChild(el('strong', { color: ECO_THEME_B.weekend }, '休：'))
      offChip.appendChild(document.createTextNode(t('scheduling.cellOff')))
      legendItems.appendChild(offChip)
      legendCard.appendChild(legendItems)

      const noteCard = el('div', {
        border: `1px solid ${ECO_THEME_B.border}`, borderRadius: '8px',
        padding: '8px 10px', backgroundColor: '#FFFFFF', fontSize: '9.5px', minHeight: '58px',
      })
      noteCard.appendChild(el('div', {
        fontWeight: '800', color: ECO_THEME_B.secondary, marginBottom: '4px', fontSize: '10px',
      }, '備考・連絡事項'))
      noteCard.appendChild(el('div', {
        color: ECO_THEME_B.muted, fontSize: '9px',
      }, '※ シフト変更・交代希望は店長まで事前にご連絡ください。'))

      const sealWrap = buildApprovalStampBar(['承認', '確認', '担当'], ECO_THEME_B.border, ECO_THEME_B.accent)
      sealWrap.style.marginTop = '0'
      sealWrap.style.alignItems = 'flex-end'

      footerWrap.appendChild(legendCard)
      footerWrap.appendChild(noteCard)
      footerWrap.appendChild(sealWrap)
      return footerWrap
    }

    await renderOffscreenPagesToPdf(`schedule-${gridMonth.value}`, widthPx, (addPage) => {
      const contLabels: HTMLElement[] = []
      let page = addPage()
      let pageCount = 1
      page.appendChild(buildThemeBHeader())
      let { table, tbody } = buildShell()
      page.appendChild(table)

      const startNext = () => {
        page = addPage()
        pageCount += 1
        const hdr = buildReportContinuationHeader(docTitle, branchText, ECO_THEME_B.accent)
        contLabels.push(hdr.children[1] as HTMLElement)
        page.appendChild(hdr)
        ;({ table, tbody } = buildShell())
        page.appendChild(table)
      }

      staff.forEach((emp) => {
        const tr = document.createElement('tr')
        const nameTd = el('td', {
          padding: '4px 6px', border: `1px solid ${ECO_THEME_B.border}`,
          backgroundColor: '#FFFFFF', verticalAlign: 'middle',
        })
        nameTd.appendChild(el('div', { fontWeight: '800', color: ECO_THEME_B.ink, fontSize: '10px', whiteSpace: 'nowrap' }, emp.name))
        nameTd.appendChild(el('div', { fontSize: '8.5px', color: ECO_THEME_B.muted, whiteSpace: 'nowrap' }, `${emp.role || t(`staff.workArea${emp.workArea === 'kitchen' ? 'Kitchen' : 'Hall'}`)}`))
        tr.appendChild(nameTd)

        for (const d of days) {
          const cell = getCell(emp.id, d.date)
          const isOff = !cell.shift
          tr.appendChild(el('td', {
            padding: '3px 1px',
            border: `1px solid ${ECO_THEME_B.border}`,
            backgroundColor: '#FFFFFF',
            textAlign: 'center',
            fontWeight: isOff ? '600' : '700',
            color: isOff ? ECO_THEME_B.weekend : ECO_THEME_B.ink,
            fontSize: days.length > 16 ? '8px' : '9px',
            whiteSpace: 'pre-line',
            lineHeight: '1.25',
          }, compactCellText(cell)))
        }

        tr.appendChild(el('td', {
          padding: '4px 2px', border: `1px solid ${ECO_THEME_B.border}`,
          backgroundColor: '#FFFFFF', textAlign: 'center',
          fontWeight: '700', color: ECO_THEME_B.ink, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap',
        }, `${employeeVisibleDays(emp.id)}日`))
        tr.appendChild(el('td', {
          padding: '4px 3px', border: `1px solid ${ECO_THEME_B.border}`,
          backgroundColor: '#FFFFFF', textAlign: 'right',
          fontWeight: '800', color: ECO_THEME_B.accent, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap',
        }, formatHours(employeeVisibleMinutes(emp.id))))

        tbody.appendChild(tr)
        if (page.scrollHeight > threshold && tbody.children.length > 1) {
          tbody.removeChild(tr)
          startNext()
          tbody.appendChild(tr)
        }
      })

      // Daily Headcount Summary Row at bottom of grid
      const countRow = document.createElement('tr')
      countRow.appendChild(el('td', {
        padding: '5px 6px',
        border: `1px solid ${ECO_THEME_B.border}`,
        borderTop: `2px solid ${ECO_THEME_B.secondary}`,
        backgroundColor: '#FFFFFF',
        fontWeight: '800', color: ECO_THEME_B.secondary, fontSize: '9.5px', whiteSpace: 'nowrap',
      }, t('scheduling.dailyHeadcountRow')))
      for (const d of days) {
        const cov = dayCoverageSummary(d.date).total
        countRow.appendChild(el('td', {
          padding: '4px 1px',
          border: `1px solid ${ECO_THEME_B.border}`,
          borderTop: `2px solid ${ECO_THEME_B.secondary}`,
          backgroundColor: '#FFFFFF',
          textAlign: 'center', fontWeight: '800', fontSize: '9.5px',
          color: cov === 0 ? ECO_THEME_B.weekend : ECO_THEME_B.accent,
          fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap',
        }, String(cov)))
      }
      countRow.appendChild(el('td', {
        padding: '4px 2px', border: `1px solid ${ECO_THEME_B.border}`,
        borderTop: `2px solid ${ECO_THEME_B.secondary}`, backgroundColor: '#FFFFFF',
        textAlign: 'center', fontSize: '8.5px', color: ECO_THEME_B.muted, whiteSpace: 'nowrap',
      }, '日平均'))
      countRow.appendChild(el('td', {
        padding: '4px 3px', border: `1px solid ${ECO_THEME_B.border}`,
        borderTop: `2px solid ${ECO_THEME_B.secondary}`, backgroundColor: '#FFFFFF',
        textAlign: 'right', fontWeight: '800', color: ECO_THEME_B.secondary,
        fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap',
      }, `${averageDailyHeadcount.value}名`))
      tbody.appendChild(countRow)

      const footerBlock = buildLegendAndNotes()
      page.appendChild(footerBlock)
      if (page.scrollHeight > threshold) {
        page.removeChild(footerBlock)
        startNext()
        page.removeChild(table)
        page.appendChild(footerBlock)
      }

      contLabels.forEach((l, i) => { l.textContent = `${branchText}　${i + 2}/${pageCount}` })
    }, { colorCrisp: true, orientation })
  } finally {
    pdfExporting.value = false
  }
}

// A typed time that happens to equal a template's is shown as that
// template, so the grid does not fill up with look-alike "custom" cells.
function matchTemplate(shift: ShiftTimes): string | null {
  const hit = activeTemplates.value.find((tpl) => (
    tpl.startTime === shift.start && tpl.endTime === shift.end && tpl.breakMinutes === shift.breakMinutes
  ))
  return hit?.id ?? null
}

function customShift(start: string, end: string, breakMinutes: number): CellShift {
  const times = { start, end, breakMinutes: Number(breakMinutes) || 0, crossesMidnight: endsNextDay(start, end) }
  return { ...times, templateId: matchTemplate(times) }
}

const cellEditor = reactive({
  visible: false, employeeId: '', date: '', start: '10:00', end: '15:00', breakMinutes: 0,
})

function openCellEditor(employeeId: string, date: string) {
  const current = getCell(employeeId, date).shift
  const fallback = activeTemplates.value[0]
  cellEditor.employeeId = employeeId
  cellEditor.date = date
  cellEditor.start = current?.start ?? fallback?.startTime ?? '10:00'
  cellEditor.end = current?.end ?? fallback?.endTime ?? '15:00'
  cellEditor.breakMinutes = current?.breakMinutes ?? fallback?.breakMinutes ?? 0
  cellEditor.visible = true
}

const cellEditorShift = computed(() => customShift(cellEditor.start, cellEditor.end, cellEditor.breakMinutes))
const cellEditorError = computed(() => shiftTimesError(cellEditorShift.value))

function applyEditorTemplate(tpl: ShiftTemplate) {
  setCell(cellEditor.employeeId, cellEditor.date, shiftFromTemplate(tpl))
  cellEditor.visible = false
}

function applyEditorOff() {
  setCell(cellEditor.employeeId, cellEditor.date, null)
  cellEditor.visible = false
}

function applyEditorCustom() {
  if (cellEditorError.value) return
  setCell(cellEditor.employeeId, cellEditor.date, cellEditorShift.value)
  cellEditor.visible = false
}

function hasAvailabilityConflict(employeeId: string, date: string): boolean {
  const cell = getCell(employeeId, date)
  if (!cell.shift) return false
  const avail = gridAvailability.value.find((a) => a.employeeId === employeeId && a.workDate === date)
  return !!avail && avail.availability === 'day_off'
}

function employeeMonthMinutes(employeeId: string) {
  let minutes = 0
  for (const d of gridDays.value) {
    const shift = getCell(employeeId, d.date).shift
    if (shift) minutes += paidMinutes(shift)
  }
  return minutes
}

// ---- Batch operations -------------------------------------------------

const batchDialogVisible = ref(false)
// choice: 'off', 'custom', or a template id.
const batchApply = reactive({
  employeeId: '', rangeStart: '', rangeEnd: '', choice: 'off' as string,
  start: '10:00', end: '15:00', breakMinutes: 0,
})
const batchCustomShift = computed(() => customShift(batchApply.start, batchApply.end, batchApply.breakMinutes))
const batchCustomError = computed(() => (batchApply.choice === 'custom' ? shiftTimesError(batchCustomShift.value) : null))

function openBatchApply() {
  batchApply.employeeId = staffList.value[0]?.id ?? ''
  batchApply.rangeStart = gridDays.value[0]?.date ?? ''
  batchApply.rangeEnd = gridDays.value[gridDays.value.length - 1]?.date ?? ''
  batchApply.choice = activeTemplates.value[0]?.id ?? 'custom'
  batchDialogVisible.value = true
}

function applyBatchRange() {
  if (!batchApply.employeeId || !batchApply.rangeStart || !batchApply.rangeEnd || batchCustomError.value) return
  let shift: CellShift | null = null
  if (batchApply.choice === 'custom') {
    shift = batchCustomShift.value
  } else if (batchApply.choice !== 'off') {
    const tpl = templateById.value.get(batchApply.choice)
    if (!tpl) return
    shift = shiftFromTemplate(tpl)
  }
  for (const d of gridDays.value) {
    if (d.date >= batchApply.rangeStart && d.date <= batchApply.rangeEnd) {
      setCell(batchApply.employeeId, d.date, shift ? { ...shift } : null)
    }
  }
  batchDialogVisible.value = false
  // Only filled into the grid — 保存 still has to be pressed.
  ElMessage.success(t('scheduling.appliedNotSaved'))
}

async function copyPreviousMonth() {
  if (dirtyCount.value > 0) {
    try {
      await ElMessageBox.confirm(t('scheduling.copyPreviousMonthConfirm'), t('common.confirm'), {
        type: 'warning', confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel'),
      })
    } catch { return }
  }
  const prevMonthStart = `${shiftMonth(gridMonth.value, -1)}-01`
  const allPeriods = await fetchSchedulePeriods({ branchId: activeBranchId.value })
  const prevPeriod = allPeriods.find((p) => p.month === prevMonthStart)
  if (!prevPeriod) {
    ElMessage.warning(t('scheduling.noPreviousMonth'))
    return
  }
  const prevShifts = await fetchShifts({ periodId: prevPeriod.id })
  const bySlot = new Map<string, ShiftRecord>()
  for (const s of prevShifts) bySlot.set(`${s.employeeId}:${s.workDate.slice(8, 10)}`, s)
  for (const emp of staffList.value) {
    for (const d of gridDays.value) {
      const prevShift = bySlot.get(`${emp.id}:${d.date.slice(8, 10)}`)
      // The exact times are copied, not re-derived from a template, so a
      // day typed by hand last month comes across exactly as it was.
      const next = prevShift ? shiftFromRecord(prevShift) : null
      if (!sameShift(getCell(emp.id, d.date).shift, next)) setCell(emp.id, d.date, next)
    }
  }
  ElMessage.success(t('scheduling.appliedNotSaved'))
}

// ---- Save / publish ----------------------------------------------------

async function saveSingleCell(periodId: string, employeeId: string, date: string, cell: GridCell, override: boolean, overrideReason = ''): Promise<string | null> {
  if (!cell.shift) {
    if (cell.shiftId) await deleteShift(cell.shiftId)
    return null
  }
  const payload = {
    periodId, branchId: activeBranchId.value, employeeId, workDate: date,
    plannedStart: cell.shift.start, plannedEnd: cell.shift.end, crossesMidnight: cell.shift.crossesMidnight,
    plannedBreakMinutes: cell.shift.breakMinutes, templateId: cell.shift.templateId,
    position: '', note: '', override, overrideReason,
  }
  if (cell.shiftId) {
    const saved = await updateShift(cell.shiftId, payload)
    return saved.id
  }
  const saved = await createShift(payload)
  return saved.id
}

async function saveDraft() {
  if (dirtyCount.value === 0) return
  gridSaving.value = true
  try {
    if (!gridPeriod.value) {
      gridPeriod.value = await createSchedulePeriod({ branchId: activeBranchId.value, month: monthFirstDay(gridMonth.value) })
    }
    const periodId = gridPeriod.value.id

    const dirtyCells: { employeeId: string; date: string; cell: GridCell }[] = []
    for (const emp of staffList.value) {
      for (const d of gridDays.value) {
        const cell = grid[emp.id]?.[d.date]
        if (cell && cell.dirty) dirtyCells.push({ employeeId: emp.id, date: d.date, cell })
      }
    }

    const results = await Promise.allSettled(
      dirtyCells.map(({ employeeId, date, cell }) => saveSingleCell(periodId, employeeId, date, cell, false)),
    )

    const outcomes: ScheduleSaveOutcome[] = []
    const needOverride: typeof dirtyCells = []
    const failed: { item: typeof dirtyCells[number]; message: string }[] = []
    results.forEach((r, i) => {
      const item = dirtyCells[i]
      if (!item) return
      const key = `${item.employeeId}:${item.date}`
      if (r.status === 'fulfilled') {
        outcomes.push({ key, ok: true, shiftId: r.value })
        return
      }
      const err = r.reason
      if (err instanceof ShiftOverrideRequiredError) needOverride.push(item)
      else failed.push({ item, message: saveFailureText(err) })
    })

    if (needOverride.length) {
      try {
        const { value: reason } = await ElMessageBox.prompt(
          t('scheduling.batchSaveOverrideHint'), t('scheduling.batchSaveOverrideTitle'),
          { confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel'), inputValidator: (v: string) => !!v?.trim() },
        )
        const retryResults = await Promise.allSettled(
          needOverride.map(({ employeeId, date, cell }) => saveSingleCell(periodId, employeeId, date, cell, true, reason)),
        )
        retryResults.forEach((r, i) => {
          const item = needOverride[i]
          if (!item) return
          if (r.status === 'fulfilled') outcomes.push({ key: `${item.employeeId}:${item.date}`, ok: true, shiftId: r.value })
          else failed.push({ item, message: saveFailureText(r.reason) })
        })
      } catch {
        for (const item of needOverride) {
          failed.push({ item, message: t('scheduling.overrideDeclined') })
        }
      }
    }

    for (const entry of failed) {
      outcomes.push({ key: `${entry.item.employeeId}:${entry.item.date}`, ok: false, reason: entry.message })
    }
    const cellMap: Record<string, GridCell> = {}
    for (const item of dirtyCells) cellMap[`${item.employeeId}:${item.date}`] = item.cell
    const reconciled = reconcileScheduleSave(cellMap, outcomes)
    for (const [key, cell] of Object.entries(reconciled.cells)) {
      const [employeeId, date] = key.split(':')
      if (employeeId && date && grid[employeeId]) grid[employeeId][date] = cell
    }

    // Keep Attendance records in sync with every save, not just after publish —
    // idempotent (only fills in shifts that don't have a record yet), so
    // this never touches a row a manager has already adjusted.
    if (reconciled.succeeded > 0 && auth.hasFeature('attendance')) {
      await generateActualRecords(periodId)
    }

    if (failed.length) {
      const lines = failed.map((f) => `${employeeName(f.item.employeeId)} ${f.item.date}: ${f.message}`).join('\n')
      ElMessageBox.alert(
        `${t('scheduling.saveSummary', { success: reconciled.succeeded, failed: failed.length })}\n${lines}`,
        t('scheduling.batchSaveFailedTitle'), { type: 'error' },
      )
    } else {
      ElMessage.success(t('scheduling.saveSummary', { success: reconciled.succeeded, failed: 0 }))
    }
  } finally {
    gridSaving.value = false
  }
}

/** A failed cell save as words ('このスタッフの他のシフトと時間が重複しています'),
 * not 'API error 400'. */
function saveFailureText(err: unknown): string {
  if (err instanceof ApiError) return apiErrorText(err)
  return err instanceof Error ? err.message : String(err)
}

async function handlePublishMonth() {
  if (dirtyCount.value > 0) {
    ElMessage.warning(t('scheduling.savePendingBeforePublishHint'))
    return
  }
  if (!gridPeriod.value) {
    ElMessage.warning(t('scheduling.savePendingBeforePublishHint'))
    return
  }
  const isRepublish = gridPeriod.value.status === 'published'
  try {
    await ElMessageBox.confirm(
      isRepublish ? t('scheduling.republishMonthConfirm') : t('scheduling.publishMonthConfirm'),
      t('common.confirm'),
      { type: 'warning', confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel') },
    )
  } catch { return }
  gridPeriod.value = await publishSchedulePeriod(gridPeriod.value.id)
  if (auth.hasFeature('attendance')) {
    const result = await generateActualRecords(gridPeriod.value.id)
    ElMessage.success(t('scheduling.publishAndGenerateResult', { created: result.created }))
  } else {
    ElMessage.success(t('common.savedSuccess'))
  }
}

const printRoot = ref<HTMLElement>()
// Landscape, and floored at 0.6 rather than forced to exactly one page — a
// full month's schedule for many staff is long enough that squeezing it
// onto a single page would make it illegible; beyond that floor it's
// allowed to legitimately continue onto further (non-blank) pages.
const { fitAndPrint } = usePrintFit(printRoot, {
  marginMm: 8, pageWidthMm: 297, pageHeightMm: 210, minScale: 0.6,
})

// e.g. "心斎橋店-2026年08月-シフト表"
async function printGrid() {
  const [year, month] = gridMonth.value.split('-')
  const originalTitle = document.title
  document.title = `${branchLabel(activeBranchId.value)}-${year}年${month}月-${t('scheduling.printFileSuffix')}`
  await fitAndPrint()
  document.title = originalTitle
}

// Actual work records moved cleanly into AttendanceView.vue so managers have
// one single authoritative place for attendance & payroll pre-checks.

// ---- Shift templates & attendance rules -------------------------------------

const templateDialogVisible = ref(false)
const templateForm = reactive<{ id: string } & ShiftTemplateInput>({
  id: '', branchId: '', name: '', startTime: '10:00', endTime: '15:00', breakMinutes: 0,
  color: 'blue', sortOrder: 0, active: true,
})
const templateFormShift = computed<ShiftTimes>(() => ({
  start: templateForm.startTime, end: templateForm.endTime, breakMinutes: Number(templateForm.breakMinutes) || 0,
  crossesMidnight: endsNextDay(templateForm.startTime, templateForm.endTime),
}))
const templateFormError = computed(() => shiftTimesError(templateFormShift.value))

async function reloadTemplates() {
  templates.value = await fetchShiftTemplates(activeBranchId.value)
}

function openTemplateDialog(tpl?: ShiftTemplate) {
  Object.assign(templateForm, tpl
    ? { ...tpl }
    : {
        id: '', branchId: activeBranchId.value, name: '', startTime: '10:00', endTime: '15:00', breakMinutes: 0,
        color: SHIFT_TEMPLATE_COLORS[templates.value.length % SHIFT_TEMPLATE_COLORS.length] ?? 'blue',
        sortOrder: templates.value.length + 1, active: true,
      })
  templateDialogVisible.value = true
}

// A double click on 保存 used to create the same template twice.
const savingTemplate = ref(false)

async function saveTemplate() {
  if (templateFormError.value || savingTemplate.value) return
  const payload: ShiftTemplateInput = {
    branchId: activeBranchId.value, name: templateForm.name.trim(), startTime: templateForm.startTime,
    endTime: templateForm.endTime, breakMinutes: Number(templateForm.breakMinutes) || 0,
    color: templateForm.color, sortOrder: templateForm.sortOrder, active: templateForm.active,
  }
  savingTemplate.value = true
  try {
    if (templateForm.id) await updateShiftTemplate(templateForm.id, payload)
    else await createShiftTemplate(payload)
    templateDialogVisible.value = false
    ElMessage.success(t('common.savedSuccess'))
    await reloadTemplates()
  } catch (err) {
    ElMessage.error(apiErrorText(err, 'common.saveFailed'))
  } finally {
    savingTemplate.value = false
  }
}

async function setTemplateActive(tpl: ShiftTemplate, active: boolean) {
  await updateShiftTemplate(tpl.id, { ...tpl, active })
  await reloadTemplates()
}

async function handleDeleteTemplate(tpl: ShiftTemplate) {
  try {
    await ElMessageBox.confirm(t('scheduling.deleteTemplateConfirm'), t('common.confirm'), {
      type: 'warning', confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel'),
    })
  } catch { return }
  await deleteShiftTemplate(tpl.id)
  if (brush.value === tpl.id) brush.value = 'edit'
  ElMessage.success(t('common.savedSuccess'))
  await reloadTemplates()
}

// Attendance rules are head-office policy: the server lets only admin
// change them, and the form is read-only for a branch account to match.
const rulesForm = reactive({
  lateGraceMinutes: 0, earlyLeaveGraceMinutes: 0, attendanceDayCutoverHour: 5, selfPunchEnabled: true,
})
const rulesSaving = ref(false)

watch(scheduleSetting, (setting) => {
  if (!setting) return
  rulesForm.lateGraceMinutes = setting.lateGraceMinutes
  rulesForm.earlyLeaveGraceMinutes = setting.earlyLeaveGraceMinutes
  rulesForm.attendanceDayCutoverHour = setting.attendanceDayCutoverHour
  rulesForm.selfPunchEnabled = setting.selfPunchEnabled
})

async function saveRules() {
  rulesSaving.value = true
  try {
    scheduleSetting.value = await updateBranchScheduleSetting(activeBranchId.value, { ...rulesForm })
    ElMessage.success(t('common.savedSuccess'))
  } finally {
    rulesSaving.value = false
  }
}

// ---- Boot -------------------------------------------------------------------

async function loadAll() {
  await loadStaff()
  await loadGrid()
}

onMounted(async () => {
  window.addEventListener('mouseup', stopPainting)
  await branchStore.ensureLoaded()
  if (!isAdmin.value) activeBranchId.value = auth.branchId ?? activeBranchId.value
  else if (!activeBranchId.value) activeBranchId.value = branchStore.list[0]?.id ?? ''
  await loadAll()
})

onBeforeUnmount(() => {
  window.removeEventListener('mouseup', stopPainting)
})

// Switching branch reloads the grid, so unsaved cells would be lost: ask,
// and put the old branch back when the user wants to keep editing.
let revertingBranch = false
watch(activeBranchId, async (_next, previous) => {
  if (revertingBranch) { revertingBranch = false; return }
  if (dirtyCount.value > 0 && !(await confirmDiscardChanges())) {
    revertingBranch = true
    activeBranchId.value = previous
    return
  }
  await loadAll()
})
</script>

<template>
  <div class="scheduling-view">
    <div class="card">
      <!-- Senior-Friendly Top Command Deck: Huge Month Stepper + Prominent View Mode Pills + Save/Publish -->
      <div class="mgr-top-deck no-print">
        <div class="mgr-deck-left">
          <el-select v-if="isAdmin" v-model="activeBranchId" class="branch-select">
            <el-option v-for="b in branchStore.list" :key="b.id" :value="b.id" :label="branchDisplayName(b, locale)" />
          </el-select>
          <span v-else class="branch-badge branch-badge-lg">{{ branchLabel(activeBranchId) }}</span>

          <div class="month-hero-nav">
            <el-button :icon="ArrowLeft" class="month-step-btn" @click="stepGridMonth(-1)">
              {{ t('scheduling.prevMonthBtn') }}
            </el-button>
            <div class="month-hero-picker">
              <span class="month-hero-text">{{ gridMonthLabel }}</span>
              <el-date-picker
                v-model="gridMonth"
                type="month"
                value-format="YYYY-MM"
                :clearable="false"
                class="month-picker-overlay"
              />
            </div>
            <el-button class="month-step-btn" @click="stepGridMonth(1)">
              {{ t('scheduling.nextMonthBtn') }}<el-icon class="el-icon--right"><ArrowRight /></el-icon>
            </el-button>
          </div>

          <el-tag
            v-if="gridPeriod?.status === 'published'"
            type="success"
            effect="dark"
            size="large"
            round
          >
            {{ t('scheduling.status.published') }} v{{ gridPeriod.version }}
          </el-tag>
          <el-tag v-else type="warning" effect="light" size="large" round>
            {{ gridPeriod ? t(`scheduling.status.${gridPeriod.status}`) : t('scheduling.statusNotCreated') }}
          </el-tag>
        </div>

        <div class="mgr-deck-actions">
          <span v-if="dirtyCount > 0" class="dirty-pill">{{ t('scheduling.unsavedChanges', { count: dirtyCount }) }}</span>
          <el-button type="primary" size="large" :loading="gridSaving" :disabled="dirtyCount === 0" @click="saveDraft">
            {{ t('scheduling.saveDraft') }}
          </el-button>
          <el-button type="success" size="large" @click="handlePublishMonth">
            {{ t('scheduling.publishMonth') }}
          </el-button>
        </div>
      </div>

      <el-tabs v-model="activeTab">
        <el-tab-pane :label="t('scheduling.shiftsTab')" name="grid">
          <!-- Big, Unmistakable View Mode Bar (Week / Half-Month / Full Month) -->
          <div class="view-mode-deck no-print">
            <div class="view-mode-pills" role="tablist" :aria-label="t('scheduling.viewRangeLabel')">
              <button
                v-for="opt in ([
                  { key: 'week', label: t('scheduling.rangeWeek') },
                  { key: 'firstHalf', label: t('scheduling.rangeFirstHalf') },
                  { key: 'secondHalf', label: t('scheduling.rangeSecondHalf') },
                  { key: 'month', label: t('scheduling.rangeMonth') },
                ] as const)"
                :key="opt.key"
                type="button"
                class="view-pill"
                :class="{ active: viewRange === opt.key }"
                @click="viewRange = opt.key"
              >
                {{ opt.label }}
              </button>
            </div>

            <div v-if="viewRange === 'week'" class="week-nav-card">
              <el-button :icon="ArrowLeft" :disabled="weekIndex <= 0" @click="weekIndex -= 1">
                {{ t('scheduling.prevWeekBtn') }}
              </el-button>
              <span class="week-span-badge">
                {{ t('scheduling.weekNumberLabel', { n: weekIndex + 1, total: monthWeeks.length }) }}
                <strong>{{ currentWeekSpanLabel }}</strong>
              </span>
              <el-button :disabled="weekIndex >= monthWeeks.length - 1" @click="weekIndex += 1">
                {{ t('scheduling.nextWeekBtn') }}<el-icon class="el-icon--right"><ArrowRight /></el-icon>
              </el-button>
              <el-button type="primary" plain :disabled="weekIndex <= 0" @click="copyPreviousWeek">
                {{ t('scheduling.copyPreviousWeek') }}
              </el-button>
            </div>
          </div>

          <!-- Step-by-Step Large Stamp Palette (Zero Jargon for Older Managers) -->
          <div class="stamp-deck no-print">
            <div class="brush-bar" role="radiogroup" :aria-label="t('scheduling.brushLabel')">
              <span class="brush-bar-label">{{ t('scheduling.stepSelectShift') }}</span>
              <button
                type="button" class="brush brush-lg brush-inline" :class="{ active: brush === 'edit' }" role="radio"
                :aria-checked="brush === 'edit'" @click="brush = 'edit'"
              >
                <el-icon><Edit /></el-icon>{{ t('scheduling.brushEdit') }}
              </button>
              <button
                type="button" class="brush brush-lg cell-off" :class="{ active: brush === 'off' }" role="radio"
                :aria-checked="brush === 'off'" @click="brush = 'off'"
              >
                ✕ {{ t('scheduling.cellOff') }}
              </button>
              <button
                v-for="tpl in activeTemplates" :key="tpl.id" type="button" class="brush brush-lg"
                :class="[`cell-color-${tpl.color}`, { active: brush === tpl.id }]" role="radio"
                :aria-checked="brush === tpl.id" @click="brush = tpl.id"
              >
                <span class="brush-name">{{ templateLabel(tpl) }}</span>
                <span v-if="tpl.name" class="brush-times">{{ timeRangeLabel(tpl.startTime, tpl.endTime, tpl.crossesMidnight) }}</span>
              </button>
              <el-button v-if="!activeTemplates.length" text type="primary" @click="activeTab = 'templates'">
                {{ t('scheduling.noTemplatesYet') }}
              </el-button>
            </div>
            <div class="active-guide-strip">
              <span class="guide-dot" />
              <span>{{ activeBrushGuide }}</span>
            </div>
          </div>

          <!-- Area Filter (with live counts) + Quick Utilities -->
          <div class="grid-toolbar no-print">
            <div class="area-filter-pills">
              <button
                type="button"
                class="area-pill"
                :class="{ active: areaFilter === 'all' }"
                @click="areaFilter = 'all'"
              >
                {{ t('common.all') }} ({{ areaCounts.all }})
              </button>
              <button
                type="button"
                class="area-pill"
                :class="{ active: areaFilter === 'hall' }"
                @click="areaFilter = 'hall'"
              >
                {{ t('staff.workAreaHall') }} ({{ areaCounts.hall }})
              </button>
              <button
                type="button"
                class="area-pill"
                :class="{ active: areaFilter === 'kitchen' }"
                @click="areaFilter = 'kitchen'"
              >
                {{ t('staff.workAreaKitchen') }} ({{ areaCounts.kitchen }})
              </button>
            </div>
            <el-input
              v-model="staffKeyword"
              clearable
              :prefix-icon="Search"
              :placeholder="t('scheduling.searchStaffPlaceholder')"
              style="width: 185px"
            />
            <el-button @click="adoptAvailability">{{ t('scheduling.adoptAvailabilityBtn') }}</el-button>
            <el-button @click="copyPreviousMonth">{{ t('scheduling.copyPreviousMonth') }}</el-button>
            <el-button @click="openBatchApply">{{ t('scheduling.batchApplyTitle') }}</el-button>
            <div class="grid-toolbar-spacer" />
            <el-button :icon="Download" :loading="pdfExporting" @click="handleDownloadSchedulePdf">{{ t('common.downloadPdf') }}</el-button>
            <el-button :icon="Printer" @click="printGrid">{{ t('common.print') }}</el-button>
            <el-tooltip v-if="auth.hasFeature('attendance') && gridPeriod?.status === 'published'" :content="t('scheduling.generateActualRecordsHint')" placement="top">
              <el-button text @click="handleGenerateActualRecords(gridPeriod)">
                {{ t('scheduling.generateActualRecords') }}
              </el-button>
            </el-tooltip>
          </div>

          <!-- Large-Font Standard Matrix: Prominent Month/Day/Weekday + Dedicated Daily Attendance Row -->
          <div id="print-area" ref="printRoot">
            <div class="print-only print-header">
              <h3>{{ branchLabel(activeBranchId) }} — {{ gridMonthLabel }} {{ t('scheduling.shiftsTab') }}</h3>
            </div>

            <div v-loading="gridLoading" class="grid-scroll matrix-scroll">
              <table class="schedule-grid standard-matrix">
                <thead>
                  <!-- Header Row 1: Big Unambiguous Month/Date + Color-Coded Weekday Pill -->
                  <tr>
                    <th class="sticky-emp-col col-head-emp">
                      <div>{{ t('staff.name') }}</div>
                      <small>{{ gridMonthLabel }}</small>
                    </th>
                    <th
                      v-for="d in visibleDays"
                      :key="d.date"
                      class="col-day-head"
                      :class="{
                        'is-sat': d.weekdayIdx === 6,
                        'is-sun': d.weekdayIdx === 0,
                        'is-today': d.date === todayDateStr,
                      }"
                      :title="t('scheduling.clickDayForTimeline')"
                      @click="timelineDate = d.date"
                    >
                      <div class="dh-date-row">
                        <span class="dh-md">{{ gridMonthNumber }}/{{ d.day }}</span>
                        <span v-if="d.date === todayDateStr" class="today-dot" />
                      </div>
                      <div
                        class="dh-weekday-pill"
                        :class="{ 'wk-sat': d.weekdayIdx === 6, 'wk-sun': d.weekdayIdx === 0 }"
                      >
                        {{ weekdayShortNames[d.weekdayIdx] }}
                      </div>
                    </th>
                    <th class="col-hours-head">
                      <div>{{ t('scheduling.monthSummaryCol') }}</div>
                      <small>{{ t('scheduling.daysAndHoursCol') }}</small>
                    </th>
                  </tr>
                  <!-- Header Row 2 (Sticky): Dedicated High-Visibility Daily Attendance Headcount Row -->
                  <tr class="cov-summary-row">
                    <th class="sticky-emp-col cov-summary-label">
                      <div class="cov-title">{{ t('scheduling.dailyHeadcountRow') }}</div>
                      <small>{{ t('scheduling.clickDayForTimelineShort') }}</small>
                    </th>
                    <th
                      v-for="d in visibleDays"
                      :key="`cov-${d.date}`"
                      class="cov-summary-cell"
                      :class="{
                        'cov-zero': dayCoverageSummary(d.date).total === 0,
                        'cov-low': dayCoverageSummary(d.date).total === 1,
                        'cov-ok': dayCoverageSummary(d.date).total >= 2,
                      }"
                      :title="t('scheduling.clickDayForTimeline')"
                      @click="timelineDate = d.date"
                    >
                      <div class="cov-total-pill">
                        {{ dayCoverageSummary(d.date).total }}<small>{{ t('scheduling.personUnit') }}</small>
                      </div>
                      <div class="cov-ld-line">
                        <span>{{ t('scheduling.lunchShort') }}{{ dayCoverageSummary(d.date).lunch }}</span>
                        <span class="cov-sep">/</span>
                        <span>{{ t('scheduling.dinnerShort') }}{{ dayCoverageSummary(d.date).dinner }}</span>
                      </div>
                    </th>
                    <th class="cov-summary-avg">
                      <div>{{ averageDailyHeadcount }}<small>{{ t('scheduling.personUnit') }}</small></div>
                      <small>{{ t('scheduling.dailyAvgShort') }}</small>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="emp in filteredStaff" :key="emp.id">
                    <td class="sticky-emp-col emp-info-cell">
                      <div class="emp-name-line">
                        <strong>{{ emp.name }}</strong>
                        <span class="area-dot" :class="emp.workArea">
                          {{ t(`staff.workArea${emp.workArea === 'kitchen' ? 'Kitchen' : 'Hall'}`).slice(0, 2) }}
                        </span>
                      </div>
                      <div class="emp-sub-line">
                        <span>{{ employeeVisibleDays(emp.id) }}{{ t('myShifts.daysUnit') }} · {{ formatHours(employeeVisibleMinutes(emp.id)) }}</span>
                        <span v-if="exceedsWeeklyLimit(emp)" class="limit-warn">
                          {{ t('scheduling.weeklyLimitExceeded', { max: employeeMaxWeekHours(emp.id), limit: emp.weeklyHoursLimit }) }}
                        </span>
                      </div>
                    </td>
                    <td
                      v-for="d in visibleDays"
                      :key="d.date"
                      class="col-day-cell cell"
                      :class="[cellClass(getCell(emp.id, d.date)), {
                        'cell-conflict': hasAvailabilityConflict(emp.id, d.date),
                        'cell-dirty': getCell(emp.id, d.date).dirty,
                        'cell-weekend': d.weekdayIdx === 0 || d.weekdayIdx === 6,
                      }]"
                      :title="cellTooltip(emp.id, d.date)"
                      tabindex="0"
                      role="button"
                      @mousedown.prevent="handleCellMouseDown(emp.id, d.date)"
                      @mouseenter="handleCellMouseEnter(emp.id, d.date)"
                      @keydown.enter.prevent="handleCellClick(emp.id, d.date)"
                    >
                      <template v-if="getCell(emp.id, d.date).shift">
                        <span class="cell-label">{{ cellLabel(getCell(emp.id, d.date)) }}</span>
                        <span v-if="cellSubLabel(getCell(emp.id, d.date))" class="cell-sub">{{ cellSubLabel(getCell(emp.id, d.date)) }}</span>
                      </template>
                      <template v-else>
                        <span
                          v-if="availabilityFor(emp.id, d.date)"
                          class="avail-hint"
                          :class="availabilityFor(emp.id, d.date)?.availability"
                        >
                          {{ availabilityFor(emp.id, d.date)?.availability === 'day_off' ? t('scheduling.availOffShort') : t('scheduling.availOkShort') }}
                        </span>
                        <span v-else class="cell-label cell-off-text">{{ t('scheduling.cellOff') }}</span>
                      </template>
                    </td>
                    <td class="col-hours-cell count-cell total">
                      <div class="month-tot-hours">{{ formatHours(employeeMonthMinutes(emp.id)) }}</div>
                      <div class="month-tot-days">{{ employeeMonthDays(emp.id) }}{{ t('myShifts.daysUnit') }}</div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </el-tab-pane>

        <el-tab-pane :label="t('scheduling.templatesTab')" name="templates">
          <el-alert type="info" :closable="false" show-icon class="notice-alert">
            {{ t('scheduling.templatesHint') }}
          </el-alert>
          <div class="tab-header">
            <div class="grid-toolbar-spacer" />
            <el-button type="primary" :icon="Plus" @click="openTemplateDialog()">{{ t('scheduling.addTemplate') }}</el-button>
          </div>
          <el-table :data="templates" :empty-text="t('scheduling.noTemplates')">
            <el-table-column :label="t('scheduling.templateName')" min-width="160">
              <template #default="{ row }">
                <span class="template-swatch" :class="`cell-color-${row.color}`" aria-hidden="true" />
                {{ row.name || t('scheduling.templateUnnamed') }}
              </template>
            </el-table-column>
            <el-table-column :label="t('scheduling.templateTime')" min-width="140">
              <template #default="{ row }">{{ timeRangeLabel(row.startTime, row.endTime, row.crossesMidnight) }}</template>
            </el-table-column>
            <el-table-column :label="t('scheduling.plannedBreakMinutes')" width="110" align="right">
              <template #default="{ row }">{{ row.breakMinutes }}</template>
            </el-table-column>
            <el-table-column :label="t('scheduling.paidHours')" width="100" align="right">
              <template #default="{ row }">
                {{ formatHours(paidMinutes({ start: row.startTime, end: row.endTime, breakMinutes: row.breakMinutes, crossesMidnight: row.crossesMidnight })) }}
              </template>
            </el-table-column>
            <el-table-column :label="t('scheduling.templateActive')" width="100">
              <template #default="{ row }">
                <el-switch :model-value="row.active" @change="(v: string | number | boolean) => setTemplateActive(row, Boolean(v))" />
              </template>
            </el-table-column>
            <el-table-column :label="t('common.actions')" width="110">
              <template #default="{ row }">
                <el-button circle text :icon="Edit" size="small" :aria-label="t('common.edit')" @click="openTemplateDialog(row)" />
                <el-button circle text :icon="Delete" size="small" :aria-label="t('common.delete')" @click="handleDeleteTemplate(row)" />
              </template>
            </el-table-column>
          </el-table>

          <section v-if="auth.hasFeature('attendance')" class="rules-section">
            <h4>{{ t('scheduling.attendanceRules') }}</h4>
            <p class="rules-hint">{{ isAdmin ? t('scheduling.attendanceRulesHint') : t('scheduling.attendanceRulesAdminOnly') }}</p>
            <el-form label-position="top" class="rules-form" :disabled="!isAdmin">
              <el-form-item :label="t('scheduling.lateGraceMinutes')">
                <el-input-number v-model="rulesForm.lateGraceMinutes" :min="0" :max="240" />
              </el-form-item>
              <el-form-item :label="t('scheduling.earlyLeaveGraceMinutes')">
                <el-input-number v-model="rulesForm.earlyLeaveGraceMinutes" :min="0" :max="240" />
              </el-form-item>
              <el-form-item :label="t('scheduling.cutoverHour')">
                <el-input-number v-model="rulesForm.attendanceDayCutoverHour" :min="0" :max="23" />
                <div class="field-hint">{{ t('scheduling.cutoverHourHint', { hour: rulesForm.attendanceDayCutoverHour }) }}</div>
              </el-form-item>
              <el-form-item :label="t('scheduling.selfPunchEnabled')">
                <el-switch v-model="rulesForm.selfPunchEnabled" />
              </el-form-item>
            </el-form>
            <el-button v-if="isAdmin" type="primary" :loading="rulesSaving" @click="saveRules">{{ t('common.save') }}</el-button>
          </section>
        </el-tab-pane>
      </el-tabs>
    </div>

    <el-dialog
      v-model="cellEditor.visible"
      :close-on-click-modal="false" width="420px"
      :title="t('scheduling.cellEditorTitle', { name: employeeName(cellEditor.employeeId), date: cellEditor.date })"
    >
      <div v-if="activeTemplates.length" class="editor-templates">
        <button
          v-for="tpl in activeTemplates" :key="tpl.id" type="button" class="brush"
          :class="`cell-color-${tpl.color}`" @click="applyEditorTemplate(tpl)"
        >
          <span class="brush-name">{{ templateLabel(tpl) }}</span>
          <span v-if="tpl.name" class="brush-times">{{ timeRangeLabel(tpl.startTime, tpl.endTime, tpl.crossesMidnight) }}</span>
        </button>
        <button type="button" class="brush cell-off" @click="applyEditorOff">{{ t('scheduling.cellOff') }}</button>
      </div>
      <h5 class="editor-subtitle">{{ t('scheduling.customTime') }}</h5>
      <el-form label-position="top">
        <div class="form-grid-2">
          <el-form-item :label="t('scheduling.startTime')">
            <el-time-picker v-model="cellEditor.start" value-format="HH:mm" format="HH:mm" :clearable="false" style="width: 100%" />
          </el-form-item>
          <el-form-item :label="t('scheduling.endTime')">
            <el-time-picker v-model="cellEditor.end" value-format="HH:mm" format="HH:mm" :clearable="false" style="width: 100%" />
          </el-form-item>
        </div>
        <el-form-item :label="t('scheduling.plannedBreakMinutes')">
          <el-input-number v-model="cellEditor.breakMinutes" :min="0" :step="15" />
        </el-form-item>
      </el-form>
      <p class="editor-summary" :class="{ error: cellEditorError }">
        <template v-if="cellEditorError">{{ t(`scheduling.conflicts.${cellEditorError}`) }}</template>
        <template v-else>
          {{ timeRangeLabel(cellEditorShift.start, cellEditorShift.end, cellEditorShift.crossesMidnight) }}
          · {{ formatHours(paidMinutes(cellEditorShift)) }}
        </template>
      </p>
      <template #footer>
        <el-button @click="cellEditor.visible = false">{{ t('common.cancel') }}</el-button>
        <el-button v-if="getCell(cellEditor.employeeId, cellEditor.date).shift" @click="applyEditorOff">
          {{ t('scheduling.clearCell') }}
        </el-button>
        <el-button type="primary" :disabled="!!cellEditorError" @click="applyEditorCustom">{{ t('scheduling.applyCustom') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="templateDialogVisible" :close-on-click-modal="false" width="420px" :title="templateForm.id ? t('scheduling.editTemplate') : t('scheduling.addTemplate')">
      <el-form label-position="top">
        <el-form-item :label="t('scheduling.templateName')">
          <el-input v-model="templateForm.name" maxlength="40" :placeholder="t('scheduling.templateNamePlaceholder')" />
        </el-form-item>
        <div class="form-grid-2">
          <el-form-item :label="t('scheduling.startTime')">
            <el-time-picker v-model="templateForm.startTime" value-format="HH:mm" format="HH:mm" :clearable="false" style="width: 100%" />
          </el-form-item>
          <el-form-item :label="t('scheduling.endTime')">
            <el-time-picker v-model="templateForm.endTime" value-format="HH:mm" format="HH:mm" :clearable="false" style="width: 100%" />
          </el-form-item>
        </div>
        <el-form-item :label="t('scheduling.plannedBreakMinutes')">
          <el-input-number v-model="templateForm.breakMinutes" :min="0" :step="15" />
        </el-form-item>
        <el-form-item :label="t('scheduling.templateColor')">
          <div class="color-choices" role="radiogroup">
            <button
              v-for="color in SHIFT_TEMPLATE_COLORS" :key="color" type="button" class="color-choice"
              :class="[`cell-color-${color}`, { active: templateForm.color === color }]" role="radio"
              :aria-checked="templateForm.color === color" :aria-label="t(`scheduling.colors.${color}`)"
              @click="templateForm.color = color"
            />
          </div>
        </el-form-item>
      </el-form>
      <p class="editor-summary" :class="{ error: templateFormError }">
        <template v-if="templateFormError">{{ t(`scheduling.conflicts.${templateFormError}`) }}</template>
        <template v-else>
          {{ timeRangeLabel(templateFormShift.start, templateFormShift.end, templateFormShift.crossesMidnight) }}
          · {{ formatHours(paidMinutes(templateFormShift)) }}
        </template>
      </p>
      <template #footer>
        <el-button @click="templateDialogVisible = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :disabled="!!templateFormError" :loading="savingTemplate" @click="saveTemplate">{{ t('common.save') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="batchDialogVisible" :close-on-click-modal="false" :title="t('scheduling.batchApplyTitle')" width="420px">
      <el-form label-position="top">
        <el-form-item :label="t('scheduling.batchApplyEmployee')">
          <el-select v-model="batchApply.employeeId" style="width: 100%">
            <el-option v-for="s in staffList" :key="s.id" :value="s.id" :label="s.name" />
          </el-select>
        </el-form-item>
        <div class="form-grid-2">
          <el-form-item :label="t('scheduling.batchApplyRangeStart')">
            <el-date-picker v-model="batchApply.rangeStart" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
          </el-form-item>
          <el-form-item :label="t('scheduling.batchApplyRangeEnd')">
            <el-date-picker v-model="batchApply.rangeEnd" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
          </el-form-item>
        </div>
        <el-form-item :label="t('scheduling.batchApplyState')">
          <el-select v-model="batchApply.choice" style="width: 100%">
            <el-option v-for="tpl in activeTemplates" :key="tpl.id" :value="tpl.id" :label="templateLabel(tpl)" />
            <el-option value="custom" :label="t('scheduling.customTime')" />
            <el-option value="off" :label="t('scheduling.cellOff')" />
          </el-select>
        </el-form-item>
        <template v-if="batchApply.choice === 'custom'">
          <div class="form-grid-2">
            <el-form-item :label="t('scheduling.startTime')">
              <el-time-picker v-model="batchApply.start" value-format="HH:mm" format="HH:mm" :clearable="false" style="width: 100%" />
            </el-form-item>
            <el-form-item :label="t('scheduling.endTime')">
              <el-time-picker v-model="batchApply.end" value-format="HH:mm" format="HH:mm" :clearable="false" style="width: 100%" />
            </el-form-item>
          </div>
          <el-form-item :label="t('scheduling.plannedBreakMinutes')">
            <el-input-number v-model="batchApply.breakMinutes" :min="0" :step="15" />
          </el-form-item>
          <p v-if="batchCustomError" class="editor-summary error">{{ t(`scheduling.conflicts.${batchCustomError}`) }}</p>
        </template>
      </el-form>
      <template #footer>
        <el-button @click="batchDialogVisible = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :disabled="!!batchCustomError" @click="applyBatchRange">{{ t('scheduling.batchApplyButton') }}</el-button>
      </template>
    </el-dialog>

    <!-- Single-Day 24h Gantt Timeline Drawer (peak-hour coverage at a glance) -->
    <el-drawer
      :model-value="!!timelineDate"
      :title="timelineDate ? `${timelineDate} ${t('scheduling.timelineTitle')}` : ''"
      size="min(760px, 96vw)"
      @update:model-value="(v: boolean) => { if (!v) timelineDate = null }"
    >
      <div v-if="timelineDate" class="timeline-wrap">
        <div class="tl-hours-head">
          <div class="tl-emp-col"><el-icon><Clock /></el-icon> {{ t('staff.name') }}</div>
          <div class="tl-track-head">
            <span v-for="h in TIMELINE_HOURS" :key="h" class="tl-h-cell">{{ h >= 24 ? h - 24 : h }}</span>
          </div>
        </div>
        <div v-if="timelineRows.length" class="tl-rows">
          <div v-for="row in timelineRows" :key="row.emp.id" class="tl-row">
            <div class="tl-emp-col">
              <strong>{{ row.emp.name }}</strong>
              <small>{{ row.shift.start }}–{{ row.shift.end }}</small>
            </div>
            <div class="tl-track">
              <div
                class="tl-bar"
                :class="cellClass({ shift: row.shift, shiftId: null, dirty: false })"
                :style="timelineBarStyle(row.shift)"
              >
                {{ row.shift.start }}–{{ row.shift.end }}
              </div>
            </div>
          </div>
        </div>
        <el-empty v-else :image-size="56" :description="t('scheduling.noShiftsOnDay')" />

        <div class="tl-footer">
          <div class="tl-emp-col"><strong>{{ t('scheduling.hourlyHeadcount') }}</strong></div>
          <div class="tl-track-head">
            <span
              v-for="h in TIMELINE_HOURS"
              :key="h"
              class="tl-count-cell"
              :class="{ busy: timelineHourlyCount(h) >= 4, low: timelineHourlyCount(h) === 1 }"
            >
              {{ timelineHourlyCount(h) }}
            </span>
          </div>
        </div>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.form-header {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.branch-badge {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0 14px;
  height: 32px;
  display: inline-flex;
  align-items: center;
}

.tab-header {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 14px;
}

.exception-toggle-label {
  font-size: 13px;
  color: var(--text-secondary);
}

.notice-alert {
  margin-bottom: 14px;
}

.form-grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.grid-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}

.grid-toolbar-spacer {
  flex: 1;
}

.cell-click-hint {
  font-size: 12.5px;
  color: var(--text-tertiary);
}

.dirty-indicator {
  font-size: 12.5px;
  color: var(--danger);
  font-weight: 600;
}

.planned-time {
  color: var(--text-tertiary);
}

.actual-deviates {
  color: var(--danger);
  font-weight: 600;
}

.planned-reference {
  margin: -4px 0 12px;
  font-size: 12.5px;
  color: var(--text-secondary);
  background: var(--surface-alt);
  border-radius: var(--radius-sm);
  padding: 8px 10px;
}

.grid-scroll {
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
}

.area-section + .area-section {
  margin-top: 20px;
}

/* overflow-x makes this box the scroll container its sticky header sticks
   to — and the box never scrolled vertically, so on a page scroll the staff
   names went off screen with it. Capped to the viewport, the box scrolls
   itself and the header row stays put. Print resets it (see @media print). */
.area-grid-scroll {
  max-height: calc(100vh - 140px);
  overflow: auto;
}

.area-section h4 {
  margin: 0 0 8px;
  font-size: 14px;
}

.transposed-grid {
  min-width: 100%;
}

.col-date,
.col-weekday {
  position: sticky;
  background: var(--surface);
  z-index: 1;
}

.col-date {
  left: 0;
  min-width: 66px;
}

.col-weekday {
  left: 66px;
  min-width: 52px;
}

.schedule-grid thead .col-date,
.schedule-grid thead .col-weekday {
  z-index: 3;
  background: var(--surface-alt);
}

.col-person {
  min-width: 92px;
}

.col-count {
  min-width: 72px;
}

.schedule-grid {
  border-collapse: collapse;
  font-size: 12.5px;
  white-space: nowrap;
}

.schedule-grid th,
.schedule-grid td {
  border: 1px solid var(--border);
  padding: 4px 6px;
  text-align: center;
}

.schedule-grid thead th {
  background: var(--surface-alt);
  position: sticky;
  top: 0;
  z-index: 2;
}

.col-employee {
  position: sticky;
  left: 0;
  background: var(--surface);
  z-index: 1;
  min-width: 150px;
  text-align: left;
}

.schedule-grid thead .col-employee {
  z-index: 3;
  background: var(--surface-alt);
}

.employee-cell {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.employee-cell-actions {
  display: flex;
  gap: 2px;
}

.col-day {
  min-width: 46px;
}

.weekday {
  font-size: 10.5px;
  color: var(--text-tertiary);
}

.cell {
  cursor: pointer;
  user-select: none;
  transition: background-color 0.1s;
}

.cell-off {
  color: var(--text-tertiary);
}

.cell-label,
.cell-sub {
  display: block;
  line-height: 1.25;
}

.cell-sub {
  font-size: 10.5px;
  opacity: 0.8;
}

/* A time typed by hand rather than placed from a template. */
.cell-custom {
  background: var(--surface-alt);
  color: var(--text-primary);
  box-shadow: inset 0 0 0 1px var(--border-strong, var(--border));
}

/* Template colours — shared by grid cells, the brush bar and the swatches. */
.cell-color-blue { background: rgba(0, 113, 227, 0.12); color: #0058b0; }
.cell-color-green { background: rgba(30, 166, 114, 0.15); color: #137a52; }
.cell-color-orange { background: rgba(255, 159, 10, 0.18); color: #9a5a00; }
.cell-color-purple { background: rgba(137, 80, 220, 0.14); color: #6a36b8; }
.cell-color-red { background: rgba(224, 57, 62, 0.12); color: #b3262b; }
.cell-color-teal { background: rgba(0, 150, 160, 0.14); color: #00707a; }
.cell-color-gray { background: rgba(120, 120, 128, 0.15); color: #55555c; }

/* Same hues, lighter text, so the labels stay readable on a dark surface. */
html[data-theme='dark'] .cell-color-blue { background: rgba(10, 132, 255, 0.22); color: #7cb8ff; }
html[data-theme='dark'] .cell-color-green { background: rgba(48, 209, 88, 0.2); color: #6fe08f; }
html[data-theme='dark'] .cell-color-orange { background: rgba(255, 159, 10, 0.22); color: #ffc261; }
html[data-theme='dark'] .cell-color-purple { background: rgba(191, 90, 242, 0.22); color: #d49bf7; }
html[data-theme='dark'] .cell-color-red { background: rgba(255, 69, 58, 0.2); color: #ff8c84; }
html[data-theme='dark'] .cell-color-teal { background: rgba(64, 200, 224, 0.2); color: #7fdcea; }
html[data-theme='dark'] .cell-color-gray { background: rgba(152, 152, 157, 0.2); color: #c7c7cc; }

.cell-dirty {
  outline: 2px dashed var(--accent);
  outline-offset: -3px;
}

.cell:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: -2px;
}

.brush-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 10px;
}

.brush-bar-label {
  font-size: 12.5px;
  color: var(--text-secondary);
  margin-right: 2px;
}

.brush {
  display: inline-flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  gap: 1px;
  min-height: 36px;
  padding: 4px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface);
  color: var(--text-primary);
  font-size: 12.5px;
  line-height: 1.2;
  cursor: pointer;
}

.brush .el-icon {
  margin-right: 4px;
}

.brush.brush-inline {
  flex-direction: row;
  align-items: center;
}

.brush.active {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent);
}

.brush-name {
  font-weight: 600;
}

.brush-times {
  font-size: 11px;
  opacity: 0.85;
}

.editor-templates {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 14px;
}

.editor-subtitle {
  margin: 0 0 6px;
  font-size: 13px;
  color: var(--text-secondary);
}

.editor-summary {
  margin: 0;
  font-size: 13px;
  color: var(--text-secondary);
}

.editor-summary.error {
  color: var(--danger);
}

.template-swatch {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 3px;
  margin-right: 6px;
  vertical-align: -1px;
}

.color-choices {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.color-choice {
  width: 32px;
  height: 32px;
  border-radius: 8px;
  border: 1px solid var(--border);
  cursor: pointer;
}

.color-choice.active {
  box-shadow: 0 0 0 2px var(--accent);
}

/* Swatches show the template colour at full strength (its text colour),
   not the pale cell background, so the hues are easy to tell apart. */
.template-swatch[class*='cell-color-'],
.color-choice[class*='cell-color-'],
html[data-theme='dark'] .template-swatch[class*='cell-color-'],
html[data-theme='dark'] .color-choice[class*='cell-color-'] {
  background: currentColor;
}

.rules-section {
  margin-top: 24px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
}

.rules-section h4 {
  margin: 0 0 4px;
}

.rules-hint,
.field-hint {
  font-size: 12.5px;
  color: var(--text-tertiary);
  margin: 0 0 10px;
  line-height: 1.5;
}

.field-hint {
  margin: 4px 0 0;
  width: 100%;
}

.rules-form {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 0 16px;
  max-width: 900px;
}

.schedule-grid tfoot th,
.schedule-grid tfoot td {
  background: var(--surface-alt);
  font-weight: 600;
}

.cell-conflict {
  box-shadow: inset 0 0 0 2px var(--danger);
}

.count-cell {
  color: var(--text-secondary);
  font-size: 11.5px;
}

.count-cell.total {
  font-weight: 700;
  color: var(--text-primary);
}

.print-only {
  display: none;
}

.print-header {
  margin-bottom: 10px;
}

.print-header h3 {
  margin: 0;
  font-size: 15px;
}

/* ---- Senior-Friendly Manager Command Deck & High-Visibility Matrix ---- */
.mgr-top-deck {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding-bottom: 14px;
  margin-bottom: 8px;
  border-bottom: 1px solid var(--border);
}

.mgr-deck-left,
.mgr-deck-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.branch-select {
  width: 175px;
}

.branch-badge-lg {
  height: 40px;
  font-size: 14.5px;
  padding: 0 16px;
}

.month-hero-nav {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: var(--surface-alt);
  border: 1.5px solid var(--border);
  border-radius: 12px;
  padding: 3px;
}

.month-step-btn {
  border: none !important;
  background: transparent !important;
  font-weight: 700;
  font-size: 13.5px;
  height: 34px;
  padding: 0 10px !important;
}

.month-hero-picker {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 126px;
  height: 34px;
  padding: 0 12px;
  border-radius: 9px;
  background: var(--surface);
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.08);
  cursor: pointer;
}

.month-hero-text {
  font-size: 18px;
  font-weight: 800;
  color: var(--text-primary);
  letter-spacing: 0.02em;
  white-space: nowrap;
}

.month-picker-overlay {
  position: absolute !important;
  inset: 0;
  width: 100% !important;
  height: 100% !important;
  opacity: 0;
  cursor: pointer;
}

.dirty-pill {
  font-size: 13px;
  font-weight: 700;
  color: #dc2626;
  background: rgba(220, 38, 38, 0.12);
  border: 1px solid rgba(220, 38, 38, 0.3);
  border-radius: 999px;
  padding: 5px 12px;
}

.view-mode-deck {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 12px;
}

.view-mode-pills {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 6px;
  background: var(--surface-alt);
  padding: 4px;
  border-radius: 12px;
  border: 1.5px solid var(--border);
}

.view-pill {
  height: 38px;
  padding: 0 18px;
  border: none;
  border-radius: 9px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 14px;
  font-weight: 700;
  cursor: pointer;
  transition: all 0.15s ease;
  white-space: nowrap;
}

.view-pill:hover {
  color: var(--text-primary);
  background: var(--surface);
}

.view-pill.active {
  background: var(--accent);
  color: #ffffff;
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.16);
}

.week-nav-card {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 6px 12px;
  background: rgba(13, 148, 136, 0.07);
  border: 1.5px solid rgba(13, 148, 136, 0.35);
  border-radius: 12px;
}

.week-span-badge {
  font-size: 14px;
  color: var(--text-secondary);
  padding: 0 6px;
  white-space: nowrap;
}

.week-span-badge strong {
  color: var(--text-primary);
  font-weight: 800;
  margin-left: 6px;
}

.stamp-deck {
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px 14px;
  margin-bottom: 12px;
}

.brush-lg {
  min-height: 44px;
  padding: 6px 14px;
  font-size: 13.5px;
  border-radius: 10px;
}

.active-guide-strip {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text-primary);
}

.guide-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: var(--accent);
  flex-shrink: 0;
}

.area-filter-pills {
  display: inline-flex;
  gap: 4px;
  background: var(--surface-alt);
  padding: 3px;
  border-radius: 9px;
  border: 1px solid var(--border);
}

.area-pill {
  height: 32px;
  padding: 0 12px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
}

.area-pill.active {
  background: var(--surface);
  color: var(--text-primary);
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.1);
}

.matrix-scroll {
  max-height: calc(100vh - 280px);
  overflow: auto;
  border-radius: 10px;
}

.standard-matrix {
  min-width: 100%;
  font-size: 13.5px;
}

.sticky-emp-col {
  position: sticky;
  left: 0;
  z-index: 2;
  background: var(--surface);
  min-width: 178px;
  max-width: 210px;
  text-align: left !important;
  padding: 8px 12px !important;
}

.standard-matrix thead .sticky-emp-col {
  z-index: 5;
  background: var(--surface-alt);
}

.col-head-emp div {
  font-size: 14px;
  font-weight: 800;
}

.col-head-emp small {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--accent);
}

.col-day-head {
  min-width: 86px;
  padding: 8px 6px !important;
  cursor: pointer;
  transition: background-color 0.15s;
}

.col-day-head:hover {
  background: var(--accent-soft) !important;
}

.col-day-head.is-today {
  box-shadow: inset 0 3px 0 #0d9488;
}

.dh-date-row {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
}

.dh-md {
  font-size: 14.5px;
  font-weight: 800;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.col-day-head.is-sat .dh-md {
  color: #1d4ed8;
}

.col-day-head.is-sun .dh-md {
  color: #dc2626;
}

.today-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #0d9488;
}

.dh-weekday-pill {
  display: inline-block;
  margin-top: 4px;
  padding: 1px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 800;
  background: var(--surface);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}

.dh-weekday-pill.wk-sat {
  background: #dbeafe;
  color: #1d4ed8;
  border-color: #93c5fd;
}

.dh-weekday-pill.wk-sun {
  background: #fee2e2;
  color: #dc2626;
  border-color: #fca5a5;
}

/* Dedicated Sticky Daily Attendance Headcount Row */
.cov-summary-row th {
  position: sticky;
  top: 58px;
  z-index: 3;
  background: #f0fdfa !important;
  border-bottom: 2px solid #0d9488 !important;
  padding: 7px 6px !important;
}

html[data-theme='dark'] .cov-summary-row th {
  background: #0f2928 !important;
}

.cov-summary-label {
  z-index: 5 !important;
}

.cov-title {
  font-size: 13.5px;
  font-weight: 800;
  color: #0f766e;
}

html[data-theme='dark'] .cov-title {
  color: #5eead4;
}

.cov-summary-label small {
  display: block;
  font-size: 11px;
  font-weight: 500;
  color: var(--text-tertiary);
}

.cov-summary-cell {
  cursor: pointer;
  transition: filter 0.15s;
}

.cov-summary-cell:hover {
  filter: brightness(0.95);
}

.cov-total-pill {
  display: inline-flex;
  align-items: baseline;
  justify-content: center;
  gap: 1px;
  min-width: 44px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 15px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  background: #ccfbf1;
  color: #0f766e;
}

.cov-total-pill small {
  font-size: 11px;
  font-weight: 700;
}

.cov-summary-cell.cov-zero .cov-total-pill {
  background: #fee2e2;
  color: #b91c1c;
}

.cov-summary-cell.cov-low .cov-total-pill {
  background: #ffedd5;
  color: #c2410c;
}

.cov-ld-line {
  margin-top: 3px;
  font-size: 11.5px;
  font-weight: 700;
  color: var(--text-secondary);
  white-space: nowrap;
}

.cov-sep {
  margin: 0 2px;
  opacity: 0.5;
}

.cov-summary-avg {
  font-size: 14px;
  font-weight: 800;
  color: #0f766e;
}

.cov-summary-avg small {
  display: block;
  font-size: 10.5px;
  font-weight: 600;
  color: var(--text-tertiary);
}

.col-day-cell {
  height: 52px;
  padding: 5px 4px !important;
  font-size: 13px;
}

.col-day-cell .cell-label {
  font-weight: 800;
  font-size: 13px;
}

.col-day-cell .cell-sub {
  font-size: 11px;
  font-weight: 600;
}

.cell-off-text {
  opacity: 0.45;
  font-weight: 500 !important;
}

.col-hours-head,
.col-hours-cell {
  min-width: 78px;
}

.month-tot-hours {
  font-size: 13.5px;
  font-weight: 800;
  color: var(--text-primary);
}

.month-tot-days {
  font-size: 11px;
  font-weight: 600;
  color: var(--text-tertiary);
}

.emp-info-cell {
  white-space: normal;
}

.emp-name-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 14px;
}

.area-dot {
  font-size: 10.5px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: 999px;
  flex-shrink: 0;
}

.area-dot.hall {
  background: rgba(37, 99, 235, 0.12);
  color: #1d4ed8;
}

.area-dot.kitchen {
  background: rgba(234, 88, 12, 0.14);
  color: #c2410c;
}

.emp-sub-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
  margin-top: 3px;
}

.limit-warn {
  background: rgba(220, 38, 38, 0.12);
  color: #dc2626;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
}

.avail-hint {
  display: inline-block;
  font-size: 11.5px;
  font-weight: 700;
  padding: 2px 6px;
  border-radius: 5px;
}

.avail-hint.day_off {
  background: rgba(220, 38, 38, 0.1);
  color: #b91c1c;
}

.avail-hint.available {
  background: rgba(22, 163, 74, 0.12);
  color: #15803d;
}

/* Single-Day 24h Gantt Timeline Drawer */
.timeline-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tl-hours-head,
.tl-row,
.tl-footer {
  display: grid;
  grid-template-columns: 126px 1fr;
  align-items: center;
  gap: 10px;
}

.tl-hours-head {
  padding-bottom: 6px;
  border-bottom: 1.5px solid var(--border);
  font-size: 11.5px;
  font-weight: 700;
  color: var(--text-secondary);
}

.tl-emp-col {
  display: flex;
  flex-direction: column;
  font-size: 12.5px;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
}

.tl-emp-col small {
  font-size: 11px;
  color: var(--text-tertiary);
}

.tl-track-head {
  display: grid;
  grid-template-columns: repeat(18, 1fr);
  text-align: center;
}

.tl-h-cell {
  font-size: 10.5px;
  color: var(--text-tertiary);
  border-left: 1px dashed var(--border);
}

.tl-rows {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tl-track {
  position: relative;
  height: 30px;
  background: var(--surface-alt);
  border-radius: 6px;
  background-image: repeating-linear-gradient(
    to right,
    transparent,
    transparent calc(100% / 18 - 1px),
    var(--border) calc(100% / 18 - 1px),
    var(--border) calc(100% / 18)
  );
}

.tl-bar {
  position: absolute;
  top: 3px;
  bottom: 3px;
  border-radius: 5px;
  font-size: 11px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  white-space: nowrap;
  padding: 0 4px;
}

.tl-footer {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1.5px solid var(--border);
}

.tl-count-cell {
  font-size: 11.5px;
  font-weight: 700;
  padding: 3px 0;
  border-radius: 4px;
  color: var(--text-secondary);
}

.tl-count-cell.busy {
  background: rgba(22, 163, 74, 0.14);
  color: #15803d;
}

.tl-count-cell.low {
  background: rgba(234, 88, 12, 0.14);
  color: #c2410c;
}

@media (max-width: 640px) {
  .scheduling-view,
  .mgr-top-deck,
  .mgr-deck-left,
  .mgr-deck-actions,
  .view-mode-deck,
  .stamp-deck {
    max-width: 100%;
    min-width: 0;
    box-sizing: border-box;
  }

  .mgr-deck-left,
  .mgr-deck-actions,
  .branch-select,
  .month-hero-nav,
  .view-mode-pills,
  .week-nav-card {
    width: 100%;
    max-width: 100%;
    box-sizing: border-box;
  }

  .month-hero-nav {
    justify-content: space-between;
  }

  .month-hero-picker {
    min-width: 0;
    flex: 1 1 auto;
    padding: 0 8px;
  }

  .month-hero-text {
    font-size: 15px;
  }

  .view-pill {
    flex: 1 1 auto;
    padding: 0 10px;
    font-size: 13px;
  }

  .week-span-badge {
    white-space: normal;
  }
}

@media print {
  @page {
    size: A4 landscape;
    margin: 8mm;
  }

  .no-print,
  .form-header,
  :deep(.el-tabs__header) {
    display: none !important;
  }

  .print-only {
    display: block;
  }

  .card {
    box-shadow: none;
    border: 0;
    padding: 0;
  }

  .area-section {
    page-break-inside: avoid;
  }

  .grid-scroll {
    overflow: visible;
    border: none;
    max-height: none;
  }

  .schedule-grid {
    width: 100%;
    table-layout: fixed;
    font-size: 8.5px;
  }

  .schedule-grid th,
  .schedule-grid td {
    padding: 2px 3px;
    border: 1px solid #999;
    color: #000;
    background: #fff !important;
  }

  .col-date,
  .col-weekday,
  .schedule-grid thead .col-date,
  .schedule-grid thead .col-weekday,
  .schedule-grid thead th {
    position: static;
  }
}
</style>
