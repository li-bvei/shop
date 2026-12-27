<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessageBox } from 'element-plus'
import {
  ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Calendar, Delete, Edit, Hide, Menu, Plus, Refresh, Search, Switch, SwitchButton, Tickets, Trophy, User, View,
} from '@element-plus/icons-vue'
import { ApiError, apiErrorText } from '@/api/http'
import {
  deleteDabingRecord, deleteKyotoRecord, fetchDabingMonths, fetchDabingPeople, fetchDabingRecords, fetchDabingStores,
  fetchKyotoBatches, fetchKyotoPeople, fetchKyotoRecords, saveKyotoResults, updateDabingRecord,
  type DabingMonth, type DabingPerson, type DabingRecord, type DabingStore, type KyotoDrawBatch, type KyotoPerson, type KyotoRecord,
} from '@/api/lottery'
import { checkLotterySession, closeLottery, lotteryLocked } from '@/api/lotteryHttp'
import MobileSheet from '@/components/mobile/MobileSheet.vue'
import LotteryBatchForm from '@/components/lottery/LotteryBatchForm.vue'
import LotteryDateField from '@/components/lottery/LotteryDateField.vue'
import LotteryDownloadBar from '@/components/lottery/LotteryDownloadBar.vue'
import LotteryEntrySheet, { type EntryPreset, type EntryResult, type LotteryModule } from '@/components/lottery/LotteryEntrySheet.vue'
import LotteryLock from '@/components/lottery/LotteryLock.vue'
import LotteryPeopleList from '@/components/lottery/LotteryPeopleList.vue'
import LotteryPersonForm from '@/components/lottery/LotteryPersonForm.vue'
import LotteryResultSheet from '@/components/lottery/LotteryResultSheet.vue'
import LotteryWhenPicker from '@/components/lottery/LotteryWhenPicker.vue'
import { useLotteryDates } from '@/composables/useLotteryDates'
import { useLotteryPhones } from '@/composables/useLotteryPhones'
import { useRoutePanels } from '@/composables/useRoutePanels'
import { useTodayJst } from '@/composables/useTodayJst'
import { usePreferenceStore } from '@/stores/preference'
import { addDays, drawTimeMinutes, monthRange, splitPersonName, weekOf, type PersonGroup } from '@/utils/lotteryEntry'
import { downloadLotteryDocument, type DownloadFormat, type LotteryDocument } from '@/utils/lotteryDownload'
import '@/assets/styles/lottery.css'

type Person = DabingPerson | KyotoPerson
type Tab = 'records' | 'people'
/** A month is its own 'YYYY-MM'. */
type RangeKey = 'all' | 'upcoming' | 'last2w' | 'custom' | `${number}-${number}`

const { t } = useI18n()
const panels = useRoutePanels()
const { weekday, shortDay, monthLabel, longDay, daySpan, batchName } = useLotteryDates()
const { showPhones, togglePhones, describePhone } = useLotteryPhones()

// A page left open overnight follows the calendar, unless another day was chosen.
const { today } = useTodayJst((previous, next) => { if (date.value === previous) date.value = next })

const module = ref<LotteryModule>(localStorage.getItem('lottery_module') === 'kyoto' ? 'kyoto' : 'dabing')
const tab = ref<Tab>('records')
watch(module, (value) => { localStorage.setItem('lottery_module', value); window.scrollTo(0, 0) })
watch(tab, () => window.scrollTo(0, 0))

// ---- messages at the bottom, large enough to read, with an undo button ----
const notice = ref<{ text: string; undo?: () => Promise<void> } | null>(null)
let noticeTimer = 0
function notify(text: string, undo?: () => Promise<void>) {
  window.clearTimeout(noticeTimer)
  notice.value = { text, undo }
  noticeTimer = window.setTimeout(() => { notice.value = null }, undo ? 9000 : 5000)
}
function dismissNotice() {
  window.clearTimeout(noticeTimer)
  notice.value = null
}
/** A leftover message must not cover the buttons of what is being opened. */
function openPanel(name: string) {
  dismissNotice()
  return panels.open(name)
}
async function runUndo() {
  const undo = notice.value?.undo
  dismissNotice()
  if (undo) await undo()
}

// ---- loading ----
const state = ref<'loading' | 'ready' | 'failed'>('loading')
/** Rows of the newest request only: an older, slower answer is dropped. */
function latestRows<T>(fetchRows: () => Promise<T[]>) {
  const rows = shallowRef<T[]>([])
  const loading = ref(false)
  let ticket = 0
  async function load() {
    const mine = ++ticket
    loading.value = true
    try {
      const result = await fetchRows()
      if (mine === ticket) rows.value = result
    } finally {
      if (mine === ticket) loading.value = false
    }
  }
  return { rows, loading, load }
}
/** A failed load must not look like "no records": show the retry page. */
async function guarded(job: Promise<unknown>) {
  try { await job } catch { state.value = 'failed' }
}

// ---- master data ----
const stores = ref<DabingStore[]>([])
const dabingPeople = ref<DabingPerson[]>([])
const kyotoPeople = ref<KyotoPerson[]>([])
const batches = ref<KyotoDrawBatch[]>([])
const commonTimes = ref<string[]>([])

const COMMON_TIME_DAYS = 120
const COMMON_TIME_COUNT = 6
async function loadCommonTimes() {
  const counts = new Map<string, number>()
  for (const row of await fetchDabingRecords({ dateFrom: addDays(today.value, -COMMON_TIME_DAYS) })) {
    if (row.drawTime) counts.set(row.drawTime, (counts.get(row.drawTime) ?? 0) + 1)
  }
  commonTimes.value = [...counts].sort((a, b) => b[1] - a[1]).slice(0, COMMON_TIME_COUNT).map(([time]) => time)
}
async function loadPeople() {
  [dabingPeople.value, kyotoPeople.value] = await Promise.all([fetchDabingPeople(), fetchKyotoPeople()])
}

// ---- 大饼, by day ----
const date = ref(today.value)
const week = computed(() => weekOf(date.value))
const { rows: weekRecords, loading: weekLoading, load: loadWeek } = latestRows(() => fetchDabingRecords({ dateFrom: week.value[0], dateTo: week.value[6] }))
const byTime = (a: DabingRecord, b: DabingRecord) => drawTimeMinutes(a.drawTime) - drawTimeMinutes(b.drawTime)
const dayRecords = computed(() => weekRecords.value.filter((row) => row.drawDate === date.value).sort(byTime))
const countOn = (iso: string) => weekRecords.value.filter((row) => row.drawDate === iso).length

watch(() => week.value[0], () => { weekRecords.value = []; void guarded(loadWeek()) })

