/**
 * Live preview: draws a scene on a canvas from the cut's preview video, in the same
 * order and with the same animation formulas as backend `scene_render.py`:
 * panels -> zoom -> colour -> frame -> speed lines -> captions -> layers ->
 * watermark -> end card -> progress bar (brand.ts) -> shake -> flash -> glitch. Layer and frame graphics are rasterised once and cached.
 */
import type { Captions, Cut, Layer, Scene } from '@/lib/api/client'
import { mediaUrl } from '@/lib/api/client'
import {
  H,
  W,
  coverCrop,
  even,
  viewCrop,
  captionPx,
  family,
  frameCanvas,
  panels,
  camList,
  sceneTiles,
  FIT_TEMPLATES,
  isPodcast,
  designSize,
  CAM_MAX_GROW,
  hideRects,
  matteCrop,
  renderImageLayer,
  renderTextLayer,
  speedLines,
  type Rect,
} from './draw'
import {
  MEME_FLASH_S,
  MEME_SHAKE_S,
  MEME_VIGNETTE_S,
  decayAt,
  memeZoomAt,
  visualTimes,
} from './audio'
import { drawBrand } from './brand'
import { SCRIPT_FALLBACK, isRtl, noSpace } from './scripts'
import { trackTargets, xAt, zoomAt, type Key } from './track'
import {
  cropAt,
  faceCrop,
  faceOf,
  frameSpecs,
  pieceAt,
  shotFaceH,
  sourceAt,
  talkerAt,
  type Crop,
  type FrameSpec,
  type Piece,
} from './podcast'

export type Model = {
  scene: Scene
  cut: Cut
  values: Record<string, string | null | undefined>
  overrides: Record<string, string>
  keywords: string[]
}

export type Bounds = { id: string; x: number; y: number; w: number; h: number }
export type Framed = {
  panel: Rect
  crop: [number, number, number, number]
  w0: number
  h0: number
  minZoom: number
  /** podcast frames: the view is an offset from the automatic framing, centred at
   * `origin` (fractions of the source); `view` is the current one */
  origin?: [number, number]
  view?: { x: number; y: number; zoom: number }
}

const ALPHA_IN: Record<string, number> = { pop: 0.12, zoom: 0.2, fade: 0.3, none: 0 }
const SLIDE: Record<string, [number, number]> = {
  slide_up: [0, 220],
  slide_down: [0, -220],
  slide_left: [700, 0],
  slide_right: [-700, 0],
}
const clip = (v: number, a = 0, b = 1) => Math.min(b, Math.max(a, v))

export function fillText(text: string, values: Model['values']): string {
  return text
    .replace(/\{(hook|title|channel|reaction)\}/g, (_, k: string) => (values[k] ?? '').trim())
    .trim()
}

/** Scale, alpha and offset of a layer at time t (backend _scale_expr/_offset_exprs). */
export function layerAnim(ly: Layer, t: number, duration: number) {
  const end = ly.end != null ? Math.min(duration, ly.end) : duration
  const u = Math.max(0, t - ly.start)
  let s = 1
  if (ly.anim_in === 'pop')
    s = u < 0.22 ? 0.3 + (0.85 * u) / 0.22 : u < 0.37 ? 1.15 - (0.15 * (u - 0.22)) / 0.15 : 1
  else if (ly.anim_in === 'zoom') s = u < 0.3 ? 1.8 - (0.8 * u) / 0.3 : 1
  if (ly.loop === 'pulse') s *= 1 + 0.06 * Math.sin(2 * Math.PI * 1.6 * u)
  const aIn = ALPHA_IN[ly.anim_in] ?? 0.2
  let alpha = aIn > 0 ? clip(u / aIn) : 1
  if (ly.anim_out === 'fade' && ly.end != null && end - ly.start > 0.4)
    alpha *= clip((end - t) / 0.25)
  let dx = 0
  let dy = 0
  const sl = SLIDE[ly.anim_in]
  if (sl) {
    const e = 1 - (1 - clip(u / 0.35)) ** 3
    dx += sl[0] * (1 - e)
    dy += sl[1] * (1 - e)
  }
  if (ly.loop === 'shake') {
    dx += 6 * Math.sin(2 * Math.PI * 9 * u)
    dy += 4 * Math.sin(2 * Math.PI * 13 * u + 1)
  } else if (ly.loop === 'float') dy += 10 * Math.sin(2 * Math.PI * 0.8 * u)
  const visible = ly.visible && t >= ly.start && t < end && end - ly.start >= 0.05
  return { s, alpha, dx, dy, visible }
}

/** A bar layer (formats: wait for it): the track, and a fill growing from start
 * to end (backend scene_render, `ly.kind == "bar"`). Returns its box. */
export function drawBar(
  ctx: CanvasRenderingContext2D,
  ly: Layer,
  t: number,
  duration: number,
  W: number,
  H: number,
  alpha = 1,
) {
  const end = ly.end != null ? Math.min(duration, ly.end) : duration
  const w = even(ly.max_width * W)
  const h = even(ly.size)
  const x = Math.round(ly.x * W - w / 2)
  const y = Math.round(ly.y * H - h / 2)
  const k = clip((t - ly.start) / Math.max(0.05, end - ly.start))
  ctx.save()
  ctx.globalAlpha = alpha
  ctx.fillStyle = ly.shape_color
  ctx.fillRect(x, y, w, h)
  ctx.fillStyle = ly.color
  ctx.fillRect(x, y, w * k, h)
  ctx.restore()
  return { x, y, w, h }
}

// ------------------------------------------------------------------ captions
type Word = { start: number; end: number; text: string }
type Group = { words: Word[]; start: number; end: number }

