import {
  AlertTriangle,
  CalendarClock,
  ChevronLeft,
  ChevronRight,
  Download,
  Loader2,
  Send,
  Sparkles,
  X,
} from 'lucide-react'
import { useState, type DragEvent, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, Card, CardHeader } from '@/components/ui'
import { ShortThumb } from '@/features/shorts/ShortTile'
import type { ShortPick } from '@/lib/api/client'
import {
  POST_PLATFORMS,
  addDays,
  byDay,
  csvUrl,
  dayKey,
  needsApproval,
  onDay,
  toLocalInput,
  useAutoPlan,
  useCancelPost,
  useMovePost,
  usePlanPost,
  useSchedule,
  userTimezone,
  weekStart,
  type PostPlatform,
  type ScheduleEntry,
} from '@/lib/schedule'
import { useNow } from '@/lib/useNow'
import { cn } from '@/lib/utils'
import { PostHelper } from '@/features/schedule/PostHelper'
import { SendPanel, SendState } from '@/features/schedule/SendPanel'
import type { Tone } from '@/components/ui'
import { PageHeader } from './Dashboard'

const input = 'h-8 rounded-md border border-border bg-surface-2 px-2 text-xs'
const DRAG = 'application/x-cutify'
const STATE_TONE: Partial<Record<ScheduleEntry['status'], Tone>> = {
  approved: 'info',
  sending: 'info',
  sent: 'ok',
  failed: 'danger',
}
const DEFAULT_HOUR = 18 // a dropped Short goes out at 18:00 that day

const timeOf = (d: Date) => d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })

