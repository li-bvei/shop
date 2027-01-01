<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import type { EChartsOption } from 'echarts'
import {
  ArrowRight,
  CircleCheck,
  EditPen,
  TrendCharts,
  Warning,
} from '@element-plus/icons-vue'
import { fetchDashboardSummary, type DashboardSummary } from '@/api/dashboard'
import {
  fetchDashboardRadar,
  fetchOnboardingStatus,
  type DashboardRadar,
  type OnboardingStatus,
} from '@/api/v2'
import { useAuthStore } from '@/stores/auth'
import { useBranchStore } from '@/stores/branches'
import {
  branchDisplayName,
  formatCurrency,
  formatDateKanji,
  formatNumber,
  todayJst,
} from '@/utils/format'
import { useChartTheme } from '@/composables/useChartTheme'

const { t, locale } = useI18n()
const router = useRouter()
const auth = useAuthStore()
const branchStore = useBranchStore()
const chartTheme = useChartTheme()

const canSwitchBranch = computed(() => (
  (auth.role === 'admin' || auth.role === 'accountant') && branchStore.list.length > 1
))
/** Empty string = All Stores combined; otherwise a specific branch ID. */
const selectedBranchId = ref(auth.role === 'admin' || auth.role === 'accountant' ? '' : (auth.branchId ?? ''))
const switching = ref(false)

const summary = ref<DashboardSummary | null>(null)
const radar = ref<DashboardRadar | null>(null)
const onboarding = ref<OnboardingStatus | null>(null)
const onboardingDismissed = ref(localStorage.getItem('sa_onboarding_dismissed') === '1')

const todayLabel = computed(() => formatDateKanji(todayJst()))

const activeScopeLabel = computed(() => {
  if (!selectedBranchId.value) return t('monthlyAnalysis.allBranches')
  const branch = branchStore.list.find((b) => b.id === selectedBranchId.value)
  return branchDisplayName(branch, locale.value, selectedBranchId.value)
})

const showOnboarding = computed(() => (
  !onboardingDismissed.value
  && !auth.isAccountant
  && onboarding.value
  && !onboarding.value.allDone
))

function dismissOnboarding() {
  onboardingDismissed.value = true
  localStorage.setItem('sa_onboarding_dismissed', '1')
}

let loadSeq = 0
async function loadDashboardData() {
  const seq = ++loadSeq
  switching.value = true
  try {
    const scope = selectedBranchId.value || undefined
    const [sumRes, radarRes] = await Promise.allSettled([
      fetchDashboardSummary(scope),
      fetchDashboardRadar(scope),
    ])
    if (seq !== loadSeq) return
    if (sumRes.status === 'fulfilled') summary.value = sumRes.value
    if (radarRes.status === 'fulfilled') radar.value = radarRes.value
  } finally {
    if (seq === loadSeq) switching.value = false
  }
}

onMounted(async () => {
  const [, obRes] = await Promise.allSettled([
    branchStore.ensureLoaded(),
    auth.isAccountant ? Promise.resolve(null) : fetchOnboardingStatus(),
  ])
  if (obRes.status === 'fulfilled') onboarding.value = obRes.value
  await loadDashboardData()
})

watch(selectedBranchId, () => {
  void loadDashboardData()
})

function selectBranch(branchId: string) {
  if (!canSwitchBranch.value) return
  selectedBranchId.value = selectedBranchId.value === branchId ? '' : branchId
}

function goWithBranch(path: string) {
  if (selectedBranchId.value) {
    router.push({ path, query: { branch: selectedBranchId.value } })
  } else {
    router.push(path)
  }
}

function delta(value: number | null | undefined, unit: string, vsKey: string) {
  const vs = t(vsKey)
  if (value === null || value === undefined) return { tone: 'flat', text: `— ${vs}` }
  if (value === 0) return { tone: 'flat', text: `±0${unit} ${vs}` }
  return {
    tone: value > 0 ? 'up' : 'down',
    text: `${value > 0 ? '↑' : '↓'} ${Math.abs(value)}${unit} ${vs}`,
  }
}