// ---- 大饼, all records ----
const dabingView = ref<'day' | 'list'>(localStorage.getItem('lottery_dabing_view') === 'list' ? 'list' : 'day')
const rangeKey = ref<RangeKey>('all')
const months = ref<DabingMonth[]>([])
async function loadMonths() { months.value = await fetchDabingMonths() }
const customFrom = ref(monthRange(today.value)[0])
const customTo = ref(today.value)
const listStoreId = ref('')
const listKeyword = ref('')
const LIST_PAGE = 60
const listLimit = ref(LIST_PAGE)

const range = computed<[string | undefined, string | undefined]>(() => {
  switch (rangeKey.value) {
    case 'upcoming': return [today.value, undefined]
    case 'last2w': return [addDays(today.value, -13), today.value]
    case 'custom': return customFrom.value <= customTo.value ? [customFrom.value, customTo.value] : [customTo.value, customFrom.value]
    case 'all': return [undefined, undefined]
    default: return monthRange(`${rangeKey.value}-01`)
  }
})
const listFilters = () => ({
  dateFrom: range.value[0], dateTo: range.value[1], storeId: listStoreId.value || undefined, search: listKeyword.value.trim() || undefined,
})
const { rows: listRecords, loading: listLoading, load: loadList } = latestRows(() => fetchDabingRecords(listFilters()))
// The nearest day first: ascending when looking ahead, descending when looking back.
const sortedList = computed(() => {
  const direction = rangeKey.value === 'upcoming' ? 1 : -1
  return [...listRecords.value].sort((a, b) => direction * a.drawDate.localeCompare(b.drawDate) || byTime(a, b))
})
/** The draw dates the list covers, in words: what the count and the download refer to. */
const rangeText = computed(() => {
  if (rangeKey.value === 'upcoming') return t('lottery.since', { day: shortDay(today.value) })
  const days = listRecords.value.map((row) => row.drawDate).sort()
  const from = range.value[0] ?? days[0]
  const to = range.value[1] ?? days[days.length - 1]
  return from && to ? daySpan(from, to, today.value) : ''
})
const listDays = computed(() => {
  const days = new Map<string, DabingRecord[]>()
  for (const row of sortedList.value.slice(0, listLimit.value)) {
    const rows = days.get(row.drawDate)
    if (rows) rows.push(row)
    else days.set(row.drawDate, [row])
  }
  return [...days]
})

watch(listRecords, () => { listLimit.value = LIST_PAGE })
function selectView(view: 'day' | 'list') {
  dabingView.value = view
  localStorage.setItem('lottery_dabing_view', view)
  if (view === 'list') void guarded(loadList())
}
watch([range, listStoreId], () => { if (dabingView.value === 'list') void guarded(loadList()) })
let searchTimer = 0
watch(listKeyword, () => {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => void guarded(loadList()), 300)
})

// ---- 京都 ----
const ALL_BATCHES = 'all'
const kyotoBatchId = ref('')
const { rows: kyotoRecords, loading: kyotoLoading, load: loadKyotoRecords } = latestRows(async () => {
  if (!kyotoBatchId.value) return []
  return fetchKyotoRecords(kyotoBatchId.value === ALL_BATCHES ? {} : { batchId: kyotoBatchId.value })
})
const kyotoKeyword = ref('')
const openName = ref('')
const kyotoView = ref<'all' | 'won'>('all')
const currentBatch = computed(() => batches.value.find((batch) => batch.id === kyotoBatchId.value))
const currentBatchName = computed(() => (currentBatch.value
  ? batchName(currentBatch.value.displayLabel, currentBatch.value.drawStartDate, currentBatch.value.drawEndDate)
  : t('lottery.allBatches')))
const wonCount = computed(() => kyotoRecords.value.filter((row) => row.won).length)
/** What is on screen, by name: the entries, or only those that were drawn. */
const kyotoGroups = computed(() => {
  const needle = kyotoKeyword.value.normalize('NFKC').trim().toLowerCase()
  const groups = new Map<string, { key: string; name: string; records: KyotoRecord[] }>()
  for (const row of kyotoRecords.value) {
    if (kyotoView.value === 'won' && !row.won) continue
    const name = splitPersonName(row.personName).name || t('lottery.unnamed')
    if (needle && !name.toLowerCase().includes(needle) && !row.phone.includes(needle)) continue
    const key = name.toLowerCase()
    const group = groups.get(key)
    if (group) group.records.push(row)
    else groups.set(key, { key, name, records: [row] })
  }
  return [...groups.values()]
})
const kyotoShown = computed(() => kyotoGroups.value.flatMap((group) => group.records))
/** "1号 45 · 4号 45": how many of each product, for the entries given. */
const productTotals = (rows: KyotoRecord[]) => (currentBatch.value?.products ?? [])
  .map((name) => `${name} ${rows.filter((row) => row.wonProducts.includes(name)).length}`).join(' · ')
const wonText = (row: KyotoRecord) => row.wonProducts.join('、') || t('lottery.won')

watch(kyotoBatchId, (value) => {
  if (value) localStorage.setItem('lottery_kyoto_batch', value)
  openName.value = ''
  kyotoRecords.value = []
  void guarded(loadKyotoRecords())
})
function chooseBatch(id: string) {
  kyotoBatchId.value = id
  void panels.close('batches')
}

// ---- everything ----
let loadedAt = 0
async function loadAll() {
  await Promise.all([
    fetchDabingStores().then((rows) => { stores.value = rows }),
    loadPeople(),
    loadCommonTimes(),
    loadWeek(),
    loadMonths(),
    dabingView.value === 'list' ? loadList() : undefined,
    fetchKyotoBatches().then(async (rows) => {
      batches.value = rows
      const saved = kyotoBatchId.value || localStorage.getItem('lottery_kyoto_batch') || ''
      const known = saved === ALL_BATCHES || rows.some((batch) => batch.id === saved)
      const next = known ? saved : (rows.find((batch) => batch.publishDate === today.value) ?? rows[0])?.id ?? ''
      kyotoBatchId.value = next
      await loadKyotoRecords()
    }),
  ])
  loadedAt = Date.now()
}
async function firstLoad() {
  state.value = 'loading'
  try {
    await checkLotterySession()
    await loadAll()
    state.value = 'ready'
  } catch { state.value = 'failed' }
}
// Signed out here or because the passcode was changed: nothing stays on screen.
watch(lotteryLocked, (locked) => {
  if (!locked) return void firstLoad()
  dismissNotice()
  void panels.reset()
})
async function signOut() {
  await panels.close('more')
  try { await closeLottery() } catch (error) { notify(apiErrorText(error, 'lottery.loadFailed')) }
}
const preference = usePreferenceStore()
async function switchLanguage() {
  await panels.close('more')
  // Only on this device: a shop account's own language setting is not touched.
  await preference.setLocale(preference.locale === 'zh' ? 'ja' : 'zh', false)
  document.title = t('lottery.pageTitle')
}
async function refresh() {
  await panels.close('more')
  try {
    await loadAll()
    notify(t('lottery.refreshed'))
  } catch (error) { notify(apiErrorText(error, 'lottery.loadFailed')) }
}
function reloadRecords() {
  return guarded(Promise.all([loadWeek(), loadMonths(), dabingView.value === 'list' ? loadList() : undefined, loadKyotoRecords(), loadPeople()]))
}
// Coming back to the page from another app shows what others entered meanwhile.
const STALE_AFTER_MS = 60_000
function onVisible() {
  if (document.visibilityState === 'visible' && state.value === 'ready' && Date.now() - loadedAt > STALE_AFTER_MS) void loadAll().catch(() => { /* keep what is shown */ })
}

