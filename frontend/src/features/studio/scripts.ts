/** Captions in other scripts (Phase 8f), like backend fonts.is_rtl / no_space / script_family. */

const letters = (text: string) => Array.from(text).filter((c) => /\p{L}/u.test(c))
const code = (c: string) => c.codePointAt(0) ?? 0

const RTL: [number, number][] = [
  [0x0590, 0x08ff],
  [0xfb1d, 0xfdff],
  [0xfe70, 0xfeff],
]

/** Mostly Hebrew / Arabic-script letters (Urdu, Persian...): laid out right to left. */
export function isRtl(text: string): boolean {
  const ls = letters(text)
  const rtl = ls.filter((c) => RTL.some(([a, b]) => code(c) >= a && code(c) <= b)).length
  return ls.length > 0 && rtl * 2 > ls.length
}

/** Chinese, Japanese and Thai words sit next to each other without a space. */
export function noSpace(text: string): boolean {
  const ls = letters(text)
  const odd = ls.filter((c) => {
    const o = code(c)
    return (
      (o >= 0x0e00 && o <= 0x0e7f) ||
      (o >= 0x3040 && o <= 0x30ff) ||
      (o >= 0x3400 && o <= 0x9fff) ||
      (o >= 0xf900 && o <= 0xfaff)
    )
  }).length
  return ls.length > 0 && odd * 2 > ls.length
}

/** Fonts the canvas falls back to, letter by letter, for scripts the caption font lacks
 * (the render picks the same families: Segoe UI, Nirmala UI, Yu Gothic...). */
export const SCRIPT_FALLBACK =
  '"Segoe UI", "Nirmala UI", "Leelawadee UI", "Yu Gothic", "Microsoft YaHei", "Malgun Gothic", "Noto Sans", sans-serif'