const todayDelta = computed(() => delta(summary.value?.todayRevenueDeltaPct, '%', 'dashboard.vsYesterday'))
const customerDelta = computed(() => delta(summary.value?.customerCountDelta, t('dashboard.personUnit'), 'dashboard.vsYesterday'))
const avgSpendDelta = computed(() => delta(summary.value?.avgSpendDeltaPct, '%', 'dashboard.vsYesterday'))
const purchasingDelta = computed(() => delta(summary.value?.monthlyPurchasingDeltaPct, '%', 'dashboard.vsLastMonth'))

// Precision SVG circular gauge math (radius 54, circumference ~339.29)
const RING_R = 54
const RING_C = 2 * Math.PI * RING_R
const targetPct = computed(() => {
  if (!radar.value || radar.value.revenueTargetPct === null) return null
  return Math.max(0, Math.round(radar.value.revenueTargetPct))
})
const ringOffset = computed(() => {
  const pct = Math.min(100, targetPct.value ?? 0)
  return RING_C * (1 - pct / 100)
})
const ringColor = computed(() => {
  const pct = targetPct.value ?? 0
  if (pct >= 100) return '#34D399'
  if (pct >= 65) return '#2DD4BF'
  return '#FBBF24'
})

// Compact actionable alerts for the right-hand Obsidian Radar card
interface RadarItem {
  key: string
  tone: 'danger' | 'warn' | 'info'
  title: string
  detail: string
  route: string
}

const radarItems = computed<RadarItem[]>(() => {
  const r = radar.value
  if (!r) return []
  const items: RadarItem[] = []
  if (r.missingYesterdayBranches.length) {
    items.push({
      key: 'missing',
      tone: 'danger',
      title: t('dashboardRadar.missingYesterday', { date: r.yesterday }),
      detail: r.missingYesterdayBranches.map((b) => (locale.value === 'ja' ? b.nameJa : b.nameZh)).join('・'),
      route: '/daily-report',
    })
  }
  if (r.overdueInvoicesCount && r.overdueInvoicesCount > 0 && auth.hasFeature('billing')) {
    items.push({
      key: 'overdue-invoices',
      tone: 'danger',
      title: t('dashboardRadar.overdueInvoices'),
      detail: t('dashboardRadar.overdueInvoicesDetail', {
        n: r.overdueInvoicesCount,
        amount: formatCurrency(r.overdueInvoicesAmount ?? 0),
      }),
      route: '/billing',
    })
  }
  if (r.purchasingRatioExceeded) {
    items.push({
      key: 'ratio',
      tone: 'warn',
      title: t('dashboardRadar.purchasingAlert'),
      detail: t('dashboardRadar.purchasingAlertDetail', {
        pct: r.purchasingRatioPct,
        limit: r.purchasingRatioAlertPct,
      }),
      route: '/monthly-analysis',
    })
  }
  if (r.priceSpikes.length && auth.hasFeature('purchasing')) {
    items.push({
      key: 'spikes',
      tone: 'warn',
      title: t('dashboardRadar.priceSpikes'),
      detail: r.priceSpikes.slice(0, 2).map((s) => `${s.itemName} +${s.deltaPct}%`).join(' / '),
      route: '/purchasing',
    })
  }
  if (r.unpaidSuppliersCount > 0 && auth.hasFeature('suppliers')) {
    items.push({
      key: 'unpaid',
      tone: 'info',
      title: t('dashboardRadar.unpaidSuppliers'),
      detail: t('dashboardRadar.unpaidSuppliersDetail', {
        n: r.unpaidSuppliersCount,
        amount: formatCurrency(r.unpaidSuppliersAmount),
      }),
      route: '/suppliers',
    })
  }
  if (r.lowStockCount > 0 && auth.hasFeature('inventory')) {
    items.push({
      key: 'low-stock',
      tone: 'warn',
      title: t('dashboardRadar.lowStock'),
      detail: t('dashboardRadar.lowStockDetail', { n: r.lowStockCount }),
      route: '/inventory',
    })
  }
  if (r.pendingCorrectionsCount > 0 && auth.hasFeature('attendance')) {
    items.push({
      key: 'corrections',
      tone: 'info',
      title: t('dashboardRadar.pendingCorrections'),
      detail: t('dashboardRadar.pendingCorrectionsDetail', { n: r.pendingCorrectionsCount }),
      route: '/attendance',
    })
  }
  return items
})