export function groupWords(words: Word[], size: number, maxGap = 0.6): Group[] {
  const groups: Word[][] = []
  for (const w of words) {
    const cur = groups[groups.length - 1]
    if (
      !cur ||
      cur.length >= size ||
      w.start - cur[cur.length - 1]!.end > maxGap ||
      /[.?!]$/.test(cur[cur.length - 1]!.text.trimEnd())
    )
      groups.push([w])
    else cur.push(w)
  }
  return groups.map((g, i) => {
    const nxt = i + 1 < groups.length ? groups[i + 1]![0]!.start : g[g.length - 1]!.end + 0.6
    return { words: g, start: g[0]!.start, end: Math.min(nxt, g[g.length - 1]!.end + 0.6) }
  })
}

const norm = (w: string) => w.replace(/[^\p{L}\p{N}']/gu, '').toUpperCase()

/** How a new group comes in: scale, opacity and a rise (px), as captions.entrance(). */
export function entrance(
  animation: string,
  dt: number,
): { scale: number; alpha: number; rise: number } {
  const s = (a: number, b: number, from: number, to: number) =>
    from + (to - from) * clip((dt - a) / (b - a))
  if (animation === 'pop') return { scale: s(0, 0.11, 1.14, 1), alpha: 1, rise: 0 }
  if (animation === 'bounce')
    return { scale: dt < 0.12 ? s(0, 0.12, 0.7, 1.12) : s(0.12, 0.22, 1.12, 1), alpha: 1, rise: 0 }
  if (animation === 'fade') return { scale: 1, alpha: clip(dt / 0.15), rise: 0 }
  if (animation === 'slide')
    return { scale: 1, alpha: clip(dt / 0.12), rise: SLIDE_PX * (1 - clip(dt / 0.15)) }
  return { scale: 1, alpha: 1, rise: 0 }
}
const SLIDE_PX = 50 // captions.SLIDE_PX
const SHADOW_ALPHA = 1 - 0x60 / 255 // libass BackColour &H60…

function drawCaptions(
  ctx: CanvasRenderingContext2D,
  c: Captions,
  groups: Group[],
  kw: Set<string>,
  t: number,
  W: number,
  H: number,
) {
  const g = groups.find((x) => t >= x.start && t < x.end)
  if (!g) return
  const word = (w: Word) => (c.upper ? w.text.trim().toUpperCase() : w.text.trim())
  const shadow = c.shadow ?? 0
  const glow = c.glow ?? 0
  const grow = c.grow ?? 1
  let enter = entrance(c.animation, t - g.start)
  const colourOf = (w: Word) => (kw.has(norm(w.text)) ? c.keyword : c.color)
  let parts: { text: string; color: string; scale: number; raw: string }[]
  if (c.mode === 'single') {
    const i = g.words.findIndex((w, k) => t >= w.start && t < (g.words[k + 1]?.start ?? g.end))
    const w = g.words[Math.max(0, i)]!
    parts = [{ text: word(w), color: colourOf(w), scale: 1, raw: w.text }]
    enter = { scale: 1.18 - 0.18 * clip((t - w.start) / 0.09), alpha: 1, rise: 0 }
  } else {
    parts = g.words.map((w, i) => {
      const next = g.words[i + 1]?.start ?? g.end
      const from = i === 0 ? g.start : w.start
      let color = colourOf(w)
      let scale = 1
      if (c.mode === 'highlight' && t >= from && t < next) {
        color = c.highlight
        scale = grow
      }
      if (c.mode === 'karaoke' && t >= w.start)
        color = kw.has(norm(w.text)) ? c.keyword : c.highlight
      return { text: word(w), color, scale, raw: w.text }
    })
  }
  ctx.save()
  ctx.font = `${captionPx(c.font, c.size)}px "${family(c.font)}", ${SCRIPT_FALLBACK}`
  ctx.letterSpacing = `${c.spacing ?? 0}px`
  ctx.textBaseline = 'middle'
  const space = ctx.measureText(' ').width
  const widths = parts.map((p) => ctx.measureText(p.text).width * p.scale)
  // the space before each word: none between Chinese / Japanese / Thai words
  const gap = parts.map((p, i) =>
    i > 0 && noSpace(parts[i - 1]!.raw) && noSpace(p.raw) ? 0 : space,
  )
  // Urdu, Arabic, Hebrew: the first word is on the right (libass's bidi)
  const rtl = isRtl(parts.map((p) => p.raw).join(' '))
  const lineW = (idx: number[]) => idx.reduce((a, i, k) => a + widths[i]! + (k ? gap[i]! : 0), 0)
  // wrap like libass (80 px side margins): two balanced lines when too wide
  const total = lineW([...parts.keys()])
  const lines: number[][] = []
  if (total > W - 160 && parts.length > 1) {
    let acc = 0
    let cut = parts.length - 1
    for (let i = 0; i < parts.length; i++) {
      acc += widths[i]! + gap[i]!
      if (acc >= total / 2) {
        cut = Math.max(1, i + 1)
        break
      }
    }
    lines.push([...parts.keys()].slice(0, cut), [...parts.keys()].slice(cut))
  } else lines.push([...parts.keys()])
  const lh = c.size // libass: an ASS size is the whole line height
  ctx.globalAlpha = enter.alpha
  ctx.translate(W / 2, c.y * H + enter.rise)
  ctx.scale(enter.scale, enter.scale)

  // one word at (x, y), scaled about its own left-middle like \fscx/\fscy
  const each = (fn: (p: (typeof parts)[number], x: number, y: number) => void) =>
    lines.forEach((idx, li) => {
      const lw = lineW(idx)
      const y = (li - (lines.length - 1)) * lh
      let x = -lw / 2
      idx.forEach((i, k) => {
        const p = parts[i]!
        if (k) x += gap[i]!
        ctx.save()
        ctx.translate(rtl ? -x - widths[i]! : x, y)
        ctx.scale(p.scale, p.scale)
        fn(p, 0, 0)
        ctx.restore()
        x += widths[i]!
      })
    })
  const outlined = !c.box && c.outline > 0
  const stroke = (color: string) => (p: (typeof parts)[number], x: number, y: number) => {
    ctx.lineJoin = 'round'
    ctx.lineWidth = c.outline * 2
    ctx.strokeStyle = color
    ctx.strokeText(p.text, x, y)
  }

  if (c.box) {
    ctx.fillStyle = c.box
    lines.forEach((idx, li) => {
      const lw = lineW(idx)
      const y = (li - (lines.length - 1)) * lh
      ctx.fillRect(
        -lw / 2 - c.outline,
        y - c.size / 2 - c.outline,
        lw + 2 * c.outline,
        c.size + 2 * c.outline,
      )
    })
  } else if (shadow > 0) {
    // libass draws the shadow of the letters and their outline, in BackColour
    ctx.save()
    ctx.globalAlpha = enter.alpha * SHADOW_ALPHA
    ctx.translate(shadow, shadow)
    if (glow > 0) ctx.filter = `blur(${glow}px)`
    const col = c.shadow_color ?? '#000000'
    each((p, x, y) => {
      if (outlined) stroke(col)(p, x, y)
      ctx.fillStyle = col
      ctx.fillText(p.text, x, y)
    })
    ctx.restore()
  }
  if (outlined) {
    ctx.save()
    if (glow > 0) ctx.filter = `blur(${glow}px)` // \blur softens the outline, not the fill
    each(stroke(c.outline_color))
    ctx.restore()
  }
  each((p, x, y) => {
    ctx.fillStyle = p.color
    ctx.fillText(p.text, x, y)
  })
  ctx.restore()
}

// ------------------------------------------------------------------ compositor
/** Approximations of scene_render.HDR and cam_look (canvas filters cannot sharpen). */
const HDR_FILTER = 'saturate(1.3) contrast(1.1) brightness(1.02)'
const PREPARE_S = 1 // a frame's next footage starts loading this long before it shows
const CAM_ENHANCE = 'contrast(1.06) saturate(1.08)'
const BLUR_BACKGROUNDS: Record<string, number> = { blur_soft: 10, blur_strong: 26 } // scene.py

type Cached = { key: string; img: HTMLCanvasElement }

export class Compositor {
  private ctx: CanvasRenderingContext2D | null
  private model: Model | null = null
  private frame: Cached | null = null
  private layers = new Map<string, Cached>()
  private keys = new Map<string, Key[]>()
  private groups: Group[] = []
  private kw = new Set<string>()
  bounds: Bounds[] = []
  private zoomBuf: HTMLCanvasElement | null = null
  private canvas: HTMLCanvasElement
  private video: HTMLVideoElement
  private images: Map<string, HTMLImageElement>
  private resolution: number
  private matte: HTMLVideoElement | null = null
  private bgs = new Map<string, HTMLImageElement>()
  private scratches: HTMLCanvasElement[] = []
  private pod: { key: string; specs: FrameSpec[] } | null = null
  private aux = new Map<string, HTMLVideoElement>()
  private held: HTMLCanvasElement[] = []
  private lastT = 0

  constructor(
    canvas: HTMLCanvasElement,
    video: HTMLVideoElement,
    images: Map<string, HTMLImageElement>,
    resolution = 0.5,
  ) {
    this.canvas = canvas
    this.video = video
    this.images = images
    this.resolution = resolution
    canvas.width = Math.round(W * resolution)
    canvas.height = Math.round(H * resolution)
    this.ctx = canvas.getContext('2d') // null in test environments without canvas
  }

  setModel(m: Model) {
    const prev = this.model
    this.model = m
    const [dw, dh] = designSize(m.scene)
    const cw = Math.round(dw * this.resolution)
    const ch = Math.round(dh * this.resolution)
    if (this.canvas.width !== cw || this.canvas.height !== ch) {
      this.canvas.width = cw // the video size changed: resize the drawing surface
      this.canvas.height = ch
    }
    if (!prev || prev.cut !== m.cut || prev.overrides !== m.overrides) {
      const words = m.cut.words
        .map(([start, end, text, key]) => {
          const fix = m.overrides[key]
          return fix === undefined
            ? { start, end, text }
            : fix.trim()
              ? { start, end, text: fix.trim() }
              : null
        })
        .filter((w): w is Word => w !== null)
      this.groups = groupWords(words, m.scene.captions.words)
    }
    if (prev && prev.scene.captions.words !== m.scene.captions.words) {
      this.groups = groupWords(
        this.groups.flatMap((g) => g.words),
        m.scene.captions.words,
      )
    }
    this.kw = new Set(m.keywords.map(norm).filter(Boolean))
  }

  /** The person cut-out video (cut.matte_asset_id); kept in step with the preview. */
  setMatte(el: HTMLVideoElement | null) {
    this.matte = el
  }

  /** Called when a background picture finished loading (redraw). */
  onAsset: (() => void) | null = null

  private background(id: string, w: number, h: number): HTMLImageElement | null {
    const key = `${id}_${w}x${h}`
    let img = this.bgs.get(key)
    if (!img) {
      img = new Image()
      img.onload = () => this.onAsset?.()
      img.src = `/api/v1/render/backgrounds/${id}.png?w=${w}&h=${h}`
      this.bgs.set(key, img)
    }
    return img.complete && img.naturalWidth ? img : null
  }

  private syncMatte(t: number) {
    const m = this.matte
    if (!m || m.readyState < 1) return
    if (this.video.paused) {
      if (!m.paused) m.pause()
      if (Math.abs(m.currentTime - t) > 0.02) m.currentTime = t
    } else {
      if (m.paused) void m.play().catch(() => undefined)
      if (Math.abs(m.currentTime - t) > 0.15) m.currentTime = t
    }
  }

  /** Like the renderer's alphamerge: the streamer from the cam crop, with the matte as
   *  alpha, on a tile-sized canvas. Null when there is nothing to cut out. */
  private cutOut(
    scene: Scene,
    cut: Cut,
    rect: [number, number, number, number],
    r: Rect,
    f: number,
    look: string,
  ): HTMLCanvasElement | null {
    const m = this.matte
    const ok =
      scene.regions.cam_bg !== 'original' &&
      !!cut.matte_asset_id &&
      (cut.cam_kind === 'overlay' || cut.cam_kind === 'camera') &&
      !!m &&
      m.readyState >= 2
    if (!ok || !m) return null
    const w = Math.max(2, Math.round(r.w * this.resolution))
    const h = Math.max(2, Math.round(r.h * this.resolution))
    const pc = this.scratch(0, w, h)
    const mc = this.scratch(1, w, h)
    const pctx = pc.getContext('2d', { willReadFrequently: true })
    const mctx = mc.getContext('2d', { willReadFrequently: true })
    if (!pctx || !mctx) return null
    const [x, y, cw, ch] = rect
    pctx.filter = look || 'none'
    pctx.drawImage(this.video, x * f, y * f, cw * f, ch * f, 0, 0, w, h)
    const mw = cut.matte_w || m.videoWidth
    const mh = cut.matte_h || m.videoHeight
    if (!mw || !mh) return null
    const [qx, qy, qw, qh] = matteCrop(rect, cut.src_w, cut.src_h, mw, mh)
    const k = (m.videoWidth || mw) / mw
    mctx.drawImage(m, qx * k, qy * k, qw * k, qh * k, 0, 0, w, h)
    const pd = pctx.getImageData(0, 0, w, h)
    const md = mctx.getImageData(0, 0, w, h).data
    for (let i = 3; i < pd.data.length; i += 4) pd.data[i] = md[i - 3]!
    pctx.putImageData(pd, 0, 0)
    return pc
  }

  private scratch(i: number, w: number, h: number): HTMLCanvasElement {
    let c = this.scratches[i]
    if (!c) {
      c = document.createElement('canvas')
      this.scratches[i] = c
    }
    if (c.width !== w || c.height !== h) {
      c.width = w
      c.height = h
    }
    return c
  }

  /** Like scene_render.hide_cams: blur the facecam overlays inside the gameplay when
   *  the cams have their own panel. `at` maps source px to canvas px. */
  private hideCams(
    scene: Scene,
    cut: Cut,
    at: (sx: number, sy: number) => [number, number],
    kx: number,
    ky: number,
    filter: string,
  ) {
    const ctx = this.ctx
    if (!ctx || cut.cam_kind !== 'overlay' || !this.layout(scene, cut).cam) return
    const v = this.video
    const f = (v.videoWidth || cut.src_w) / cut.src_w
    const cams = cut.cams?.length ? cut.cams : cut.cam ? [cut.cam] : []
    for (const [x, y, w, h] of hideRects(cams, cut.src_w, cut.src_h) as [
      number,
      number,
      number,
      number,
    ][]) {
      const [dx, dy] = at(x, y)
      const r = Math.max(2, Math.min(20, Math.floor(w / 8), Math.floor(h / 8))) * kx
      ctx.save()
      ctx.beginPath()
      ctx.rect(dx, dy, w * kx, h * ky)
      ctx.clip()
      ctx.filter = `${filter === 'none' ? '' : filter} blur(${r.toFixed(1)}px) brightness(0.92)`
      ctx.drawImage(v, x * f, y * f, w * f, h * f, dx, dy, w * kx, h * ky)
      ctx.restore()
    }
  }

  /** Panels for this cut. */
  private layout(scene: Scene, cut: Cut) {
    return panels(scene, camList(cut, scene.template).length)
  }

  // ---------------------------------------------------------------- podcasts
  /** What each frame of a podcast layout shows (podcast.ts), for this scene. */
  podSpecs(scene: Scene, cut: Cut): FrameSpec[] {
    const key = JSON.stringify([scene.template, scene.regions, scene.canvas, cut.key])
    if (this.pod?.key !== key) {
      this.pod = { key, specs: frameSpecs(scene, cut.pod, cut.src_w, cut.src_h) }
      this.held = []
    }
    return this.pod.specs
  }

  /** A hidden copy of the preview for a frame that shows footage from another moment
   * of the clip, or from around it (pod.ctx): one per frame and file, so switching
   * between them never reloads a video. */
  private auxVideo(key: string, other?: string): HTMLVideoElement | null {
    const src = other ?? (this.video.currentSrc || this.video.src)
    if (!src || typeof document === 'undefined') return null
    let a = this.aux.get(key)
    if (!a) {
      a = document.createElement('video')
      a.muted = true
      a.playsInline = true
      a.preload = 'auto'
      a.crossOrigin = this.video.crossOrigin
      a.oncanplay = () => this.onAsset?.()
      a.onseeked = () => this.onAsset?.()
      this.aux.set(key, a)
    }
    if (a.src !== src) a.src = src
    return a
  }

  private syncAux(a: HTMLVideoElement, ts: number, still = false) {
    if (a.readyState < 1) return
    if (this.video.paused || still) {
      // paused, or a piece playing backwards: shown frame by frame, one seek at a time
      if (!a.paused) a.pause()
      if (!a.seeking && Math.abs(a.currentTime - ts) > 0.04) a.currentTime = ts
    } else {
      if (a.paused) void a.play().catch(() => undefined)
      if (!a.seeking && Math.abs(a.currentTime - ts) > 0.25) a.currentTime = ts
    }
  }

  /** Which hidden video a piece plays from (null: the preview itself). */
  private auxFor(i: number, pc: Piece, t: number, cut: Cut): [string, string?] | null {
    const ctx = pc.file === 1 && cut.pod.ctx?.asset ? mediaUrl(cut.pod.ctx.asset) : undefined
    if (!ctx && !pc.rev && Math.abs(sourceAt(pc, t) - t) <= 0.05) return null
    return [`${i}:${pc.file}`, ctx && new URL(ctx, location.href).href]
  }

  /** The last picture a frame showed, so a hidden video that is still loading or
   * seeking keeps it on screen instead of falling back to whoever the clip shows. */
  private holdPanel(i: number, v: CanvasImageSource, crop: Crop, f: number, r: Rect) {
    if (typeof document === 'undefined') return null
    let h = this.held[i]
    const w = Math.max(1, Math.round(r.w * this.resolution))
    const hh = Math.max(1, Math.round(r.h * this.resolution))
    if (!h) h = this.held[i] = document.createElement('canvas')
    if (h.width !== w || h.height !== hh) {
      h.width = w
      h.height = hh
    }
    const [x, y, cw, ch] = crop
    h.getContext('2d')?.drawImage(v, x * f, y * f, cw * f, ch * f, 0, 0, w, hh)
    return h
  }

  /** Like scene_render._pod_panels: each frame's piece at t, cropped around the face
   * (Single Screen: eased moves between people, a push-in on the loud moments). */
  private drawPod(
    ctx: CanvasRenderingContext2D,
    scene: Scene,
    cut: Cut,
    t: number,
    filter: string,
  ) {
    const fx = scene.effects
    const z =
      scene.template === 'pod_single' && fx.zoom_punch
        ? zoomAt(cut.zoom_peaks, t, fx.zoom_amount)
        : 1
    this.podSpecs(scene, cut).forEach((spec, i) => {
      const pc = pieceAt(spec.pieces, t)
      if (!pc) return
      const r = spec.rect
      const used = this.auxFor(i, pc, t, cut)
      // the next piece's hidden video gets ready ahead of time
      const next = spec.pieces[spec.pieces.indexOf(pc) + 1]
      if (next && next.t0 - t < PREPARE_S) {
        const nx = this.auxFor(i, next, next.t0, cut)
        if (nx && nx[0] !== used?.[0]) {
          const a = this.auxVideo(nx[0], nx[1])
          if (a) this.syncAux(a, sourceAt(next, next.t0), true)
        }
      }
      let v: HTMLVideoElement | null = this.video
      if (used) {
        const a = this.auxVideo(used[0], used[1])
        if (a) this.syncAux(a, sourceAt(pc, t), pc.rev)
        // a hidden video that ran past its piece (or has not seeked back yet) would
        // show whatever comes next in its file, often someone else
        const lo = pc.src0 - 0.02
        const hi = pc.src0 + (pc.t1 - pc.t0) - 0.02
        const inside = !!a && a.currentTime >= lo && a.currentTime <= hi
        if (a && !pc.rev && !a.paused && a.currentTime > hi) a.pause()
        v = a && a.readyState >= 2 && inside && !a.seeking ? a : null
      }
      ctx.save()
      ctx.beginPath()
      ctx.rect(r.x, r.y, r.w, r.h)
      ctx.clip()
      ctx.filter = filter
      ctx.translate(r.x + r.w / 2, r.y + r.h / 2)
      ctx.scale(z, z)
      ctx.translate(-(r.x + r.w / 2), -(r.y + r.h / 2))
      const crop = cropAt(pc, t)
      if (!v) {
        // its footage is not ready yet: keep the frame's last picture
        const h = this.held[i]
        if (h) ctx.drawImage(h, r.x, r.y, r.w, r.h)
        ctx.restore()
        return
      }
      const f = (v.videoWidth || cut.src_w) / cut.src_w
      if (crop) {
        const h = this.holdPanel(i, v, crop, f, r)
        if (h) ctx.drawImage(h, r.x, r.y, r.w, r.h)
        else {
          const [x, y, cw, ch] = crop
          ctx.drawImage(v, x * f, y * f, cw * f, ch * f, r.x, r.y, r.w, r.h)
        }
      } else {
        // nobody in the shot: the whole picture on a blurred copy
        const sc = Math.max(r.w / cut.src_w, r.h / cut.src_h)
        ctx.filter = `${filter === 'none' ? '' : filter} blur(12px) brightness(0.86)`
        ctx.drawImage(
          v,
          r.x + (r.w - cut.src_w * sc) / 2,
          r.y + (r.h - cut.src_h * sc) / 2,
          cut.src_w * sc,
          cut.src_h * sc,
        )
        ctx.filter = filter
        const fs = Math.min(r.w / cut.src_w, r.h / cut.src_h)
        ctx.drawImage(
          v,
          r.x + (r.w - cut.src_w * fs) / 2,
          r.y + (r.h - cut.src_h * fs) / 2,
          cut.src_w * fs,
          cut.src_h * fs,
        )
      }
      ctx.restore()
    })
  }

  /** Like raster.ring_image: a glowing ring around the frame of whoever talks. */
  private drawRing(ctx: CanvasRenderingContext2D, scene: Scene, cut: Cut, t: number) {
    const specs = this.podSpecs(scene, cut)
    if (!scene.regions.active_ring || specs.length < 2) return
    const who = talkerAt(cut.pod, t)
    const spec = specs.find((s) => s.person === who && who >= 0)
    if (!spec) return
    const r = spec.rect
    const fr = scene.regions.frame
    const radius = fr.style !== 'none' ? fr.radius : 0
    ctx.save()
    ctx.strokeStyle = scene.regions.active_color
    ctx.lineWidth = 7
    ctx.shadowColor = scene.regions.active_color
    ctx.shadowBlur = 16
    ctx.beginPath()
    ctx.roundRect(r.x + 3.5, r.y + 3.5, r.w - 7, r.h - 7, Math.max(0, radius - 3.5))
    ctx.stroke()
    ctx.restore()
  }

  /** The podcast frame under a point / of a person, at time t: which person it
   * shows and its crop with and without the studio adjustment. */
  private podFrame(person: number, t: number): Framed | null {
    const m = this.model
    if (!m) return null
    const { scene, cut } = m
    const specs = this.podSpecs(scene, cut)
    const single = scene.template === 'pod_single'
    const spec = single ? specs[0] : specs.find((s) => s.person === person)
    if (!spec) return null
    let shot = -1
    let file = 0
    if (single) {
      const e = cut.pod.single.find(([a, b]) => a <= t && t < b) ?? cut.pod.single.at(-1)
      if (!e || e[2] !== person) return null
      shot = e[3]
    } else {
      const e = cut.pod.tracks[person]?.find(([a, b]) => a <= t && t < b)
      if (!e) return null
      shot = e[3]
      file = e[4]
    }
    const box = faceOf(cut.pod, shot, person, file)
    const pc = pieceAt(spec.pieces, t)
    const crop = pc ? cropAt(pc, t) : null
    if (!box || !crop) return null
    const r = spec.rect
    const base = faceCrop(
      box,
      r.w / r.h,
      cut.src_w,
      cut.src_h,
      r.h,
      null,
      single ? shotFaceH(cut.pod, shot) : null,
    )
    const view = scene.regions.views?.[`cam${person}` as 'cam0'] ?? { x: 0.5, y: 0.5, zoom: 1 }
    return {
      panel: r,
      crop: [crop[0], crop[1], crop[2], crop[3]],
      w0: base[2],
      h0: base[3],
      minZoom: 0.25,
      origin: [(base[0] + base[2] / 2) / cut.src_w, (base[1] + base[3] / 2) / cut.src_h],
      view,
    }
  }

  /** The person a podcast frame shows at t (Single Screen: whoever it is on). */
  private podPersonAt(px: number, py: number, t: number): number | null {
    const m = this.model!
    const inside = (b: Rect) => px >= b.x && px <= b.x + b.w && py >= b.y && py <= b.y + b.h
    const spec = this.podSpecs(m.scene, m.cut).find((s) => inside(s.rect))
    if (!spec) return null
    if (spec.person >= 0) return spec.person
    const e = m.cut.pod.single.find(([a, b]) => a <= t && t < b) ?? m.cut.pod.single.at(-1)
    return e && e[2] >= 0 ? e[2] : null
  }

  private camCrop(scene: Scene, cam: number[], r: Rect, i: number) {
    const cut = this.model!.cut
    const base = coverCrop(cam, r.w / r.h, cut.src_w, cut.src_h, CAM_MAX_GROW)
    const cv = scene.regions.views?.[`cam${i}` as 'cam0']
    return cv ? viewCrop(base[2], base[3], cv, cut.src_w, cut.src_h) : base
  }

  /** What a panel shows right now (for dragging / zooming it in the studio):
   * the panel, its source crop, the template's crop size and the smallest zoom. */
  frameOf(key: string, t: number): Framed | null {
    const m = this.model
    if (!m) return null
    const { scene, cut } = m
    if (isPodcast(scene.template)) {
      const person = Number(key.slice(3))
      return key.startsWith('cam') && !Number.isNaN(person) ? this.podFrame(person, t) : null
    }
    const p = this.layout(scene, cut)
    if (key === 'game') {
      const g = p.game!
      const ar = g.w / g.h
      let ch = cut.src_h
      let cw = even(ch * ar)
      if (cw > cut.src_w) {
        cw = even(cut.src_w)
        ch = even(cw / ar)
      }
      const view = scene.regions.views?.game
      const crop: [number, number, number, number] = view
        ? viewCrop(cw, ch, view, cut.src_w, cut.src_h, 1)
        : [xAt(this.gameKeys(g, cw), t) * cut.src_w, Math.floor((cut.src_h - ch) / 2), cw, ch]
      return { panel: g, crop, w0: cw, h0: ch, minZoom: 1 }
    }
    const i = Number(key.slice(3))
    if (!p.cam || Number.isNaN(i)) return null
    const cams = camList(cut, scene.template)
    const r = sceneTiles(scene, p.cam, cams.length)[i]
    if (!r || !cams[i]) return null
    const base = coverCrop(cams[i]!, r.w / r.h, cut.src_w, cut.src_h, CAM_MAX_GROW)
    return {
      panel: r,
      crop: this.camCrop(scene, cams[i]!, r, i),
      w0: base[2],
      h0: base[3],
      minZoom: 0.25,
    }
  }

  /** Which framed panel is under a point (design units): a facecam tile, else the
   * game; podcast layouts: the person in that frame (cam<k>) at the last drawn time. */
  frameAt(px: number, py: number): string | null {
    const m = this.model
    if (!m) return null
    if (isPodcast(m.scene.template)) {
      const person = this.podPersonAt(px, py, this.lastT)
      return person === null ? null : `cam${person}`
    }
    const p = this.layout(m.scene, m.cut)
    const inside = (b: Rect) => px >= b.x && px <= b.x + b.w && py >= b.y && py <= b.y + b.h
    if (p.cam) {
      const tiles = sceneTiles(m.scene, p.cam, camList(m.cut, m.scene.template).length)
      const i = tiles.findIndex(inside)
      if (i >= 0) return `cam${i}`
    }
    return p.game && inside(p.game) ? 'game' : null
  }

  private gameKeys(rect: Rect, cw: number): Key[] {
    const m = this.model!
    const k = `${rect.w}x${rect.h}:${cw}`
    let keys = this.keys.get(k)
    if (!keys) {
      keys = trackTargets(
        m.cut.targets as [number, number | null][],
        m.cut.cuts,
        Math.min(1, cw / m.cut.src_w),
      )
      this.keys.set(k, keys)
    }
    return keys
  }

  private frameImage(scene: Scene) {
    const cut = this.model!.cut
    const n = isPodcast(scene.template)
      ? this.podSpecs(scene, cut).length
      : camList(cut, scene.template).length
    const key = JSON.stringify([
      n,
      scene.template,
      scene.regions,
      scene.canvas,
      scene.effects.letterbox,
      scene.effects.vignette,
    ])
    if (this.frame?.key !== key)
      this.frame = { key, img: frameCanvas(scene, n) ?? document.createElement('canvas') }
    return this.frame.img.width > 1 ? this.frame.img : null
  }

  private layerImage(ly: Layer): HTMLCanvasElement | null {
    const m = this.model!
    if (ly.kind === 'image') {
      const img = ly.asset_id ? this.images.get(ly.asset_id) : undefined
      if (!img?.complete || !img.naturalWidth) return null
      const cw = designSize(m.scene)[0]
      const key = JSON.stringify([ly.width, ly.scale, ly.rotation, ly.opacity, ly.asset_id, cw])
      const c = this.layers.get(ly.id)
      if (c?.key === key) return c.img
      const out = renderImageLayer(ly, img, cw)
      this.layers.set(ly.id, { key, img: out })
      return out
    }
    const text = fillText(ly.text, m.values)
    if (!text) return null
    const cw = designSize(m.scene)[0]
    const key = JSON.stringify([ly, text, cw])
    const c = this.layers.get(ly.id)
    if (c?.key === key) return c.img
    const out = renderTextLayer(ly, text, cw)
    this.layers.set(ly.id, { key, img: out })
    return out
  }

  /** Forget cached rasters (e.g. after fonts finish loading). */
  invalidate() {
    this.layers.clear()
    this.frame = null
  }

  draw(t: number) {
    const m = this.model
    if (!m) return
    const { scene, cut } = m
    const ctx = this.ctx
    if (!ctx) return
    const v = this.video
    const fx = scene.effects
    const d = cut.duration
    const moments = fx.moments.filter((x) => x >= 0 && x < d)
    const decay = (len: number) =>
      moments.reduce((a, x) => a + (t >= x && t <= x + len ? 1 - (t - x) / len : 0), 0)
    const within = (len: number) => moments.some((x) => t >= x && t <= x + len)
    const [W, H] = designSize(scene)

    ctx.setTransform(this.resolution, 0, 0, this.resolution, 0, 0)
    ctx.clearRect(0, 0, W, H)
    const memes = scene.audio?.memes ?? []
    const shakeK =
      (fx.shake && moments.length ? decay(0.35) : 0) +
      decayAt(visualTimes(memes, 'shake', d), t, MEME_SHAKE_S)
    if (shakeK > 0) {
      const k = Math.min(1, shakeK)
      const ox = 24 + 18 * Math.sin(75 * t) * k
      const oy = 24 + 14 * Math.sin(61 * t + 1) * k
      ctx.scale(W / (W - 48), H / (H - 48))
      ctx.translate(-ox, -oy)
    }
    ctx.fillStyle = scene.regions.frame.background
    ctx.fillRect(0, 0, W, H)

    this.syncMatte(t)
    const p = this.layout(scene, cut)
    const vw = v.videoWidth || cut.src_w
    const f = vw / cut.src_w // preview video is smaller than the source
    const filter =
      fx.color === 'hdr'
        ? HDR_FILTER
        : fx.color === 'vivid'
          ? 'saturate(1.22) contrast(1.05)'
          : fx.color === 'cinematic'
            ? 'saturate(1.1) contrast(1.12) brightness(0.98)'
            : 'none'
    const ready = v.readyState >= 2
    const fit = FIT_TEMPLATES.includes(scene.template) ? scene.regions.fit : 'fill'
    this.lastT = t
    const pod = isPodcast(scene.template)
    if (ready && pod) this.drawPod(ctx, scene, cut, t, filter)
    else if (ready) {
      const g = p.game!
      ctx.save()
      ctx.beginPath()
      ctx.rect(g.x, g.y, g.w, g.h)
      ctx.clip()
      ctx.filter = filter
      const z = fx.zoom_punch ? zoomAt(cut.zoom_peaks, t, fx.zoom_amount) : 1
      // zoom around the panel centre (server: scale the panel, crop the middle)
      ctx.translate(g.x + g.w / 2, g.y + g.h / 2)
      ctx.scale(z, z)
      ctx.translate(-(g.x + g.w / 2), -(g.y + g.h / 2))
      const gameView = scene.regions.views?.game
      if (fit === 'blur' && !gameView) {
        const sc = Math.max(g.w / cut.src_w, g.h / cut.src_h)
        ctx.filter = `${filter === 'none' ? '' : filter} blur(12px) brightness(0.86)`
        ctx.drawImage(
          v,
          g.x + (g.w - cut.src_w * sc) / 2,
          g.y + (g.h - cut.src_h * sc) / 2,
          cut.src_w * sc,
          cut.src_h * sc,
        )
        ctx.filter = filter
        const fs = Math.min(g.w / cut.src_w, g.h / cut.src_h)
        const ox = g.x + (g.w - cut.src_w * fs) / 2
        const oy = g.y + (g.h - cut.src_h * fs) / 2
        ctx.drawImage(v, ox, oy, cut.src_w * fs, cut.src_h * fs)
        this.hideCams(scene, cut, (sx, sy) => [ox + sx * fs, oy + sy * fs], fs, fs, filter)
      } else {
        const ar = g.w / g.h
        let ch = cut.src_h
        let cw = even(ch * ar)
        if (cw > cut.src_w) {
          cw = even(cut.src_w)
          ch = even(cw / ar)
        }
        let x: number
        let y: number
        if (gameView) [x, y, cw, ch] = viewCrop(cw, ch, gameView, cut.src_w, cut.src_h, 1)
        else {
          x = xAt(this.gameKeys(g, cw), t) * cut.src_w
          y = Math.floor((cut.src_h - ch) / 2)
        }
        ctx.drawImage(v, x * f, y * f, cw * f, ch * f, g.x, g.y, g.w, g.h)
        const kx = g.w / cw
        const ky = g.h / ch
        this.hideCams(
          scene,
          cut,
          (sx, sy) => [g.x + (sx - x) * kx, g.y + (sy - y) * ky],
          kx,
          ky,
          filter,
        )
      }
      ctx.restore()
      const cams = p.cam ? camList(cut, scene.template) : []
      const tiles = p.cam ? sceneTiles(scene, p.cam, cams.length) : []
      cams.forEach((cam, i) => {
        const r = tiles[i]!
        const rect = this.camCrop(scene, cam, r, i)
        const [x, y, cw, ch] = rect
        ctx.save()
        ctx.filter = filter
        if (scene.template === 'floating_facecam') {
          ctx.beginPath()
          const shape = scene.regions.cam.shape
          if (shape === 'circle')
            ctx.ellipse(r.x + r.w / 2, r.y + r.h / 2, r.w / 2, r.h / 2, 0, 0, Math.PI * 2)
          else ctx.roundRect(r.x, r.y, r.w, r.h, shape === 'rounded' ? r.w * 0.22 : 0)
          ctx.clip()
        }
        const look = scene.regions.cam_enhance ? CAM_ENHANCE : ''
        const person = this.cutOut(scene, cut, rect, r, f, look)
        if (person) {
          const bg = scene.regions.cam_bg
          const blur = BLUR_BACKGROUNDS[bg]
          if (blur) {
            const px = Math.max(2, Math.min((blur * r.w) / 1080, r.w / 8, r.h / 8))
            const soft = (px * 0.6 * this.resolution).toFixed(1)
            ctx.filter = `${filter === 'none' ? '' : filter} blur(${soft}px) brightness(0.97)`
            ctx.drawImage(v, x * f, y * f, cw * f, ch * f, r.x, r.y, r.w, r.h)
          } else {
            const img = this.background(bg, r.w, r.h)
            if (img) ctx.drawImage(img, r.x, r.y, r.w, r.h)
          }
          ctx.filter = filter
          ctx.drawImage(person, r.x, r.y, r.w, r.h)
        } else {
          ctx.filter = [filter === 'none' ? '' : filter, look].join(' ').trim() || 'none'
          ctx.drawImage(v, x * f, y * f, cw * f, ch * f, r.x, r.y, r.w, r.h)
        }
        ctx.restore()
      })
    }

    const frame = this.frameImage(scene)
    if (frame) ctx.drawImage(frame, 0, 0)
    if (pod) this.drawRing(ctx, scene, cut, t)
    if (fx.speed_lines && within(0.45)) ctx.drawImage(speedLines(W, H), 0, 0)
    if (scene.captions.visible) drawCaptions(ctx, scene.captions, this.groups, this.kw, t, W, H)

    const bounds: Bounds[] = []
    for (const ly of scene.layers) {
      const a = layerAnim(ly, t, d)
      if (!a.visible) continue
      if (ly.kind === 'bar') {
        const b = drawBar(ctx, ly, t, d, W, H, a.alpha)
        bounds.push({ id: ly.id, ...b })
        continue
      }
      const img = this.layerImage(ly)
      if (!img) continue
      const w = img.width * a.s
      const h = img.height * a.s
      const cx = ly.x * W + a.dx
      const cy = ly.y * H + a.dy
      ctx.save()
      ctx.globalAlpha = a.alpha
      ctx.drawImage(img, cx - w / 2, cy - h / 2, w, h)
      ctx.restore()
      bounds.push({
        id: ly.id,
        x: cx - img.width / 2,
        y: cy - img.height / 2,
        w: img.width,
        h: img.height,
      })
    }
    this.bounds = bounds
    // meme visuals that change the picture, before the branding (backend order)
    const z = memeZoomAt(visualTimes(memes, 'zoom', d), t)
    if (z > 1.0001) {
      const c = this.canvas
      this.zoomBuf ??= document.createElement('canvas')
      const tmp = this.zoomBuf
      tmp.width = c.width
      tmp.height = c.height
      tmp.getContext('2d')!.drawImage(c, 0, 0)
      ctx.save()
      ctx.setTransform(1, 0, 0, 1, 0, 0)
      ctx.drawImage(
        tmp,
        (-(z - 1) * c.width) / 2,
        (-(z - 1) * c.height) / 2,
        c.width * z,
        c.height * z,
      )
      ctx.restore()
    }
    if (visualTimes(memes, 'vignette', d).some((x) => t >= x && t <= x + MEME_VIGNETTE_S)) {
      const g = ctx.createRadialGradient(W / 2, H / 2, 0, W / 2, H / 2, Math.hypot(W, H) / 2)
      g.addColorStop(0.25, 'rgba(0,0,0,0)')
      g.addColorStop(0.85, 'rgba(0,0,0,0.75)')
      g.addColorStop(1, 'rgba(0,0,0,0.92)')
      ctx.fillStyle = g
      ctx.fillRect(0, 0, W, H)
    }
    if (scene.brand) drawBrand(ctx, scene.brand, t, d, W, H, (ly) => this.layerImage(ly))

    const flashK =
      (fx.flash && moments.length ? decay(0.15) : 0) +
      decayAt(visualTimes(memes, 'flash', d), t, MEME_FLASH_S)
    {
      const k = Math.min(2, flashK)
      if (k > 0) {
        ctx.save()
        ctx.globalAlpha = Math.min(0.6, 0.3 * k)
        ctx.fillStyle = '#fff'
        ctx.fillRect(0, 0, W, H)
        ctx.restore()
      }
    }
    if (fx.glitch && within(0.12)) {
      ctx.save()
      ctx.setTransform(1, 0, 0, 1, 0, 0)
      ctx.globalAlpha = 0.35
      ctx.globalCompositeOperation = 'screen'
      ctx.drawImage(this.canvas, 14 * this.resolution, 0)
      ctx.drawImage(this.canvas, -14 * this.resolution, 0)
      ctx.restore()
    }
  }
}
