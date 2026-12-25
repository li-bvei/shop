import assert from 'node:assert/strict'
import test from 'node:test'
import { addDays, drawTimeMinutes, groupPeople, monthRange, searchGroups, splitPersonName, weekOf } from '../src/utils/lotteryEntry.ts'

const person = (id: string, name: string, phone = '', lastUsed: string | null = null, mobileModel = '') =>
  ({ id, name, phone, phoneLastFour: phone.slice(-4), lastUsed, mobileModel })

test('dates: week starts on Monday, months and years roll over', () => {
  assert.equal(addDays('2026-12-31', 1), '2027-01-01')
  assert.deepEqual([weekOf('2026-12-27')[0], weekOf('2026-12-27')[6]], ['2026-12-21', '2026-12-27'])
  assert.deepEqual(monthRange('2028-02-10'), ['2028-02-01', '2028-02-29'])
  assert.deepEqual(monthRange('2026-12-25'), ['2026-12-01', '2026-12-31'])
})

test('birthday is split off imported names', () => {
  assert.deepEqual(splitPersonName('DEMOTARO  1970/01/02'), { name: 'DEMOTARO', birthday: '1970-01-02' })
  assert.deepEqual(splitPersonName('見本二郎\u3000ミホン ジロウ 1971/3/4'), { name: '見本二郎 ミホン ジロウ', birthday: '1971-03-04' })
  assert.deepEqual(splitPersonName('見本花子'), { name: '見本花子', birthday: '' })
})

test('times sort through the working day', () => {
  const sorted = ['3点', '', '11点半～11点59', '12点', '10点', '1点半', '１点'].sort((a, b) => drawTimeMinutes(a) - drawTimeMinutes(b))
  assert.deepEqual(sorted, ['10点', '11点半～11点59', '12点', '１点', '1点半', '3点', ''])
})

test('phones of one person are grouped, recent first', () => {
  const groups = groupPeople([
    person('1', '测试華子', '09000001082', '2026-08-01'),
    person('2', '見本花子', '', '2026-08-20'),
    person('3', '测试華子 ', '09000006229', '2026-09-01', 'UQ华为'),
    person('4', '新人'),
  ])
  assert.deepEqual(groups.map((g) => [g.name, g.entries.map((p) => p.id)]), [['测试華子', ['3', '1']], ['見本花子', ['2']], ['新人', ['4']]])
  assert.deepEqual(searchGroups(groups, '華子').flatMap((g) => g.entries.map((p) => p.id)), ['3', '1'])
  assert.deepEqual(searchGroups(groups, '６２２９').flatMap((g) => g.entries.map((p) => p.id)), ['3'])
  assert.deepEqual(searchGroups(groups, 'uq').flatMap((g) => g.entries.map((p) => p.id)), ['3'])
  assert.equal(searchGroups(groups, '没有').length, 0)
})
