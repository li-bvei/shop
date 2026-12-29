/**
 * Japanese Qualified Invoice (適格請求書) & Qualified Receipt (領収書) A4 PDF
 * builders — Eco-Print Theme A (Modern Minimal SaaS, Teal #0D9488 accent,
 * 100% pure-white #FFFFFF surfaces, crisp 2.5x lossless PNG, zero dark fills).
 */
import type { OrganizationInfo } from '@/api/accounts'
import type { Invoice } from '@/api/billing'
import { formatAccountingCurrency, formatDateKanji } from '@/utils/format'
import {
  ECO_THEME_A,
  buildApprovalStampBar,
  el,
  renderOffscreenToPdf,
  styleReportRoot,
} from '@/utils/pdfExport'

const PAGE_WIDTH_PX = 794

function buildBankCard(org: OrganizationInfo | null): HTMLDivElement {
  const box = el('div', {
    border: `1px solid ${ECO_THEME_A.border}`,
    borderRadius: '8px',
    padding: '10px 14px',
    backgroundColor: '#FFFFFF',
  })
  box.appendChild(el('div', {
    fontSize: '11px',
    fontWeight: '800',
    color: ECO_THEME_A.accent,
    letterSpacing: '0.06em',
    borderBottom: `1.5px solid ${ECO_THEME_A.accent}`,
    paddingBottom: '4px',
    marginBottom: '7px',
  }, 'お振込先口座　BANK TRANSFER DETAILS'))

  const addLine = (label: string, value: string) => {
    if (!value) return
    const row = el('div', {
      display: 'flex',
      gap: '8px',
      fontSize: '11.5px',
      lineHeight: '1.6',
      color: ECO_THEME_A.ink,
    })
    row.appendChild(el('span', {
      fontWeight: '700',
      minWidth: '52px',
      color: ECO_THEME_A.muted,
      flexShrink: '0',
    }, label))
    row.appendChild(el('span', { fontWeight: '600', wordBreak: 'break-word' }, value))
    box.appendChild(row)
  }

  if (org) {
    const bankVal = [org.bankName, org.bankNameFurigana ? `（${org.bankNameFurigana}）` : ''].filter(Boolean).join(' ')
    const branchVal = [org.branchName, org.branchNameFurigana ? `（${org.branchNameFurigana}）` : ''].filter(Boolean).join(' ')
    const accVal = [org.accountType, org.accountNumber].filter(Boolean).join(' ')
    addLine('銀行名', bankVal)
    addLine('支店名', branchVal)
    addLine('口座', accVal)
    addLine('名義', org.accountHolderFurigana)
  }
  if (box.children.length === 1) {
    box.appendChild(el('div', { fontSize: '11px', color: ECO_THEME_A.muted }, '※ 振込先口座は「設定 → 帳票発行情報」からご登録ください。'))
  }
  return box
}

function buildIssuerPanel(org: OrganizationInfo | null, branchName: string, showTax = true): HTMLDivElement {
  const wrap = el('div', {
    position: 'relative',
    textAlign: 'right',
    fontSize: '11px',
    lineHeight: '1.6',
    color: ECO_THEME_A.ink,
    paddingRight: org?.stampUrl ? '10px' : '0',
  })
  const company = org ? (org.nameJa || org.nameZh) : ''
  const titleLine = [company, branchName].filter(Boolean).join('　')
  if (titleLine) {
    wrap.appendChild(el('div', {
      fontSize: '13.5px',
      fontWeight: '800',
      color: ECO_THEME_A.ink,
      marginBottom: '2px',
    }, titleLine))
  }
  if (org?.postalCode || org?.address) {
    wrap.appendChild(el('div', { color: ECO_THEME_A.muted }, [
      org.postalCode ? `〒${org.postalCode}` : '',
      org.address,
    ].filter(Boolean).join(' ')))
  }
  if (org?.phone) {
    wrap.appendChild(el('div', { color: ECO_THEME_A.muted, whiteSpace: 'nowrap' }, `TEL: ${org.phone}`))
  }
  if (showTax && org?.invoiceNumber) {
    wrap.appendChild(el('div', {
      fontWeight: '700',
      color: ECO_THEME_A.ink,
      marginTop: '3px',
      whiteSpace: 'nowrap',
    }, `適格請求書発行事業者：${org.invoiceNumber}`))
  }
  if (org?.representative) {
    wrap.appendChild(el('div', {
      fontWeight: '600',
      color: ECO_THEME_A.ink,
      whiteSpace: 'nowrap',
    }, `担当：${org.representative}`))
  }

  if (org?.stampUrl) {
    const stamp = document.createElement('img')
    stamp.src = org.stampUrl
    Object.assign(stamp.style, {
      width: '56px',
      height: '56px',
      objectFit: 'contain',
      position: 'absolute',
      right: '-4px',
      top: '10px',
      opacity: '0.82',
      pointerEvents: 'none',
    })
    wrap.appendChild(stamp)
  }
  return wrap
}

