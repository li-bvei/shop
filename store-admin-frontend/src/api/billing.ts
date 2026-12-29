import { http } from './http'
import type { TaxRate } from '@/utils/accounting'

export interface CreditCustomer {
  id: number
  name: string
  honorific: '御中' | '様'
  contactName: string
  phone: string
  email: string
  postalCode: string
  address: string
  paymentTerms: string
  note: string
  active: boolean
}

interface CreditCustomerDto {
  id: number
  name: string
  honorific: '御中' | '様'
  contact_name: string
  phone: string
  email: string
  postal_code: string
  address: string
  payment_terms: string
  note: string
  active: boolean
}

function fromCustomerDto(d: CreditCustomerDto): CreditCustomer {
  return {
    id: d.id,
    name: d.name,
    honorific: d.honorific,
    contactName: d.contact_name,
    phone: d.phone,
    email: d.email,
    postalCode: d.postal_code,
    address: d.address,
    paymentTerms: d.payment_terms,
    note: d.note,
    active: d.active,
  }
}

export async function fetchCreditCustomers(activeOnly = false): Promise<CreditCustomer[]> {
  const q = activeOnly ? '?active_only=1' : ''
  const rows = await http.get<CreditCustomerDto[]>(`/billing/customers/${q}`)
  return rows.map(fromCustomerDto)
}

export async function createCreditCustomer(payload: Omit<CreditCustomer, 'id'>): Promise<CreditCustomer> {
  return fromCustomerDto(await http.post<CreditCustomerDto>('/billing/customers/', {
    name: payload.name,
    honorific: payload.honorific,
    contact_name: payload.contactName,
    phone: payload.phone,
    email: payload.email,
    postal_code: payload.postalCode,
    address: payload.address,
    payment_terms: payload.paymentTerms,
    note: payload.note,
    active: payload.active,
  }))
}

export async function updateCreditCustomer(id: number, payload: Partial<Omit<CreditCustomer, 'id'>>): Promise<CreditCustomer> {
  return fromCustomerDto(await http.patch<CreditCustomerDto>(`/billing/customers/${id}/`, {
    ...(payload.name !== undefined ? { name: payload.name } : {}),
    ...(payload.honorific !== undefined ? { honorific: payload.honorific } : {}),
    ...(payload.contactName !== undefined ? { contact_name: payload.contactName } : {}),
    ...(payload.phone !== undefined ? { phone: payload.phone } : {}),
    ...(payload.email !== undefined ? { email: payload.email } : {}),
    ...(payload.postalCode !== undefined ? { postal_code: payload.postalCode } : {}),
    ...(payload.address !== undefined ? { address: payload.address } : {}),
    ...(payload.paymentTerms !== undefined ? { payment_terms: payload.paymentTerms } : {}),
    ...(payload.note !== undefined ? { note: payload.note } : {}),
    ...(payload.active !== undefined ? { active: payload.active } : {}),
  }))
}

export async function deleteCreditCustomer(id: number): Promise<void> {
  await http.delete(`/billing/customers/${id}/`)
}

export interface InvoiceLineInput {
  serviceDate: string | null
  description: string
  quantity: number
  unit: string
  unitPrice: number
  taxRate: TaxRate
}

export interface InvoiceLine extends InvoiceLineInput {
  id: number
  amount: number
}

export type InvoiceStatus = 'draft' | 'issued' | 'paid'

export interface Invoice {
  id: number
  branchId: string
  branchNameZh: string
  branchNameJa: string
  customerId: number
  customerName: string
  customerHonorific: string
  customerPostalCode: string
  customerAddress: string
  invoiceNumber: string
  subject: string
  issueDate: string
  dueDate: string
  status: InvoiceStatus
  paidDate: string | null
  receiptPurpose: string
  note: string
  subtotal10: number
  tax10: number
  subtotal8: number
  tax8: number
  subtotal0: number
  totalAmount: number
  lines: InvoiceLine[]
}

interface InvoiceDto {
  id: number
  branch: string
  branch_name_zh: string
  branch_name_ja: string
  customer: number
  customer_name: string
  customer_honorific: string
  customer_postal_code: string
  customer_address: string
  invoice_number: string
  subject: string
  issue_date: string
  due_date: string
  status: InvoiceStatus
  paid_date: string | null
  receipt_purpose: string
  note: string
  subtotal_10: string
  tax_10: string
  subtotal_8: string
  tax_8: string
  subtotal_0: string
  total_amount: string
  lines: {
    id: number
    service_date: string | null
    description: string
    quantity: string
    unit: string
    unit_price: string
    tax_rate: TaxRate
    amount: string
  }[]
}

