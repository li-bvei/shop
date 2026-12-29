export type TaxRate = '10' | '8' | '0' | ''

export type ExpenseCategory =
  | 'rent'
  | 'utilities'
  | 'telecom'
  | 'advertising'
  | 'consumables'
  | 'travel'
  | 'repairs'
  | 'fees'
  | 'lease'
  | 'insurance'
  | 'tax_dues'
  | 'outsourcing'
  | 'entertainment'
  | 'other'

export const EXPENSE_CATEGORIES: readonly ExpenseCategory[] = [
  'rent',
  'utilities',
  'telecom',
  'advertising',
  'consumables',
  'travel',
  'repairs',
  'fees',
  'lease',
  'insurance',
  'tax_dues',
  'outsourcing',
  'entertainment',
  'other',
] as const

export const TAX_RATES: readonly TaxRate[] = ['10', '8', '0'] as const