export function Schedule() {
  const { t, i18n } = useTranslation()
  const [start, setStart] = useState(() => weekStart(new Date()))
  const end = addDays(start, 7)
  const view = useSchedule(start, end)
  const plan = usePlanPost()
  const move = useMovePost()
  const days = Array.from({ length: 7 }, (_, i) => addDays(start, i))
  const grouped = byDay(view.data?.entries ?? [])
  const now = useNow(60_000)
  const today = dayKey(new Date(now))
  const ready = view.data?.unscheduled ?? []
  const range = `${start.toLocaleDateString(i18n.language, { day: 'numeric', month: 'short' })} – ${addDays(end, -1).toLocaleDateString(i18n.language, { day: 'numeric', month: 'short', year: 'numeric' })}`

  const drop = (day: Date) => (e: DragEvent) => {
    e.preventDefault()
    const [kind, id, at] = e.dataTransfer.getData(DRAG).split('|')
    if (kind === 'entry' && id && at) move.mutate({ id, at: onDay(day, new Date(at)) })
    if (kind === 'short' && id) {
      const when = new Date(day)
      when.setHours(DEFAULT_HOUR, 0, 0, 0)
      plan.mutate({ short_id: id, at: when })
    }
  }

  return (
    <div className="mx-auto max-w-7xl px-4 py-8 sm:px-8">
      <PageHeader title={t('schedule.title')} subtitle={t('schedule.subtitle')} />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Button
          variant="secondary"
          size="sm"
          aria-label={t('schedule.prev')}
          onClick={() => setStart(addDays(start, -7))}
        >
          <ChevronLeft size={14} aria-hidden />
        </Button>
        <Button variant="secondary" size="sm" onClick={() => setStart(weekStart(new Date()))}>
          {t('schedule.thisWeek')}
        </Button>
        <Button
          variant="secondary"
          size="sm"
          aria-label={t('schedule.next')}
          onClick={() => setStart(addDays(start, 7))}
        >
          <ChevronRight size={14} aria-hidden />
        </Button>
        <span className="ml-1 text-sm font-medium tabular-nums">{range}</span>
        {view.isFetching && <Loader2 size={14} className="animate-spin text-muted" aria-hidden />}
        <span className="ml-auto text-xs text-muted">
          {t('schedule.timezone', { tz: userTimezone() })}
        </span>
        <a
          href={csvUrl(start, end)}
          download
          className="inline-flex h-8 items-center gap-2 rounded-lg border border-border px-3 text-xs font-medium hover:bg-surface-2"
        >
          <Download size={14} aria-hidden />
          {t('schedule.csv')}
        </a>
      </div>

      <div className="grid items-start gap-6 xl:grid-cols-[1fr_20rem]">
        <ol className="grid gap-2 sm:grid-cols-2 lg:grid-cols-7" aria-label={t('schedule.week')}>
          {days.map((d) => {
            const k = dayKey(d)
            const items = grouped.get(k) ?? []
            const past = k < today
            return (
              <li
                key={k}
                onDragOver={(e) => !past && e.preventDefault()}
                onDrop={drop(d)}
                className={cn(
                  'flex min-h-40 min-w-0 flex-col gap-2 rounded-xl border border-border bg-surface p-2',
                  k === today && 'border-accent/60',
                  past && 'opacity-60',
                )}
              >
                <div className="flex items-baseline justify-between px-1">
                  <span className="text-xs font-semibold">
                    {d.toLocaleDateString(i18n.language, { weekday: 'short' })}
                  </span>
                  <span
                    className={cn('text-xs tabular-nums text-muted', k === today && 'text-accent')}
                  >
                    {d.toLocaleDateString(i18n.language, { day: 'numeric', month: 'short' })}
                  </span>
                </div>
                {items.map((e) => (
                  <EntryCard key={e.id} entry={e} />
                ))}
                {!items.length && !past && (
                  <p className="m-auto px-1 text-center text-[11px] text-muted">
                    {t('schedule.dropHere')}
                  </p>
                )}
              </li>
            )
          })}
        </ol>

        <div className="space-y-6">
          <ReadyList shorts={ready} />
          <AutoPlan shorts={ready} />
        </div>
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ one post
function EntryCard({ entry }: { entry: ScheduleEntry }) {
  const { t } = useTranslation()
  const move = useMovePost()
  const cancel = useCancelPost()
  const [open, setOpen] = useState(false)
  const [sending, setSending] = useState(false)
  const at = new Date(entry.scheduled_at_utc)
  const [when, setWhen] = useState(toLocalInput(at))
  const [caption, setCaption] = useState(entry.caption_text ?? '')
  const short = entry.short
  const waiting = needsApproval(entry)
  const title = short?.title || short?.hook || t('schedule.untitled')
  // planned or failed: can still be moved, edited, removed and sent
  const editable = entry.status === 'planned' || entry.status === 'failed'

  const save = (e: FormEvent) => {
    e.preventDefault()
    move.mutate({ id: entry.id, at: new Date(when), caption }, { onSuccess: () => setOpen(false) })
  }

  const edit = () => {
    // start from the entry as it is now (a drag may have moved it)
    setWhen(toLocalInput(at))
    setCaption(entry.caption_text ?? '')
    setSending(false)
    setOpen(true)
  }

  return (
    <div
      draggable={!open && editable}
      onDragStart={(e) => e.dataTransfer.setData(DRAG, `entry|${entry.id}|${at.toISOString()}`)}
      className="rounded-lg border border-border bg-surface-2 text-xs"
    >
      <button
        type="button"
        onClick={edit}
        aria-haspopup="dialog"
        aria-label={`${timeOf(at)} · ${title} · ${t(`schedule.platform.${entry.platform}`)}`}
        className="flex w-full cursor-grab gap-2 p-1.5 text-left active:cursor-grabbing"
      >
        <span className="min-w-0 flex-1 space-y-1">
          <span className="block font-semibold tabular-nums">{timeOf(at)}</span>
          <span className="line-clamp-3 block leading-snug break-words">{title}</span>
          <span className="flex flex-wrap gap-1">
            <Badge tone="info">{t(`schedule.platform.${entry.platform}`)}</Badge>
            {entry.status !== 'planned' && (
              <Badge tone={STATE_TONE[entry.status] ?? 'neutral'}>
                {t(`schedule.state.${entry.status}`)}
              </Badge>
            )}
            {waiting && (
              <Badge tone="warn">
                <AlertTriangle size={11} className="mr-1" aria-hidden />
                {t('schedule.needsApproval')}
              </Badge>
            )}
          </span>
        </span>
      </button>
      {open && (
        <div
          className="fixed inset-0 z-40 flex items-center justify-center bg-black/50 p-4 backdrop-blur-[2px]"
          onMouseDown={(e) => e.target === e.currentTarget && setOpen(false)}
          onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label={title}
            className="w-full max-w-md space-y-3 rounded-2xl border border-border bg-surface p-4 text-xs shadow-2xl"
          >
            <div className="flex items-start gap-3">
              {short && <ShortThumb short={short} className="w-12 shrink-0 rounded" />}
              <div className="min-w-0 flex-1 space-y-1">
                <p className="text-sm font-semibold">{title}</p>
                <Badge tone="info">{t(`schedule.platform.${entry.platform}`)}</Badge>
              </div>
              <button
                type="button"
                onClick={() => setOpen(false)}
                aria-label={t('schedule.close')}
                className="rounded-md p-1 text-muted hover:bg-surface-2"
              >
                <X size={14} aria-hidden />
              </button>
            </div>
            <SendState entry={entry} />
            {sending && entry.platform === 'youtube' ? (
              <SendPanel entry={entry} onBack={() => setSending(false)} />
            ) : sending ? (
              <PostHelper entry={entry} onBack={() => setSending(false)} />
            ) : editable ? (
              <form onSubmit={save} className="space-y-3">
                <label className="block space-y-1">
                  <span className="text-muted">{t('schedule.when')}</span>
                  <input
                    type="datetime-local"
                    value={when}
                    onChange={(e) => setWhen(e.target.value)}
                    className={cn(input, 'w-full')}
                  />
                </label>
                <label className="block space-y-1">
                  <span className="text-muted">{t('schedule.caption')}</span>
                  <textarea
                    value={caption}
                    onChange={(e) => setCaption(e.target.value)}
                    rows={4}
                    maxLength={5000}
                    className="w-full rounded-md border border-border bg-surface p-2 text-xs"
                  />
                </label>
                {waiting && <p className="text-warn">{t('schedule.needsApprovalHelp')}</p>}
                <div className="flex flex-wrap gap-1.5">
                  <Button size="sm" type="submit" disabled={move.isPending || !when}>
                    {t('runs.save')}
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    type="button"
                    onClick={() => setSending(true)}
                  >
                    <Send size={13} aria-hidden />
                    {entry.platform !== 'youtube'
                      ? t('schedule.helper.button')
                      : entry.status === 'failed'
                        ? t('schedule.send.retry')
                        : t('schedule.send.button')}
                  </Button>
                  {short && (
                    <Link
                      to={`/shorts/${short.id}`}
                      className="inline-flex h-8 items-center rounded-lg px-2 font-medium hover:bg-surface"
                    >
                      {t('schedule.open')}
                    </Link>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    type="button"
                    disabled={cancel.isPending}
                    onClick={() => cancel.mutate(entry.id)}
                    className="ml-auto text-danger"
                  >
                    <X size={13} aria-hidden />
                    {t('schedule.remove')}
                  </Button>
                </div>
              </form>
            ) : (
              short && (
                <Link
                  to={`/shorts/${short.id}`}
                  className="inline-flex h-8 items-center rounded-lg font-medium text-accent hover:underline"
                >
                  {t('schedule.open')}
                </Link>
              )
            )}
          </div>
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------ approved, not planned
function tomorrowAt(hour: number) {
  const d = addDays(new Date(), 1)
  d.setHours(hour, 0, 0, 0)
  return d
}

function ReadyList({ shorts }: { shorts: ShortPick[] }) {
  const { t } = useTranslation()
  return (
    <Card>
      <CardHeader title={t('schedule.ready', { n: shorts.length })} />
      <div className="space-y-2 p-3">
        {!shorts.length && <p className="p-2 text-xs text-muted">{t('schedule.readyEmpty')}</p>}
        {shorts.length > 0 && <p className="px-1 text-xs text-muted">{t('schedule.readyHelp')}</p>}
        {shorts.map((s) => (
          <ReadyRow key={s.id} short={s} />
        ))}
      </div>
    </Card>
  )
}

function ReadyRow({ short }: { short: ShortPick }) {
  const { t } = useTranslation()
  const plan = usePlanPost()
  const [when, setWhen] = useState(() => toLocalInput(tomorrowAt(DEFAULT_HOUR)))
  const [platform, setPlatform] = useState<PostPlatform>('youtube')
  return (
    <div
      draggable
      onDragStart={(e) => e.dataTransfer.setData(DRAG, `short|${short.id}`)}
      className="flex cursor-grab gap-2 rounded-lg border border-border p-2 active:cursor-grabbing"
    >
      <ShortThumb short={short} className="w-10 shrink-0 rounded" />
      <div className="min-w-0 flex-1 space-y-1.5">
        <p className="line-clamp-2 text-xs font-medium">
          {short.title || short.hook || t('schedule.untitled')}
        </p>
        <input
          type="datetime-local"
          aria-label={t('schedule.when')}
          value={when}
          onChange={(e) => setWhen(e.target.value)}
          className={cn(input, 'w-full')}
        />
        <div className="flex gap-1">
          <select
            aria-label={t('schedule.platformLabel')}
            value={platform}
            onChange={(e) => setPlatform(e.target.value as PostPlatform)}
            className={cn(input, 'min-w-0 flex-1')}
          >
            {POST_PLATFORMS.map((p) => (
              <option key={p} value={p}>
                {t(`schedule.platform.${p}`)}
              </option>
            ))}
          </select>
          <Button
            size="sm"
            disabled={plan.isPending || !when}
            onClick={() => plan.mutate({ short_id: short.id, at: new Date(when), platform })}
          >
            <CalendarClock size={13} aria-hidden />
            {t('schedule.add')}
          </Button>
        </div>
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ auto-plan
const WEEKDAYS = [0, 1, 2, 3, 4, 5, 6] // Monday first, like the calendar

function AutoPlan({ shorts }: { shorts: ShortPick[] }) {
  const count = shorts.length
  const titles = new Map(shorts.map((s) => [s.id, s.title || s.hook || '']))
  const { t, i18n } = useTranslation()
  const auto = useAutoPlan()
  const [startDay, setStartDay] = useState(() => dayKey(addDays(new Date(), 1)))
  const [perDay, setPerDay] = useState(2)
  const [first, setFirst] = useState('12:00')
  const [last, setLast] = useState('20:00')
  const [weekdays, setWeekdays] = useState(WEEKDAYS)
  const [platform, setPlatform] = useState<PostPlatform>('youtube')
  const body = (dry_run: boolean) => ({
    start: startDay,
    per_day: perDay,
    first,
    last,
    weekdays,
    platform,
    timezone: userTimezone(),
    dry_run,
  })
  const preview = auto.data && !auto.data.created?.length ? auto.data.slots : null
  const monday = weekStart(new Date(2026, 0, 5)) // any Monday: only the weekday names

  return (
    <Card>
      <CardHeader title={t('schedule.auto.title')} />
      <form
        className="space-y-3 p-4 text-xs"
        onSubmit={(e) => {
          e.preventDefault()
          auto.mutate(body(true))
        }}
      >
        <p className="text-muted">{t('schedule.auto.help')}</p>
        <div className="grid grid-cols-2 gap-2">
          <label className="space-y-1">
            <span className="text-muted">{t('schedule.auto.start')}</span>
            <input
              type="date"
              value={startDay}
              onChange={(e) => setStartDay(e.target.value)}
              className={cn(input, 'w-full')}
            />
          </label>
          <label className="space-y-1">
            <span className="text-muted">{t('schedule.auto.perDay')}</span>
            <input
              type="number"
              min={1}
              max={12}
              value={perDay}
              onChange={(e) => setPerDay(Math.max(1, Math.min(12, Number(e.target.value) || 1)))}
              className={cn(input, 'w-full')}
            />
          </label>
          <label className="space-y-1">
            <span className="text-muted">{t('schedule.auto.first')}</span>
            <input
              type="time"
              value={first}
              onChange={(e) => setFirst(e.target.value)}
              className={cn(input, 'w-full')}
            />
          </label>
          <label className="space-y-1">
            <span className="text-muted">{t('schedule.auto.last')}</span>
            <input
              type="time"
              value={last}
              onChange={(e) => setLast(e.target.value)}
              className={cn(input, 'w-full')}
            />
          </label>
        </div>
        <fieldset className="space-y-1">
          <legend className="text-muted">{t('schedule.auto.days')}</legend>
          <div className="flex flex-wrap gap-1">
            {WEEKDAYS.map((w) => {
              const on = weekdays.includes(w)
              return (
                <button
                  key={w}
                  type="button"
                  aria-pressed={on}
                  onClick={() =>
                    setWeekdays(on ? weekdays.filter((x) => x !== w) : [...weekdays, w].sort())
                  }
                  className={cn(
                    'h-7 rounded-md border px-2',
                    on ? 'border-accent bg-accent/15 text-accent' : 'border-border text-muted',
                  )}
                >
                  {addDays(monday, w).toLocaleDateString(i18n.language, { weekday: 'short' })}
                </button>
              )
            })}
          </div>
        </fieldset>
        <label className="flex items-center gap-2">
          <span className="text-muted">{t('schedule.platformLabel')}</span>
          <select
            value={platform}
            onChange={(e) => setPlatform(e.target.value as PostPlatform)}
            className={input}
          >
            {POST_PLATFORMS.map((p) => (
              <option key={p} value={p}>
                {t(`schedule.platform.${p}`)}
              </option>
            ))}
          </select>
        </label>
        {auto.error && <p className="text-danger">{auto.error.message}</p>}
        <Button
          type="submit"
          size="sm"
          variant="secondary"
          disabled={auto.isPending || !count || !weekdays.length}
        >
          <Sparkles size={13} aria-hidden />
          {t('schedule.auto.preview', { n: count })}
        </Button>

        {preview && (
          <div className="space-y-2 rounded-lg border border-border p-2">
            {preview.length === 0 ? (
              <p className="text-muted">{t('schedule.auto.nothing')}</p>
            ) : (
              <ol className="space-y-1">
                {preview.map((s) => (
                  <li key={s.short_id} className="flex justify-between gap-2 tabular-nums">
                    <span className="truncate">
                      {titles.get(s.short_id) || t('schedule.untitled')}
                    </span>
                    <span>
                      {new Date(s.at).toLocaleString(i18n.language, {
                        weekday: 'short',
                        day: 'numeric',
                        month: 'short',
                        hour: '2-digit',
                        minute: '2-digit',
                      })}
                    </span>
                  </li>
                ))}
              </ol>
            )}
            {preview.length > 0 && (
              <Button
                type="button"
                size="sm"
                disabled={auto.isPending}
                onClick={() => auto.mutate(body(false))}
              >
                {t('schedule.auto.confirm', { n: preview.length })}
              </Button>
            )}
          </div>
        )}
        {(auto.data?.created?.length ?? 0) > 0 && (
          <p className="text-ok">
            {t('schedule.auto.done', { n: auto.data?.created?.length ?? 0 })}
          </p>
        )}
      </form>
    </Card>
  )
}
