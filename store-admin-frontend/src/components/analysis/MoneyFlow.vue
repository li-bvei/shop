<script setup lang="ts">
import { formatCurrency } from '@/utils/format'

/** One line of "where the money went". `share` is the part of revenue. */
export interface MoneyFlowRow {
  key: string
  label: string
  amount: number
  share: number | null
  kind: 'revenue' | 'cost' | 'subtotal' | 'result'
  hint?: string
}

defineProps<{ rows: MoneyFlowRow[] }>()

function barWidth(share: number | null) {
  return `${Math.min(100, Math.max(0, share ?? 0))}%`
}
</script>

<template>
  <div class="flow">
    <div v-for="row in rows" :key="row.key" class="flow-row" :class="[`is-${row.kind}`, { 'is-neg': row.amount < 0 }]">
      <span class="flow-label">
        {{ row.kind === 'cost' ? `− ${row.label}` : row.label }}
        <small v-if="row.hint">{{ row.hint }}</small>
      </span>
      <span class="flow-bar" aria-hidden="true">
        <span v-if="row.kind !== 'subtotal'" :style="{ width: barWidth(row.share) }" />
      </span>
      <span class="flow-amount">{{ formatCurrency(row.amount) }}</span>
      <span class="flow-pct">{{ row.share === null ? '' : `${row.share.toFixed(1)}%` }}</span>
    </div>
  </div>
</template>

<style scoped>
.flow {
  margin-top: 10px;
}

.flow-row {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(40px, 1fr) 112px 50px;
  align-items: center;
  gap: 10px;
  padding: 9px 0;
  font-size: 13.5px;
  color: var(--text-primary);
}

.flow-row + .flow-row {
  border-top: 1px solid var(--border);
}

.flow-label small {
  display: block;
  font-size: 11.5px;
  color: var(--text-secondary);
}

.flow-bar {
  height: 8px;
  border-radius: 4px;
  overflow: hidden;
}

.flow-bar span {
  display: block;
  height: 100%;
  border-radius: 4px;
  background: #64748b;
}

.is-revenue .flow-bar span,
.is-result .flow-bar span {
  background: #0d9488;
}

.flow-amount {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  text-align: right;
  white-space: nowrap;
}

.flow-pct {
  text-align: right;
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.is-subtotal {
  color: var(--text-secondary);
}

.is-subtotal .flow-amount {
  font-weight: 600;
}

.is-result {
  font-size: 15px;
  font-weight: 700;
}

.is-result .flow-amount {
  font-weight: 800;
  color: #0d9488;
}

.is-result.is-neg .flow-amount {
  color: var(--danger);
}

@media (max-width: 640px) {
  .flow-row {
    grid-template-columns: minmax(0, 1fr) auto 50px;
  }

  .flow-bar {
    display: none;
  }
}
</style>