const originalTitle = document.title
onMounted(() => {
  document.title = t('lottery.pageTitle')
  document.addEventListener('visibilitychange', onVisible)
  void panels.reset()
  void firstLoad()
})
onBeforeUnmount(() => {
  document.title = originalTitle
  document.removeEventListener('visibilitychange', onVisible)
  window.clearTimeout(noticeTimer)
  window.clearTimeout(searchTimer)
})

// ---- new record ----
const entrySheet = ref<InstanceType<typeof LotteryEntrySheet>>()
function openEntry(preset: Partial<EntryPreset> = {}) {
  // 京都: a new draw; one more phone goes into the last draw.
  if (module.value === 'kyoto') return openBatchForm(preset.personIds ? batches.value[0] ?? null : null, preset.personIds)
  entrySheet.value?.start({ date: tab.value === 'records' && dabingView.value === 'day' ? date.value : today.value, ...preset })
  void openPanel('entry')
}
async function onEntrySaved(result: EntryResult) {
  if (result.error) {
    notify(result.ids.length ? t('lottery.partlySaved', { count: result.ids.length, error: result.error }) : result.error)
    if (result.ids.length) await reloadRecords()
    return
  }
  if (!result.ids.length) return notify(t('lottery.allDuplicate'))
  tab.value = 'records'
  date.value = result.date
  selectView('day')
  const text = t('lottery.savedCount', { count: result.ids.length }) + (result.skipped ? t('lottery.skippedCount', { count: result.skipped }) : '')
  notify(text, () => undoEntry(result))
  await panels.close('entry')
  await reloadRecords()
}
async function undoEntry(result: EntryResult) {
  try {
    await Promise.all(result.ids.map((id) => deleteDabingRecord(id)))
    notify(t('lottery.undone'))
  } catch (error) { notify(apiErrorText(error, 'lottery.undoFailed')) }
  await reloadRecords()
}

// ---- one record ----
const activeDabing = ref<DabingRecord | null>(null)
const activeKyoto = ref<KyotoRecord | null>(null)
const moving = ref(false)
const busy = ref(false)
const moveDate = ref('')
const moveStoreId = ref('')
const moveTime = ref('')

function openDabingRecord(row: DabingRecord) {
  activeDabing.value = row
  activeKyoto.value = null
  moving.value = false
  void openPanel('record')
}
function openKyotoRecord(row: KyotoRecord) {
  activeKyoto.value = row
  activeDabing.value = null
  void openPanel('record')
}
async function onResultsSaved(count: number) {
  kyotoView.value = 'won'
  kyotoKeyword.value = ''
  await panels.close('results')
  notify(t('lottery.wonSaved', { count }))
  await guarded(loadKyotoRecords())
}
const productsOf = (row: KyotoRecord) => batches.value.find((batch) => batch.id === row.batchId)?.products ?? []
/** One product of one entry; the sheet stays open for the next product. */
async function setProductWon(row: KyotoRecord, product: string, won: boolean) {
  busy.value = true
  try {
    await saveKyotoResults([{ product, won: won ? [row.id] : [], notWon: won ? [] : [row.id] }])
    await guarded(loadKyotoRecords())
    activeKyoto.value = kyotoRecords.value.find((other) => other.id === row.id) ?? row
  } catch (error) {
    notify(apiErrorText(error, 'lottery.saveFailed'))
  } finally {
    busy.value = false
  }
}
async function setWon(row: KyotoRecord, won: boolean) {
  busy.value = true
  try {
    await saveKyotoResults([{ product: '', won: won ? [row.id] : [], notWon: won ? [] : [row.id] }])
    await panels.close('record')
    notify(t(won ? 'lottery.markedWon' : 'lottery.unmarkedWon', { name: splitPersonName(row.personName).name }))
    await guarded(loadKyotoRecords())
  } catch (error) {
    notify(apiErrorText(error, 'lottery.saveFailed'))
  } finally {
    busy.value = false
  }
}
function startMoving(row: DabingRecord) {
  moveDate.value = row.drawDate
  moveStoreId.value = row.storeId
  moveTime.value = row.drawTime
  moving.value = true
}
async function saveMove(row: DabingRecord) {
  busy.value = true
  try {
    await updateDabingRecord(row.id, { storeId: moveStoreId.value, drawDate: moveDate.value, drawTime: moveTime.value })
    if (dabingView.value === 'day') date.value = moveDate.value
    await panels.close('record')
    notify(t('lottery.moved'))
    await reloadRecords()
  } catch (error) {
    const duplicate = error instanceof ApiError && error.messages().includes('record-already-exists')
    notify(duplicate ? t('lottery.duplicateRecord') : apiErrorText(error, 'lottery.saveFailed'))
  } finally {
    busy.value = false
  }
}
/** Same person, same shop and time, the next day. */
async function repeatRecord(row: DabingRecord) {
  await panels.close('record')
  const nextDay = addDays(row.drawDate, 1)
  openEntry({ date: nextDay > today.value ? nextDay : today.value, storeId: row.storeId, time: row.drawTime, personIds: [row.personId] })
}
async function removeRecord() {
  const dabing = activeDabing.value
  const kyoto = activeKyoto.value
  if (!dabing && !kyoto) return
  try {
    await ElMessageBox.confirm(t('lottery.deleteRecordConfirm'), t('lottery.deleteRecord'), {
      type: 'warning', customClass: 'lt-confirm', confirmButtonText: t('common.delete'), cancelButtonText: t('lottery.keep'),
    })
  } catch { return }
  busy.value = true
  try {
    if (dabing) await deleteDabingRecord(dabing.id)
    else if (kyoto) await deleteKyotoRecord(kyoto.id)
    await panels.close('record')
    activeDabing.value = null
    activeKyoto.value = null
    notify(t('common.deletedSuccess'))
    await reloadRecords()
  } catch (error) {
    notify(apiErrorText(error, 'lottery.saveFailed'))
  } finally {
    busy.value = false
  }
}

