/** Watermark, progress bar and end card settings: used by the studio's Brand tab
 * (this Short) and by the Brand page (the kit new Shorts start with). */
import { ImagePlus, Loader2 } from 'lucide-react'
import { useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui'
import {
  mediaUrl,
  type Brand,
  type EndCard,
  type FontInfo,
  type ProgressBar,
  type Watermark,
} from '@/lib/api/client'
import { useImages, useUploadImage } from '@/lib/studio'
import { cn } from '@/lib/utils'
import { ColorField, Row, Section, Segmented, Select, Slider, Toggle } from './controls'

/** fn edits the brand; transient = live while dragging, `onCommit` ends the drag */
export type BrandChange = (fn: (b: Brand) => Brand, transient?: boolean) => void

const pct = (v: number) => `${Math.round(v * 100)}%`
const POSITIONS = [
  'top_left',
  'top',
  'top_right',
  'bottom_left',
  'bottom',
  'bottom_right',
  'bounce',
] as const

const input = 'h-8 w-full rounded-md border border-border bg-surface-2 px-2 text-xs'

export function BrandControls({
  brand,
  onChange,
  onCommit,
  fonts,
}: {
  brand: Brand
  onChange: BrandChange
  onCommit?: () => void
  fonts: FontInfo[]
}) {
  const { t } = useTranslation()
  const images = useImages()
  const upload = useUploadImage()
  const fileRef = useRef<HTMLInputElement>(null)
  const wm = brand.watermark
  const pb = brand.progress
  const ec = brand.end_card
  const setWm = (p: Partial<Watermark>, tr = false) =>
    onChange((b) => ({ ...b, watermark: { ...b.watermark, ...p } }), tr)
  const setPb = (p: Partial<ProgressBar>, tr = false) =>
    onChange((b) => ({ ...b, progress: { ...b.progress, ...p } }), tr)
  const setEc = (p: Partial<EndCard>, tr = false) =>
    onChange((b) => ({ ...b, end_card: { ...b.end_card, ...p } }), tr)
  const fontOpts = fonts.filter((f) => f.id !== 'emoji').map((f) => ({ id: f.id, label: f.label }))

  return (
    <>
      <Section title={t('brand.wm.title')}>
        <Segmented
          label={t('brand.wm.title')}
          value={wm.kind}
          options={(['none', 'text', 'image'] as const).map((id) => ({
            id,
            label: t(`brand.wm.kind.${id}`),
          }))}
          onChange={(v) => setWm({ kind: v })}
        />
        {wm.kind === 'text' && (
          <>
            <input
              value={wm.text}
              maxLength={60}
              placeholder="@yourchannel"
              aria-label={t('brand.wm.text')}
              onChange={(ev) => setWm({ text: ev.target.value }, true)}
              onBlur={onCommit}
              className={input}
            />
            <Row label={t('cz.font')}>
              <Select
                label={t('cz.font')}
                value={wm.font}
                options={fontOpts}
                onChange={(v) => setWm({ font: v })}
              />
            </Row>
            <Row label={t('cz.textColor')}>
              <ColorField
                label={t('cz.textColor')}
                value={wm.color}
                onChange={(v) => setWm({ color: v })}
              />
            </Row>
          </>
        )}
        {wm.kind === 'image' && (
          <>
            <input
              ref={fileRef}
              type="file"
              accept="image/png,image/jpeg,image/webp,image/gif"
              className="hidden"
              onChange={(ev) => {
                const f = ev.target.files?.[0]
                if (f) upload.mutate(f, { onSuccess: (img) => setWm({ asset_id: img.id }) })
                ev.target.value = ''
              }}
            />
            <Button
              size="sm"
              variant="secondary"
              onClick={() => fileRef.current?.click()}
              disabled={upload.isPending}
            >
              {upload.isPending ? (
                <Loader2 size={14} className="animate-spin" aria-hidden />
              ) : (
                <ImagePlus size={14} aria-hidden />
              )}
              {t('brand.wm.upload')}
            </Button>
            {upload.error && <p className="text-xs text-danger">{upload.error.message}</p>}
            {(images.data?.length ?? 0) > 0 ? (
              <div
                className="grid grid-cols-4 gap-2"
                role="radiogroup"
                aria-label={t('brand.wm.logo')}
              >
                {images.data!.map((img) => (
                  <button
                    key={img.id}
                    type="button"
                    role="radio"
                    aria-checked={wm.asset_id === img.id}
                    onClick={() => setWm({ asset_id: img.id })}
                    title={img.name ?? ''}
                    className={cn(
                      'flex aspect-square w-full items-center justify-center rounded-md border bg-[repeating-conic-gradient(#8882_0_25%,transparent_0_50%)] bg-[length:12px_12px] p-1',
                      wm.asset_id === img.id
                        ? 'border-accent ring-2 ring-accent/40'
                        : 'border-border hover:border-accent',
                    )}
                  >
                    <img
                      src={mediaUrl(img.id)}
                      alt={img.name ?? ''}
                      className="max-h-full max-w-full object-contain"
                    />
                  </button>
                ))}
              </div>
            ) : (
              <p className="text-[11px] text-muted">{t('brand.wm.noLogos')}</p>
            )}
          </>
        )}
        {wm.kind !== 'none' && (
          <>
            <Row label={t('brand.wm.position')}>
              <Select
                label={t('brand.wm.position')}
                value={wm.position}
                options={POSITIONS.map((id) => ({ id, label: t(`brand.wm.pos.${id}`) }))}
                onChange={(v) => setWm({ position: v })}
              />
            </Row>
            <Row label={t('cz.size')}>
              <Slider
                label={t('cz.size')}
                value={wm.size}
                min={0.4}
                max={3}
                step={0.05}
                format={pct}
                onChange={(v) => setWm({ size: v }, true)}
                onCommit={onCommit}
              />
            </Row>
            <Row label={t('brand.opacity')}>
              <Slider
                label={t('brand.opacity')}
                value={wm.opacity}
                min={0.1}
                max={1}
                step={0.05}
                format={pct}
                onChange={(v) => setWm({ opacity: v }, true)}
                onCommit={onCommit}
              />
            </Row>
            {wm.position === 'bounce' && (
              <p className="text-[11px] text-muted">{t('brand.wm.bounceHelp')}</p>
            )}
          </>
        )}
      </Section>

      <Section
        title={t('brand.pb.title')}
        action={
          <Toggle
            label={t('brand.pb.title')}
            checked={pb.visible}
            onChange={(v) => setPb({ visible: v })}
          />
        }
      >
        {pb.visible ? (
          <>
            <Row label={t('brand.color')}>
              <ColorField
                label={t('brand.color')}
                value={pb.color}
                onChange={(v) => setPb({ color: v })}
              />
            </Row>
            <Row label={t('brand.pb.height')}>
              <Slider
                label={t('brand.pb.height')}
                value={pb.height}
                min={4}
                max={32}
                format={(v) => `${v}px`}
                onChange={(v) => setPb({ height: v }, true)}
                onCommit={onCommit}
              />
            </Row>
            <Row label={t('brand.wm.position')}>
              <Segmented
                label={t('brand.wm.position')}
                value={pb.position}
                options={(['top', 'bottom'] as const).map((id) => ({
                  id,
                  label: t(`brand.wm.pos.${id}`),
                }))}
                onChange={(v) => setPb({ position: v })}
              />
            </Row>
            <Row label={t('brand.pb.track')}>
              <Toggle
                label={t('brand.pb.track')}
                checked={pb.track}
                onChange={(v) => setPb({ track: v })}
              />
            </Row>
          </>
        ) : (
          <p className="text-[11px] text-muted">{t('brand.pb.help')}</p>
        )}
      </Section>

      <Section
        title={t('brand.ec.title')}
        action={
          <Toggle
            label={t('brand.ec.title')}
            checked={ec.visible}
            onChange={(v) => setEc({ visible: v })}
          />
        }
      >
        {ec.visible ? (
          <>
            <input
              value={ec.text}
              maxLength={80}
              aria-label={t('brand.ec.text')}
              placeholder={t('brand.ec.text')}
              onChange={(ev) => setEc({ text: ev.target.value }, true)}
              onBlur={onCommit}
              className={input}
            />
            <input
              value={ec.subtext}
              maxLength={80}
              aria-label={t('brand.ec.subtext')}
              placeholder={t('brand.ec.subtext')}
              onChange={(ev) => setEc({ subtext: ev.target.value }, true)}
              onBlur={onCommit}
              className={input}
            />
            <Row label={t('brand.ec.seconds')}>
              <Slider
                label={t('brand.ec.seconds')}
                value={ec.seconds}
                min={1}
                max={6}
                step={0.5}
                format={(v) => `${v.toFixed(1)}s`}
                onChange={(v) => setEc({ seconds: v }, true)}
                onCommit={onCommit}
              />
            </Row>
            <Row label={t('cz.font')}>
              <Select
                label={t('cz.font')}
                value={ec.font}
                options={fontOpts}
                onChange={(v) => setEc({ font: v })}
              />
            </Row>
            <Row label={t('cz.textColor')}>
              <ColorField
                label={t('cz.textColor')}
                value={ec.color}
                onChange={(v) => setEc({ color: v })}
              />
            </Row>
            <Row label={t('brand.ec.accent')}>
              <ColorField
                label={t('brand.ec.accent')}
                value={ec.accent}
                onChange={(v) => setEc({ accent: v })}
              />
            </Row>
            <Row label={t('brand.ec.dim')}>
              <Slider
                label={t('brand.ec.dim')}
                value={ec.dim}
                min={0}
                max={0.95}
                step={0.05}
                format={pct}
                onChange={(v) => setEc({ dim: v }, true)}
                onCommit={onCommit}
              />
            </Row>
          </>
        ) : (
          <p className="text-[11px] text-muted">{t('brand.ec.help')}</p>
        )}
      </Section>
    </>
  )
}
