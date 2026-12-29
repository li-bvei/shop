"""Japanese accounting software CSV journal export (仕訳インポート).

Builds import-ready CSV files for the three dominant Japanese SME accounting
packages:
  - `freee`  : freee 会計 (エクセルインポート / 取引インポート形式)
  - `mf`     : Money Forward クラウド会計 (仕訳インポート形式)
  - `yayoi`  : 弥生会計 (25列 仕訳インポート形式)

All numbers stay in integer yen (`Decimal`), derived directly from the
organization's real `DailyReport`, `PurchaseRecord`, and `MonthlyExpense`
records for the selected month and branch scope.
"""
from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

from branches.models import Branch
from common.accounting import EXPENSE_CATEGORY_JA, TAX_RATE_0, TAX_RATE_8, TAX_RATE_10
from dailyreports.models import DailyReport
from paymentmethods.models import PaymentMethodDef
from purchasing.models import PurchaseRecord

from .analysis import _d, month_bounds
from .models import MonthlyExpense

SUPPORTED_FORMATS = ('freee', 'mf', 'yayoi')
SUPPORTED_ENCODINGS = ('utf8', 'sjis')

_TAX_LABELS_PURCHASE = {
    'freee': {
        TAX_RATE_10: '課対仕入10%',
        TAX_RATE_8: '課対仕入8%（軽）',
        TAX_RATE_0: '対象外',
    },
    'mf': {
        TAX_RATE_10: '課仕 10%',
        TAX_RATE_8: '課仕 8%(軽)',
        TAX_RATE_0: '対象外',
    },
    'yayoi': {
        TAX_RATE_10: '課税仕入込10%',
        TAX_RATE_8: '課税仕入込軽減8%',
        TAX_RATE_0: '対象外',
    },
}

_TAX_LABELS_SALES = {
    'freee': '課税売上10%',
    'mf': '課売 10%',
    'yayoi': '課税売上込10%',
}


def _tax_label_purchase(fmt: str, tax_rate: str) -> str:
    if tax_rate in (TAX_RATE_10, TAX_RATE_8, TAX_RATE_0):
        return _TAX_LABELS_PURCHASE[fmt][tax_rate]
    # Never guess a tax rate when the user left it blank.
    return ''


def encode_csv_text(text: str, encoding: str) -> tuple[bytes, bool]:
    """Encodes CSV text in UTF-8 (with BOM) or CP932 (Shift-JIS), returning
    `(payload_bytes, is_lossy)` where `is_lossy` is True if CP932 had to
    replace unsupported characters (e.g. Simplified Chinese)."""
    if encoding == 'sjis':
        try:
            return text.encode('cp932'), False
        except UnicodeEncodeError:
            return text.encode('cp932', errors='replace'), True
    return text.encode('utf-8-sig'), False


def _debit_account_for_payment(method: PaymentMethodDef) -> tuple[str, str]:
    """Maps a payment method to (account_title, sub_account) in Japanese bookkeeping."""
    if method.protected or method.code == 'cash':
        return '現金', ''
    label = method.custom_name or method.code
    if method.code == 'onCredit':
        return '売掛金', label
    return '売掛金', label


