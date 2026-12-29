import assert from 'node:assert/strict'
import test from 'node:test'

import { MAX_SLICES, paymentColorSlots, splitSmallMethods, type PaymentRow } from '../src/utils/paymentMix.ts'

function rows(shares: Record<string, number>): PaymentRow[] {
  return Object.entries(shares)
    .map(([key, pct]) => ({ key, name: key, amount: pct * 1000, pct, feeRate: 0, estimatedFee: 0 }))
    .sort((a, b) => b.amount - a.amount)
}

const keys = (list: PaymentRow[]) => list.map((r) => r.key)

test('methods too small to see share one "other" slice', () => {
  const { main, small } = splitSmallMethods(rows({ cash: 60, card: 36, a: 2, b: 1.5, c: 0.5 }))
  assert.deepEqual(keys(main), ['cash', 'card'])
  assert.deepEqual(keys(small), ['a', 'b', 'c'])
})

test('a single small method keeps its own name', () => {
  const { main, small } = splitSmallMethods(rows({ cash: 60, card: 39, points: 1 }))
  assert.deepEqual(keys(main), ['cash', 'card', 'points'])
  assert.equal(small.length, 0)
})

test('never more slices than can be told apart', () => {
  const { main, small } = splitSmallMethods(rows({ a: 20, b: 18, c: 14, d: 13, e: 12, f: 12, g: 11 }))
  assert.equal(main.length, MAX_SLICES)
  assert.deepEqual(keys(small), ['g'])
})

test('nothing is lost by folding, and negative amounts get no slice', () => {
  const all = rows({ cash: 60, card: 38, a: 1, b: 1, refund: -5 })
  const { main, small } = splitSmallMethods(all)
  assert.equal(main.length + small.length, all.length - 1)
})

test('a method keeps its colour whichever others are on screen', () => {
  const few = paymentColorSlots(['paymentMethod.cash', 'paymentMethod.paypay'])
  const many = paymentColorSlots(['paymentMethod.paypay', 'custom:x', 'paymentMethod.creditCard', 'paymentMethod.cash'])
  assert.equal(few.get('paymentMethod.paypay'), many.get('paymentMethod.paypay'))
  assert.equal(few.get('paymentMethod.cash'), many.get('paymentMethod.cash'))
})

test('no two methods share a colour, and yesterday\'s shortage has none', () => {
  const slots = paymentColorSlots(['paymentMethod.cash', 'paymentMethod.points', 'custom:a', 'custom:b', 'paymentMethod.previousShortage'])
  assert.equal(new Set(slots.values()).size, slots.size)
  assert.equal(slots.has('paymentMethod.previousShortage'), false)
})
