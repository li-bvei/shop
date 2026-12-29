import jsPDF from 'jspdf'
import html2canvas from 'html2canvas'
import { encode as encodePng } from 'fast-png'

const A4_PORTRAIT_W_MM = 210
const A4_PORTRAIT_H_MM = 297
const MARGIN_MM = 12

function pageDimensions(orientation: 'portrait' | 'landscape' = 'portrait') {
  const w = orientation === 'landscape' ? A4_PORTRAIT_H_MM : A4_PORTRAIT_W_MM
  const h = orientation === 'landscape' ? A4_PORTRAIT_W_MM : A4_PORTRAIT_H_MM
  return {
    widthMm: w,
    heightMm: h,
    usableWidthMm: w - MARGIN_MM * 2,
    usableHeightMm: h - MARGIN_MM * 2,
  }
}

/**
 * Eco-Print Design Tokens (strictly pure white #FFFFFF surfaces, zero heavy
 * solid fills, high-contrast linework that looks crisp in both color and B&W
 * laser print).
 */
export const ECO_THEME_A = {
  accent: '#0D9488',       // Modern SaaS Teal
  accentSoft: '#14B8A6',
  ink: '#1E293B',          // Deep Slate (primary text)
  muted: '#64748B',        // Secondary text
  border: '#CBD5E1',       // Card / outer borders
  hairline: '#E2E8F0',     // Table row dividers
  danger: '#DC2626',
  bg: '#FFFFFF',
} as const

export const ECO_THEME_B = {
  accent: '#5C4033',       // Warm Hospitality Brown
  secondary: '#556B2F',    // Olive Green
  weekend: '#C2410C',      // Warm Terracotta (Sunday / Off text only)
  saturday: '#475569',     // Cool Slate (Saturday text only)
  ink: '#292524',          // Warm Charcoal
  muted: '#78716C',        // Warm Stone
  border: '#D6D3D1',       // Fine gridlines
  hairline: '#E7E5E4',
  bg: '#FFFFFF',
} as const

export const REPORT_PDF_FONT =
  '"Noto Sans JP", "Hiragino Kaku Gothic ProN", "Hiragino Sans", "Yu Gothic", "Meiryo", sans-serif'

export const REPORT_PDF_TEXT = {
  title: { fontSize: '21px', fontWeight: '800' },
  reportType: { fontSize: '15px', fontWeight: '800' },
  sectionTitle: { fontSize: '13.5px', fontWeight: '800' },
  body: { fontSize: '12px', fontWeight: '400' },
  heroLabel: { fontSize: '10.5px', fontWeight: '700' },
  heroValue: { fontSize: '22px', fontWeight: '800' },
} as const

/**
 * The offscreen-node height (in the same CSS-px units as `widthPx`) above
 * which a single A4 page would have to shrink below natural font size.
 */
export function estimateUnshrunkHeightPx(
  widthPx: number,
  orientation: 'portrait' | 'landscape' = 'portrait',
): number {
  const { usableWidthMm, usableHeightMm } = pageDimensions(orientation)
  return usableHeightMm * (widthPx / usableWidthMm)
}

function computeImagePlacement(
  canvas: { width: number; height: number },
  orientation: 'portrait' | 'landscape' = 'portrait',
) {
  const { usableWidthMm, usableHeightMm } = pageDimensions(orientation)
  const canvasAspectRatio = canvas.height / canvas.width
  let renderWidthMm = usableWidthMm
  let renderHeightMm = renderWidthMm * canvasAspectRatio
  if (renderHeightMm > usableHeightMm) {
    renderHeightMm = usableHeightMm
    renderWidthMm = renderHeightMm / canvasAspectRatio
  }
  const xOffset = MARGIN_MM + (usableWidthMm - renderWidthMm) / 2
  const yOffset = MARGIN_MM
  return { renderWidthMm, renderHeightMm, xOffset, yOffset }
}

