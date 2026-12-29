"""Shared accounting vocabulary across dailyreports, purchasing, and dashboard.

Centralized here so expense categories (勘定科目), Japanese consumption tax
rates (10% / 8% 軽減 / 0% 非課税), and Qualified Invoice issuer numbers
(インボイス登録番号 T+13 digits) stay identical across forms, P&L rollups,
and accounting-software CSV exports (freee / Money Forward / 弥生会計).
"""
import re

INVOICE_NUMBER_RE = re.compile(r'^T\d{13}$')

TAX_RATE_10 = '10'
TAX_RATE_8 = '8'
TAX_RATE_0 = '0'

TAX_RATE_CHOICES = [
    (TAX_RATE_10, '10%'),
    (TAX_RATE_8, '8% (軽減)'),
    (TAX_RATE_0, '非課税 / 対象外'),
]
VALID_TAX_RATES = {TAX_RATE_10, TAX_RATE_8, TAX_RATE_0}

# Ordered list of Japanese small-business expense categories (勘定科目).
# `account_ja` is the exact Japanese bookkeeping account title used in
# freee / Money Forward / 弥生会計 journal exports.
EXPENSE_CATEGORY_SPECS = [
    ('rent', '地代家賃', '房租'),
    ('utilities', '水道光熱費', '水电燃气'),
    ('telecom', '通信費', '通信网络'),
    ('advertising', '広告宣伝費', '广告推广'),
    ('consumables', '消耗品費', '消耗品'),
    ('travel', '旅費交通費', '交通差旅'),
    ('repairs', '修繕費', '维修保养'),
    ('fees', '支払手数料', '手续费/佣金'),
    ('lease', 'リース料', '设备租赁'),
    ('insurance', '損害保険料', '保险费'),
    ('tax_dues', '租税公課', '税费公课'),
    ('outsourcing', '外注費', '外包/税理士'),
    ('entertainment', '接待交際費', '交际招待'),
    ('other', '雑費', '杂费/其他'),
]

EXPENSE_CATEGORY_CHOICES = [(code, ja) for code, ja, _zh in EXPENSE_CATEGORY_SPECS]
VALID_EXPENSE_CATEGORIES = {code for code, _ja, _zh in EXPENSE_CATEGORY_SPECS}
EXPENSE_CATEGORY_JA = {code: ja for code, ja, _zh in EXPENSE_CATEGORY_SPECS}
EXPENSE_CATEGORY_ZH = {code: zh for code, _ja, zh in EXPENSE_CATEGORY_SPECS}
