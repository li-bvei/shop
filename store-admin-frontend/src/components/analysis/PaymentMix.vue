<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { EChartsOption } from 'echarts'
import { useChartTheme } from '@/composables/useChartTheme'
import { formatCurrency } from '@/utils/format'
import { paymentColorSlots, splitSmallMethods, type PaymentRow } from '@/utils/paymentMix'

const props = defineProps<{ rows: PaymentRow[]; feeTotal: number }>()

const { t } = useI18n()
const chartTheme = useChartTheme()

const split = computed(() => splitSmallMethods(props.rows))
const slots = computed(() => paymentColorSlots(split.value.main.map((r) => r.key)))

function colorOf(key: string) {
  const slot = slots.value.get(key)
  return (slot === undefined ? undefined : chartTheme.value.series[slot]) ?? chartTheme.value.seriesOther
}

/** The list carries every name, amount and share — the chart only has to
 * show the proportions, so it needs no labels that could collide. */
const option = computed<EChartsOption>(() => {
  const { main, small } = split.value
  const data = main.map((r) => ({ name: r.name, value: r.amount, itemStyle: { color: colorOf(r.key) } }))
  if (small.length) {
    data.push({
      name: small.map((r) => r.name).join('、'),
      value: small.reduce((sum, r) => sum + r.amount, 0),
      itemStyle: { color: chartTheme.value.seriesOther },
    })
  }
  return {
    tooltip: { trigger: 'item', confine: true, valueFormatter: (v) => formatCurrency(v as number) },
    series: [{
      type: 'pie', radius: ['62%', '94%'], label: { show: false }, labelLine: { show: false },
      itemStyle: { borderColor: chartTheme.value.surface, borderWidth: 2 },
      emphasis: { scale: false },
      data,
    }],
  }
})

function feeText(row: PaymentRow) {
  if (row.estimatedFee <= 0) return ''
  const amount = formatCurrency(row.estimatedFee)
  return row.feeRate === null
    ? t('monthlyAnalysis.feeEstimate', { amount })
    : t('monthlyAnalysis.feeEstimateShort', { rate: row.feeRate, amount })
}
</script>

<template>
  <p v-if="!rows.length" class="empty-hint">{{ t('monthlyAnalysis.noData') }}</p>
  <div v-else class="payment-mix">
    <div class="mix-chart">
      <v-chart class="mix-canvas" :option="option" autoresize />
      <div v-if="feeTotal > 0" class="mix-center">
        <span>{{ t('monthlyAnalysis.paymentFeeTotal') }}</span>
        <strong>{{ formatCurrency(feeTotal) }}</strong>
      </div>
    </div>
    <ul class="mix-list">
      <li v-for="row in rows" :key="row.key" class="mix-row">
        <span class="mix-dot" :style="{ background: colorOf(row.key) }" aria-hidden="true" />
        <span class="mix-name">{{ row.name }}</span>
        <span class="mix-amount">{{ formatCurrency(row.amount) }}</span>
        <span class="mix-pct">{{ row.pct.toFixed(1) }}%</span>
        <small v-if="feeText(row)" class="mix-fee">{{ feeText(row) }}</small>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.payment-mix {
  display: flex;
  align-items: center;
  gap: 20px;
  margin-top: 14px;
}

.mix-chart {
  position: relative;
  flex: 0 0 156px;
  height: 156px;
}

.mix-canvas {
  width: 100%;
  height: 100%;
}

.mix-center {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  font-size: 11px;
  color: var(--text-secondary);
  pointer-events: none;
}

.mix-center strong {
  font-size: 15px;
  font-weight: 800;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.mix-list {
  flex: 1;
  min-width: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mix-row {
  display: grid;
  grid-template-columns: 10px minmax(0, 1fr) auto 50px;
  align-items: center;
  gap: 0 10px;
  padding: 9px 0;
  font-size: 13.5px;
  color: var(--text-primary);
}

.mix-row + .mix-row {
  border-top: 1px solid var(--border);
}

.mix-dot {
  width: 10px;
  height: 10px;
  border-radius: 3px;
}

.mix-name {
  overflow-wrap: anywhere;
}

.mix-fee {
  grid-column: 2 / -1;
  font-size: 11.5px;
  color: var(--text-secondary);
}

.mix-amount {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.mix-pct {
  text-align: right;
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.empty-hint {
  color: var(--text-tertiary);
  font-size: 13px;
  text-align: center;
  padding: 12px 0;
}

@media (max-width: 640px) {
  .payment-mix {
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
  }

  .mix-chart {
    flex-basis: auto;
    width: 156px;
    align-self: center;
  }
}
</style>
