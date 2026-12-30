import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { dailyReportSnapshotKey } from '../src/utils/dailyReportDirty.ts'

describe('dailyReportSnapshotKey', () => {
  it('stays identical when empty payment method slots are backfilled as null', () => {
    const beforeSync = {
      personInCharge: '',
      totalRevenue: null,
      paymentAmounts: {},
      expenses: [],
      cashRegisterCounts: {},
      cashRegisterFloat: { '500': 20, '100': 50 },
      note: '',
    }
    const afterChildSync = {
      ...beforeSync,
      paymentAmounts: { '1': null, '2': null, '3': null },
      cashRegisterCounts: { '10000': null, '5000': null, '1000': null },
      cashRegisterFloat: { '500': 20, '100': 50, '50': null, '10': null, '5': null },
    }
    assert.equal(dailyReportSnapshotKey(beforeSync), dailyReportSnapshotKey(afterChildSync))
  })

  it('stays identical regardless of paymentAmounts key order or omitted optional expense fields', () => {
    const a = {
      paymentAmounts: { '2': 5000, '1': 12000 },
      expenses: [{ itemName: '氷', amount: 500, purpose: '補充' }],
    }
    const b = {
      paymentAmounts: { '1': 12000, '2': 5000, '3': null },
      expenses: [{ itemName: '氷', amount: 500, purpose: '補充', category: '', taxRate: '' }],
    }
    assert.equal(dailyReportSnapshotKey(a), dailyReportSnapshotKey(b))
  })

  it('detects any real user edit (including typing 0 into a previously empty payment field)', () => {
    const initial = {
      totalRevenue: null,
      paymentAmounts: { '1': null },
      note: '',
    }
    assert.notEqual(
      dailyReportSnapshotKey(initial),
      dailyReportSnapshotKey({ ...initial, totalRevenue: 1000 }),
    )
    assert.notEqual(
      dailyReportSnapshotKey(initial),
      dailyReportSnapshotKey({ ...initial, paymentAmounts: { '1': 0 } }),
    )
    assert.notEqual(
      dailyReportSnapshotKey(initial),
      dailyReportSnapshotKey({ ...initial, note: '雨天' }),
    )
  })
})
