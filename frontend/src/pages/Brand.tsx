/** Brand page: the watermark, progress bar and end card every new Short starts with,
 * with a live preview drawn by the same code as the studio canvas. */
import { Loader2, Pause, Play, RotateCcw, Save } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Card, CardHeader } from '@/components/ui'
import { mediaUrl, type Brand as BrandKit, type Layer } from '@/lib/api/client'
import { useRenderOptions } from '@/lib/runs'
import { useBrandKit, useSaveBrandKit } from '@/lib/studio'
import { BrandControls } from '@/features/studio/BrandControls'
import { drawBrand, endCardStart } from '@/features/studio/brand'
import { fillText } from '@/features/studio/compositor'
import { loadFonts, renderImageLayer, renderTextLayer } from '@/features/studio/draw'
import { PageHeader } from './Dashboard'

const W = 1080
const H = 1920
const D = 8 // seconds of the sample Short
const VALUES = { channel: 'YourChannel', hook: 'Big moment', title: 'Big moment' }

function sample(ctx: CanvasRenderingContext2D, label: string) {
  const g = ctx.createLinearGradient(0, 0, W, H)
  g.addColorStop(0, '#1E1B4B')
  g.addColorStop(0.55, '#312E81')
  g.addColorStop(1, '#0F172A')
  ctx.fillStyle = g
  ctx.fillRect(0, 0, W, H)
  ctx.fillStyle = 'rgba(255,255,255,0.06)'
  for (let i = 0; i < 6; i++) ctx.fillRect(0, i * 340 + 60, W, 150)
  ctx.fillStyle = 'rgba(255,255,255,0.35)'
  ctx.font = '600 64px system-ui, sans-serif'
  ctx.textAlign = 'center'
  ctx.fillText(label, W / 2, H * 0.7)
  ctx.textAlign = 'start'
}

function Preview({ kit }: { kit: BrandKit }) {
  const { t } = useTranslation()
  const ref = useRef<HTMLCanvasElement>(null)
  const [time, setTime] = useState(D - 3.5)
  const [playing, setPlaying] = useState(true)
  const [tick, setTick] = useState(0) // a font or logo finished loading
  const cache = useRef(new Map<string, { key: string; img: HTMLCanvasElement }>())
  const images = useRef(new Map<string, HTMLImageElement>())
  const label = t('brand.sample')

  const fontKey = [kit.watermark.font, kit.end_card.font].sort().join(',')
  useEffect(() => {
    let live = true
    void loadFonts(fontKey.split(',')).then(() => {
      if (!live) return
      cache.current.clear()
      setTick((n) => n + 1)
    })
    return () => {
      live = false
    }
  }, [fontKey])

  const logo = kit.watermark.kind === 'image' ? kit.watermark.asset_id : null
  useEffect(() => {
    if (!logo || images.current.has(logo)) return
    const img = new Image()
    img.onload = () => setTick((n) => n + 1)
    img.src = mediaUrl(logo)
    images.current.set(logo, img)
  }, [logo])

  useEffect(() => {
    if (!playing) return
    let raf = 0
    let last = performance.now()
    const step = (now: number) => {
      setTime((v) => (v + (now - last) / 1000) % D)
      last = now
      raf = requestAnimationFrame(step)
    }
    raf = requestAnimationFrame(step)
    return () => cancelAnimationFrame(raf)
  }, [playing])

  useEffect(() => {
    const ctx = ref.current?.getContext('2d')
    if (!ctx) return
    sample(ctx, label)
    const raster = (ly: Layer) => {
      const key = JSON.stringify(ly)
      const hit = cache.current.get(ly.id)
      if (hit?.key === key) return hit.img
      let img: HTMLCanvasElement | null = null
      if (ly.kind === 'image') {
        const src = ly.asset_id ? images.current.get(ly.asset_id) : undefined
        if (src?.complete && src.naturalWidth) img = renderImageLayer(ly, src, W)
      } else {
        const text = fillText(ly.text, VALUES)
        if (text) img = renderTextLayer(ly, text, W)
      }
      if (img) cache.current.set(ly.id, { key, img })
      return img
    }
    drawBrand(ctx, kit, time, D, W, H, raster)
  }, [kit, time, tick, label])

  return (
    <div className="flex flex-col items-center gap-3">
      <canvas
        ref={ref}
        width={W}
        height={H}
        aria-label={t('brand.preview')}
        className="aspect-[9/16] w-full max-w-[19rem] rounded-xl border border-border bg-black shadow-lg"
      />
      <div className="flex w-full max-w-[19rem] items-center gap-2">
        <Button
          size="sm"
          variant="secondary"
          aria-label={playing ? t('brand.pause') : t('brand.play')}
          onClick={() => setPlaying((p) => !p)}
        >
          {playing ? <Pause size={14} aria-hidden /> : <Play size={14} aria-hidden />}
        </Button>
        <input
          type="range"
          aria-label={t('brand.time')}
          min={0}
          max={D - 0.01}
          step={0.01}
          value={time}
          onChange={(e) => {
            setPlaying(false)
            setTime(Number(e.target.value))
          }}
          className="h-1.5 flex-1 cursor-pointer accent-accent"
        />
        <span className="w-10 text-right text-[11px] text-muted tabular-nums">
          {time.toFixed(1)}s
        </span>
      </div>
      {kit.end_card.visible && (
        <button
          type="button"
          className="text-xs text-accent hover:underline"
          onClick={() => {
            setPlaying(false)
            setTime(Math.min(D - 0.01, endCardStart(kit.end_card, D) + 0.8))
          }}
        >
          {t('brand.showEndCard')}
        </button>
      )}
    </div>
  )
}

