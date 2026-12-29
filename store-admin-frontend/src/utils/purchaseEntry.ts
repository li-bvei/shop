import type { PurchaseRecordType } from '@/api/purchasing'
import type { TaxRate } from '@/utils/accounting'

/** Rules for one purchase-entry row, shared by the desktop single-row entry
 * and the phone entry form so both accept and reject exactly the same input
 * (and produce the same payload). Returns the i18n key of the first problem,
 * in the same order the desktop row always checked them. */
export interface PurchaseEntryRow {
  date: string
  branchId: string
  supplierId: string
  recordType?: PurchaseRecordType
  taxRate?: TaxRate
  itemName: string
  quantity: number
  unitPrice: number
  note: string
}

export type PurchaseEntryProblem = { key: string; field?: 'itemName' }

export function validatePurchaseRow(row: PurchaseEntryRow): PurchaseEntryProblem | null {
  if (!row.branchId) return { key: 'purchasing.validateBranch' }
  if (!row.supplierId) return { key: 'purchasing.validateSupplier' }
  if (!row.itemName.trim()) return { key: 'purchasing.validateItemName', field: 'itemName' }
  if (!row.quantity || row.quantity <= 0) return { key: 'purchasing.validateQuantity' }
  if (!row.unitPrice || row.unitPrice <= 0) return { key: 'purchasing.validateUnitPrice' }
  return null
}

export function buildPurchasePayload(row: PurchaseEntryRow) {
  return {
    date: row.date,
    branchId: row.branchId,
    supplierId: row.supplierId,
    recordType: row.recordType ?? 'purchase',
    taxRate: row.taxRate ?? '',
    itemName: row.itemName.trim(),
    quantity: row.quantity,
    unitPrice: row.unitPrice,
    note: row.note,
  }
}

/** The on-screen 金額 preview, computed the way the server stores it
 * (purchasing/models.py): quantity to 2 decimals × yen unit price, rounded
 * half up to whole yen. In integer hundredths, so 1.1 × 3 is 3, not
 * 3.3000000000000003. Return entries display as negative amounts. */
export function purchaseAmountPreview(row: Pick<PurchaseEntryRow, 'quantity' | 'unitPrice' | 'recordType'>) {
  const quantityHundredths = Math.round((Number(row.quantity) || 0) * 100)
  const unitPrice = Math.round(Number(row.unitPrice) || 0)
  const amt = Math.round((quantityHundredths * unitPrice) / 100)
  return row.recordType === 'return' ? -Math.abs(amt) : amt
}