export interface PdfPagesOptions {
  /** Crisp lossless color PNG at 2.5x (~240-290 dpi). Default true so Eco-Print
   * Teal (#0D9488), Warm Brown (#5C4033) & red stamps print razor-sharp. */
  colorCrisp?: boolean
  /** 16-level greyscale lossless PNG at 3x (used by /lottery monochrome print). */
  sharpText?: boolean
  orientation?: 'portrait' | 'landscape'
}

async function rasterize(element: HTMLElement) {
  return html2canvas(element, { scale: 1.5, backgroundColor: '#ffffff' })
}

async function rasterizeColorCrisp(element: HTMLElement) {
  return html2canvas(element, {
    scale: 2.5,
    backgroundColor: '#ffffff',
    ignoreElements: (node) =>
      document.body.contains(node) && !node.contains(element) && !element.contains(node),
  })
}

async function rasterizeSharp(element: HTMLElement) {
  const canvas = await html2canvas(element, {
    scale: 3,
    backgroundColor: '#ffffff',
    ignoreElements: (node) =>
      document.body.contains(node) && !node.contains(element) && !element.contains(node),
  })
  const { width, height } = canvas
  const pixels = canvas.getContext('2d')!.getImageData(0, 0, width, height).data
  const rowBytes = Math.ceil(width / 2)
  const data = new Uint8Array(rowBytes * height)
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const at = (y * width + x) * 4
      const grey = Math.round(
        (pixels[at]! * 0.299 + pixels[at + 1]! * 0.587 + pixels[at + 2]! * 0.114) / 17,
      )
      data[y * rowBytes + (x >> 1)]! |= x % 2 ? grey : grey << 4
    }
  }
  canvas.width = 0
  return {
    width,
    height,
    png: encodePng({ width, height, data, depth: 4, channels: 1 }, { zlib: { level: 1 } }),
  }
}

function resolveMode(options: PdfPagesOptions): 'color' | 'sharp' | 'jpeg' {
  if (options.colorCrisp === true) return 'color'
  if (options.sharpText === true && options.colorCrisp !== false) return 'sharp'
  if (options.sharpText === false && options.colorCrisp === false) return 'jpeg'
  return 'color'
}

export async function downloadElementAsPdf(
  element: HTMLElement,
  filename: string,
  options: PdfPagesOptions = {},
) {
  const orientation = options.orientation ?? 'portrait'
  const mode = resolveMode(options)
  const pdf = new jsPDF({ unit: 'mm', format: 'a4', orientation })
  if (mode === 'color') {
    const canvas = await rasterizeColorCrisp(element)
    const { renderWidthMm, renderHeightMm, xOffset, yOffset } = computeImagePlacement(canvas, orientation)
    pdf.addImage(canvas.toDataURL('image/png'), 'PNG', xOffset, yOffset, renderWidthMm, renderHeightMm, undefined, 'FAST')
    canvas.width = 0
  } else if (mode === 'sharp') {
    const image = await rasterizeSharp(element)
    const { renderWidthMm, renderHeightMm, xOffset, yOffset } = computeImagePlacement(image, orientation)
    pdf.addImage(image.png, 'PNG', xOffset, yOffset, renderWidthMm, renderHeightMm, undefined, 'FAST')
  } else {
    const canvas = await rasterize(element)
    const { renderWidthMm, renderHeightMm, xOffset, yOffset } = computeImagePlacement(canvas, orientation)
    pdf.addImage(canvas.toDataURL('image/jpeg', 0.92), 'JPEG', xOffset, yOffset, renderWidthMm, renderHeightMm)
    canvas.width = 0
  }
  pdf.save(filename.endsWith('.pdf') ? filename : `${filename}.pdf`)
}