// 14-day revenue trend stats + ECharts config harmonized in Luminous Teal (#0D9488)
const trendStats = computed(() => {
  const pts = summary.value?.revenueTrend ?? []
  const sum = pts.reduce((acc, p) => acc + p.revenue, 0)
  const avg = pts.length ? Math.round(sum / pts.length) : 0
  return { sum, avg }
})

const trendOption = computed<EChartsOption>(() => {
  const theme = chartTheme.value
  const points = summary.value?.revenueTrend ?? []
  return {
    grid: { left: 8, right: 16, top: 20, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      valueFormatter: (value) => formatCurrency(value as number),
    },
    xAxis: {
      type: 'category',
      data: points.map((p) => p.date.slice(5).replace('-', '/')),
      boundaryGap: false,
      axisLine: { lineStyle: { color: theme.axisLine } },
      axisTick: { show: false },
      axisLabel: { color: theme.textTertiary, fontSize: 11, interval: 1 },
    },
    yAxis: {
      type: 'value',
      show: false,
    },
    series: [
      {
        type: 'line',
        data: points.map((p) => p.revenue),
        smooth: 0.35,
        symbol: 'circle',
        symbolSize: 7,
        showSymbol: false,
        lineStyle: { color: '#0D9488', width: 3 },
        itemStyle: { color: '#0D9488', borderWidth: 2, borderColor: '#fff' },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(13, 148, 136, 0.24)' },
              { offset: 1, color: 'rgba(13, 148, 136, 0.01)' },
            ],
          },
        },
        markLine: trendStats.value.avg > 0
          ? {
            silent: true,
            symbol: 'none',
            lineStyle: { type: 'dashed', color: '#94A3B8', width: 1.2 },
            label: { show: false },
            data: [{ yAxis: trendStats.value.avg }],
          }
          : undefined,
      },
    ],
  }
})

// Ranked store leaderboard — clicking switches Dashboard scope in-place (never jumps away!)
const leaderboard = computed(() => {
  const rows = summary.value?.branchRevenueToday ?? []
  const total = rows.reduce((s, r) => s + r.revenue, 0)
  const max = Math.max(1, ...rows.map((r) => r.revenue))
  return rows.map((r, i) => ({
    rank: String(i + 1).padStart(2, '0'),
    branchId: r.branchId,
    name: branchDisplayName(branchStore.list.find((b) => b.id === r.branchId), locale.value, r.branchId),
    revenue: r.revenue,
    barPct: Math.round((r.revenue / max) * 100),
    sharePct: total > 0 ? Math.round((r.revenue / total) * 100) : 0,
  }))
})
</script>

