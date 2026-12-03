import {
  Bot,
  CheckCircle2,
  Clock,
  Loader2,
  Scissors,
  Swords,
  Wand2,
  X,
  XCircle,
} from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { Badge, Button, Card, CardHeader, PageHeader, Skeleton } from '@/components/ui'
import { segmented } from '@/components/styles'
import { TemplatePicker } from '@/features/studio/TemplatePicker'
import { CanvasPicker } from '@/features/studio/CanvasPicker'
import { limitsOf, type CanvasValue } from '@/features/studio/canvas'
import type { ContentType, PickMode, TemplateChoice } from '@/lib/api/client'
import { ContentTypePicker } from '@/features/sources/ContentTypePicker'
import { useAIStatus, useClearRuns, useCreateRun, useRenderOptions, useRuns } from '@/lib/runs'
import { useSources } from '@/lib/sources'
import { cn, formatClock } from '@/lib/utils'

const MODES: PickMode[] = ['smart', 'deep', 'custom']
const LENGTHS = ['short', 'medium', 'long'] as const
type Length = (typeof LENGTHS)[number]
const MAX_SHORTS = 50

function AIStatusLine() {
  const ai = useAIStatus()
  if (!ai.data) return null
  const Icon = ai.data.ok ? CheckCircle2 : XCircle
  return (
    <p className={cn('flex items-center gap-2 text-xs', ai.data.ok ? 'text-ok' : 'text-warn')}>
      <Icon size={14} aria-hidden />
      {ai.data.detail}
    </p>
  )
}

