/** How the payment-method chart is split and coloured. Pure functions, no
 * Vue — see components/analysis/PaymentMix.vue. */

export interface PaymentRow {
  key: string
  name: string
  amount: number
  pct: number
  /** null when the branches' rates differ. */
  feeRate: number | null
  estimatedFee: number
}

/** Fixed colour slots (indexes into useChartTheme's `series`), so cash stays
 * the same colour whichever month or branch is on screen. */
const FIXED_SLOTS: Record<string, number> = {
  'paymentMethod.cash': 0,
  'paymentMethod.creditCard': 1,
  'paymentMethod.paypay': 2,
  'paymentMethod.emoney': 3,
  'paymentMethod.points': 4,
  'paymentMethod.wechat': 5,
  'paymentMethod.onCredit': 6,
  'paymentMethod.osakaCoupon': 7,
}
const SLOT_COUNT = 8
/** Not ways a customer pays: always the neutral grey. */
const NEUTRAL = new Set(['paymentMethod.previousShortage', 'deleted'])

/** Slices smaller than this share can't be seen, let alone told apart. */
export const MIN_SLICE_PCT = 3
export const MAX_SLICES = 6

/** `main` get a slice and a colour of their own; `small` share one grey
 * "other" slice. A single small one is left alone — "other" would only hide
 * its name. */
export function splitSmallMethods(rows: PaymentRow[]) {
  const positive = rows.filter((r) => r.amount > 0)
  const main = positive.slice(0, MAX_SLICES).filter((r) => r.pct >= MIN_SLICE_PCT)
  const small = positive.slice(main.length)
  if (small.length === 1 && main.length < MAX_SLICES) return { main: positive, small: [] }
  return { main, small }
}

/** key → colour slot. A shop's own methods take the slots no standard method
 * on screen is using, in name order. */
export function paymentColorSlots(keys: string[]): Map<string, number> {
  const slots = new Map<string, number>()
  for (const key of keys) {
    const fixed = FIXED_SLOTS[key]
    if (fixed !== undefined) slots.set(key, fixed)
  }
  const free = Array.from({ length: SLOT_COUNT }, (_, i) => SLOT_COUNT - 1 - i)
    .filter((slot) => ![...slots.values()].includes(slot))
  for (const key of keys.filter((k) => !slots.has(k) && !NEUTRAL.has(k)).sort()) {
    const slot = free.shift()
    if (slot !== undefined) slots.set(key, slot)
  }
  return slots
}
