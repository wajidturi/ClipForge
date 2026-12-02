import { Eye, Loader2, Play, Save } from 'lucide-react'
import { useState, type FormEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, Card, CardHeader, Progress } from '@/components/ui'
import {
  useAutopilot,
  useAutopilotPreview,
  useRunAutopilot,
  useSaveAutopilot,
  type Autopilot,
  type AutopilotParams,
} from '@/lib/autopilot'
import { useJob } from '@/lib/jobs'
import { addDays, userTimezone, weekStart } from '@/lib/schedule'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'

const input = 'h-9 w-full rounded-lg border border-border bg-surface-2 px-3 text-sm'
const WEEKDAYS = [0, 1, 2, 3, 4, 5, 6] // Monday first
const MODES = ['smart', 'deep', 'free'] as const
const LENGTHS = ['short', 'medium', 'long'] as const
const MONDAY = weekStart(new Date(2026, 0, 5)) // any Monday: only the weekday names

type Form = {
  enabled: boolean
  days: number[]
  time_local: string
  params: AutopilotParams
}

const formOf = (a: Autopilot): Form => ({
  enabled: a.enabled,
  days: a.days,
  time_local: a.time_local,
  params: a.params,
})

/** Settings › Autopilot: Shorts from the creators' new videos on chosen days. */
export function AutopilotCard() {
  const ap = useAutopilot()
  if (!ap.data) return null
  // saved settings reset the form (a save moves the next run)
  return <AutopilotForm key={ap.data.next_run_at ?? 'off'} data={ap.data} />
}