// ---- people ----
const personForm = ref<InstanceType<typeof LotteryPersonForm>>()
const people = computed<Person[]>(() => (module.value === 'dabing' ? dabingPeople.value : kyotoPeople.value))
// Shallow, so that loadHistory() can compare it with the group it was called for.
const activeGroup = shallowRef<PersonGroup<Person> | null>(null)
const personView = ref<'history' | 'phones'>('history')
interface HistoryRow { id: string; date: string; text: string }
const history = ref<HistoryRow[]>([])
const historyState = ref<'loading' | 'ready' | 'failed'>('loading')
const HISTORY_PAGE = 20
const historyLimit = ref(HISTORY_PAGE)

async function loadHistory(group: PersonGroup<Person>) {
  historyState.value = 'loading'
  history.value = []
  historyLimit.value = HISTORY_PAGE
  const ids = new Set(group.entries.map((person) => person.id))
  // The server searches raw names; their first word is common to all spellings.
  const search = group.entries[0]!.name.trim().split(/[\s\u3000]/)[0]
  try {
    const rows: HistoryRow[] = module.value === 'dabing'
      ? (await fetchDabingRecords({ search })).filter((row) => ids.has(row.personId)).map((row) => ({
          id: row.id, date: row.drawDate, text: [row.storeName, row.drawTime, describePhone(row)].filter(Boolean).join(' · '),
        }))
      : (await fetchKyotoRecords({ search })).filter((row) => ids.has(row.personId)).map((row) => ({
          id: row.id, date: row.publishDate, text: [batchName(row.batchLabel, row.drawStartDate, row.drawEndDate), describePhone(row), row.won ? wonText(row) : ''].filter(Boolean).join(' · '),
        }))
    if (activeGroup.value !== group) return
    history.value = rows
    historyState.value = 'ready'
  } catch {
    if (activeGroup.value === group) historyState.value = 'failed'
  }
}
function openPerson(group: PersonGroup<Person>) {
  activeGroup.value = group
  personView.value = 'history'
  void loadHistory(group)
  void openPanel('person')
}
async function enterFor(person: Person) {
  await panels.close('person')
  openEntry({ personIds: [person.id] })
}
function openPersonForm(person: Partial<DabingPerson>) {
  personForm.value?.start(person)
  void openPanel('form')
}
async function onPersonSaved(person: Person, isNew: boolean) {
  const list = (module.value === 'dabing' ? dabingPeople : kyotoPeople) as typeof dabingPeople
  // A new name goes on top of the list, also above people booked for later days.
  const latest = list.value.reduce((max, other) => ((other.lastUsed ?? '') > max ? other.lastUsed! : max), today.value)
  const saved = (isNew ? { ...person, lastUsed: latest } : person) as DabingPerson
  list.value = [saved, ...list.value.filter((other) => other.id !== person.id)]
  if (isNew && panels.isOpen('entry')) entrySheet.value?.select(person.id)
  if (isNew && panels.isOpen('batch')) batchForm.value?.select(person.id)
  notify(t('lottery.personSaved'))
  await panels.close(panels.isOpen('person') ? 'person' : 'form')
}

// ---- batches ----
const batchForm = ref<InstanceType<typeof LotteryBatchForm>>()
async function openBatchForm(batch: KyotoDrawBatch | null, personIds?: string[]) {
  await panels.close('batches')
  void batchForm.value?.start(batch, personIds)
  await openPanel('batch')
}
async function onBatchSaved(batch: KyotoDrawBatch, count: number) {
  batches.value = [batch, ...batches.value.filter((other) => other.id !== batch.id)].sort((a, b) => b.drawStartDate.localeCompare(a.drawStartDate))
  kyotoBatchId.value = batch.id
  kyotoView.value = 'all'
  tab.value = 'records'
  await panels.close('batch')
  notify(t('lottery.batchSaved', { count }))
  await guarded(Promise.all([loadKyotoRecords(), loadPeople()]))
}

// ---- download: exactly what the screen shows ----
const downloading = ref<DownloadFormat | ''>('')
async function download(format: DownloadFormat, makeDocument: () => LotteryDocument | Promise<LotteryDocument>) {
  if (downloading.value) return
  dismissNotice()
  downloading.value = format
  try {
    const doc = await makeDocument()
    await downloadLotteryDocument(format, doc)
    notify(t('lottery.downloaded', { count: doc.groups.reduce((sum, group) => sum + group.rows.length, 0) }))
  } catch (error) {
    notify(apiErrorText(error, 'lottery.downloadFailed'))
  } finally { downloading.value = '' }
}
function groupRows<T>(rows: T[], keyOf: (row: T) => string): T[][] {
  const groups = new Map<string, T[]>()
  for (const row of rows) {
    const group = groups.get(keyOf(row))
    if (group) group.push(row)
    else groups.set(keyOf(row), [row])
  }
  return [...groups.values()]
}
function dabingDocument(records: DabingRecord[], scope: string[]): LotteryDocument {
  const rows = [...records].sort((a, b) => a.drawDate.localeCompare(b.drawDate) || byTime(a, b))
  return {
    title: t('lottery.documentTitle', { name: t('lottery.dabing') }), scope, countText: t('lottery.recordTotal', { count: rows.length }),
    leadColumns: [{ header: t('lottery.drawDate'), width: 14 }],
    columns: [
      { header: t('lottery.drawTime'), width: 16, pdf: '145px' }, { header: t('lottery.store'), width: 14, pdf: '80px' },
      { header: t('lottery.name'), width: 26, pdf: '1fr' }, { header: t('lottery.phone'), width: 18, pdf: '115px' },
      { header: t('lottery.mobileModel'), width: 18, pdf: '120px' },
    ],
    groups: groupRows(rows, (row) => row.drawDate).map((day) => ({
      heading: `${longDay(day[0]!.drawDate, '')} · ${t('lottery.recordTotal', { count: day.length })}`, lead: [day[0]!.drawDate],
      rows: day.map((row) => [row.drawTime, row.storeName, row.personName, row.phone, row.mobileModel]),
    })),
  }
}
const downloadDay = (format: DownloadFormat) => download(format, () => dabingDocument(dayRecords.value, [daySpan(date.value, date.value, '')]))
// Asked again rather than taken from the screen: the search box answers with a delay.
const downloadList = (format: DownloadFormat) => download(format, async () => {
  const [from, to] = range.value
  const month = /^\d/.test(rangeKey.value) ? monthLabel(`${rangeKey.value}-01`) : ''
  const others = [stores.value.find((store) => store.id === listStoreId.value)?.name, listKeyword.value.trim()].filter((text) => !!text) as string[]
  const rows = await fetchDabingRecords(listFilters())
  const days = rows.map((row) => row.drawDate).sort()
  const [first, last] = [from ?? days[0], to ?? days[days.length - 1]]
  return dabingDocument(rows, [month || (first && last ? daySpan(first, last, '') : ''), ...others].filter(Boolean))
})
const downloadKyoto = (format: DownloadFormat) => download(format, () => {
  const rows = kyotoShown.value
  const onlyWon = kyotoView.value === 'won'
  // Before the results are known the column would only be empty.
  const withResult = rows.some((row) => (onlyWon ? row.wonProducts.length : row.won))
  return {
    title: t(onlyWon ? 'lottery.wonDocumentTitle' : 'lottery.documentTitle', { name: t('lottery.kyoto') }),
    scope: [currentBatchName.value, kyotoKeyword.value.trim()].filter(Boolean),
    countText: [t('lottery.peopleTotal', { people: kyotoGroups.value.length, count: rows.length }), withResult ? productTotals(rows) : ''].filter(Boolean).join(' · '),
    leadColumns: [{ header: t('lottery.drawPeriod'), width: 26 }, { header: t('lottery.publishDate'), width: 16 }],
    columns: [
      { header: t('lottery.name'), width: 26, pdf: '1fr' }, { header: t('lottery.phone'), width: 20, pdf: '1fr' },
      ...(withResult ? [{ header: t(onlyWon ? 'lottery.products' : 'lottery.result'), width: 24, pdf: '1.4fr' }] : []),
    ],
    groups: groupRows(rows, (row) => row.batchId)
      .sort((a, b) => b[0]!.drawStartDate.localeCompare(a[0]!.drawStartDate))
      .map((records) => {
        const { drawStartDate, drawEndDate, publishDate } = records[0]!
        return {
          heading: `${t('lottery.drawPeriod')} ${daySpan(drawStartDate, drawEndDate, '')} · ${t('lottery.publishOn', { day: longDay(publishDate, '') })}`,
          lead: [`${drawStartDate}〜${drawEndDate}`, publishDate],
          rows: records.map((row) => [row.personName, row.phone, ...(withResult ? [row.won ? wonText(row) : ''] : [])]),
        }
      }),
  }
})
</script>

