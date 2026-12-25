import { downloadTableExcel } from '@/utils/excelExport'
import {
  buildReportContinuationHeader, buildReportHeader, createPageFlow, el, renderOffscreenPagesToPdf, REPORT_PDF_FONT,
} from '@/utils/pdfExport'

export type DownloadFormat = 'excel' | 'pdf'

/** One list, written as Excel or PDF from the same data. Rows are grouped by
 * draw day (大饼) or batch (京都): the PDF prints a group once as a heading,
 * Excel repeats its `lead` cells on every row so the table can be filtered. */
export interface LotteryDocument {
  title: string
  /** What was selected on screen: period, store, search word. */
  scope: string[]
  countText: string
  leadColumns: { header: string; width: number }[]
  /** `width`: Excel characters. `pdf`: CSS grid track. */
  columns: { header: string; width: number; pdf: string }[]
  groups: { heading: string; lead: string[]; rows: string[][] }[]
}

const PAGE_WIDTH_PX = 720
const CELL = { padding: '4px 6px', overflowWrap: 'anywhere', minWidth: '0' }

function buildPdf(doc: LotteryDocument, addPage: () => HTMLDivElement) {
  const tracks = doc.columns.map((column) => column.pdf).join(' ')
  const line = (cells: string[], styles: Partial<CSSStyleDeclaration>) => {
    const node = el('div', { display: 'grid', gridTemplateColumns: tracks, fontSize: '15px', lineHeight: '1.4', ...styles })
    for (const cell of cells) node.appendChild(el('div', CELL, cell))
    return node
  }
  const tableHead = () => line(doc.columns.map((column) => column.header), { fontWeight: '800', borderBottom: '1.5px solid #333' })
  const groupHead = (heading: string) => el('div', {
    padding: '5px 6px', marginTop: '8px', background: '#eef0f3', fontSize: '15px', fontWeight: '800',
  }, heading)

  const pageHeaders: HTMLElement[] = []
  /** Set while a group's rows are being written: repeated if they run on. */
  let running = ''
  const flow = createPageFlow(() => {
    const page = addPage()
    // The PDF has its own margins. PingFang first: it has the simplified
    // characters and the kana, so one name is not set in two weights.
    Object.assign(page.style, { padding: '0', fontFamily: `"PingFang SC", ${REPORT_PDF_FONT}` })
    return page
  }, {
    widthPx: PAGE_WIDTH_PX,
    continuationHeader(page) {
      const header = buildReportContinuationHeader([doc.title, ...doc.scope].join(' · '), '')
      pageHeaders.push(header)
      page.append(header, tableHead())
      if (running) page.appendChild(groupHead(running))
    },
  })
  const header = buildReportHeader(doc.title, '')
  pageHeaders.push(header)
  flow.appendBlock(header)
  flow.appendBlock(el('div', { fontSize: '16px', fontWeight: '700', marginBottom: '8px' }, [...doc.scope, doc.countText].join(' · ')))
  flow.appendBlock(tableHead())
  for (const group of doc.groups) {
    running = ''
    flow.appendBlock(groupHead(group.heading), true)
    for (const row of group.rows) {
      flow.appendBlock(line(row, { borderBottom: '1px solid #ccc' }))
      running = group.heading
    }
  }
  pageHeaders.forEach((node, index) => { node.lastElementChild!.textContent = `${index + 1} / ${pageHeaders.length}` })
}

export async function downloadLotteryDocument(format: DownloadFormat, doc: LotteryDocument) {
  const filename = [doc.title, ...doc.scope].join('-').replace(/[\\/:*?"<>|]/g, '-')
  if (format === 'pdf') return renderOffscreenPagesToPdf(filename, PAGE_WIDTH_PX, (addPage) => buildPdf(doc, addPage), { sharpText: true })
  await downloadTableExcel(
    filename, doc.title,
    [...doc.leadColumns, ...doc.columns].map(({ header, width }, index) => ({ header, width, key: String(index) })),
    doc.groups.flatMap((group) => group.rows.map((row) => Object.fromEntries([...group.lead, ...row].map((cell, index) => [String(index), cell])))),
  )
}