export async function downloadElementsAsPdf(
  elements: HTMLElement[],
  filename: string,
  options: PdfPagesOptions = {},
) {
  const orientation = options.orientation ?? 'portrait'
  const mode = resolveMode(options)
  const pdf = new jsPDF({ unit: 'mm', format: 'a4', orientation })
  for (const [index, element] of elements.entries()) {
    if (index > 0) pdf.addPage('a4', orientation)
    if (mode === 'color') {
      const canvas = await rasterizeColorCrisp(element)
      const { renderWidthMm, renderHeightMm, xOffset, yOffset } = computeImagePlacement(canvas, orientation)
      pdf.addImage(canvas.toDataURL('image/png'), 'PNG', xOffset, yOffset, renderWidthMm, renderHeightMm, undefined, 'FAST')
      canvas.width = 0
    } else if (mode === 'sharp') {
      const image = await rasterizeSharp(element)
      const { renderWidthMm, renderHeightMm, xOffset, yOffset } = computeImagePlacement(image, orientation)
      pdf.addImage(image.png, 'PNG', xOffset, yOffset, renderWidthMm, renderHeightMm, undefined, 'FAST')
    } else {
      const canvas = await rasterize(element)
      const { renderWidthMm, renderHeightMm, xOffset, yOffset } = computeImagePlacement(canvas, orientation)
      pdf.addImage(canvas.toDataURL('image/jpeg', 0.92), 'JPEG', xOffset, yOffset, renderWidthMm, renderHeightMm)
      canvas.width = 0
    }
  }
  pdf.save(filename.endsWith('.pdf') ? filename : `${filename}.pdf`)
}

export async function renderOffscreenToPdf(
  filename: string,
  widthPx: number,
  build: (root: HTMLDivElement) => void,
  options: PdfPagesOptions = {},
) {
  const root = document.createElement('div')
  root.style.position = 'fixed'
  root.style.top = '0'
  root.style.left = '-99999px'
  root.style.width = `${widthPx}px`
  root.style.background = '#ffffff'
  document.body.appendChild(root)
  try {
    build(root)
    await downloadElementAsPdf(root, filename, options)
  } finally {
    document.body.removeChild(root)
  }
}

export const REPORT_PAGE_CLASS = 'report-page'

export function buildPagesInHost(
  host: HTMLElement,
  widthPx: number,
  build: (addPage: () => HTMLDivElement) => void,
): HTMLDivElement[] {
  const pages: HTMLDivElement[] = []
  function addPage(): HTMLDivElement {
    const page = document.createElement('div')
    page.className = REPORT_PAGE_CLASS
    page.style.width = `${widthPx}px`
    styleReportRoot(page)
    host.appendChild(page)
    pages.push(page)
    return page
  }
  build(addPage)
  return pages
}

export async function renderOffscreenPagesToPdf(
  filename: string,
  widthPx: number,
  build: (addPage: () => HTMLDivElement) => void,
  options: PdfPagesOptions = {},
) {
  const host = document.createElement('div')
  host.style.position = 'fixed'
  host.style.top = '0'
  host.style.left = '-99999px'
  document.body.appendChild(host)
  try {
    await downloadElementsAsPdf(buildPagesInHost(host, widthPx, build), filename, options)
  } finally {
    document.body.removeChild(host)
  }
}

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  styles: Partial<CSSStyleDeclaration>,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag)
  Object.assign(node.style, styles)
  if (text !== undefined) node.textContent = text
  return node
}

export function styleReportRoot(root: HTMLElement) {
  root.style.fontFamily = REPORT_PDF_FONT
  root.style.color = ECO_THEME_A.ink
  root.style.background = ECO_THEME_A.bg
  root.style.padding = '22px 26px'
  root.style.boxSizing = 'border-box'
  root.style.lineHeight = '1.45'
}

export interface DocumentIssuerMeta {
  orgName?: string
  branchName?: string
  postalCode?: string
  address?: string
  phone?: string
  invoiceNumber?: string
  representative?: string
  printedAt?: string
  englishSubtitle?: string
  periodText?: string
  docNumber?: string
}