function buildTaxSummaryCard(invoice: Invoice): HTMLTableElement {
  const tbl = el('table', {
    width: '100%',
    borderCollapse: 'collapse',
    fontSize: '11.5px',
    backgroundColor: '#FFFFFF',
  })
  const hr = document.createElement('tr')
  for (const [label, align] of [
    ['税率区分', 'left'],
    ['対象額（税込）', 'right'],
    ['うち消費税等', 'right'],
  ] as const) {
    hr.appendChild(el('th', {
      padding: '5px 6px',
      borderBottom: `2px solid ${ECO_THEME_A.accent}`,
      borderTop: `1px solid ${ECO_THEME_A.border}`,
      backgroundColor: '#FFFFFF',
      textAlign: align,
      fontWeight: '800',
      color: ECO_THEME_A.ink,
      fontSize: '10.5px',
      whiteSpace: 'nowrap',
    }, label))
  }
  tbl.appendChild(hr)

  const addTaxRow = (label: string, subtotal: number, tax: number) => {
    if (subtotal === 0) return
    const tr = document.createElement('tr')
    const base: Partial<CSSStyleDeclaration> = {
      padding: '5px 6px',
      borderBottom: `1px solid ${ECO_THEME_A.hairline}`,
      color: ECO_THEME_A.ink,
      backgroundColor: '#FFFFFF',
    }
    tr.appendChild(el('td', { ...base, fontWeight: '600', whiteSpace: 'nowrap' }, label))
    tr.appendChild(el('td', { ...base, textAlign: 'right', fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }, formatAccountingCurrency(subtotal)))
    tr.appendChild(el('td', { ...base, textAlign: 'right', fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }, formatAccountingCurrency(tax)))
    tbl.appendChild(tr)
  }

  addTaxRow('10%対象（標準）', invoice.subtotal10, invoice.tax10)
  addTaxRow('8%対象（軽減 ※）', invoice.subtotal8, invoice.tax8)
  addTaxRow('非課税・対象外', invoice.subtotal0, 0)

  const tot = document.createElement('tr')
  const tBase: Partial<CSSStyleDeclaration> = {
    padding: '7px 6px',
    borderTop: `1.5px solid ${ECO_THEME_A.accent}`,
    borderBottom: `2px solid ${ECO_THEME_A.accent}`,
    fontWeight: '800',
    color: ECO_THEME_A.ink,
    backgroundColor: '#FFFFFF',
    whiteSpace: 'nowrap',
  }
  tot.appendChild(el('td', tBase, '合計金額（税込）'))
  tot.appendChild(el('td', {
    ...tBase,
    textAlign: 'right',
    fontSize: '13px',
    color: ECO_THEME_A.accent,
    fontVariantNumeric: 'tabular-nums',
  }, formatAccountingCurrency(invoice.totalAmount)))
  tot.appendChild(el('td', {
    ...tBase,
    textAlign: 'right',
    fontVariantNumeric: 'tabular-nums',
  }, formatAccountingCurrency(invoice.tax10 + invoice.tax8)))
  tbl.appendChild(tot)
  return tbl
}

