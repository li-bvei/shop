/**
 * Shared cleaning for every typed-in number (amounts, counts, PINs, JAN codes).
 *
 * Japanese IMEs very often produce full-width digits (１２３，４５６) and
 * full-width punctuation; JavaScript's `\d` only matches ASCII 0-9, so a plain
 * `replace(/[^\d]/g, '')` silently deletes everything the user typed. NFKC
 * folds full-width digits, commas, periods and the full-width hyphen-minus to
 * their ASCII forms first. The other dash-like characters an IME may produce
 * for "minus" (−, ー, ‐) are not folded by NFKC, so they are mapped by hand.
 */
export function toHalfWidth(raw: string): string {
  return raw.normalize('NFKC').replace(/[−ー‐―]/g, '-')
}

/** Digits only (full-width folded), optionally cut to `maxLength` — PINs,
 * phone tails, JAN codes. */
export function digitsOnly(raw: string, maxLength?: number): string {
  const digits = toHalfWidth(raw).replace(/\D/g, '')
  return maxLength === undefined ? digits : digits.slice(0, maxLength)
}

export interface NumericTextOptions {
  /** Keep one decimal point and the digits after it. Off: everything from the
   * first "." on is dropped, so a pasted "12,000.00" is 12000, never 1200000. */
  decimal?: boolean
  /** Keep a leading minus sign. Off: any minus is dropped. */
  negative?: boolean
}

/**
 * Cleans what the user typed into the text a number field should keep
 * showing: half-width, no grouping commas / spaces / currency marks, at most
 * one leading "-" and one "." (per the options). The result can be a partial
 * number ("", "-", "12.") so typing is never fought mid-way.
 */
export function sanitizeNumericText(raw: string, options: NumericTextOptions = {}): string {
  let text = toHalfWidth(raw).replace(/[,\s¥円]/g, '')
  const isNegative = options.negative === true && text.trimStart().startsWith('-')
  if (!options.decimal) {
    const dot = text.indexOf('.')
    if (dot >= 0) text = text.slice(0, dot)
    text = text.replace(/\D/g, '')
  } else {
    text = text.replace(/[^\d.]/g, '')
    const dot = text.indexOf('.')
    if (dot >= 0) text = text.slice(0, dot + 1) + text.slice(dot + 1).replace(/\./g, '')
  }
  return isNegative ? `-${text}` : text
}

/** The number a sanitized text stands for, or null while it is empty or still
 * only a partial ("-", "."). */
export function parseNumericText(text: string): number | null {
  if (text === '' || text === '-' || text === '.' || text === '-.') return null
  const value = Number(text)
  return Number.isFinite(value) ? value : null
}