/** Eco-Print pure-white horizontal issuer strip (company / store / T-number / rep). */
export function buildIssuerMetaStrip(meta: DocumentIssuerMeta): HTMLDivElement {
  const card = el('div', {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
    gap: '16px',
    border: `1px solid ${ECO_THEME_A.border}`,
    borderRadius: '8px',
    padding: '10px 14px',
    marginBottom: '14px',
    backgroundColor: '#FFFFFF',
    fontSize: '11px',
    lineHeight: '1.55',
    color: ECO_THEME_A.ink,
  })

  const left = el('div', { flex: '1.2', minWidth: '0' })
  const orgLine = [meta.orgName, meta.branchName].filter(Boolean).join('　')
  if (orgLine) {
    left.appendChild(el('div', { fontSize: '12.5px', fontWeight: '800', color: ECO_THEME_A.ink }, orgLine))
  }
  const addrLine = [meta.postalCode ? `〒${meta.postalCode}` : '', meta.address].filter(Boolean).join(' ')
  if (addrLine) {
    left.appendChild(el('div', { color: ECO_THEME_A.muted }, addrLine))
  }
  if (meta.phone) {
    left.appendChild(el('div', { color: ECO_THEME_A.muted }, `TEL: ${meta.phone}`))
  }

  const right = el('div', { textAlign: 'right', flexShrink: '0' })
  if (meta.invoiceNumber) {
    right.appendChild(el('div', {
      fontWeight: '700', color: ECO_THEME_A.ink, whiteSpace: 'nowrap',
    }, `登録番号：${meta.invoiceNumber}`))
  }
  if (meta.representative) {
    right.appendChild(el('div', {
      fontWeight: '600', color: ECO_THEME_A.ink, whiteSpace: 'nowrap',
    }, `担当・責任者：${meta.representative}`))
  }
  if (meta.printedAt) {
    right.appendChild(el('div', {
      color: ECO_THEME_A.muted, whiteSpace: 'nowrap',
    }, `出力日：${meta.printedAt}`))
  }

  card.appendChild(left)
  card.appendChild(right)
  return card
}

/** Eco-Print compact right-aligned issuer block (kept for backwards compatibility). */
export function buildIssuerMetaBlock(
  meta: DocumentIssuerMeta,
  labels: { invoicePrefix?: string; repLabel?: string; printedLabel?: string } = {},
): HTMLDivElement {
  const box = el('div', {
    textAlign: 'right',
    fontSize: '10.5px',
    lineHeight: '1.55',
    color: ECO_THEME_A.ink,
  })
  const heading = [meta.orgName, meta.branchName].filter(Boolean).join('　')
  if (heading) box.appendChild(el('div', { fontSize: '12px', fontWeight: '800' }, heading))
  const addr = [meta.postalCode ? `〒${meta.postalCode}` : '', meta.address].filter(Boolean).join(' ')
  if (addr) box.appendChild(el('div', { color: ECO_THEME_A.muted }, addr))
  const contactLine = [
    meta.phone ? `TEL: ${meta.phone}` : '',
    meta.invoiceNumber ? `${labels.invoicePrefix ?? '登録番号'}: ${meta.invoiceNumber}` : '',
  ].filter(Boolean).join('　')
  if (contactLine) box.appendChild(el('div', { fontWeight: '600', whiteSpace: 'nowrap' }, contactLine))
  const metaLine = [
    meta.representative ? `${labels.repLabel ?? '担当'}: ${meta.representative}` : '',
    meta.printedAt ? `${labels.printedLabel ?? '出力日'}: ${meta.printedAt}` : '',
  ].filter(Boolean).join('　')
  if (metaLine) box.appendChild(el('div', { color: ECO_THEME_A.muted, whiteSpace: 'nowrap' }, metaLine))
  return box
}

/**
 * Eco-Print 3-box Japanese approval stamp strip (`承認` / `確認` / `担当`),
 * pure white background, clean thin border, zero ink fill.
 */
export function buildApprovalStampBar(
  labels: [string, string, string] = ['承認', '確認', '担当'],
  borderColor: string = ECO_THEME_A.border,
  labelColor: string = ECO_THEME_A.muted,
): HTMLDivElement {
  const wrap = el('div', { display: 'flex', justifyContent: 'flex-end', marginTop: '16px' })
  const table = el('table', {
    borderCollapse: 'collapse',
    fontSize: '10px',
    textAlign: 'center',
    backgroundColor: '#FFFFFF',
  })
  const head = document.createElement('tr')
  const body = document.createElement('tr')
  for (const label of labels) {
    head.appendChild(el('th', {
      width: '58px',
      padding: '3px 4px',
      border: `1px solid ${borderColor}`,
      backgroundColor: '#FFFFFF',
      fontWeight: '700',
      color: labelColor,
      letterSpacing: '0.12em',
    }, label))
    body.appendChild(el('td', {
      width: '58px',
      height: '48px',
      border: `1px solid ${borderColor}`,
      backgroundColor: '#FFFFFF',
    }))
  }
  table.appendChild(head)
  table.appendChild(body)
  wrap.appendChild(table)
  return wrap
}