def _collect_journal_entries(*, branch_ids, year: int, month: int, include_tax: bool = True):
    """Produces normalized journal dicts ordered by date for one month."""
    month_start, month_end = month_bounds(year, month)
    branches = {b.id: (b.name_ja or b.name_zh) for b in Branch.objects.filter(id__in=branch_ids)}
    methods = {
        str(m.id): m
        for m in PaymentMethodDef.objects.filter(branch_id__in=branch_ids)
    }

    entries = []

    # 1. Daily sales split by payment method & daily report cash expenses
    reports = DailyReport.objects.filter(
        branch_id__in=branch_ids, date__gte=month_start, date__lte=month_end,
    ).order_by('date', 'branch_id')

    for report in reports:
        branch_label = branches.get(report.branch_id, report.branch_id)
        for mid, raw_amt in (report.payment_amounts or {}).items():
            amount = int(_d(raw_amt))
            if amount == 0:
                continue
            method = methods.get(str(mid))
            if not method:
                continue
            # Skip previous_shortage carry-over row (internal cash drawer reconciliation, not sales)
            if method.auto_source == 'previous_shortage':
                continue
            debit_acct, debit_sub = _debit_account_for_payment(method)
            method_label = method.custom_name or method.code
            if amount > 0:
                entries.append({
                    'kind': 'income',
                    'date': report.date,
                    'branch': branch_label,
                    'counterparty': '',
                    'debit_account': debit_acct,
                    'debit_sub': debit_sub,
                    'debit_tax': '対象外',
                    'credit_account': '売上高',
                    'credit_sub': '',
                    'credit_tax_mode': 'sales',
                    'tax_rate': TAX_RATE_10,
                    'amount': amount,
                    'summary': f'{branch_label} 日次売上（{method_label}）',
                })
            else:
                # Negative cash adjustment (e.g. refunds/shortages exceeding cash sales)
                entries.append({
                    'kind': 'expense',
                    'date': report.date,
                    'branch': branch_label,
                    'counterparty': '',
                    'debit_account': '売上高',
                    'debit_sub': '',
                    'debit_tax': 'sales',
                    'credit_account': debit_acct,
                    'credit_sub': debit_sub,
                    'credit_tax_mode': 'none',
                    'tax_rate': TAX_RATE_10,
                    'amount': abs(amount),
                    'summary': f'{branch_label} 日次売上調整（{method_label}）',
                })

        for exp in report.expenses or []:
            amount = int(_d(exp.get('amount')))
            if amount <= 0:
                continue
            category = exp.get('category') or 'other'
            account_ja = EXPENSE_CATEGORY_JA.get(category, '雑費')
            tax_rate = str(exp.get('taxRate') or '').strip() if include_tax else ''
            item_name = (exp.get('itemName') or '').strip()
            purpose = (exp.get('purpose') or '').strip()
            desc = ' / '.join(p for p in (item_name, purpose) if p) or account_ja
            entries.append({
                'kind': 'expense',
                'date': report.date,
                'branch': branch_label,
                'counterparty': '',
                'debit_account': account_ja,
                'debit_sub': '',
                'debit_tax': 'purchase',
                'credit_account': '現金',
                'credit_sub': '',
                'credit_tax_mode': 'none',
                'tax_rate': tax_rate,
                'amount': amount,
                'summary': f'{branch_label} 日報経費：{desc}',
            })

    # 2. Purchasing (仕入高 / 買掛金, returns reversed)
    purchases = PurchaseRecord.objects.filter(
        branch_id__in=branch_ids, date__gte=month_start, date__lte=month_end,
    ).select_related('supplier').order_by('date', 'id')

    for p in purchases:
        amount = int(_d(p.amount))
        if amount == 0:
            continue
        branch_label = branches.get(p.branch_id, p.branch_id)
        supplier_name = p.supplier.name
        inv_tag = f' [{p.supplier.invoice_number}]' if (include_tax and p.supplier.invoice_number) else ''
        tax_rate = (p.tax_rate or '') if include_tax else ''
        if amount > 0:
            entries.append({
                'kind': 'expense',
                'date': p.date,
                'branch': branch_label,
                'counterparty': supplier_name,
                'debit_account': '仕入高',
                'debit_sub': '',
                'debit_tax': 'purchase',
                'credit_account': '買掛金',
                'credit_sub': supplier_name,
                'credit_tax_mode': 'none',
                'tax_rate': tax_rate,
                'amount': amount,
                'summary': f'{branch_label} 仕入：{p.item_name}{inv_tag}',
            })
        else:
            # Return / credit entry reverses 買掛金 / 仕入高
            entries.append({
                'kind': 'income',
                'date': p.date,
                'branch': branch_label,
                'counterparty': supplier_name,
                'debit_account': '買掛金',
                'debit_sub': supplier_name,
                'debit_tax': 'none',
                'credit_account': '仕入高',
                'credit_sub': '',
                'credit_tax_mode': 'purchase',
                'tax_rate': tax_rate,
                'amount': abs(amount),
                'summary': f'{branch_label} 仕入返品：{p.item_name}{inv_tag}',
            })

    # 3. Monthly fixed expenses (posted on month_end)
    fixed_expenses = MonthlyExpense.objects.filter(
        branch_id__in=branch_ids, month=month_start,
    ).order_by('branch_id', 'category', 'id')

    for fe in fixed_expenses:
        amount = int(_d(fe.amount))
        if amount <= 0:
            continue
        branch_label = branches.get(fe.branch_id, fe.branch_id)
        account_ja = EXPENSE_CATEGORY_JA.get(fe.category, '雑費')
        note_part = f'（{fe.note}）' if fe.note else ''
        entries.append({
            'kind': 'expense',
            'date': month_end,
            'branch': branch_label,
            'counterparty': '',
            'debit_account': account_ja,
            'debit_sub': '',
            'debit_tax': 'purchase',
            'credit_account': '普通預金',
            'credit_sub': '',
            'credit_tax_mode': 'none',
            'tax_rate': (fe.tax_rate or '') if include_tax else '',
            'amount': amount,
            'summary': f'{branch_label} 月次費用：{fe.name}{note_part}',
        })

    # 4. Paid credit invoices (売掛金回収 -> 普通預金 / 売掛金)
    try:
        from billing.models import Invoice

        paid_invoices = (
            Invoice.objects
            .filter(
                branch_id__in=branch_ids,
                status=Invoice.Status.PAID,
                paid_date__gte=month_start,
                paid_date__lte=month_end,
            )
            .select_related('customer')
            .order_by('paid_date', 'id')
        )
        for inv in paid_invoices:
            amt = int(_d(inv.total_amount))
            if amt <= 0:
                continue
            branch_label = branches.get(inv.branch_id, inv.branch_id)
            entries.append({
                'kind': 'income',
                'date': inv.paid_date,
                'branch': branch_label,
                'counterparty': inv.customer.name,
                'debit_account': '普通預金',
                'debit_sub': '',
                'debit_tax': 'none',
                'credit_account': '売掛金',
                'credit_sub': inv.customer.name,
                'credit_tax_mode': 'none',
                'tax_rate': TAX_RATE_0,
                'amount': amt,
                'summary': f'{branch_label} 売掛金回収：{inv.invoice_number} {inv.customer.name}',
            })
    except Exception:
        pass

    entries.sort(key=lambda e: e['date'])
    return entries


