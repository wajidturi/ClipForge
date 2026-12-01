/**
 * Studio "Format" tab: how the Short's parts are put together (callback,
 * compilation, ...). Parts are source times; the server snaps them to whole
 * sentences. Saving changes the cut, so it renders straight away.
 */
import { ArrowDown, ArrowUp, Clapperboard, Plus, RotateCcw, Trash2 } from 'lucide-react'
import { useState } from 'react'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { Badge, Button } from '@/components/ui'
import type { ShortDetail } from '@/lib/api/client'
import {
  formatPreviewUrl,
  parseClock,
  useFormatSuggestions,
  useFormats,
  fitParts,
  useSetFormat,
  type DraftPart,
  type FormatInfo,
} from '@/lib/formats'
import { useRenderOne } from '@/lib/shorts'
import { cn, formatClock } from '@/lib/utils'

type Draft = { format: string; parts: DraftPart[]; payoff: number | null }

const EXACT = 'exact'

function fromShort(s: ShortDetail): Draft {
  const parts = (s.parts ?? []).map((p) => ({
    start: p.start_s,
    end: p.end_s,
    label: p.label && p.label !== EXACT ? p.label : '',
  }))
  const payoff = (s.format_opts as { payoff?: number } | undefined)?.payoff ?? null
  return { format: s.format, parts, payoff }
}

function TimeInput({
  value,
  onChange,
  label,
}: {
  value: number
  onChange: (v: number) => void
  label: string
}) {
  const [text, setText] = useState<string | null>(null)
  const bad = text != null && Number.isNaN(parseClock(text))
  return (
    <input
      aria-label={label}
      value={text ?? formatClock(value)}
      onChange={(e) => setText(e.target.value)}
      onBlur={() => {
        if (text != null && !bad) onChange(parseClock(text))
        setText(null)
      }}
      onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()}
      className={cn(
        'h-8 w-20 rounded-md border bg-surface-2 px-2 text-center text-xs tabular-nums',
        bad ? 'border-danger' : 'border-border',
      )}
    />
  )
}

function defaultLabel(fmt: string, i: number, n: number, t: TFunction) {
  switch (fmt) {
    case 'callback':
      return i === 0 ? t('format.card.earlier') : t('format.card.later')
    case 'compilation':
      return `#${n - i}`
    case 'escalation':
      return t('format.card.attempt', { n: i + 1 })
    case 'thenvsnow':
      return i === 0 ? 'THEN' : 'NOW'
    case 'reveal':
      return t('format.card.started')
    case 'waitforit':
      return 'WAIT FOR IT...'
    default:
      return ''
  }
}