<template>
  <div v-if="lotteryLocked" class="lt lt-page"><LotteryLock /></div>
  <div v-else class="lt lt-page">
    <header class="lt-top">
      <div class="lt-segment" role="group" :aria-label="t('lottery.moduleSwitch')">
        <button type="button" :aria-pressed="module === 'dabing'" @click="module = 'dabing'">{{ t('lottery.dabing') }}</button>
        <button type="button" :aria-pressed="module === 'kyoto'" @click="module = 'kyoto'">{{ t('lottery.kyoto') }}</button>
      </div>
      <button type="button" class="lt-text-btn" aria-haspopup="dialog" @click="openPanel('more')"><el-icon :size="24"><Menu /></el-icon>{{ t('lottery.more') }}</button>
    </header>

    <main class="lt-main">
      <p v-if="state === 'loading'" class="lt-empty">{{ t('lottery.loading') }}</p>
      <div v-else-if="state === 'failed'" class="lt-empty">
        <p>{{ t('lottery.loadFailed') }}</p>
        <button type="button" class="lt-btn is-primary" @click="firstLoad">{{ t('lottery.retry') }}</button>
      </div>

      <LotteryPeopleList v-else-if="tab === 'people'" :key="module" :people="people" @open="openPerson" @add="openPersonForm({ name: $event })" />

      <template v-else-if="module === 'dabing'">
        <div class="lt-segment is-sub" role="group">
          <button type="button" :aria-pressed="dabingView === 'day'" @click="selectView('day')">{{ t('lottery.viewDay') }}</button>
          <button type="button" :aria-pressed="dabingView === 'list'" @click="selectView('list')">{{ t('lottery.viewList') }}</button>
        </div>

        <template v-if="dabingView === 'day'">
          <section class="lt-card lt-calendar">
            <div class="lt-calendar-head">
              <button type="button" class="lt-text-btn" @click="date = addDays(date, -7)"><el-icon :size="22"><ArrowLeft /></el-icon>{{ t('lottery.prevWeek') }}</button>
              <LotteryDateField v-model="date" :label="t('lottery.otherDate')" class="lt-text-btn is-strong">{{ monthLabel(date) }}<el-icon :size="20"><Calendar /></el-icon></LotteryDateField>
              <button type="button" class="lt-text-btn" @click="date = addDays(date, 7)">{{ t('lottery.nextWeek') }}<el-icon :size="22"><ArrowRight /></el-icon></button>
            </div>
            <div class="lt-week">
              <button
                v-for="iso in week" :key="iso" type="button" :class="{ 'is-today': iso === today }" :aria-pressed="iso === date"
                :aria-label="`${shortDay(iso)} ${t('lottery.recordTotal', { count: countOn(iso) })}`" @click="date = iso"
              >
                <small>{{ weekday(iso) }}</small><strong>{{ Number(iso.slice(8)) }}</strong><span>{{ countOn(iso) ? t('lottery.recordTotal', { count: countOn(iso) }) : '' }}</span>
              </button>
            </div>
            <button v-if="date !== today" type="button" class="lt-btn is-wide" @click="date = today">{{ t('lottery.backToToday') }}</button>
          </section>

          <div class="lt-day-head">
            <h2>{{ longDay(date, today) }}<small>{{ t('lottery.recordTotal', { count: dayRecords.length }) }}</small></h2>
          </div>
          <LotteryDownloadBar v-if="dayRecords.length" :busy="downloading" @download="downloadDay" />
          <div v-if="dayRecords.length" class="lt-cards">
            <button v-for="row in dayRecords" :key="row.id" type="button" class="lt-card lt-record" @click="openDabingRecord(row)">
              <span class="lt-record-when"><b>{{ row.drawTime || t('lottery.timeUnset') }}</b><b>{{ row.storeName }}</b></span>
              <strong>{{ splitPersonName(row.personName).name }}</strong>
              <span class="lt-record-phone">{{ describePhone(row) }}</span>
            </button>
          </div>
          <p v-else class="lt-empty">{{ t(weekLoading ? 'lottery.loading' : 'lottery.emptyDay') }}</p>
        </template>

        <template v-else>
          <section class="lt-card lt-filters">
            <label class="lt-field"><span class="lt-label">{{ t('lottery.range') }}</span>
              <select v-model="rangeKey" class="lt-input">
                <option v-for="key in ['all', 'upcoming', 'last2w', 'custom']" :key="key" :value="key">{{ t(`lottery.ranges.${key}`) }}</option>
                <optgroup :label="t('lottery.byMonth')"><option v-for="month in months" :key="month.month" :value="month.month">{{ monthLabel(`${month.month}-01`) }}</option></optgroup>
              </select>
            </label>
            <label class="lt-field"><span class="lt-label">{{ t('lottery.store') }}</span>
              <select v-model="listStoreId" class="lt-input"><option value="">{{ t('lottery.allStores') }}</option><option v-for="store in stores" :key="store.id" :value="store.id">{{ store.name }}</option></select>
            </label>
            <div v-if="rangeKey === 'custom'" class="lt-options is-single is-full">
              <LotteryDateField v-model="customFrom" :label="t('lottery.from')" class="lt-option"><small>{{ t('lottery.from') }}</small><strong>{{ longDay(customFrom, today) }}</strong></LotteryDateField>
              <LotteryDateField v-model="customTo" :label="t('lottery.to')" class="lt-option"><small>{{ t('lottery.to') }}</small><strong>{{ longDay(customTo, today) }}</strong></LotteryDateField>
            </div>
            <label class="lt-search is-full"><el-icon :size="24"><Search /></el-icon>
              <input v-model="listKeyword" type="search" enterkeyhint="search" autocomplete="off" :placeholder="t('lottery.findPerson')" :aria-label="t('lottery.findPerson')">
            </label>
          </section>
          <div class="lt-day-head">
            <p><strong>{{ t('lottery.recordTotal', { count: listRecords.length }) }}</strong><span v-if="rangeText" class="lt-count">{{ t('lottery.rangeBasis', { range: rangeText }) }}</span></p>
          </div>
          <LotteryDownloadBar v-if="listRecords.length" :busy="downloading" @download="downloadList" />
          <section v-for="[day, rows] in listDays" :key="day" class="lt-cards">
            <h2 class="lt-list-day">{{ longDay(day, today) }}</h2>
            <button v-for="row in rows" :key="row.id" type="button" class="lt-card lt-record" @click="openDabingRecord(row)">
              <span class="lt-record-when"><b>{{ row.drawTime || t('lottery.timeUnset') }}</b><b>{{ row.storeName }}</b></span>
              <strong>{{ splitPersonName(row.personName).name }}</strong>
              <span class="lt-record-phone">{{ describePhone(row) }}</span>
            </button>
          </section>
          <p v-if="!listRecords.length" class="lt-empty">{{ t(listLoading ? 'lottery.loading' : 'lottery.emptyList') }}</p>
          <button v-if="listRecords.length > listLimit" type="button" class="lt-btn is-wide" @click="listLimit += LIST_PAGE">{{ t('lottery.showMore') }}</button>
        </template>
      </template>

      <template v-else>
        <button v-if="batches.length" type="button" class="lt-card lt-summary" aria-haspopup="dialog" @click="openPanel('batches')">
          <span v-if="currentBatch"><small>{{ t('lottery.drawPeriod') }}</small><strong>{{ currentBatchName }}</strong><small>{{ t('lottery.publishOn', { day: longDay(currentBatch.publishDate, today) }) }}</small></span>
          <span v-else><strong>{{ currentBatchName }}</strong></span>
          <span class="lt-summary-edit"><el-icon :size="22"><Tickets /></el-icon>{{ t('lottery.changeBatch') }}</span>
        </button>
        <div v-else class="lt-empty">
          <p>{{ t('lottery.noBatchHint') }}</p>
          <button type="button" class="lt-btn is-primary" @click="openBatchForm(null)">{{ t('lottery.addBatch') }}</button>
        </div>
        <template v-if="batches.length">
          <div class="lt-segment is-sub" role="group">
            <button type="button" :aria-pressed="kyotoView === 'all'" @click="kyotoView = 'all'">{{ t('lottery.viewEntries', { count: kyotoRecords.length }) }}</button>
            <button type="button" :aria-pressed="kyotoView === 'won'" @click="kyotoView = 'won'">{{ t('lottery.viewWon', { count: wonCount }) }}</button>
          </div>
          <button v-if="kyotoView === 'all' && currentBatch" type="button" class="lt-btn is-wide is-big" @click="openBatchForm(currentBatch)"><el-icon :size="22"><Edit /></el-icon>{{ t('lottery.editBatch') }}</button>
          <button v-if="kyotoView === 'won' && currentBatch && kyotoRecords.length" type="button" class="lt-btn is-wide is-big" :class="{ 'is-primary': !wonCount }" @click="openPanel('results')"><el-icon :size="22"><Trophy /></el-icon>{{ t(wonCount ? 'lottery.changeWon' : 'lottery.recordWon') }}</button>
          <label v-if="kyotoView === 'all' || wonCount" class="lt-search"><el-icon :size="24"><Search /></el-icon>
            <input v-model="kyotoKeyword" type="search" enterkeyhint="search" autocomplete="off" :placeholder="t('lottery.findPerson')" :aria-label="t('lottery.findPerson')">
          </label>
          <div v-if="kyotoShown.length" class="lt-day-head">
            <p><strong>{{ t('lottery.peopleTotal', { people: kyotoGroups.length, count: kyotoShown.length }) }}</strong><span v-if="kyotoView === 'won' && currentBatch?.products.length" class="lt-count">{{ productTotals(kyotoShown) }}</span></p>
          </div>
          <LotteryDownloadBar v-if="kyotoShown.length" :busy="downloading" @download="downloadKyoto" />
          <div v-if="kyotoView === 'won' && kyotoShown.length" class="lt-rows">
            <button v-for="row in kyotoShown" :key="row.id" type="button" class="lt-row" @click="openKyotoRecord(row)">
              <span class="lt-row-main"><strong>{{ splitPersonName(row.personName).name || t('lottery.unnamed') }}</strong><strong>{{ row.phone || t('lottery.noPhone') }}</strong><em v-if="row.wonProducts.length">{{ wonText(row) }}</em><span v-if="!currentBatch">{{ batchName(row.batchLabel, row.drawStartDate, row.drawEndDate) }}</span></span>
              <el-icon :size="22"><ArrowRight /></el-icon>
            </button>
          </div>
          <div v-else-if="kyotoGroups.length" class="lt-rows">
            <template v-for="group in kyotoGroups" :key="group.key">
              <button
                type="button" class="lt-row" :aria-expanded="group.records.length > 1 ? openName === group.key : undefined"
                @click="group.records.length > 1 ? (openName = openName === group.key ? '' : group.key) : openKyotoRecord(group.records[0]!)"
              >
                <span class="lt-row-main"><strong>{{ group.name }}</strong><span>{{ group.records.length > 1 ? t('lottery.recordTotal', { count: group.records.length }) : describePhone(group.records[0]!) }}</span><em v-if="group.records.some((row) => row.won)">{{ group.records.length > 1 ? t('lottery.viewWon', { count: group.records.filter((row) => row.won).length }) : wonText(group.records[0]!) }}</em></span>
                <el-icon :size="22"><component :is="group.records.length === 1 ? ArrowRight : openName === group.key ? ArrowUp : ArrowDown" /></el-icon>
              </button>
              <template v-if="group.records.length > 1 && openName === group.key">
                <button v-for="row in group.records" :key="row.id" type="button" class="lt-row is-sub" @click="openKyotoRecord(row)">
                  <span class="lt-row-main"><strong>{{ describePhone(row) }}</strong><span v-if="!currentBatch">{{ batchName(row.batchLabel, row.drawStartDate, row.drawEndDate) }}</span><em v-if="row.won">{{ wonText(row) }}</em></span>
                  <el-icon :size="22"><ArrowRight /></el-icon>
                </button>
              </template>
            </template>
          </div>
          <p v-else class="lt-empty">{{ t(kyotoLoading ? 'lottery.loading' : kyotoView === 'all' || wonCount || !kyotoRecords.length ? 'lottery.emptyList' : currentBatch ? 'lottery.noneWon' : 'lottery.noneWonAnywhere') }}</p>
        </template>
      </template>
    </main>

    <nav class="lt-bar" :aria-label="t('lottery.pageTitle')">
      <button type="button" class="lt-bar-tab" :aria-current="tab === 'records' ? 'page' : undefined" @click="tab = 'records'"><el-icon :size="26"><Calendar /></el-icon>{{ t('lottery.tabRecords') }}</button>
      <button type="button" class="lt-bar-add" :disabled="state !== 'ready'" @click="openEntry()"><el-icon :size="26"><Plus /></el-icon>{{ t(module === 'dabing' ? 'lottery.addRecord' : 'lottery.addBatch') }}</button>
      <button type="button" class="lt-bar-tab" :aria-current="tab === 'people' ? 'page' : undefined" @click="tab = 'people'"><el-icon :size="26"><User /></el-icon>{{ t('lottery.tabPeople') }}</button>
    </nav>

    <!-- one record -->
    <MobileSheet
      :model-value="panels.isOpen('record') && !!(activeDabing || activeKyoto)" :title="splitPersonName((activeDabing ?? activeKyoto)?.personName ?? '').name"
      :close-label="t('lottery.close')" @update:model-value="panels.close('record')"
    >
      <div v-if="activeDabing" class="lt lt-sheet">
        <template v-if="!moving">
          <dl class="lt-facts">
            <div><dt>{{ t('lottery.drawDate') }}</dt><dd>{{ longDay(activeDabing.drawDate, today) }}</dd></div>
            <div><dt>{{ t('lottery.drawTime') }}</dt><dd>{{ activeDabing.drawTime || t('lottery.timeUnset') }}</dd></div>
            <div><dt>{{ t('lottery.store') }}</dt><dd>{{ activeDabing.storeName }}</dd></div>
            <div v-if="activeDabing.phone"><dt>{{ t('lottery.phone') }}</dt><dd>{{ activeDabing.phone }}</dd></div>
            <div v-if="activeDabing.mobileModel"><dt>{{ t('lottery.mobileModel') }}</dt><dd>{{ activeDabing.mobileModel }}</dd></div>
            <div v-if="activeDabing.contact"><dt>{{ t('lottery.contact') }}</dt><dd>{{ activeDabing.contact }}</dd></div>
            <div v-if="activeDabing.birthday"><dt>{{ t('lottery.birthday') }}</dt><dd>{{ activeDabing.birthday }}</dd></div>
            <div><dt>{{ t('lottery.operator') }}</dt><dd>{{ activeDabing.createdByName || t('lottery.importedRecord') }}</dd></div>
          </dl>
          <button type="button" class="lt-btn is-primary is-wide is-big" @click="repeatRecord(activeDabing)"><el-icon :size="22"><Plus /></el-icon>{{ t('lottery.repeat') }}</button>
          <button type="button" class="lt-btn is-wide is-big" @click="startMoving(activeDabing)"><el-icon :size="22"><Edit /></el-icon>{{ t('lottery.move') }}</button>
          <button type="button" class="lt-btn is-danger is-wide is-big" :disabled="busy" @click="removeRecord"><el-icon :size="22"><Delete /></el-icon>{{ t('lottery.deleteRecord') }}</button>
        </template>
        <template v-else>
          <LotteryWhenPicker v-model:date="moveDate" v-model:store-id="moveStoreId" v-model:time="moveTime" :stores="stores" :common-times="commonTimes" :today="today" />
          <button type="button" class="lt-btn is-primary is-wide is-big" :disabled="busy" @click="saveMove(activeDabing)">{{ t(busy ? 'lottery.saving' : 'common.save') }}</button>
          <button type="button" class="lt-btn is-wide is-big" @click="moving = false">{{ t('lottery.dontMove') }}</button>
        </template>
      </div>
      <div v-else-if="activeKyoto" class="lt lt-sheet">
        <dl class="lt-facts">
          <div><dt>{{ t('lottery.phone') }}</dt><dd>{{ activeKyoto.phone || t('lottery.noPhone') }}</dd></div>
          <div><dt>{{ t('lottery.drawPeriod') }}</dt><dd>{{ batchName(activeKyoto.batchLabel, activeKyoto.drawStartDate, activeKyoto.drawEndDate) }}</dd></div>
          <div><dt>{{ t('lottery.publishDate') }}</dt><dd>{{ longDay(activeKyoto.publishDate, today) }}</dd></div>
          <div v-if="activeKyoto.won"><dt>{{ t('lottery.result') }}</dt><dd>{{ wonText(activeKyoto) }}</dd></div>
          <div><dt>{{ t('lottery.operator') }}</dt><dd>{{ activeKyoto.createdByName || t('lottery.importedRecord') }}</dd></div>
        </dl>
        <template v-if="productsOf(activeKyoto).length">
          <h3 class="lt-label">{{ t('lottery.tapWonProducts') }}</h3>
          <div class="lt-chips">
            <button v-for="name in productsOf(activeKyoto)" :key="name" type="button" class="lt-btn" :class="{ 'is-primary': activeKyoto.wonProducts.includes(name) }" :aria-pressed="activeKyoto.wonProducts.includes(name)" :disabled="busy" @click="setProductWon(activeKyoto, name, !activeKyoto.wonProducts.includes(name))">{{ name }}</button>
          </div>
        </template>
        <button v-else type="button" class="lt-btn is-wide is-big" :class="{ 'is-primary': !activeKyoto.won }" :disabled="busy" @click="setWon(activeKyoto, !activeKyoto.won)"><el-icon :size="22"><Trophy /></el-icon>{{ t(activeKyoto.won ? 'lottery.unmarkWon' : 'lottery.markWon') }}</button>
        <button type="button" class="lt-btn is-danger is-wide is-big" :disabled="busy" @click="removeRecord"><el-icon :size="22"><Delete /></el-icon>{{ t('lottery.deleteRecord') }}</button>
      </div>
    </MobileSheet>

    <!-- one person -->
    <MobileSheet :model-value="panels.isOpen('person') && !!activeGroup" :title="activeGroup?.name ?? ''" :close-label="t('lottery.close')" @update:model-value="panels.close('person')">
      <div v-if="activeGroup" class="lt lt-sheet">
        <p v-if="activeGroup.birthday" class="lt-count">{{ t('lottery.birthday') }} {{ activeGroup.birthday }}</p>
        <div class="lt-segment" role="group" :aria-label="activeGroup.name">
          <button type="button" :aria-pressed="personView === 'history'" @click="personView = 'history'">{{ t('lottery.history') }}<template v-if="historyState === 'ready'"> {{ history.length }}</template></button>
          <button type="button" :aria-pressed="personView === 'phones'" @click="personView = 'phones'">{{ t('lottery.phones') }} {{ activeGroup.entries.length }}</button>
        </div>
        <template v-if="personView === 'history'">
          <p v-if="historyState !== 'ready' || !history.length" class="lt-empty">{{ t(historyState === 'loading' ? 'lottery.loading' : historyState === 'failed' ? 'lottery.loadFailed' : 'lottery.emptyList') }}</p>
          <ul v-else class="lt-history"><li v-for="row in history.slice(0, historyLimit)" :key="row.id"><strong>{{ longDay(row.date, today) }}</strong><span>{{ row.text }}</span></li></ul>
          <button v-if="history.length > historyLimit" type="button" class="lt-btn is-wide" @click="historyLimit += HISTORY_PAGE">{{ t('lottery.showMore') }}</button>
        </template>
        <template v-else>
          <article v-for="person in activeGroup.entries" :key="person.id" class="lt-phone">
            <strong>{{ describePhone(person) }}</strong>
            <p v-if="person.note">{{ person.note }}</p>
            <div>
              <button type="button" class="lt-btn is-primary" @click="enterFor(person)">{{ t(module === 'dabing' ? 'lottery.addRecord' : 'lottery.joinLast') }}</button>
              <button type="button" class="lt-btn" @click="openPersonForm(person)">{{ t('lottery.correct') }}</button>
            </div>
          </article>
          <button type="button" class="lt-btn is-wide" @click="openPersonForm({ name: activeGroup.entries[0]!.name, birthday: activeGroup.birthday || null })"><el-icon :size="22"><Plus /></el-icon>{{ t('lottery.addPhone') }}</button>
        </template>
      </div>
    </MobileSheet>

    <!-- choose a batch -->
    <MobileSheet :model-value="panels.isOpen('batches')" :title="t('lottery.changeBatch')" :close-label="t('lottery.close')" @update:model-value="panels.close('batches')">
      <div class="lt lt-sheet">
        <div class="lt-options is-single">
          <button v-for="batch in batches" :key="batch.id" type="button" class="lt-option" :aria-pressed="kyotoBatchId === batch.id" @click="chooseBatch(batch.id)">
            <strong>{{ batchName(batch.displayLabel, batch.drawStartDate, batch.drawEndDate) }}</strong><small>{{ t('lottery.publishOn', { day: longDay(batch.publishDate, today) }) }}</small>
          </button>
          <button type="button" class="lt-option" :aria-pressed="kyotoBatchId === ALL_BATCHES" @click="chooseBatch(ALL_BATCHES)"><strong>{{ t('lottery.allBatches') }}</strong></button>
        </div>
        <button type="button" class="lt-btn is-wide" @click="openBatchForm(null)"><el-icon :size="22"><Plus /></el-icon>{{ t('lottery.addBatch') }}</button>
      </div>
    </MobileSheet>

    <!-- more -->
    <MobileSheet :model-value="panels.isOpen('more')" :title="t('lottery.more')" :close-label="t('lottery.close')" @update:model-value="panels.close('more')">
      <div class="lt lt-sheet lt-menu">
        <button type="button" @click="togglePhones"><el-icon :size="26"><component :is="showPhones ? Hide : View" /></el-icon>{{ t(showPhones ? 'lottery.hidePhones' : 'lottery.showPhones') }}</button>
        <button type="button" @click="refresh"><el-icon :size="26"><Refresh /></el-icon>{{ t('lottery.refresh') }}</button>
        <button type="button" @click="switchLanguage"><el-icon :size="26"><Switch /></el-icon>{{ t('lottery.switchLanguage') }}</button>
        <button type="button" @click="signOut"><el-icon :size="26"><SwitchButton /></el-icon>{{ t('lottery.signOut') }}</button>
      </div>
    </MobileSheet>

    <LotteryEntrySheet
      ref="entrySheet" :model-value="panels.isOpen('entry')" :today="today" :stores="stores" :people="dabingPeople" :common-times="commonTimes"
      @close="panels.close('entry')" @saved="onEntrySaved" @add-person="openPersonForm({ name: $event })"
    />
    <LotteryBatchForm ref="batchForm" :model-value="panels.isOpen('batch')" :today="today" :people="kyotoPeople" :last-batch="batches[0]" @add-person="openPersonForm({ name: $event })" @close="panels.close('batch')" @saved="onBatchSaved" />
    <!-- after the forms it can be opened from, so that it lies on top of them -->
    <LotteryPersonForm ref="personForm" :model-value="panels.isOpen('form')" :module="module" :dabing-people="dabingPeople" @close="panels.close('form')" @saved="onPersonSaved" />
    <LotteryResultSheet :model-value="panels.isOpen('results')" :batch-title="currentBatchName" :products="currentBatch?.products ?? []" :records="kyotoRecords" @close="panels.close('results')" @saved="onResultsSaved" />

    <Teleport to="body">
      <div v-if="notice" class="lt lt-notice" role="status">
        <span>{{ notice.text }}</span>
        <button v-if="notice.undo" type="button" @click="runUndo">{{ t('lottery.undo') }}</button>
      </div>
    </Teleport>
  </div>
</template>
