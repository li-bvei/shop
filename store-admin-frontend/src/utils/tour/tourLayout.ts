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

const MIN_LIT = 48 // less of a page than this is not worth lighting up

/** The phone's way: the card always sits right above the bottom bar, the
 * button it talks about is lit below it and the page above it. */
export function tabLayout(tab: Box, target: Box | null, card: Size, screen: Size): { card: { left: number; top: number }; tab: Box; spot: Box | null } {
  const lit = { left: tab.left + 2, top: tab.top + 2, width: tab.width - 4, height: tab.height - 4 }
  const cardTop = Math.max(MARGIN, tab.top - GAP - card.height)
  const place = { left: (screen.width - card.width) / 2, top: cardTop }
  if (!target) return { card: place, tab: lit, spot: null }

  const left = Math.max(MARGIN / 2, target.left - PADDING)
  const top = Math.max(MARGIN / 2, target.top - PADDING)
  const right = Math.min(screen.width - MARGIN / 2, target.left + target.width + PADDING)
  const bottom = Math.min(cardTop - GAP, target.top + target.height + PADDING)
  const spot = { left, top, width: right - left, height: bottom - top }
  return { card: place, tab: lit, spot: spot.width >= MIN_LIT && spot.height >= Math.min(MIN_LIT, target.height) ? spot : null }
}

/** One frame of the way from `from` to `to`; arrives exactly. `share` is how
 * much of the remaining distance this frame covers, 1 = all of it. */
export function approach(from: Box, to: Box, share: number): Box {
  const keys = ['left', 'top', 'width', 'height'] as const
  if (share >= 1 || keys.every((key) => Math.abs(to[key] - from[key]) < 0.5)) return to
  const at = (key: typeof keys[number]) => from[key] + (to[key] - from[key]) * share
  return { left: at('left'), top: at('top'), width: at('width'), height: at('height') }
}

/** A box of the same centre, from which a light opens up. */
export function shrunk(box: Box, scale: number): Box {
  const width = box.width * scale
  const height = box.height * scale
  return { left: box.left + (box.width - width) / 2, top: box.top + (box.height - height) / 2, width, height }
}

/** An SVG path for the whole screen with rounded holes (fill rule evenodd). */
export function shadePath(holes: Box[], screen: Size, radius: number): string {
  const px = (value: number) => Math.round(value * 10) / 10
  return holes.reduce((path, { left, top, width, height }) => {
    const r = Math.max(0, Math.min(radius, width / 2, height / 2))
    const corner = (dx: number, dy: number) => `a${px(r)} ${px(r)} 0 0 1 ${px(dx)} ${px(dy)}`
    return `${path}M${px(left + r)} ${px(top)}h${px(width - 2 * r)}${corner(r, r)}v${px(height - 2 * r)}${corner(-r, r)}`
      + `h${px(2 * r - width)}${corner(-r, -r)}v${px(2 * r - height)}${corner(r, -r)}z`
  }, `M0 0h${px(screen.width)}v${px(screen.height)}H0z`)
}