export async function downloadQualifiedInvoicePdf(
  invoice: Invoice,
  org: OrganizationInfo | null,
  options: { showTax?: boolean } = {},
) {
  const showTax = options.showTax ?? true
  const filename = `請求書_${invoice.invoiceNumber}_${invoice.customerName}`
  await renderOffscreenToPdf(filename, PAGE_WIDTH_PX, (root) => {
    styleReportRoot(root)

    // 1. Eco-Print Theme A Header: Left Title + English Subtitle | Right Doc No / Issue / Due Date
    const topBar = el('div', {
      display: 'flex',
      justifyContent: 'space-between',
      alignItems: 'flex-end',
      gap: '16px',
      borderBottom: `2.5px solid ${ECO_THEME_A.accent}`,
      paddingBottom: '12px',
      marginBottom: '18px',
    })

    const titleLeft = el('div', {})
    titleLeft.appendChild(el('div', {
      fontSize: '9.5px',
      fontWeight: '800',
      letterSpacing: '0.16em',
      color: ECO_THEME_A.accent,
      marginBottom: '2px',
    }, 'INVOICE / BILLING DOCUMENT'))
    titleLeft.appendChild(el('div', {
      fontSize: '24px',
      fontWeight: '800',
      letterSpacing: '0.2em',
      color: ECO_THEME_A.ink,
      lineHeight: '1.2',
      whiteSpace: 'nowrap',
    }, '御 請 求 書'))
    topBar.appendChild(titleLeft)

    const metaRight = el('div', {
      textAlign: 'right',
      fontSize: '11px',
      lineHeight: '1.65',
      color: ECO_THEME_A.ink,
    })
    metaRight.appendChild(el('div', { fontWeight: '800', whiteSpace: 'nowrap' }, `請求書番号：${invoice.invoiceNumber}`))
    metaRight.appendChild(el('div', { color: ECO_THEME_A.muted, whiteSpace: 'nowrap' }, `発行日：${formatDateKanji(invoice.issueDate)}`))
    metaRight.appendChild(el('div', { fontWeight: '700', color: ECO_THEME_A.accent, whiteSpace: 'nowrap' }, `お支払期限：${formatDateKanji(invoice.dueDate)}`))
    topBar.appendChild(metaRight)
    root.appendChild(topBar)

    // 2. Two-column Customer (left) + Issuer (right)
    const partyGrid = el('div', {
      display: 'flex',
      justifyContent: 'space-between',
      alignItems: 'flex-start',
      gap: '24px',
      marginBottom: '16px',
    })

    const leftCol = el('div', { flex: '1.1', minWidth: '0' })
    if (invoice.customerPostalCode || invoice.customerAddress) {
      leftCol.appendChild(el('div', {
        fontSize: '10.5px',
        color: ECO_THEME_A.muted,
        marginBottom: '3px',
      }, [
        invoice.customerPostalCode ? `〒${invoice.customerPostalCode}` : '',
        invoice.customerAddress,
      ].filter(Boolean).join(' ')))
    }
    leftCol.appendChild(el('div', {
      fontSize: '17px',
      fontWeight: '800',
      borderBottom: `1.5px solid ${ECO_THEME_A.ink}`,
      paddingBottom: '5px',
      marginBottom: '8px',
      color: ECO_THEME_A.ink,
    }, `${invoice.customerName}　${invoice.customerHonorific}`))
    leftCol.appendChild(el('div', {
      fontSize: '11.5px',
      color: ECO_THEME_A.muted,
      marginBottom: '6px',
    }, '平素は格別のお引き立てを賜り厚く御礼申し上げます。下記の通りご請求申し上げます。'))
    if (invoice.subject) {
      leftCol.appendChild(el('div', {
        fontSize: '12px',
        fontWeight: '700',
        color: ECO_THEME_A.ink,
      }, `件名：${invoice.subject}`))
    }

    const rightCol = el('div', { flex: '0.9', minWidth: '0' })
    rightCol.appendChild(buildIssuerPanel(org, invoice.branchNameJa || invoice.branchNameZh, showTax))
    partyGrid.appendChild(leftCol)
    partyGrid.appendChild(rightCol)
    root.appendChild(partyGrid)

    // 3. Prominent Pure-White Teal-Bordered Amount Card
    const amountBox = el('div', {
      display: 'flex',
      justifyContent: 'space-between',
      alignItems: 'center',
      border: `2px solid ${ECO_THEME_A.accent}`,
      borderRadius: '10px',
      backgroundColor: '#FFFFFF',
      padding: '12px 18px',
      marginBottom: '18px',
    })
    const amountLeft = el('div', {})
    amountLeft.appendChild(el('div', {
      fontSize: '12.5px',
      fontWeight: '800',
      color: ECO_THEME_A.ink,
    }, showTax ? '御請求金額（税込）' : '御請求金額'))
    if (showTax && (invoice.tax10 + invoice.tax8) > 0) {
      amountLeft.appendChild(el('div', {
        fontSize: '10.5px',
        color: ECO_THEME_A.muted,
        marginTop: '2px',
      }, `うち消費税等合計：${formatAccountingCurrency(invoice.tax10 + invoice.tax8)}`))
    }
    amountBox.appendChild(amountLeft)
    amountBox.appendChild(el('div', {
      fontSize: '25px',
      fontWeight: '800',
      color: ECO_THEME_A.accent,
      fontVariantNumeric: 'tabular-nums',
      whiteSpace: 'nowrap',
    }, `${formatAccountingCurrency(invoice.totalAmount)} −`))
    root.appendChild(amountBox)

    // 4. Line Items Table (Pure-White Header + 2px Teal Bottom Rule, Hairline Row Dividers)
    const table = el('table', {
      width: '100%',
      borderCollapse: 'collapse',
      fontSize: '11.5px',
      tableLayout: 'fixed',
      backgroundColor: '#FFFFFF',
    })
    const cols: [string, string, 'left' | 'right' | 'center'][] = showTax
      ? [
        ['No.', '5%', 'center'],
        ['利用日', '13%', 'center'],
        ['品名・仕様', '38%', 'left'],
        ['数量', '8%', 'right'],
        ['単位', '6%', 'center'],
        ['単価', '11%', 'right'],
        ['税率', '7%', 'center'],
        ['金額（税込）', '12%', 'right'],
      ]
      : [
        ['No.', '5%', 'center'],
        ['利用日', '13%', 'center'],
        ['品名・仕様', '45%', 'left'],
        ['数量', '8%', 'right'],
        ['単位', '6%', 'center'],
        ['単価', '11%', 'right'],
        ['金額', '12%', 'right'],
      ]
    const hr = document.createElement('tr')
    for (const [label, width, align] of cols) {
      hr.appendChild(el('th', {
        width,
        padding: '7px 5px',
        borderTop: `1px solid ${ECO_THEME_A.border}`,
        borderBottom: `2px solid ${ECO_THEME_A.accent}`,
        backgroundColor: '#FFFFFF',
        textAlign: align,
        fontWeight: '800',
        fontSize: '11px',
        color: ECO_THEME_A.ink,
        whiteSpace: 'nowrap',
      }, label))
    }
    table.appendChild(hr)

    const cellStyle: Partial<CSSStyleDeclaration> = {
      padding: '7px 5px',
      borderBottom: `1px solid ${ECO_THEME_A.hairline}`,
      color: ECO_THEME_A.ink,
      backgroundColor: '#FFFFFF',
      wordBreak: 'break-word',
    }
    invoice.lines.forEach((line, idx) => {
      const tr = document.createElement('tr')
      const desc = showTax && line.taxRate === '8' ? `${line.description} ※` : line.description
      tr.appendChild(el('td', { ...cellStyle, textAlign: 'center', color: ECO_THEME_A.muted, fontVariantNumeric: 'tabular-nums' }, String(idx + 1)))
      tr.appendChild(el('td', { ...cellStyle, textAlign: 'center', whiteSpace: 'nowrap', fontSize: '10.5px', color: ECO_THEME_A.muted }, line.serviceDate || '—'))
      tr.appendChild(el('td', { ...cellStyle, fontWeight: '600' }, desc))
      tr.appendChild(el('td', { ...cellStyle, textAlign: 'right', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }, String(line.quantity)))
      tr.appendChild(el('td', { ...cellStyle, textAlign: 'center', whiteSpace: 'nowrap', color: ECO_THEME_A.muted }, line.unit || '式'))
      tr.appendChild(el('td', { ...cellStyle, textAlign: 'right', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }, formatAccountingCurrency(line.unitPrice)))
      if (showTax) {
        const rateTxt = line.taxRate === '8' ? '8%※' : (line.taxRate ? `${line.taxRate}%` : '—')
        tr.appendChild(el('td', { ...cellStyle, textAlign: 'center', whiteSpace: 'nowrap', fontWeight: '700', color: line.taxRate === '8' ? ECO_THEME_A.accent : ECO_THEME_A.muted }, rateTxt))
      }
      tr.appendChild(el('td', { ...cellStyle, textAlign: 'right', fontWeight: '800', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }, formatAccountingCurrency(line.amount)))
      table.appendChild(tr)
    })
    root.appendChild(table)

    if (showTax && invoice.subtotal8 > 0) {
      root.appendChild(el('div', {
        fontSize: '10px',
        color: ECO_THEME_A.muted,
        marginTop: '5px',
      }, '※ は軽減税率（8%）対象品目です。'))
    }

    // 5. Bottom Two-Column Split: Left Bank + Note | Right Tax Summary + Approval Seals
    const bottomSplit = el('div', {
      display: 'flex',
      justifyContent: 'space-between',
      alignItems: 'flex-start',
      gap: '18px',
      marginTop: '16px',
    })

    const bottomLeft = el('div', { flex: '1.05', minWidth: '0' })
    bottomLeft.appendChild(buildBankCard(org))
    if (invoice.note?.trim()) {
      const noteBox = el('div', {
        marginTop: '10px',
        border: `1px solid ${ECO_THEME_A.border}`,
        borderRadius: '8px',
        padding: '8px 12px',
        fontSize: '11px',
        lineHeight: '1.55',
        backgroundColor: '#FFFFFF',
      })
      noteBox.appendChild(el('div', { fontWeight: '800', color: ECO_THEME_A.muted, marginBottom: '3px', fontSize: '10.5px' }, '備考'))
      noteBox.appendChild(el('div', { whiteSpace: 'pre-wrap', color: ECO_THEME_A.ink }, invoice.note.trim()))
      bottomLeft.appendChild(noteBox)
    }

    const bottomRight = el('div', { flex: '0.95', minWidth: '0' })
    if (showTax && (invoice.subtotal10 > 0 || invoice.subtotal8 > 0 || invoice.subtotal0 > 0)) {
      bottomRight.appendChild(buildTaxSummaryCard(invoice))
    }
    bottomRight.appendChild(buildApprovalStampBar(['承認', '確認', '担当']))

    bottomSplit.appendChild(bottomLeft)
    bottomSplit.appendChild(bottomRight)
    root.appendChild(bottomSplit)
  }, { colorCrisp: true })
}