def _resolve_tax_code(fmt: str, mode: str, tax_rate: str, include_tax: bool = True) -> str:
    if not include_tax:
        return ''
    if mode == 'sales':
        return _TAX_LABELS_SALES[fmt]
    if mode == 'purchase':
        return _tax_label_purchase(fmt, tax_rate)
    return '対象外'


def _fmt_date(d: date, slash: bool = False) -> str:
    return d.strftime('%Y/%m/%d') if slash else d.isoformat()


def build_accounting_csv_with_meta(
    *, branch_ids, year: int, month: int, fmt: str = 'freee', encoding: str = 'utf8', include_tax: bool = True,
) -> tuple[bytes, bool]:
    """Renders journal entries into `(bytes, is_lossy)` in the requested
    software format and character encoding (`utf8` with BOM, or `sjis` CP932)."""
    entries = _collect_journal_entries(
        branch_ids=branch_ids, year=year, month=month, include_tax=include_tax,
    )

    buf = io.StringIO(newline='')
    writer = csv.writer(buf, lineterminator='\r\n')

    if fmt == 'freee':
        writer.writerow([
            '収支区分', '管理番号', '発生日', '決済期日', '取引先', '勘定科目',
            '税区分', '金額', '税計算区分', '税額', '備考', '品目', '部門', 'メモタグ',
        ])
        for idx, e in enumerate(entries, start=1):
            is_income = e['kind'] == 'income'
            account = e['credit_account'] if is_income else e['debit_account']
            tax_mode = e['credit_tax_mode'] if is_income else e['debit_tax']
            writer.writerow([
                '収入' if is_income else '支出',
                str(idx),
                _fmt_date(e['date']),
                '',
                e['counterparty'],
                account,
                _resolve_tax_code('freee', tax_mode, e['tax_rate'], include_tax=include_tax),
                str(e['amount']),
                '内税' if include_tax else '',
                '',
                e['summary'],
                '',
                e['branch'],
                '',
            ])
    elif fmt == 'mf':
        writer.writerow([
            '取引No', '取引日', '借方勘定科目', '借方補助科目', '借方部門', '借方税区分',
            '借方金額(円)', '貸方勘定科目', '貸方補助科目', '貸方部門', '貸方税区分',
            '貸方金額(円)', '摘要',
        ])
        for idx, e in enumerate(entries, start=1):
            writer.writerow([
                str(idx),
                _fmt_date(e['date'], slash=True),
                e['debit_account'],
                e['debit_sub'],
                e['branch'],
                _resolve_tax_code('mf', e['debit_tax'], e['tax_rate'], include_tax=include_tax),
                str(e['amount']),
                e['credit_account'],
                e['credit_sub'],
                e['branch'],
                _resolve_tax_code('mf', e['credit_tax_mode'], e['tax_rate'], include_tax=include_tax),
                str(e['amount']),
                e['summary'],
            ])
    elif fmt == 'yayoi':
        # 弥生会計 25-column journal import format (no header row required by Yayoi)
        for idx, e in enumerate(entries, start=1):
            writer.writerow([
                '2000',
                str(idx),
                '',
                _fmt_date(e['date'], slash=True),
                e['debit_account'],
                e['debit_sub'],
                e['branch'],
                _resolve_tax_code('yayoi', e['debit_tax'], e['tax_rate'], include_tax=include_tax),
                str(e['amount']),
                '0',
                e['credit_account'],
                e['credit_sub'],
                e['branch'],
                _resolve_tax_code('yayoi', e['credit_tax_mode'], e['tax_rate'], include_tax=include_tax),
                str(e['amount']),
                '0',
                e['summary'],
                '',
                '',
                '0',
                'ShopAdmin',
                '',
                '',
                '',
                'no',
            ])
    else:
        raise ValueError(f'Unsupported accounting format: {fmt}')

    return encode_csv_text(buf.getvalue(), encoding)


def build_accounting_csv(
    *, branch_ids, year: int, month: int, fmt: str = 'freee', encoding: str = 'utf8', include_tax: bool = True,
) -> bytes:
    csv_bytes, _is_lossy = build_accounting_csv_with_meta(
        branch_ids=branch_ids, year=year, month=month, fmt=fmt, encoding=encoding, include_tax=include_tax,
    )
    return csv_bytes