function AutopilotForm({ data }: { data: Autopilot }) {
  const { t, i18n } = useTranslation()
  const save = useSaveAutopilot()
  const preview = useAutopilotPreview()
  const run = useRunAutopilot()
  const [form, setForm] = useState<Form>(() => formOf(data))
  const tz = userTimezone()
  const dirty =
    JSON.stringify(form) !== JSON.stringify(formOf(data)) || (data.enabled && data.timezone !== tz)
  const setParam = <K extends keyof AutopilotParams>(k: K, v: AutopilotParams[K]) =>
    setForm((f) => ({ ...f, params: { ...f.params, [k]: v } }))
  const num = (k: 'per_creator' | 'max_videos' | 'n', max: number) => (
    <input
      type="number"
      min={1}
      max={max}
      value={form.params[k]}
      onChange={(e) => setParam(k, Math.max(1, Math.min(max, Number(e.target.value) || 1)))}
      className={input}
    />
  )
  const when = (iso: string) =>
    new Date(iso).toLocaleString(i18n.language, {
      weekday: 'short',
      day: 'numeric',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
    })

  const submit = (e: FormEvent) => {
    e.preventDefault()
    save.mutate({ ...form, timezone: tz }, { onSuccess: () => toast.ok(t('autopilot.saved')) })
  }

  const badge = data.phase ? (
    <Badge tone="info">{t('autopilot.status.busy')}</Badge>
  ) : data.enabled ? (
    <Badge tone="ok">{t('autopilot.status.on')}</Badge>
  ) : (
    <Badge>{t('autopilot.status.off')}</Badge>
  )

  return (
    <Card id="autopilot">
      <CardHeader title={t('autopilot.title')} action={badge} />
      <div className="space-y-5 p-5 text-sm">
        <p className="text-xs text-muted">{t('autopilot.intro')}</p>

        <Creators allowed={data.creators.allowed} other={data.creators.other} />
        <Status data={data} when={when} />

        <form onSubmit={submit} className="space-y-4">
          <label className="flex items-center gap-2 font-medium">
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(e) => setForm((f) => ({ ...f, enabled: e.target.checked }))}
              className="size-5 accent-accent"
            />
            {t('autopilot.enabled')}
          </label>

          <div className="grid gap-3 sm:grid-cols-[1fr_auto]">
            <fieldset className="space-y-1">
              <legend className="text-xs font-medium">{t('autopilot.days')}</legend>
              <div className="flex flex-wrap gap-1">
                {WEEKDAYS.map((w) => {
                  const on = form.days.includes(w)
                  return (
                    <button
                      key={w}
                      type="button"
                      aria-pressed={on}
                      onClick={() =>
                        setForm((f) => ({
                          ...f,
                          days: on ? f.days.filter((x) => x !== w) : [...f.days, w].sort(),
                        }))
                      }
                      className={cn(
                        'h-8 rounded-md border px-2.5 text-xs',
                        on ? 'border-accent bg-accent/15 text-accent' : 'border-border text-muted',
                      )}
                    >
                      {addDays(MONDAY, w).toLocaleDateString(i18n.language, { weekday: 'short' })}
                    </button>
                  )
                })}
              </div>
            </fieldset>
            <label className="block space-y-1">
              <span className="text-xs font-medium">{t('autopilot.time')}</span>
              <input
                type="time"
                value={form.time_local}
                onChange={(e) => setForm((f) => ({ ...f, time_local: e.target.value }))}
                className={cn(input, 'w-32')}
              />
            </label>
          </div>
          <p className="text-xs text-muted">{t('autopilot.tz', { tz })}</p>

          <div className="grid gap-3 sm:grid-cols-3">
            <Field label={t('autopilot.kind')}>
              <select
                value={form.params.kind}
                onChange={(e) => setParam('kind', e.target.value as AutopilotParams['kind'])}
                className={input}
              >
                <option value="streams">{t('autopilot.kinds.streams')}</option>
                <option value="videos">{t('autopilot.kinds.videos')}</option>
              </select>
            </Field>
            <Field label={t('autopilot.perCreator')}>{num('per_creator', 5)}</Field>
            <Field label={t('autopilot.maxVideos')}>{num('max_videos', 10)}</Field>
            <Field label={t('autopilot.n')}>{num('n', 30)}</Field>
            <Field label={t('autopilot.mode')}>
              <select
                value={form.params.pick_mode}
                onChange={(e) =>
                  setParam('pick_mode', e.target.value as AutopilotParams['pick_mode'])
                }
                className={input}
              >
                {MODES.map((m) => (
                  <option key={m} value={m}>
                    {t(`create.modes.${m}.name`)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={t('create.length')}>
              <select
                value={form.params.length}
                onChange={(e) => setParam('length', e.target.value as AutopilotParams['length'])}
                className={input}
              >
                {LENGTHS.map((l) => (
                  <option key={l} value={l}>
                    {t(`create.lengths.${l}.name`)}
                  </option>
                ))}
              </select>
            </Field>
          </div>

          {save.error && <p className="text-xs text-danger">{save.error.message}</p>}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={save.isPending || !dirty}>
              <Save size={14} aria-hidden />
              {t('autopilot.save')}
            </Button>
            <Button
              type="button"
              variant="secondary"
              onClick={() => preview.mutate({ ...form, timezone: tz })}
              disabled={preview.isPending || !form.days.length}
            >
              {preview.isPending ? (
                <Loader2 size={14} className="animate-spin" aria-hidden />
              ) : (
                <Eye size={14} aria-hidden />
              )}
              {t('autopilot.preview')}
            </Button>
            <Button
              type="button"
              variant="ghost"
              onClick={() => run.mutate(undefined, { onError: (e) => toast.error(e.message) })}
              disabled={run.isPending || Boolean(data.phase) || dirty}
              title={dirty ? t('autopilot.saveFirst') : undefined}
            >
              <Play size={14} aria-hidden />
              {t('autopilot.runNow')}
            </Button>
          </div>
        </form>

        {preview.error && <p className="text-xs text-danger">{preview.error.message}</p>}
        {preview.data && (
          <div className="space-y-3 rounded-lg border border-border p-3 text-xs">
            <div>
              <p className="font-medium">{t('autopilot.nextRuns')}</p>
              {preview.data.next_runs.length ? (
                <p className="text-muted tabular-nums">
                  {preview.data.next_runs.map(when).join(' · ')}
                </p>
              ) : (
                <p className="text-muted">{t('autopilot.noDays')}</p>
              )}
            </div>
            <div>
              <p className="font-medium">
                {t('autopilot.wouldTake', { count: preview.data.videos.length })}
              </p>
              {preview.data.videos.length === 0 ? (
                <p className="text-muted">{t('autopilot.nothingNew')}</p>
              ) : (
                <ol className="mt-1 list-decimal space-y-0.5 pl-5">
                  {preview.data.videos.map((v) => (
                    <li key={v.url}>
                      <a href={v.url} target="_blank" rel="noreferrer" className="hover:underline">
                        {v.title}
                      </a>{' '}
                      <span className="text-muted">
                        · {v.creator}
                        {v.duration_s ? ` · ${Math.round(v.duration_s / 60)} min` : ''}
                      </span>
                    </li>
                  ))}
                </ol>
              )}
            </div>
            {preview.data.problems.length > 0 && (
              <ul className="space-y-0.5 text-warn">
                {preview.data.problems.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </Card>
  )
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block space-y-1">
      <span className="text-xs font-medium">{label}</span>
      {children}
    </label>
  )
}

function Creators({ allowed, other }: { allowed: number; other: number }) {
  const { t } = useTranslation()
  return (
    <p
      className={cn(
        'rounded-md p-2 text-xs',
        allowed ? 'bg-surface-2 text-muted' : 'bg-warn/10 text-warn',
      )}
    >
      {allowed ? t('autopilot.creators', { count: allowed }) : t('autopilot.noCreators')}
      {other > 0 && <> {t('autopilot.skipped', { count: other })}</>}{' '}
      <Link to="/creators" className="font-medium text-accent hover:underline">
        {t('autopilot.openCreators')}
      </Link>
    </p>
  )
}

function Status({ data, when }: { data: Autopilot; when: (iso: string) => string }) {
  const { t } = useTranslation()
  const job = useJob(data.phase === 'finding' ? data.job_id : null)
  const last = data.last
  return (
    <div className="space-y-2 text-xs">
      {data.phase === 'finding' && (
        <div className="space-y-1">
          <p className="flex items-center gap-1.5">
            <Loader2 size={13} className="animate-spin" aria-hidden />
            {t('autopilot.finding')}
          </p>
          {job.data?.progress != null && <Progress value={job.data.progress} />}
        </div>
      )}
      {data.phase === 'waiting' && (
        <p className="flex items-center gap-1.5">
          <Loader2 size={13} className="animate-spin" aria-hidden />
          {t('autopilot.waiting', { count: data.waiting_for })}{' '}
          <Link to="/sources" className="text-accent hover:underline">
            {t('autopilot.openSources')}
          </Link>
        </p>
      )}
      {data.enabled && data.next_run_at && (
        <p>
          <span className="text-muted">{t('autopilot.next')}</span>{' '}
          <span className="tabular-nums">{when(data.next_run_at)}</span>
        </p>
      )}
      {last && (
        <p>
          <span className="text-muted">{t('autopilot.last', { at: when(last.at) })}</span>{' '}
          <span className={last.outcome === 'failed' ? 'text-danger' : undefined}>
            {last.message}
          </span>
          {last.run_id && (
            <>
              {' '}
              <Link to={`/runs/${last.run_id}`} className="text-accent hover:underline">
                {t('autopilot.openRun')}
              </Link>
            </>
          )}
        </p>
      )}
    </div>
  )
}