<template>
  <div class="bento-dashboard" :key="locale">
    <!-- Compact Onboarding Ribbon (only for newly onboarded stores) -->
    <div v-if="showOnboarding && onboarding" class="onboarding-ribbon">
      <div class="ob-head">
        <span class="ob-badge">{{ onboarding.completed }}/{{ onboarding.total }}</span>
        <strong>{{ t('onboarding.title') }}</strong>
        <el-button size="small" text class="ob-dismiss" @click="dismissOnboarding">
          {{ t('onboarding.dismiss') }}
        </el-button>
      </div>
      <div class="ob-pills">
        <button
          v-for="step in onboarding.steps"
          :key="step.key"
          type="button"
          class="ob-pill"
          :class="{ done: step.done }"
          @click="router.push(step.route)"
        >
          <el-icon><CircleCheck /></el-icon>
          <span>{{ t(`onboarding.steps.${step.key}`) }}</span>
        </button>
      </div>
    </div>

    <!-- Top Scope Control Bar: Seamless In-Place Store Switcher + Intentional Quick Links -->
    <div class="scope-bar">
      <div v-if="canSwitchBranch" class="scope-pills" role="tablist">
        <button
          type="button"
          class="scope-pill"
          :class="{ active: !selectedBranchId }"
          @click="selectedBranchId = ''"
        >
          {{ t('monthlyAnalysis.allBranches') }}
        </button>
        <button
          v-for="b in branchStore.list"
          :key="b.id"
          type="button"
          class="scope-pill"
          :class="{ active: selectedBranchId === b.id }"
          @click="selectedBranchId = b.id"
        >
          {{ branchDisplayName(b, locale) }}
        </button>
      </div>
      <div v-else class="scope-single-badge">
        <span class="live-dot" />
        <span>{{ activeScopeLabel }}</span>
      </div>

      <div class="scope-bar-right">
        <span class="scope-date">{{ todayLabel }}</span>
        <button
          v-if="!auth.isReadOnly"
          type="button"
          class="scope-action primary"
          @click="goWithBranch('/daily-report')"
        >
          <el-icon><EditPen /></el-icon>
          {{ t('nav.dailyReport') }}
        </button>
        <button
          type="button"
          class="scope-action"
          @click="goWithBranch('/monthly-analysis')"
        >
          <el-icon><TrendCharts /></el-icon>
          {{ t('nav.monthlyAnalysis') }}
        </button>
      </div>
    </div>

    <!-- Row 1: Unified Obsidian Executive Command Deck (Hero + Action Radar share one cohesive dark surface) -->
    <div class="bento-top" :class="{ 'is-switching': switching }">
      <section class="obsidian-card hero-command" data-tour="revenue">
        <div class="hero-glow" aria-hidden="true" />
        <div class="hero-body">
          <div class="hero-main">
            <div class="hero-eyebrow">
              <span class="live-dot" />
              <span class="scope-tag">{{ activeScopeLabel }}</span>
              <span class="eyebrow-sep">·</span>
              <span>{{ t('dashboard.todayRevenue') }}</span>
            </div>

            <div class="hero-kpi-row">
              <span class="hero-kpi-value">{{ formatCurrency(summary?.todayRevenue ?? 0) }}</span>
              <span class="hero-delta-pill" :class="todayDelta.tone">{{ todayDelta.text }}</span>
            </div>

            <div class="hero-micro-grid">
              <div class="micro-stat">
                <span class="micro-lbl">{{ t('dashboard.customerCount') }}</span>
                <span class="micro-val">{{ formatNumber(summary?.customerCount ?? 0) }}</span>
                <span class="micro-delta" :class="customerDelta.tone">{{ customerDelta.text }}</span>
              </div>
              <div class="micro-stat">
                <span class="micro-lbl">{{ t('dashboard.avgSpend') }}</span>
                <span class="micro-val">{{ formatCurrency(summary?.avgSpend ?? 0) }}</span>
                <span class="micro-delta" :class="avgSpendDelta.tone">{{ avgSpendDelta.text }}</span>
              </div>
              <div class="micro-stat">
                <span class="micro-lbl">{{ t('dashboard.monthlyPurchasing') }}</span>
                <span class="micro-val">{{ formatCurrency(summary?.monthlyPurchasing ?? 0) }}</span>
                <span class="micro-delta" :class="purchasingDelta.tone">
                  <template v-if="radar?.purchasingRatioPct !== null && radar?.purchasingRatioPct !== undefined">
                    {{ t('dashboard.purchasingRatioShort', { pct: radar.purchasingRatioPct }) }}
                  </template>
                  <template v-else>{{ purchasingDelta.text }}</template>
                </span>
              </div>
            </div>
          </div>

          <!-- Precision SVG Circular Monthly Target Dial -->
          <div
            v-if="radar && (radar.monthlyRevenueTarget !== null || radar.monthRevenue > 0)"
            class="hero-gauge-col"
          >
            <div class="gauge-ring-wrap">
              <svg viewBox="0 0 128 128" class="gauge-svg">
                <circle cx="64" cy="64" :r="RING_R" class="gauge-track" />
                <circle
                  v-if="targetPct !== null"
                  cx="64"
                  cy="64"
                  :r="RING_R"
                  class="gauge-fill"
                  :stroke="ringColor"
                  :stroke-dasharray="RING_C"
                  :stroke-dashoffset="ringOffset"
                />
              </svg>
              <div class="gauge-center">
                <template v-if="targetPct !== null">
                  <span class="gauge-pct">{{ targetPct }}<small>%</small></span>
                  <span class="gauge-sub">{{ t('dashboard.targetAchievedShort') }}</span>
                </template>
                <template v-else>
                  <span class="gauge-sub">{{ t('dashboard.monthToDate') }}</span>
                </template>
              </div>
            </div>
            <div class="gauge-figures">
              <div class="gauge-actual">{{ formatCurrency(radar.monthRevenue) }}</div>
              <div v-if="radar.monthlyRevenueTarget !== null" class="gauge-target">
                / {{ formatCurrency(radar.monthlyRevenueTarget) }}
              </div>
            </div>
          </div>
        </div>
      </section>

      <!-- Right: Matching Obsidian Live Action Radar -->
      <section class="obsidian-card radar-bento" data-tour="radar">
        <div class="bento-head dark-head">
          <div class="bento-title-group">
            <h3>{{ t('dashboardRadar.title') }}</h3>
            <span v-if="radarItems.length" class="count-badge">{{ radarItems.length }}</span>
          </div>
        </div>

        <div v-if="radarItems.length" class="radar-list">
          <button
            v-for="item in radarItems"
            :key="item.key"
            type="button"
            class="radar-row"
            :class="`tone-${item.tone}`"
            @click="goWithBranch(item.route)"
          >
            <span class="radar-accent" aria-hidden="true" />
            <div class="radar-text">
              <div class="radar-row-title">
                <el-icon v-if="item.tone !== 'info'"><Warning /></el-icon>
                <span>{{ item.title }}</span>
              </div>
              <div class="radar-row-detail">{{ item.detail }}</div>
            </div>
            <el-icon class="radar-arrow"><ArrowRight /></el-icon>
          </button>
        </div>

        <div v-else class="radar-all-clear">
          <el-icon :size="30" color="#34D399"><CircleCheck /></el-icon>
          <div class="clear-title">{{ t('dashboard.allClearTitle') }}</div>
          <div class="clear-sub">{{ t('dashboard.allClearSub') }}</div>
        </div>
      </section>
    </div>

    <!-- Row 2: Harmonized Architectural Analytics Row (Teal Pulse + In-Place Store Selector Leaderboard) -->
    <div class="bento-bottom">
      <section class="analytics-card pulse-card">
        <div class="bento-head">
          <div>
            <div class="bento-title-group">
              <h3>{{ t('dashboard.revenueTrend') }}</h3>
              <span class="scope-chip-sm">{{ activeScopeLabel }}</span>
            </div>
            <span class="bento-sub">{{ t('dashboard.past14Days') }}</span>
          </div>
          <div v-if="trendStats.sum > 0" class="pulse-stats">
            <span class="ps-lbl">{{ t('dashboard.avgDaily14d') }}</span>
            <strong>{{ formatCurrency(trendStats.avg) }}</strong>
          </div>
        </div>
        <v-chart class="chart" :option="trendOption" autoresize />
      </section>

      <section class="analytics-card leaderboard-card">
        <div class="bento-head">
          <div>
            <h3>{{ t('dashboard.branchCompare') }}</h3>
            <span class="bento-sub">
              {{ canSwitchBranch ? t('dashboard.clickStoreToSwitch') : t('dashboard.todayRevenueSub') }}
            </span>
          </div>
          <button
            v-if="canSwitchBranch && selectedBranchId"
            type="button"
            class="reset-scope-btn"
            @click="selectedBranchId = ''"
          >
            {{ t('dashboard.backToAllBranches') }}
          </button>
        </div>

        <div v-if="leaderboard.length" class="lb-list">
          <button
            v-for="row in leaderboard"
            :key="row.branchId"
            type="button"
            class="lb-row"
            :class="{
              interactive: canSwitchBranch,
              active: selectedBranchId === row.branchId,
              dimmed: !!selectedBranchId && selectedBranchId !== row.branchId,
            }"
            @click="selectBranch(row.branchId)"
          >
            <span class="lb-rank" :class="{ top: row.rank === '01' }">{{ row.rank }}</span>
            <div class="lb-content">
              <div class="lb-meta">
                <span class="lb-name">
                  {{ row.name }}
                  <span v-if="selectedBranchId === row.branchId" class="viewing-pill">
                    {{ t('dashboard.viewingBadge') }}
                  </span>
                </span>
                <span class="lb-amount">
                  {{ formatCurrency(row.revenue) }}
                  <small>{{ row.sharePct }}%</small>
                </span>
              </div>
              <div class="lb-bar-track">
                <div
                  class="lb-bar-fill"
                  :class="{ active: selectedBranchId === row.branchId || (!selectedBranchId && row.rank === '01') }"
                  :style="{ width: `${row.barPct}%` }"
                />
              </div>
            </div>
          </button>
        </div>
        <el-empty v-else class="chart" :image-size="60" :description="t('dashboard.noReportsToday')" />
      </section>
    </div>
  </div>
