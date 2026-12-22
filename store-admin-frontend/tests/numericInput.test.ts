import assert from 'node:assert/strict'
import test from 'node:test'

import { digitsOnly, parseNumericText, sanitizeNumericText, toHalfWidth } from '../src/utils/numericInput.ts'

const amount = (raw: string, options = {}) => parseNumericText(sanitizeNumericText(raw, options))

test('full-width digits and commas from a Japanese IME are read, not deleted', () => {
  assert.equal(amount('１２３，４５６'), 123456)
  assert.equal(amount('５００００'), 50000)
  assert.equal(digitsOnly('１２３４５６', 6), '123456')
})

test('a pasted amount with decimals keeps its size (no x100)', () => {
  assert.equal(amount('12,000.00'), 12000)
  assert.equal(amount('1500.5'), 1500)
  assert.equal(amount('¥3,000'), 3000)
})

test('decimal fields keep one point', () => {
  assert.equal(sanitizeNumericText('12.', { decimal: true }), '12.')
  assert.equal(amount('12.5', { decimal: true }), 12.5)
  assert.equal(amount('１．２５', { decimal: true }), 1.25)
  assert.equal(sanitizeNumericText('1.2.3', { decimal: true }), '1.23')
})

test('a minus is dropped unless the field allows negatives', () => {
  assert.equal(amount('-5'), 5)
  assert.equal(amount('-5', { negative: true }), -5)
  assert.equal(amount('−５', { negative: true }), -5)
  assert.equal(amount('ー１０', { negative: true }), -10)
})

test('an emptied or partial field is null, never 0', () => {
  assert.equal(amount(''), null)
  assert.equal(amount('abc'), null)
  assert.equal(parseNumericText('-'), null)
  assert.equal(parseNumericText('.'), null)
})

test('JAN codes typed by a scanner with the IME on are folded to ASCII', () => {
  assert.equal(toHalfWidth('４９０１２３４５６７８９４'), '4901234567894')
})
