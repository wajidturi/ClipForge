/**
 * Branding overlays for the canvas preview: the twin of backend
 * `pipeline/render/brand.py` (same constants, same order: watermark -> end card ->
 * progress bar), so the studio and the Brand page match the exported MP4.
 */
import type { Brand, EndCard, Layer, Watermark } from '@/lib/api/client'
import { layerAnim } from './compositor'

export const MARGIN = 36
export const BOUNCE_V: [number, number] = [120, 90]
export const TRACK_ALPHA = 0.35
export const FADE_S = 0.3
const WM_TEXT_PX = 40
const WM_LOGO_W = 0.16

const BASE: Omit<Layer, 'id' | 'kind'> = {
  role: null,
  name: '',
  visible: true,
  x: 0.5,
  y: 0.5,
  scale: 1,
  rotation: 0,
  opacity: 1,
  start: 0,
  end: null,
  anim_in: 'none',
  anim_out: 'none',
  loop: 'none',
  text: '',
  font: 'segoe_black',
  size: 80,
  color: '#FFFFFF',
  stroke_color: '#000000',
  stroke: 0,
  shadow: true,
  italic: false,
  upper: false,
  max_width: 0.86,
  shape: 'none',
  shape_color: '#7C3AED',
  shape_stroke: null,
  asset_id: null,
  width: 0.25,
}

export function watermarkLayer(wm: Watermark): Layer | null {
  if (wm.kind === 'image' && wm.asset_id)
    return {
      ...BASE,
      id: 'brand_wm',
      kind: 'image',
      asset_id: wm.asset_id,
      width: Math.min(1, WM_LOGO_W * (wm.size ?? 1)),
      opacity: wm.opacity ?? 0.7,
    }
  if (wm.kind === 'text' && (wm.text ?? '').trim())
    return {
      ...BASE,
      id: 'brand_wm',
      kind: 'text',
      text: wm.text ?? '',
      font: wm.font ?? 'segoe_black',
      size: Math.round(WM_TEXT_PX * (wm.size ?? 1)),
      color: wm.color ?? '#FFFFFF',
      stroke: 3,
      max_width: 0.8,
      opacity: wm.opacity ?? 0.7,
    }
  return null
}

/** Triangle wave 0 -> span -> 0 (FFmpeg: span - abs(mod(v, 2 span) - span)). */
const tri = (v: number, span: number) =>
  span <= 0 ? 0 : span - Math.abs((((v % (2 * span)) + 2 * span) % (2 * span)) - span)

/** Top-left corner of a w x h watermark on a cw x ch frame at time t. */
export function watermarkXY(
  position: string,
  w: number,
  h: number,
  cw: number,
  ch: number,
  t: number,
): [number, number] {
  const left = MARGIN
  const right = cw - w - MARGIN
  const top = MARGIN
  const bottom = ch - h - MARGIN
  switch (position) {
    case 'bounce':
      return [left + tri(t * BOUNCE_V[0], right - left), top + tri(t * BOUNCE_V[1], bottom - top)]
    case 'top_left':
      return [left, top]
    case 'bottom_left':
      return [left, bottom]
    case 'bottom_right':
      return [right, bottom]
    case 'top':
      return [Math.floor((cw - w) / 2), top]
    case 'bottom':
      return [Math.floor((cw - w) / 2), bottom]
    default:
      return [right, top]
  }
}

export const endCardStart = (ec: EndCard, d: number) =>
  Math.round(Math.max(0, d - (ec.seconds ?? 2.5)) * 1000) / 1000

export function endCardLayers(ec: EndCard, d: number): Layer[] {
  const t0 = endCardStart(ec, d)
  const out: Layer[] = []
  const font = ec.font ?? 'segoe_black'
  const color = ec.color ?? '#FFFFFF'
  if ((ec.text ?? '').trim())
    out.push({
      ...BASE,
      id: 'brand_end_text',
      kind: 'text',
      text: ec.text ?? '',
      font,
      size: 96,
      color,
      shape: 'pill',
      shape_color: ec.accent ?? '#8B5CF6',
      y: 0.44,
      start: t0,
      anim_in: 'pop',
    })
  if ((ec.subtext ?? '').trim())
    out.push({
      ...BASE,
      id: 'brand_end_sub',
      kind: 'text',
      text: ec.subtext ?? '',
      font,
      size: 52,
      color,
      stroke: 4,
      y: 0.53,
      start: Math.round((t0 + 0.15) * 1000) / 1000,
      anim_in: 'fade',
    })
  return out
}

/** Draw the branding on a design-size canvas. `raster` turns a layer into its
 * picture (cached by the caller; null while a logo or font is loading). */
export function drawBrand(
  ctx: CanvasRenderingContext2D,
  brand: Brand,
  t: number,
  d: number,
  W: number,
  H: number,
  raster: (ly: Layer) => HTMLCanvasElement | null,
) {
  const wm = brand.watermark ? watermarkLayer(brand.watermark) : null
  const img = wm ? raster(wm) : null
  if (img) {
    const [x, y] = watermarkXY(
      brand.watermark?.position ?? 'top_right',
      img.width,
      img.height,
      W,
      H,
      t,
    )
    ctx.drawImage(img, Math.round(x), Math.round(y))
  }
  const ec = brand.end_card
  if (ec?.visible) {
    const t0 = endCardStart(ec, d)
    const dim = ec.dim ?? 0.55
    if (t >= t0 && dim > 0) {
      ctx.save()
      ctx.globalAlpha = dim * Math.min(1, (t - t0) / FADE_S)
      ctx.fillStyle = '#000'
      ctx.fillRect(0, 0, W, H)
      ctx.restore()
    }
    for (const ly of endCardLayers(ec, d)) {
      const a = layerAnim(ly, t, d)
      if (!a.visible) continue
      const im = raster(ly)
      if (!im) continue
      const w = im.width * a.s
      const h = im.height * a.s
      ctx.save()
      ctx.globalAlpha = a.alpha
      ctx.drawImage(im, ly.x * W + a.dx - w / 2, ly.y * H + a.dy - h / 2, w, h)
      ctx.restore()
    }
  }
  const pb = brand.progress
  if (pb?.visible) {
    const h = pb.height ?? 10
    const y = pb.position === 'top' ? 0 : H - h
    if (pb.track ?? true) {
      ctx.save()
      ctx.globalAlpha = TRACK_ALPHA
      ctx.fillStyle = '#000'
      ctx.fillRect(0, y, W, h)
      ctx.restore()
    }
    ctx.fillStyle = (pb.color ?? '#8B5CF6').slice(0, 7)
    ctx.fillRect(0, y, (W * Math.min(Math.max(t, 0), d)) / Math.max(d, 0.001), h)
  }
}