</template>

<style scoped src="@/assets/styles/bento.css"></style>

<style scoped>
/* --- Compact Onboarding Ribbon --- */
.onboarding-ribbon {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 12px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ob-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}

.ob-badge {
  background: rgba(13, 148, 136, 0.12);
  color: #0d9488;
  font-weight: 700;
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 999px;
}

.ob-dismiss {
  margin-left: auto;
}

.ob-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.ob-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--text-primary);
  font-size: 12.5px;
  cursor: pointer;
  transition: border-color 0.15s;
}

.ob-pill:hover {
  border-color: #0d9488;
}

.ob-pill.done {
  opacity: 0.55;
  text-decoration: line-through;
}

.scope-chip-sm {
  font-size: 11px;
  font-weight: 700;
  color: #0d9488;
  background: rgba(13, 148, 136, 0.1);
  border: 1px solid rgba(13, 148, 136, 0.25);
  border-radius: 999px;
  padding: 1px 8px;
}

.pulse-stats {
  text-align: right;
  line-height: 1.25;
}

.ps-lbl {
  display: block;
  font-size: 11px;
  color: var(--text-tertiary);
}

.pulse-stats strong {
  font-size: 16px;
  font-weight: 800;
  color: #0d9488;
  font-variant-numeric: tabular-nums;
}