function fromInvoiceDto(d: InvoiceDto): Invoice {
  return {
    id: d.id,
    branchId: d.branch,
    branchNameZh: d.branch_name_zh,
    branchNameJa: d.branch_name_ja,
    customerId: d.customer,
    customerName: d.customer_name,
    customerHonorific: d.customer_honorific,
    customerPostalCode: d.customer_postal_code,
    customerAddress: d.customer_address,
    invoiceNumber: d.invoice_number,
    subject: d.subject,
    issueDate: d.issue_date,
    dueDate: d.due_date,
    status: d.status,
    paidDate: d.paid_date,
    receiptPurpose: d.receipt_purpose,
    note: d.note,
    subtotal10: Number(d.subtotal_10),
    tax10: Number(d.tax_10),
    subtotal8: Number(d.subtotal_8),
    tax8: Number(d.tax_8),
    subtotal0: Number(d.subtotal_0),
    totalAmount: Number(d.total_amount),
    lines: d.lines.map((l) => ({
      id: l.id,
      serviceDate: l.service_date,
      description: l.description,
      quantity: Number(l.quantity),
      unit: l.unit,
      unitPrice: Number(l.unit_price),
      taxRate: l.tax_rate,
      amount: Number(l.amount),
    })),
  }
}

export async function fetchInvoices(params: {
  month?: string
  branchId?: string
  customerId?: number
  status?: string
} = {}): Promise<Invoice[]> {
  const q = new URLSearchParams()
  if (params.month) q.set('month', params.month)
  if (params.branchId) q.set('branch', params.branchId)
  if (params.customerId) q.set('customer', String(params.customerId))
  if (params.status) q.set('status', params.status)
  const qs = q.toString() ? `?${q.toString()}` : ''
  const rows = await http.get<InvoiceDto[]>(`/billing/invoices/${qs}`)
  return rows.map(fromInvoiceDto)
}

export async function saveInvoice(
  id: number | null,
  payload: {
    branchId: string
    customerId: number
    invoiceNumber?: string
    subject: string
    issueDate: string
    dueDate: string
    receiptPurpose: string
    note: string
    lines: InvoiceLineInput[]
  },
): Promise<Invoice> {
  const body = {
    branch: payload.branchId,
    customer: payload.customerId,
    invoice_number: payload.invoiceNumber ?? '',
    subject: payload.subject,
    issue_date: payload.issueDate,
    due_date: payload.dueDate,
    receipt_purpose: payload.receiptPurpose,
    note: payload.note,
    lines: payload.lines.map((l, i) => ({
      sort_order: i,
      service_date: l.serviceDate || null,
      description: l.description,
      quantity: l.quantity,
      unit: l.unit,
      unit_price: l.unitPrice,
      tax_rate: l.taxRate,
    })),
  }
  const dto = id
    ? await http.patch<InvoiceDto>(`/billing/invoices/${id}/`, body)
    : await http.post<InvoiceDto>('/billing/invoices/', body)
  return fromInvoiceDto(dto)
}

export async function deleteInvoice(id: number): Promise<void> {
  await http.delete(`/billing/invoices/${id}/`)
}

export async function markInvoiceIssued(id: number): Promise<Invoice> {
  return fromInvoiceDto(await http.post<InvoiceDto>(`/billing/invoices/${id}/mark_issued/`))
}

export async function markInvoicePaid(id: number, paidDate?: string): Promise<Invoice> {
  return fromInvoiceDto(await http.post<InvoiceDto>(
    `/billing/invoices/${id}/mark_paid/`,
    paidDate ? { paid_date: paidDate } : {},
  ))
}

export interface BillingReconciliation {
  month: string
  dailyReportOnCreditTotal: number
  invoicedTotal: number
  difference: number
  paidTotal: number
  unpaidTotal: number
  overdueCount: number
  overdueAmount: number
}

export async function fetchBillingReconciliation(month: string, branchId?: string): Promise<BillingReconciliation> {
  const q = new URLSearchParams({ month })
  if (branchId) q.set('branch', branchId)
  const d = await http.get<{
    month: string
    dailyReportOnCreditTotal: string
    invoicedTotal: string
    difference: string
    paidTotal: string
    unpaidTotal: string
    overdueCount: number
    overdueAmount: string
  }>(`/billing/invoices/reconciliation/?${q.toString()}`)
  return {
    month: d.month,
    dailyReportOnCreditTotal: Number(d.dailyReportOnCreditTotal),
    invoicedTotal: Number(d.invoicedTotal),
    difference: Number(d.difference),
    paidTotal: Number(d.paidTotal),
    unpaidTotal: Number(d.unpaidTotal),
    overdueCount: d.overdueCount,
    overdueAmount: Number(d.overdueAmount),
  }
}