export function Brand() {
  const { t } = useTranslation()
  const kit = useBrandKit()
  const save = useSaveBrandKit()
  const opts = useRenderOptions()
  const [draft, setDraft] = useState<BrandKit | null>(null)
  const value = draft ?? kit.data ?? null
  const dirty = draft != null && JSON.stringify(draft) !== JSON.stringify(kit.data)

  return (
    <div className="mx-auto max-w-5xl px-8 py-8">
      <PageHeader title={t('nav.brand')} subtitle={t('brand.subtitle')} />
      {kit.error && <p className="text-sm text-danger">{kit.error.message}</p>}
      {!value || !opts.data ? (
        <Loader2 className="animate-spin text-muted" aria-label={t('common.loading')} />
      ) : (
        <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_20rem]">
          <Card>
            <CardHeader
              title={t('brand.kit')}
              action={
                <div className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={!dirty || save.isPending}
                    onClick={() => setDraft(null)}
                  >
                    <RotateCcw size={14} aria-hidden /> {t('brand.discard')}
                  </Button>
                  <Button
                    size="sm"
                    disabled={!dirty || save.isPending}
                    onClick={() => save.mutate(value, { onSuccess: () => setDraft(null) })}
                  >
                    {save.isPending ? (
                      <Loader2 size={14} className="animate-spin" aria-hidden />
                    ) : (
                      <Save size={14} aria-hidden />
                    )}
                    {t('brand.save')}
                  </Button>
                </div>
              }
            />
            {save.error && <p className="px-5 pt-3 text-sm text-danger">{save.error.message}</p>}
            {save.isSuccess && !dirty && (
              <p className="px-5 pt-3 text-xs text-muted">{t('brand.saved')}</p>
            )}
            <BrandControls
              brand={value}
              fonts={opts.data.fonts}
              onChange={(fn) => setDraft((d) => fn(d ?? value))}
            />
          </Card>
          <div className="space-y-3 md:sticky md:top-6 md:self-start">
            <Preview kit={value} />
            <p className="text-center text-xs text-muted">{t('brand.previewHelp')}</p>
          </div>
        </div>
      )}
    </div>
  )
}
