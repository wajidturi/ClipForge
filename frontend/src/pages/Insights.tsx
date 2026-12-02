import {
  AlertTriangle,
  ExternalLink,
  Link2,
  Loader2,
  Pencil,
  RefreshCw,
  Sparkles,
  Stethoscope,
  Trash2,
} from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, Card, CardHeader } from '@/components/ui'
import {
  useDiagnose,
  useInsights,
  useLinkPost,
  useRefreshInsights,
  useSetNumbers,
  useSetRule,
  useUnlinkPost,
  type InsightPost,
  type Insights as InsightsData,
  type LearnedRule,
} from '@/lib/insights'
import { POST_PLATFORMS, userTimezone, type PostPlatform } from '@/lib/schedule'
import { useShorts } from '@/lib/shorts'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { PageHeader } from './Dashboard'

const input = 'h-9 w-full rounded-lg border border-border bg-surface-2 px-3 text-sm'
const fmt = (n: number | null | undefined, lang: string) =>
  n == null ? '–' : n.toLocaleString(lang, { maximumFractionDigits: 1 })

export function Insights() {
  const { t, i18n } = useTranslation()
  const q = useInsights()
  const refresh = useRefreshInsights()
  const d = q.data

  return (
    <div className="mx-auto max-w-6xl space-y-6 px-8 py-8">
      <PageHeader title={t('insights.title')} subtitle={t('insights.subtitle')} />
      {q.error ? (
        <p className="flex items-start gap-1.5 rounded-lg bg-danger/10 p-3 text-sm text-danger">
          <AlertTriangle size={15} className="mt-0.5 shrink-0" aria-hidden />
          {q.error.message}
        </p>
      ) : !d ? (
        <p className="text-sm text-muted">{t('insights.loading')}</p>
      ) : (
        <>
          <Connection d={d} />
          <section className="flex flex-wrap items-end gap-6 rounded-xl border border-border bg-surface p-5">
            <Stat
              label={t('insights.subscribers')}
              value={fmt(d.channel_stats.subscribers, i18n.language)}
            />
            <Stat
              label={t('insights.channelViews')}
              value={fmt(d.channel_stats.views, i18n.language)}
            />
            <Stat label={t('insights.posts')} value={fmt(d.totals.posts, i18n.language)} />
            <Stat label={t('insights.postViews')} value={fmt(d.totals.views, i18n.language)} />
            <Stat label={t('insights.median')} value={fmt(d.totals.median_views, i18n.language)} />
            <div className="ml-auto flex flex-col items-end gap-1 text-xs text-muted">
              <Button
                size="sm"
                variant="secondary"
                onClick={() =>
                  refresh.mutate(undefined, { onError: (e) => toast.error(e.message) })
                }
                disabled={!d.connected || refresh.isPending || Boolean(d.refresh_job_id)}
              >
                <RefreshCw
                  size={13}
                  className={cn(d.refresh_job_id && 'animate-spin')}
                  aria-hidden
                />
                {d.refresh_job_id ? t('insights.refreshing') : t('insights.refresh')}
              </Button>
              {d.refreshed_at && (
                <span>
                  {t('insights.refreshedAt', {
                    at: new Date(d.refreshed_at).toLocaleString(i18n.language, {
                      dateStyle: 'medium',
                      timeStyle: 'short',
                    }),
                  })}
                </span>
              )}
            </div>
          </section>
          {d.warnings.length > 0 && (
            <ul className="space-y-1 rounded-lg bg-warn/10 p-3 text-xs text-warn">
              {d.warnings.map((w) => (
                <li key={w} className="flex items-start gap-1.5">
                  <AlertTriangle size={13} className="mt-px shrink-0" aria-hidden />
                  {w}
                </li>
              ))}
            </ul>
          )}
          <Rules d={d} />
          <Posts d={d} />
        </>
      )}
    </div>
  )
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-xs text-muted">{label}</p>
      <p className="text-xl font-semibold tabular-nums">{value}</p>
    </div>
  )
}

function Connection({ d }: { d: InsightsData }) {
  const { t } = useTranslation()
  if (d.connected && d.analytics) return null
  return (
    <p className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-surface-2 p-3 text-xs">
      <AlertTriangle size={14} className="text-warn" aria-hidden />
      {d.connected ? t('insights.needAnalytics') : t('insights.notConnected')}
      <Link to="/settings#youtube" className="font-medium text-accent hover:underline">
        {t('insights.openSettings')}
      </Link>
    </p>
  )
}