/**
 * Theme A (Modern Minimal SaaS Eco-Print) Document Header:
 * Left: Bold Japanese title + Teal uppercase English subtitle (never wraps date!).
 * Right: Clean Teal-bordered capsule badge + period / printed date (nowrap).
 * Bottom: Crisp 2px solid Teal (#0D9488) accent rule.
 * Optionally renders the pure-white issuer strip directly beneath.
 */
export function buildReportHeader(
  titleContent: string | HTMLElement,
  reportTypeText: string,
  issuer?: DocumentIssuerMeta,
): HTMLDivElement {
  const container = el('div', { marginBottom: '12px' })

  const header = el('div', {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'flex-end',
    gap: '16px',
    borderBottom: `2.5px solid ${ECO_THEME_A.accent}`,
    paddingBottom: '10px',
    marginBottom: issuer ? '10px' : '0',
  })

  const left = el('div', { minWidth: '0', flex: '1' })
  if (issuer?.englishSubtitle) {
    left.appendChild(el('div', {
      fontSize: '9.5px',
      fontWeight: '800',
      letterSpacing: '0.14em',
      color: ECO_THEME_A.accent,
      textTransform: 'uppercase',
      marginBottom: '2px',
    }, issuer.englishSubtitle))
  }
  if (typeof titleContent === 'string') {
    left.appendChild(el('div', {
      fontSize: REPORT_PDF_TEXT.title.fontSize,
      fontWeight: REPORT_PDF_TEXT.title.fontWeight,
      color: ECO_THEME_A.ink,
      lineHeight: '1.25',
      whiteSpace: 'nowrap',
    }, titleContent))
  } else {
    left.appendChild(titleContent)
  }
  header.appendChild(left)

  const right = el('div', { textAlign: 'right', flexShrink: '0' })
  right.appendChild(el('div', {
    display: 'inline-block',
    border: `1.5px solid ${ECO_THEME_A.accent}`,
    borderRadius: '999px',
    padding: '2px 12px',
    fontSize: '11.5px',
    fontWeight: '800',
    color: ECO_THEME_A.accent,
    backgroundColor: '#FFFFFF',
    whiteSpace: 'nowrap',
  }, reportTypeText))
  if (issuer?.docNumber) {
    right.appendChild(el('div', {
      fontSize: '10.5px', fontWeight: '700', color: ECO_THEME_A.ink, marginTop: '4px', whiteSpace: 'nowrap',
    }, `No. ${issuer.docNumber}`))
  }
  if (issuer?.periodText) {
    right.appendChild(el('div', {
      fontSize: '11px', fontWeight: '700', color: ECO_THEME_A.ink, marginTop: '3px', whiteSpace: 'nowrap',
    }, issuer.periodText))
  }
  header.appendChild(right)
  container.appendChild(header)

  if (
    issuer
    && (issuer.orgName || issuer.branchName || issuer.address || issuer.phone || issuer.invoiceNumber || issuer.representative || issuer.printedAt)
  ) {
    container.appendChild(buildIssuerMetaStrip(issuer))
  }
  return container
}

export function buildReportContinuationHeader(
  titleText: string,
  reportTypeText: string,
  accentColor: string = ECO_THEME_A.accent,
): HTMLDivElement {
  const header = el('div', {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'baseline',
    borderBottom: `1.5px solid ${accentColor}`,
    paddingBottom: '6px',
    marginBottom: '12px',
  })
  header.appendChild(el('div', {
    fontSize: '13px', fontWeight: '800', color: ECO_THEME_A.ink, whiteSpace: 'nowrap',
  }, titleText))
  header.appendChild(el('div', {
    fontSize: '11px', fontWeight: '700', color: ECO_THEME_A.muted, whiteSpace: 'nowrap',
  }, reportTypeText))
  return header
}

