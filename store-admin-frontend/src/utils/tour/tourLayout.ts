/** Where the tour's card goes, and how much of the target is lit up. */
export interface Box { left: number; top: number; width: number; height: number }
export interface Size { width: number; height: number }

const MARGIN = 12 // from the edge of the screen
const GAP = 14 // between the lit area and the card
const PADDING = 6 // the lit area is this much larger than its target

const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(value, Math.max(min, max)))

export function tourLayout(target: Box | null, card: Size, screen: Size): { card: { left: number; top: number }; spot: Box | null } {
  const centerLeft = (screen.width - card.width) / 2
  if (!target) return { card: { left: centerLeft, top: Math.max(MARGIN, (screen.height - card.height) / 2) }, spot: null }

  // Only the part on screen counts: a form is taller than a phone.
  const left = Math.max(MARGIN / 2, target.left - PADDING)
  const top = Math.max(MARGIN / 2, target.top - PADDING)
  const right = Math.min(screen.width - MARGIN / 2, target.left + target.width + PADDING)
  const bottom = Math.min(screen.height - MARGIN / 2, target.top + target.height + PADDING)
  const spot = { left, top, width: Math.max(0, right - left), height: Math.max(0, bottom - top) }

  const alongX = clamp((left + right - card.width) / 2, MARGIN, screen.width - card.width - MARGIN)
  const alongY = clamp((top + bottom - card.height) / 2, MARGIN, screen.height - card.height - MARGIN)
  const fits = {
    below: bottom + GAP + card.height + MARGIN <= screen.height,
    above: top - GAP - card.height >= MARGIN,
    right: right + GAP + card.width + MARGIN <= screen.width,
    left: left - GAP - card.width >= MARGIN,
  }
  if (fits.right) return { card: { left: right + GAP, top: alongY }, spot }
  if (fits.below) return { card: { left: alongX, top: bottom + GAP }, spot }
  if (fits.above) return { card: { left: alongX, top: top - GAP - card.height }, spot }
  if (fits.left) return { card: { left: left - GAP - card.width, top: alongY }, spot }

  // No room anywhere: the card takes the bottom, the light stops above it.
  const cardTop = Math.max(MARGIN, screen.height - card.height - MARGIN)
  return {
    card: { left: alongX, top: cardTop },
    spot: { ...spot, height: Math.max(0, Math.min(bottom, cardTop - GAP) - top) },
  }
}

/** How far to scroll so the target can be read with the card next to it. */
export function tourScroll(target: Box, card: Size, screen: Size, headerHeight: number): number {
  const topLimit = headerHeight + GAP
  const bottomLimit = screen.height - card.height - GAP - MARGIN * 2
  if (target.top >= topLimit && target.top + target.height <= bottomLimit) return 0
  return target.top - topLimit
}