export function Create() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const sources = useSources()
  const runs = useRuns()
  const create = useCreateRun()
  const clearRuns = useClearRuns()
  const [confirmClear, setConfirmClear] = useState(false)
  const busyRun = (s: string) => s === 'queued' || s === 'running'
  const ready = (sources.data?.items ?? []).filter((s) => s.status === 'ready')
  const [picked, setPicked] = useState<string[]>([])
  const [n, setN] = useState(5)
  const [mode, setMode] = useState<PickMode>('smart')
  const [topic, setTopic] = useState('')
  const [length, setLength] = useState<Length>('short')
  const [template, setTemplate] = useState<TemplateChoice>('auto')
  const [autoRender, setAutoRender] = useState(true)
  const [canvas, setCanvas] = useState<CanvasValue>({ preset: '9:16', w: 1080, h: 1920 })
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const opts = useRenderOptions()

  // what the chosen sources are; changing it here is remembered on them
  const [contentSet, setContentSet] = useState<ContentType | null>(null)
  const chosen = ready.filter((s) => picked.includes(s.id))
  const content: ContentType =
    contentSet ??
    (chosen.length > 0 && chosen.every((s) => s.content_type === 'podcast') ? 'podcast' : 'gaming')
  const setContent = (c: ContentType) => {
    setContentSet(c)
    // a template of the other kind does not fit: back to automatic
    if (template !== 'auto' && template.startsWith('pod_') !== (c === 'podcast'))
      setTemplate('auto')
  }

  const toggle = (id: string) =>
    setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]))

  const custom = mode === 'custom'
  const submit = (e: FormEvent) => {
    e.preventDefault()
    create.mutate(
      {
        source_ids: picked,
        n,
        pick_mode: mode,
        topic: topic.trim() || null,
        length,
        render: autoRender ? { template, aspects: [], canvas } : null,
        start: custom ? from.trim() || null : null,
        end: custom ? to.trim() || null : null,
        content_type: content,
      },
      { onSuccess: (run) => navigate(`/runs/${run.id}`) },
    )
  }

  return (
    <div className="mx-auto w-full max-w-6xl px-5 pt-8 sm:px-8 lg:px-10 pb-16">
      <PageHeader title={t('create.title')} subtitle={t('create.subtitle')} />
      <form onSubmit={submit} className="grid gap-6">
        <Card>
          <CardHeader
            title={t('create.sources', { n: picked.length })}
            action={
              ready.length > 0 && (
                <button
                  type="button"
                  className="rounded text-xs font-medium text-accent hover:underline"
                  onClick={() => setPicked(picked.length ? [] : ready.map((s) => s.id))}
                >
                  {picked.length ? t('create.none') : t('create.all')}
                </button>
              )
            }
          />
          {sources.isLoading ? (
            <ul className="divide-y divide-border" aria-busy="true">
              {Array.from({ length: 3 }, (_, i) => (
                <li key={i} className="flex items-center gap-3 px-5 py-3.5">
                  <Skeleton className="size-4" />
                  <Skeleton className="h-4 flex-1" />
                  <Skeleton className="h-3 w-24" />
                </li>
              ))}
            </ul>
          ) : ready.length === 0 ? (
            <p className="px-5 py-6 text-sm text-muted">
              {t('create.noSources')}{' '}
              <Link to="/sources" className="text-accent hover:underline">
                {t('nav.sources')}
              </Link>
            </p>
          ) : (
            <ul className="divide-y divide-border">
              {ready.map((s) => (
                <li key={s.id}>
                  <label className="flex cursor-pointer items-center gap-3 px-5 py-3 text-sm transition-colors hover:bg-surface-2/60">
                    <input
                      type="checkbox"
                      checked={picked.includes(s.id)}
                      onChange={() => toggle(s.id)}
                      className="size-4 accent-accent"
                    />
                    <span className="min-w-0 flex-1 truncate">{s.title ?? s.url}</span>
                    {s.content_type === 'podcast' && <Badge>{t('content.badge')}</Badge>}
                    <span className="shrink-0 text-xs text-muted tabular-nums">
                      {[s.channel_name, formatClock(s.duration_s)].filter(Boolean).join(' · ')}
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card className="space-y-5 p-5">
          <ContentTypePicker value={content} onChange={setContent} />
          <div>
            <p className="mb-2 text-sm font-medium">{t('create.mode')}</p>
            <div className="grid gap-2 sm:grid-cols-3" role="radiogroup">
              {MODES.map((m) => (
                <button
                  type="button"
                  role="radio"
                  aria-checked={mode === m}
                  key={m}
                  onClick={() => setMode(m)}
                  className={cn(
                    'rounded-lg border p-3.5 text-left text-sm transition-colors',
                    mode === m
                      ? 'border-accent bg-accent/5 ring-1 ring-accent/40'
                      : 'border-border hover:border-border-strong hover:bg-surface-2/50',
                  )}
                >
                  <span className="flex items-center gap-2 font-medium">
                    {m === 'custom' ? (
                      <Scissors size={14} aria-hidden />
                    ) : m === 'deep' ? (
                      <Swords size={14} aria-hidden />
                    ) : (
                      <Bot size={14} aria-hidden />
                    )}
                    {t(`create.modes.${m}.name`)}
                  </span>
                  <span className="mt-1 block text-xs text-muted">
                    {t(`create.modes.${m}.help`)}
                  </span>
                </button>
              ))}
            </div>
            {mode === 'smart' && (
              <div className="mt-2">
                <AIStatusLine />
              </div>
            )}
          </div>
          <div className="flex flex-wrap gap-6">
            {!custom && (
              <label className="text-sm">
                <span className="mb-1 block font-medium">{t('create.count')}</span>
                <input
                  type="number"
                  min={1}
                  max={MAX_SHORTS}
                  value={n}
                  onChange={(e) =>
                    setN(Math.max(1, Math.min(MAX_SHORTS, Number(e.target.value) || 1)))
                  }
                  className="field h-9 w-24 px-3"
                />
              </label>
            )}
            {mode === 'smart' && (
              <div className="text-sm">
                <span className="mb-1 block font-medium">{t('create.length')}</span>
                <div role="radiogroup" aria-label={t('create.length')} className={segmented.group}>
                  {LENGTHS.map((l) => (
                    <button
                      key={l}
                      type="button"
                      role="radio"
                      aria-checked={length === l}
                      onClick={() => setLength(l)}
                      className={cn(segmented.item(length === l), 'h-8 px-3 text-sm')}
                    >
                      {t(`create.lengths.${l}.name`)}
                    </button>
                  ))}
                </div>
                <span className="mt-1 block text-xs text-muted">
                  {t(`create.lengths.${length}.help`)}
                </span>
              </div>
            )}
            {!custom && (
              <label className="min-w-60 flex-1 text-sm">
                <span className="mb-1 block font-medium">{t('create.topic')}</span>
                <input
                  value={topic}
                  onChange={(e) => setTopic(e.target.value)}
                  placeholder={t('create.topicPh')}
                  maxLength={200}
                  className="field h-9 w-full px-3"
                />
              </label>
            )}
          </div>
          {custom && (
            <fieldset className="text-sm">
              <legend className="mb-1 flex items-center gap-2 font-medium">
                <Clock size={14} aria-hidden /> {t('create.range')}
              </legend>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  aria-label={t('create.rangeFrom')}
                  placeholder={t('create.rangeFromPh')}
                  inputMode="numeric"
                  value={from}
                  onChange={(e) => setFrom(e.target.value)}
                  className="field h-9 w-28 px-3"
                />
                <span className="text-muted">–</span>
                <input
                  aria-label={t('create.rangeTo')}
                  placeholder={t('create.rangeToPh')}
                  inputMode="numeric"
                  value={to}
                  onChange={(e) => setTo(e.target.value)}
                  className="field h-9 w-28 px-3"
                />
              </div>
              <span className="mt-1 block text-xs text-muted">{t('create.rangeHelp')}</span>
            </fieldset>
          )}
          <div className="space-y-3 border-t border-border pt-5">
            <label className="flex items-center gap-3 text-sm font-medium">
              <input
                type="checkbox"
                checked={autoRender}
                onChange={(e) => setAutoRender(e.target.checked)}
                className="size-4 accent-accent"
              />
              <Wand2 size={15} className="text-accent" aria-hidden />
              {t('create.autoRender')}
            </label>
            {autoRender && opts.data && (
              <>
                <p className="text-xs text-muted">{t('create.templateHelp')}</p>
                <TemplatePicker
                  value={template}
                  onChange={setTemplate}
                  templates={opts.data.templates}
                  withAuto
                  kind={content}
                />
                <div className="pt-2">
                  <p className="mb-1 text-sm font-medium">{t('canvas.label')}</p>
                  <p className="mb-2 text-xs text-muted">{t('create.canvasHelp')}</p>
                  <CanvasPicker
                    value={canvas}
                    onChange={setCanvas}
                    presets={opts.data.canvases ?? []}
                    limits={limitsOf(opts.data.canvas_limits)}
                    compact
                  />
                </div>
              </>
            )}
          </div>
          {create.error && (
            <p role="alert" className="text-sm text-danger">
              {create.error.message}
            </p>
          )}
          <Button
            type="submit"
            className="w-full sm:w-auto"
            disabled={!picked.length || create.isPending || (custom && !(from.trim() && to.trim()))}
          >
            {create.isPending && <Loader2 size={14} className="animate-spin" aria-hidden />}
            {custom
              ? t('create.startCustom', { count: picked.length })
              : mode === 'deep'
                ? t('create.startDeep', { n })
                : autoRender
                  ? t('create.startRender', { n })
                  : t('create.start', { n })}
          </Button>
        </Card>
      </form>

      {(runs.data?.length ?? 0) > 0 && (
        <Card className="mt-6">
          <CardHeader
            title={t('create.recent')}
            action={
              confirmClear ? (
                <span className="flex items-center gap-2 text-xs">
                  {t('create.clearConfirm')}
                  <Button
                    size="sm"
                    variant="danger"
                    disabled={clearRuns.isPending}
                    onClick={() =>
                      clearRuns.mutate(null, { onSuccess: () => setConfirmClear(false) })
                    }
                  >
                    {t('create.clearYes')}
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setConfirmClear(false)}>
                    {t('create.clearNo')}
                  </Button>
                </span>
              ) : (
                <Button size="sm" variant="ghost" onClick={() => setConfirmClear(true)}>
                  {t('create.clear')}
                </Button>
              )
            }
          />
          <ul className="divide-y divide-border text-sm">
            {runs.data!.map((r) => (
              <li key={r.id} className="flex items-center">
                <Link
                  to={`/runs/${r.id}`}
                  className="flex min-w-0 flex-1 items-center gap-3 py-3 pl-5 transition-colors hover:bg-surface-2/60"
                >
                  <span className="flex-1">
                    {t('create.runLine', {
                      n: Number(r.params.n),
                      mode: t(`create.modes.${String(r.params.pick_mode)}.name`),
                    })}
                  </span>
                  <span className="text-xs text-muted tabular-nums">
                    {new Date(r.created_at).toLocaleString()}
                  </span>
                  <Badge
                    tone={
                      r.status === 'succeeded' ? 'ok' : r.status === 'failed' ? 'danger' : 'accent'
                    }
                  >
                    {t(`runs.status.${r.status}`)}
                  </Badge>
                </Link>
                <button
                  type="button"
                  className="mx-3 flex size-8 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface-2 hover:text-danger disabled:opacity-40"
                  aria-label={t('create.removeRun')}
                  title={busyRun(r.status) ? t('create.removeBusy') : t('create.removeRun')}
                  disabled={busyRun(r.status) || clearRuns.isPending}
                  onClick={() => clearRuns.mutate(r.id)}
                >
                  <X size={14} aria-hidden />
                </button>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  )
}