export async function downloadQualifiedReceiptPdf(
  invoice: Invoice,
  org: OrganizationInfo | null,
  options: { showTax?: boolean } = {},
) {
  const showTax = options.showTax ?? true
  const filename = `領収書_${invoice.invoiceNumber}_${invoice.customerName}`
  await renderOffscreenToPdf(filename, PAGE_WIDTH_PX, (root) => {
    styleReportRoot(root)

    const frame = el('div', {
      border: `1.5px solid ${ECO_THEME_A.border}`,
      borderTop: `4px solid ${ECO_THEME_A.accent}`,
      borderRadius: '10px',
      padding: '24px 28px',
      backgroundColor: '#FFFFFF',
    })

    const head = el('div', {
      display: 'flex',
      justifyContent: 'space-between',
      alignItems: 'flex-end',
      borderBottom: `1.5px solid ${ECO_THEME_A.border}`,
      paddingBottom: '10px',
      marginBottom: '18px',
    })
    const leftTitle = el('div', {})
    leftTitle.appendChild(el('div', {
      fontSize: '9.5px',
      fontWeight: '800',
      letterSpacing: '0.18em',
      color: ECO_THEME_A.accent,
      marginBottom: '2px',
    }, 'OFFICIAL RECEIPT'))
    leftTitle.appendChild(el('div', {
      fontSize: '23px',
      fontWeight: '800',
      letterSpacing: '0.35em',
      color: ECO_THEME_A.ink,
      whiteSpace: 'nowrap',
    }, '領 収 書'))
    head.appendChild(leftTitle)

    const metaRight = el('div', { textAlign: 'right', fontSize: '11px', lineHeight: '1.6', color: ECO_THEME_A.ink })
    metaRight.appendChild(el('div', { fontWeight: '700', whiteSpace: 'nowrap' }, `No. ${invoice.invoiceNumber}`))
    metaRight.appendChild(el('div', { color: ECO_THEME_A.muted, whiteSpace: 'nowrap' }, `発行日：${formatDateKanji(invoice.paidDate || invoice.issueDate)}`))
    head.appendChild(metaRight)
    frame.appendChild(head)

    frame.appendChild(el('div', {
      fontSize: '18px',
      fontWeight: '800',
      borderBottom: `1.5px solid ${ECO_THEME_A.ink}`,
      paddingBottom: '5px',
      marginBottom: '16px',
      width: '68%',
      color: ECO_THEME_A.ink,
    }, `${invoice.customerName}　${invoice.customerHonorific}`))

    const amountBar = el('div', {
      display: 'flex',
      justifyContent: 'space-between',
      alignItems: 'center',
      border: `2px solid ${ECO_THEME_A.accent}`,
      borderRadius: '10px',
      backgroundColor: '#FFFFFF',
      padding: '14px 20px',
      marginBottom: '12px',
    })
    amountBar.appendChild(el('span', { fontSize: '13.5px', fontWeight: '800', color: ECO_THEME_A.ink }, showTax ? '金額（税込）' : '金額'))
    amountBar.appendChild(el('span', {
      fontSize: '26px',
      fontWeight: '800',
      color: ECO_THEME_A.accent,
      fontVariantNumeric: 'tabular-nums',
      whiteSpace: 'nowrap',
    }, `${formatAccountingCurrency(invoice.totalAmount)} −`))
    frame.appendChild(amountBar)

    frame.appendChild(el('div', {
      fontSize: '12.5px',
      fontWeight: '600',
      color: ECO_THEME_A.ink,
      marginBottom: '18px',
    }, `但し　${invoice.receiptPurpose || 'お食事代として'}　上記正に領収いたしました。`))

    const bottomRow = el('div', {
      display: 'flex',
      justifyContent: 'space-between',
      alignItems: 'flex-start',
      gap: '20px',
      marginTop: '12px',
    })
    const leftBottom = el('div', { flex: '1.05', minWidth: '0' })
    if (showTax && (invoice.subtotal10 > 0 || invoice.subtotal8 > 0 || invoice.subtotal0 > 0)) {
      leftBottom.appendChild(buildTaxSummaryCard(invoice))
    }

    if (invoice.totalAmount >= 50000) {
      const inshi = el('div', {
        marginTop: '14px',
        width: '92px',
        height: '72px',
        border: `1.5px dashed ${ECO_THEME_A.muted}`,
        borderRadius: '4px',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        textAlign: 'center',
        fontSize: '10.5px',
        fontWeight: '700',
        color: ECO_THEME_A.muted,
        whiteSpace: 'pre-line',
        backgroundColor: '#FFFFFF',
      }, '収入印紙\n貼付欄')
      leftBottom.appendChild(inshi)
    }

    const rightBottom = el('div', { flex: '0.95', minWidth: '0' })
    rightBottom.appendChild(buildIssuerPanel(org, invoice.branchNameJa || invoice.branchNameZh, showTax))
    rightBottom.appendChild(buildApprovalStampBar(['承認', '確認', '担当']))

    bottomRow.appendChild(leftBottom)
    bottomRow.appendChild(rightBottom)
    frame.appendChild(bottomRow)
    root.appendChild(frame)
  }, { colorCrisp: true })
}