export function FormatTab({ short }: { short: ShortDetail }) {
  const { t } = useTranslation()
  const formats = useFormats()
  const sug = useFormatSuggestions(short.id)
  const save = useSetFormat(short.id)
  const render = useRenderOne(short.id)
  const saved = fromShort(short)
  const [draft, setDraft] = useState<Draft>(saved)
  const info = formats.data?.find((f) => f.id === draft.format)
  const changed = JSON.stringify(draft) !== JSON.stringify(saved)
  const total = draft.parts.reduce((a, p) => a + Math.max(0, p.end - p.start), 0)
  const busy = save.isPending || render.isPending || short.status === 'rendering'

  const pick = (f: FormatInfo) =>
    setDraft((d) => ({
      format: f.id,
      parts: fitParts(d.parts, f),
      payoff: f.payoff ? d.payoff : null,
    }))
  const setPart = (i: number, p: Partial<DraftPart>) =>
    setDraft((d) => ({ ...d, parts: d.parts.map((x, j) => (j === i ? { ...x, ...p } : x)) }))
  const movePart = (i: number, dir: number) =>
    setDraft((d) => {
      const parts = [...d.parts]
      const j = i + dir
      if (j < 0 || j >= parts.length) return d
      ;[parts[i], parts[j]] = [parts[j]!, parts[i]!]
      return { ...d, parts }
    })

  const submit = () =>
    save.mutate(
      {
        format: draft.format,
        parts: draft.parts.map((p) => ({ start: p.start, end: p.end, label: p.label })),
        payoff: info?.payoff ? draft.payoff : null,
      },
      {
        onSuccess: (s) => {
          setDraft(fromShort(s as ShortDetail))
          if (short.active) render.mutate({ origin: 'manual_edit' })
        },
      },
    )

  const callbacks = sug.data?.callbacks ?? []
  const moments = sug.data?.moments ?? []
  const many = (info?.max_parts ?? 1) > 1

  return (
    <div className="space-y-5">
      <p className="text-xs text-muted">{t('format.help')}</p>

      <div className="grid grid-cols-4 gap-2" role="radiogroup" aria-label={t('format.title')}>
        {formats.data?.map((f) => (
          <button
            key={f.id}
            type="button"
            role="radio"
            aria-checked={draft.format === f.id}
            onClick={() => pick(f)}
            title={f.tagline}
            className={cn(
              'overflow-hidden rounded-lg border text-left transition',
              draft.format === f.id
                ? 'border-accent ring-2 ring-accent/40'
                : 'border-border hover:border-accent/60',
            )}
          >
            <img
              src={formatPreviewUrl(f.id)}
              alt=""
              loading="lazy"
              className="aspect-[9/16] w-full bg-surface-2 object-cover"
            />
            <span className="block px-2 pt-1.5 text-xs font-medium">{f.name}</span>
            <span className="block px-2 pb-1.5 text-[10px] leading-tight text-muted">
              {f.tagline}
            </span>
          </button>
        ))}
      </div>

      {info && (
        <section className="space-y-2">
          <div className="flex items-center gap-2 text-sm">
            <h3 className="font-medium">{t('format.parts')}</h3>
            <Badge tone={total > 60 ? 'warn' : 'neutral'}>{Math.round(total)}s</Badge>
            {info.ordered && many && (
              <span className="text-xs text-muted">{t('format.ordered')}</span>
            )}
          </div>
          <ol className="space-y-1.5">
            {draft.parts.map((p, i) => (
              <li
                key={i}
                className="flex flex-wrap items-center gap-2 rounded-lg border border-border p-2"
              >
                <span className="w-5 text-xs text-muted tabular-nums">{i + 1}</span>
                <TimeInput
                  label={t('format.start', { n: i + 1 })}
                  value={p.start}
                  onChange={(v) => setPart(i, { start: v })}
                />
                <span className="text-xs text-muted">–</span>
                <TimeInput
                  label={t('format.end', { n: i + 1 })}
                  value={p.end}
                  onChange={(v) => setPart(i, { end: v })}
                />
                <span className="text-xs text-muted tabular-nums">
                  {Math.max(0, Math.round(p.end - p.start))}s
                </span>
                {draft.format !== 'moment' && draft.format !== 'chat' && (
                  <input
                    aria-label={t('format.label', { n: i + 1 })}
                    value={p.label}
                    maxLength={80}
                    placeholder={defaultLabel(draft.format, i, draft.parts.length, t)}
                    onChange={(e) => setPart(i, { label: e.target.value })}
                    className="h-8 min-w-0 flex-1 rounded-md border border-border bg-surface-2 px-2 text-xs"
                  />
                )}
                {many && (
                  <span className="ml-auto flex gap-0.5">
                    <button
                      type="button"
                      className="rounded p-1 text-muted hover:bg-surface-2 disabled:opacity-30"
                      aria-label={t('format.up')}
                      disabled={i === 0}
                      onClick={() => movePart(i, -1)}
                    >
                      <ArrowUp size={13} />
                    </button>
                    <button
                      type="button"
                      className="rounded p-1 text-muted hover:bg-surface-2 disabled:opacity-30"
                      aria-label={t('format.down')}
                      disabled={i === draft.parts.length - 1}
                      onClick={() => movePart(i, 1)}
                    >
                      <ArrowDown size={13} />
                    </button>
                    <button
                      type="button"
                      className="rounded p-1 text-danger hover:bg-danger/10 disabled:opacity-30"
                      aria-label={t('format.remove')}
                      disabled={draft.parts.length <= info.min_parts}
                      onClick={() =>
                        setDraft((d) => ({ ...d, parts: d.parts.filter((_, j) => j !== i) }))
                      }
                    >
                      <Trash2 size={13} />
                    </button>
                  </span>
                )}
              </li>
            ))}
          </ol>
          {many && draft.parts.length < info.max_parts && (
            <Button
              size="sm"
              variant="secondary"
              onClick={() =>
                setDraft((d) => ({
                  ...d,
                  parts: fitParts(d.parts, { ...info, min_parts: d.parts.length + 1 }),
                }))
              }
            >
              <Plus size={13} aria-hidden /> {t('format.addPart')}
            </Button>
          )}
          {info.payoff && (
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <span>{t('format.payoff')}</span>
              <TimeInput
                label={t('format.payoff')}
                value={
                  draft.payoff ??
                  (draft.parts[0]
                    ? draft.parts[0].start + (draft.parts[0].end - draft.parts[0].start) * 0.65
                    : 0)
                }
                onChange={(v) => setDraft((d) => ({ ...d, payoff: v }))}
              />
              <span className="text-xs text-muted">
                {draft.payoff == null ? t('format.payoffAuto') : t('format.payoffHelp')}
              </span>
            </div>
          )}
          {draft.format === 'chat' && <p className="text-xs text-muted">{t('format.chatHelp')}</p>}
        </section>
      )}

      {draft.format === 'callback' && callbacks.length > 0 && (
        <section className="space-y-1.5">
          <h3 className="text-sm font-medium">{t('format.callbacks')}</h3>
          <ul className="space-y-1.5">
            {callbacks.map((c, i) => (
              <li key={i} className="rounded-lg border border-border p-2 text-xs">
                <p>
                  <span className="text-muted tabular-nums">{formatClock(c.setup[0])}</span> “
                  {c.setup_text}”
                </p>
                <p>
                  <span className="text-muted tabular-nums">{formatClock(c.payoff[0])}</span> “
                  {c.payoff_text}”
                </p>
                <div className="mt-1 flex items-center gap-2">
                  <span className="text-muted">
                    {t('format.gap', { gap: formatClock(c.gap_s) })}
                  </span>
                  <Button
                    size="sm"
                    variant="secondary"
                    className="ml-auto"
                    onClick={() =>
                      setDraft((d) => ({
                        ...d,
                        parts: [
                          { start: c.setup[0], end: c.setup[1], label: '' },
                          { start: c.payoff[0], end: c.payoff[1], label: '' },
                        ],
                      }))
                    }
                  >
                    {t('format.use')}
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {many && draft.format !== 'callback' && moments.length > 0 && info && (
        <section className="space-y-1.5">
          <h3 className="text-sm font-medium">{t('format.moments')}</h3>
          <ul className="max-h-56 space-y-1 overflow-y-auto">
            {moments.map((m) => (
              <li
                key={m.short_id}
                className="flex items-center gap-2 rounded-md px-2 py-1 text-xs hover:bg-surface-2"
              >
                <span className="text-muted tabular-nums">
                  {formatClock(m.start)}–{formatClock(m.end)}
                </span>
                <span className="min-w-0 flex-1 truncate">{m.title}</span>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={draft.parts.length >= info.max_parts}
                  onClick={() =>
                    setDraft((d) => ({
                      ...d,
                      parts: [...d.parts, { start: m.start, end: m.end, label: '' }],
                    }))
                  }
                >
                  <Plus size={12} aria-hidden /> {t('format.addAsPart')}
                </Button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {(save.error ?? render.error) && (
        <p className="text-sm text-danger">{(save.error ?? render.error)!.message}</p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button onClick={submit} disabled={!changed || busy}>
          <Clapperboard size={14} aria-hidden />
          {short.active ? t('format.saveRender') : t('format.save')}
        </Button>
        {changed && (
          <Button variant="ghost" onClick={() => setDraft(saved)} disabled={busy}>
            <RotateCcw size={14} aria-hidden /> {t('studio.undo')}
          </Button>
        )}
      </div>
    </div>
  )
}