// ------------------------------------------------------------------ rules
function Rules({ d }: { d: InsightsData }) {
  const { t } = useTranslation()
  const set = useSetRule()
  const { posts_usable: have, posts_needed: need } = d.learning
  const change = (r: LearnedRule, status: LearnedRule['status']) =>
    set.mutate({ id: r.id, status }, { onError: (e) => toast.error(e.message) })

  return (
    <Card>
      <CardHeader title={t('insights.rules.title')} />
      <div className="space-y-3 p-4 text-sm">
        <p className="text-xs text-muted">{t('insights.rules.help')}</p>
        {d.rules.length === 0 ? (
          <p className="text-xs text-muted">
            {have < need ? t('insights.rules.needMore', { have, need }) : t('insights.rules.none')}
          </p>
        ) : (
          <ul className="divide-y divide-border">
            {d.rules.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center gap-3 py-2.5">
                <Sparkles
                  size={15}
                  className={r.effect >= 1 ? 'text-ok' : 'text-danger'}
                  aria-hidden
                />
                <div className="min-w-0 flex-1">
                  <p>{r.text}</p>
                  {r.evidence.avg_view_pct != null && (
                    <p className="text-xs text-muted">
                      {t('insights.rules.watched', {
                        pct: Math.round(Number(r.evidence.avg_view_pct)),
                      })}
                    </p>
                  )}
                </div>
                {r.ranking ? (
                  r.status === 'on' ? (
                    <>
                      <Badge tone="ok">{t('insights.rules.on')}</Badge>
                      <Button size="sm" variant="ghost" onClick={() => change(r, 'off')}>
                        {t('insights.rules.turnOff')}
                      </Button>
                    </>
                  ) : (
                    <Button size="sm" variant="secondary" onClick={() => change(r, 'on')}>
                      {t('insights.rules.turnOn')}
                    </Button>
                  )
                ) : (
                  <Badge tone="info">{t('insights.rules.tip')}</Badge>
                )}
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => change(r, 'dismissed')}
                  aria-label={t('insights.rules.dismiss')}
                  title={t('insights.rules.dismiss')}
                >
                  <Trash2 size={13} aria-hidden />
                </Button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  )
}

// ------------------------------------------------------------------ posts
function Posts({ d }: { d: InsightsData }) {
  const { t } = useTranslation()
  const [adding, setAdding] = useState(false)
  return (
    <Card>
      <CardHeader
        title={t('insights.postsTitle')}
        action={
          <Button size="sm" variant="secondary" onClick={() => setAdding((a) => !a)}>
            <Link2 size={13} aria-hidden />
            {t('insights.link.open')}
          </Button>
        }
      />
      {adding && <LinkForm onDone={() => setAdding(false)} />}
      {d.posts.length === 0 ? (
        <p className="p-4 text-sm text-muted">{t('insights.noPosts')}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-muted">
              <tr className="border-b border-border">
                <th className="px-4 py-2 font-medium">{t('insights.col.short')}</th>
                <th className="px-2 py-2 font-medium">{t('insights.col.posted')}</th>
                <th className="px-2 py-2 text-right font-medium">{t('insights.col.views')}</th>
                <th className="px-2 py-2 text-right font-medium">{t('insights.col.perDay')}</th>
                <th className="px-2 py-2 text-right font-medium">{t('insights.col.watched')}</th>
                <th className="px-2 py-2 text-right font-medium">{t('insights.col.likes')}</th>
                <th className="px-2 py-2 text-right font-medium">{t('insights.col.comments')}</th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody>
              {d.posts.map((p) => (
                <PostRow key={p.entry_id} p={p} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

function PostRow({ p }: { p: InsightPost }) {
  const { t, i18n } = useTranslation()
  const [open, setOpen] = useState<'numbers' | 'diagnosis' | null>(null)
  const diagnose = useDiagnose()
  const unlink = useUnlinkPost()
  const n = (v: number | null | undefined) => fmt(v, i18n.language)
  const run = () => {
    setOpen('diagnosis')
    diagnose.mutate(p.entry_id, { onError: (e) => toast.error(e.message) })
  }
  return (
    <>
      <tr className="border-b border-border/60 align-middle">
        <td className="max-w-72 px-4 py-2">
          <Link to={`/shorts/${p.short_id}`} className="line-clamp-1 font-medium hover:underline">
            {p.title || t('schedule.untitled')}
          </Link>
          <span className="flex items-center gap-1.5 text-xs text-muted">
            <Badge>{t(`schedule.platform.${p.platform}`, { defaultValue: p.platform })}</Badge>
            {p.numbers_by === 'manual' && t('insights.typed')}
          </span>
        </td>
        <td className="px-2 py-2 text-xs whitespace-nowrap text-muted">
          {new Date(p.posted_at).toLocaleDateString(i18n.language, {
            day: 'numeric',
            month: 'short',
          })}
        </td>
        <td className="px-2 py-2 text-right tabular-nums">{n(p.views)}</td>
        <td className="px-2 py-2 text-right tabular-nums text-muted">{n(p.views_per_day)}</td>
        <td className="px-2 py-2 text-right tabular-nums">
          {p.avg_view_pct == null ? '–' : `${Math.round(p.avg_view_pct)}%`}
        </td>
        <td className="px-2 py-2 text-right tabular-nums">{n(p.likes)}</td>
        <td className="px-2 py-2 text-right tabular-nums">{n(p.comments)}</td>
        <td className="px-4 py-2">
          <div className="flex justify-end gap-1">
            {p.url && (
              <a
                href={p.url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex size-8 items-center justify-center rounded-md text-muted hover:bg-surface-2 hover:text-fg"
                aria-label={t('insights.openPost')}
                title={t('insights.openPost')}
              >
                <ExternalLink size={14} aria-hidden />
              </a>
            )}
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setOpen(open === 'numbers' ? null : 'numbers')}
              aria-label={t('insights.numbers.edit')}
              title={t('insights.numbers.edit')}
            >
              <Pencil size={13} aria-hidden />
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => (p.diagnosis && open !== 'diagnosis' ? setOpen('diagnosis') : run())}
              disabled={p.views == null || diagnose.isPending}
              title={p.views == null ? t('insights.diag.needNumbers') : t('insights.diag.run')}
            >
              {diagnose.isPending ? (
                <Loader2 size={13} className="animate-spin" aria-hidden />
              ) : (
                <Stethoscope size={13} aria-hidden />
              )}
              {t('insights.diag.why')}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                if (window.confirm(t('insights.unlinkConfirm'))) unlink.mutate(p.entry_id)
              }}
              aria-label={t('insights.unlink')}
              title={t('insights.unlink')}
            >
              <Trash2 size={13} aria-hidden />
            </Button>
          </div>
        </td>
      </tr>
      {open === 'numbers' && (
        <tr className="border-b border-border/60 bg-surface-2/40">
          <td colSpan={8} className="px-4 py-3">
            <NumbersForm p={p} onDone={() => setOpen(null)} />
          </td>
        </tr>
      )}
      {open === 'diagnosis' && (
        <tr className="border-b border-border/60 bg-surface-2/40">
          <td colSpan={8} className="px-4 py-3 text-sm">
            {diagnose.isPending ? (
              <p className="flex items-center gap-2 text-xs text-muted">
                <Loader2 size={13} className="animate-spin" aria-hidden />
                {t('insights.diag.working')}
              </p>
            ) : p.diagnosis ? (
              <DiagnosisView p={p} onAgain={run} onClose={() => setOpen(null)} />
            ) : null}
          </td>
        </tr>
      )}
    </>
  )
}

function DiagnosisView({
  p,
  onAgain,
  onClose,
}: {
  p: InsightPost
  onAgain: () => void
  onClose: () => void
}) {
  const { t, i18n } = useTranslation()
  const d = p.diagnosis!
  return (
    <div className="space-y-3">
      <ul className="list-disc space-y-0.5 pl-5">
        {d.findings.map((f) => (
          <li key={f}>{f}</li>
        ))}
        {(d.rules ?? []).map((r) => (
          <li key={r} className="text-muted">
            {r}
          </li>
        ))}
      </ul>
      {d.ai && (
        <div className="rounded-lg border border-border bg-surface p-3">
          <p className="mb-1 flex items-center gap-1.5 text-xs font-medium text-accent">
            <Sparkles size={13} aria-hidden />
            {t('insights.diag.ai')}
          </p>
          <p>{d.ai.summary}</p>
          {d.ai.ideas.length > 0 && (
            <>
              <p className="mt-2 text-xs font-medium">{t('insights.diag.ideas')}</p>
              <ul className="list-disc pl-5">
                {d.ai.ideas.map((x) => (
                  <li key={x}>{x}</li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
      {d.ai_error && (
        <p className="text-xs text-warn">{t('insights.diag.aiFailed', { err: d.ai_error })}</p>
      )}
      <div className="flex items-center gap-2 text-xs text-muted">
        {t('insights.diag.at', {
          at: new Date(d.at).toLocaleString(i18n.language, {
            dateStyle: 'medium',
            timeStyle: 'short',
          }),
        })}
        <Button size="sm" variant="ghost" onClick={onAgain}>
          {t('insights.diag.again')}
        </Button>
        <Button size="sm" variant="ghost" onClick={onClose}>
          {t('insights.close')}
        </Button>
      </div>
    </div>
  )
}

function NumbersForm({ p, onDone }: { p: InsightPost; onDone: () => void }) {
  const { t } = useTranslation()
  const set = useSetNumbers()
  const [v, setV] = useState({
    views: p.views?.toString() ?? '',
    likes: p.likes?.toString() ?? '',
    comments: p.comments?.toString() ?? '',
    avg_view_pct: p.avg_view_pct?.toString() ?? '',
  })
  const num = (s: string) => (s.trim() === '' ? null : Number(s))
  const submit = (e: FormEvent) => {
    e.preventDefault()
    set.mutate(
      {
        entryId: p.entry_id,
        body: {
          views: num(v.views),
          likes: num(v.likes),
          comments: num(v.comments),
          avg_view_pct: num(v.avg_view_pct),
        },
      },
      { onSuccess: onDone },
    )
  }
  return (
    <form onSubmit={submit} className="space-y-2">
      <p className="text-xs text-muted">{t('insights.numbers.help')}</p>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {(['views', 'likes', 'comments', 'avg_view_pct'] as const).map((k) => (
          <label key={k} className="space-y-1">
            <span className="text-xs text-muted">{t(`insights.numbers.${k}`)}</span>
            <input
              type="number"
              min={0}
              max={k === 'avg_view_pct' ? 100 : undefined}
              step={k === 'avg_view_pct' ? 0.1 : 1}
              value={v[k]}
              onChange={(e) => setV((o) => ({ ...o, [k]: e.target.value }))}
              className={input}
            />
          </label>
        ))}
      </div>
      {set.error && <p className="text-xs text-danger">{set.error.message}</p>}
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={set.isPending}>
          {t('insights.numbers.save')}
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onDone}>
          {t('insights.close')}
        </Button>
      </div>
    </form>
  )
}

function LinkForm({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation()
  const link = useLinkPost()
  const [q, setQ] = useState('')
  const shorts = useShorts({ status: ['approved', 'scheduled', 'published'], q }, 50)
  const items = shorts.data?.pages.flatMap((pg) => pg.items) ?? []
  const [shortId, setShortId] = useState('')
  const [platform, setPlatform] = useState<PostPlatform>('youtube')
  const [url, setUrl] = useState('')
  const [when, setWhen] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    link.mutate(
      {
        short_id: shortId,
        url: url.trim(),
        platform,
        posted_at: when ? new Date(when).toISOString() : null,
        timezone: userTimezone(),
      },
      {
        onSuccess: () => {
          toast.ok(t('insights.link.done'))
          onDone()
        },
      },
    )
  }
  return (
    <form onSubmit={submit} className="space-y-3 border-b border-border p-4 text-sm">
      <p className="text-xs text-muted">{t('insights.link.help')}</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1">
          <span className="text-xs font-medium">{t('insights.link.short')}</span>
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={t('insights.link.search')}
            className={input}
          />
          <select
            value={shortId}
            onChange={(e) => setShortId(e.target.value)}
            className="w-full rounded-lg border border-border bg-surface-2 p-1 text-sm"
            required
            size={Math.min(6, Math.max(2, items.length + 1))}
          >
            <option value="" disabled>
              {items.length ? t('insights.link.pick') : t('insights.link.noShorts')}
            </option>
            {items.map((s) => (
              <option key={s.id} value={s.id}>
                {s.title || s.hook || s.id}
              </option>
            ))}
          </select>
        </label>
        <div className="space-y-3">
          <label className="block space-y-1">
            <span className="text-xs font-medium">{t('insights.link.platform')}</span>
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
          <label className="block space-y-1">
            <span className="text-xs font-medium">{t('insights.link.url')}</span>
            <input
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://youtube.com/shorts/…"
              className={input}
              required
            />
          </label>
          <label className="block space-y-1">
            <span className="text-xs font-medium">{t('insights.link.when')}</span>
            <input
              type="datetime-local"
              value={when}
              onChange={(e) => setWhen(e.target.value)}
              className={input}
            />
          </label>
        </div>
      </div>
      {link.error && <p className="text-xs text-danger">{link.error.message}</p>}
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={link.isPending || !shortId || !url.trim()}>
          {t('insights.link.save')}
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onDone}>
          {t('insights.close')}
        </Button>
      </div>
    </form>
  )
}