.chart {
  width: 100%;
  height: 220px;
  margin-top: 8px;
}

/* Interactive In-Place Store Leaderboard */
.reset-scope-btn {
  border: 1px solid rgba(13, 148, 136, 0.35);
  background: rgba(13, 148, 136, 0.08);
  color: #0d9488;
  border-radius: 999px;
  padding: 4px 11px;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
  white-space: nowrap;
}

.reset-scope-btn:hover {
  background: #0d9488;
  color: #ffffff;
}

.lb-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 14px;
}

.lb-row {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 11px 13px;
  border-radius: 13px;
  border: 1px solid var(--border);
  background: var(--bg);
  text-align: left;
  cursor: default;
  transition: all 0.16s ease;
}

.lb-row.interactive {
  cursor: pointer;
}

.lb-row.interactive:hover {
  border-color: #0d9488;
  background: var(--surface-alt);
}

.lb-row.active {
  border-color: #0d9488;
  background: rgba(13, 148, 136, 0.07);
  box-shadow: 0 0 0 1px #0d9488;
}

.lb-row.dimmed {
  opacity: 0.62;
}

.lb-row.dimmed:hover {
  opacity: 1;
}

.lb-rank {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  background: var(--surface-alt);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 800;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  font-variant-numeric: tabular-nums;
}

.lb-rank.top {
  background: #0f172a;
  color: #5eead4;
}

.lb-content {
  flex: 1;
  min-width: 0;
}

.lb-meta {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.lb-name {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text-primary);
}

.viewing-pill {
  font-size: 10.5px;
  font-weight: 800;
  color: #ffffff;
  background: #0d9488;
  padding: 1px 7px;
  border-radius: 999px;
}

.lb-amount {
  font-size: 14px;
  font-weight: 800;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.lb-amount small {
  margin-left: 5px;
  font-size: 11px;
  font-weight: 600;
  color: var(--text-tertiary);
}

.lb-bar-track {
  width: 100%;
  height: 6px;
  border-radius: 999px;
  background: var(--border);
  overflow: hidden;
}

.lb-bar-fill {
  height: 100%;
  border-radius: 999px;
  background: #64748b;
  transition: width 0.4s ease;
}

.lb-bar-fill.active {
  background: linear-gradient(90deg, #0d9488 0%, #2dd4bf 100%);
}
</style>