export function reportSectionTitle(text: string): HTMLDivElement {
  return el('div', {
    fontSize: REPORT_PDF_TEXT.sectionTitle.fontSize,
    fontWeight: REPORT_PDF_TEXT.sectionTitle.fontWeight,
    color: ECO_THEME_A.ink,
    marginBottom: '8px',
    marginTop: '4px',
    borderLeft: `3px solid ${ECO_THEME_A.accent}`,
    paddingLeft: '9px',
    lineHeight: '1.3',
  }, text)
}

const CELL_BASE: Partial<CSSStyleDeclaration> = {
  padding: '6px 8px',
  borderBottom: `1px solid ${ECO_THEME_A.hairline}`,
  fontSize: REPORT_PDF_TEXT.body.fontSize,
  color: ECO_THEME_A.ink,
  backgroundColor: '#FFFFFF',
}

export function reportTextCell(
  text: string,
  options: { bold?: boolean; nowrap?: boolean } = {},
): HTMLTableCellElement {
  return el('td', {
    ...CELL_BASE,
    textAlign: 'left',
    fontWeight: options.bold ? '700' : '400',
    whiteSpace: options.nowrap ? 'nowrap' : 'normal',
    wordBreak: options.nowrap ? 'normal' : 'break-word',
  }, text)
}

export function reportAmountCell(
  text: string,
  options: { bold?: boolean; muted?: boolean; accent?: boolean } = {},
): HTMLTableCellElement {
  return el('td', {
    ...CELL_BASE,
    textAlign: 'right',
    whiteSpace: 'nowrap',
    fontVariantNumeric: 'tabular-nums',
    fontWeight: options.bold ? '800' : '500',
    color: options.accent ? ECO_THEME_A.accent : options.muted ? ECO_THEME_A.muted : ECO_THEME_A.ink,
  }, text)
}

export function reportHeaderCell(
  text: string,
  align: 'left' | 'right' | 'center' = 'left',
  width?: string,
): HTMLTableCellElement {
  return el('th', {
    ...(width ? { width } : {}),
    padding: '7px 8px',
    borderTop: `1px solid ${ECO_THEME_A.border}`,
    borderBottom: `2px solid ${ECO_THEME_A.accent}`,
    backgroundColor: '#FFFFFF',
    color: ECO_THEME_A.ink,
    textAlign: align,
    fontWeight: '800',
    fontSize: '11.5px',
    whiteSpace: 'nowrap',
  }, text)
}

export function createPageFlow(
  addPage: () => HTMLDivElement,
  options: {
    widthPx: number
    continuationHeader?: (page: HTMLDivElement, pageNumber: number) => void
  },
) {
  const threshold = estimateUnshrunkHeightPx(options.widthPx)
  let page = addPage()
  let pageCount = 1
  let pendingKeep: HTMLElement[] = []

  function newPage() {
    page = addPage()
    pageCount += 1
    options.continuationHeader?.(page, pageCount)
  }

  function fits() {
    return page.scrollHeight <= threshold
  }

  function place(nodes: HTMLElement[]): boolean {
    for (const node of nodes) page.appendChild(node)
    if (fits()) return true
    for (const node of nodes) page.removeChild(node)
    newPage()
    for (const node of nodes) page.appendChild(node)
    return fits()
  }

  return {
    appendBlock(node: HTMLElement, keepWithNext = false): boolean {
      if (keepWithNext) {
        pendingKeep.push(node)
        return true
      }
      const nodes = [...pendingKeep, node]
      pendingKeep = []
      return place(nodes)
    },
    flush() {
      if (pendingKeep.length) {
        const nodes = pendingKeep
        pendingKeep = []
        place(nodes)
      }
    },
    breakPage() {
      this.flush()
      newPage()
    },
    get pageCount() {
      return pageCount
    },
    get currentPage() {
      return page
    },
  }
}
