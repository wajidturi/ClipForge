import {
  ChevronDown,
  ExternalLink,
  Loader2,
  Plus,
  Radio,
  RefreshCw,
  Trash2,
  Users,
} from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { Badge, Button, Card, CardHeader, EmptyState, PageHeader, Skeleton } from '@/components/ui'
import { AutoShorts } from '@/features/live/AutoShorts'
import type { ClipPolicy, Creator, TemplateChoice } from '@/lib/api/client'
import {
  useAddCreator,
  useCheckLive,
  useCreatorVideos,
  useCreators,
  useDeleteCreator,
  useUpdateCreator,
} from '@/lib/creators'
import { useStartLive } from '@/lib/live'
import { useAddSource } from '@/lib/sources'
import { cn, formatClock } from '@/lib/utils'

const POLICIES: ClipPolicy[] = ['unknown', 'allowed', 'ask', 'denied']
const POLICY_TONE = { unknown: 'neutral', allowed: 'ok', ask: 'warn', denied: 'danger' } as const

const compact = (n: number) =>
  new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 }).format(n)

export function Creators() {
  const { t } = useTranslation()
  const creators = useCreators()
  const add = useAddCreator()
  const [url, setUrl] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!url.trim()) return
    add.mutate({ url: url.trim() }, { onSuccess: () => setUrl('') })
  }
  const list = creators.data ?? []
  const live = list.filter((c) => c.live?.live)
  return (
    <div className="mx-auto w-full max-w-6xl px-5 pt-8 sm:px-8 lg:px-10 pb-16">
      <PageHeader title={t('creators.title')} subtitle={t('creators.subtitle')} />
      <div className="grid gap-6">
        <Card className="p-5">
          <form onSubmit={submit} className="flex flex-wrap gap-2">
            <input
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder={t('creators.addPh')}
              aria-label={t('creators.addLabel')}
              className="field h-9 min-w-0 flex-1 px-3 text-sm sm:min-w-72"
            />
            <Button type="submit" disabled={!url.trim() || add.isPending}>
              {add.isPending ? (
                <Loader2 size={14} className="animate-spin" aria-hidden />
              ) : (
                <Plus size={14} aria-hidden />
              )}
              {t('creators.add')}
            </Button>
          </form>
          <p className="mt-2 text-xs text-muted">{t('creators.addHelp')}</p>
          {add.error && (
            <p role="alert" className="mt-2 text-sm text-danger">
              {add.error.message}
            </p>
          )}
        </Card>

        <Card>
          <CardHeader
            title={
              <>
                {t('creators.list', { n: list.length })}
                {live.length > 0 && (
                  <span className="ml-2 text-xs font-normal text-danger">
                    {t('creators.liveNow', { n: live.length })}
                  </span>
                )}
              </>
            }
          />
          {creators.isLoading ? (
            <ul className="divide-y divide-border" aria-busy="true">
              {Array.from({ length: 3 }, (_, i) => (
                <li key={i} className="flex items-center gap-4 px-5 py-4">
                  <Skeleton className="size-12 rounded-full" />
                  <div className="flex-1 space-y-2">
                    <Skeleton className="h-4 w-40" />
                    <Skeleton className="h-3 w-64 max-w-full" />
                  </div>
                </li>
              ))}
            </ul>
          ) : list.length === 0 ? (
            <EmptyState icon={<Users size={18} aria-hidden />}>{t('creators.empty')}</EmptyState>
          ) : (
            <ul className="divide-y divide-border">
              {[...live, ...list.filter((c) => !c.live?.live)].map((c) => (
                <CreatorRow key={c.id} c={c} />
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  )
}

function Avatar({ c }: { c: Creator }) {
  const name = c.display_name ?? c.handle
  return c.avatar_url ? (
    <img src={c.avatar_url} alt="" className="size-12 shrink-0 rounded-full object-cover" />
  ) : (
    <span className="flex size-12 shrink-0 items-center justify-center rounded-full bg-surface-2 text-lg font-semibold uppercase">
      {name.replace('@', '').slice(0, 1)}
    </span>
  )
}

function CreatorRow({ c }: { c: Creator }) {
  const { t } = useTranslation()
  const update = useUpdateCreator()
  const del = useDeleteCreator()
  const check = useCheckLive()
  const [open, setOpen] = useState<null | 'streams' | 'videos'>(null)
  const [confirming, setConfirming] = useState(false)
  const live = c.live?.live
  const record = useStartLive()
  const navigate = useNavigate()
  return (
    <li data-testid="creator-row" className={cn(!c.enabled && 'opacity-60')}>
      <div className="flex gap-4 px-5 py-4">
        <Avatar c={c} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="truncate text-sm font-medium">{c.display_name ?? c.handle}</h3>
            {live && (
              <Badge tone="danger">
                <Radio size={11} aria-hidden className="mr-1 inline" />
                {t('creators.live')}
                {c.live?.viewers ? ` · ${compact(c.live.viewers)}` : ''}
              </Badge>
            )}
            <Badge tone={POLICY_TONE[c.clip_policy]}>{t(`creators.policy.${c.clip_policy}`)}</Badge>
          </div>
          <p className="mt-0.5 flex items-center gap-1 truncate text-xs text-muted">
            {t(`creators.platform.${c.platform}`, { defaultValue: c.platform })} · {c.handle}
            <a
              href={c.url}
              target="_blank"
              rel="noreferrer noopener"
              className="text-accent hover:underline"
              aria-label={t('creators.openChannel')}
            >
              <ExternalLink size={12} aria-hidden />
            </a>
          </p>
          {live && c.live?.title && (
            <p className="mt-1 truncate text-xs">
              <a
                href={c.live.url ?? c.url}
                target="_blank"
                rel="noreferrer noopener"
                className="hover:underline"
              >
                {c.live.title}
              </a>
            </p>
          )}
          {c.live?.error && <p className="mt-1 text-xs text-warn">{c.live.error}</p>}
          {live && c.clip_policy !== 'denied' && (
            <div className="mt-2">
              <Button
                size="sm"
                variant="danger"
                disabled={record.isPending}
                onClick={() =>
                  record.mutate({ creator_id: c.id }, { onSuccess: () => void navigate('/live') })
                }
              >
                <Radio size={14} aria-hidden /> {t('creators.record')}
              </Button>
              {record.error && (
                <span className="ml-2 text-xs text-danger">{record.error.message}</span>
              )}
            </div>
          )}

          {c.clip_policy !== 'denied' && c.platform !== 'kick' && <AutoRecord c={c} />}

          <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
            {(['streams', 'videos'] as const).map((k) => (
              <Button
                key={k}
                size="sm"
                variant={open === k ? 'secondary' : 'ghost'}
                onClick={() => setOpen(open === k ? null : k)}
                aria-expanded={open === k}
                disabled={c.platform === 'kick'}
                title={c.platform === 'kick' ? t('creators.kickNoList') : undefined}
              >
                <ChevronDown
                  size={14}
                  className={cn('transition', open === k && 'rotate-180')}
                  aria-hidden
                />
                {t(`creators.${k}`)}
              </Button>
            ))}
            <Button
              size="sm"
              variant="ghost"
              onClick={() => check.mutate(c.id)}
              disabled={check.isPending}
              title={
                c.live
                  ? t('creators.checkedAt', {
                      time: new Date(c.live.checked_at).toLocaleTimeString(),
                    })
                  : undefined
              }
            >
              <RefreshCw size={14} className={cn(check.isPending && 'animate-spin')} aria-hidden />
              {t('creators.checkLive')}
            </Button>
            <label className="flex items-center gap-1.5 text-xs text-muted">
              {t('creators.policyLabel')}
              <select
                value={c.clip_policy}
                onChange={(e) =>
                  update.mutate({
                    id: c.id,
                    patch: { clip_policy: e.target.value as ClipPolicy },
                  })
                }
                className="field h-7 px-2 text-xs"
              >
                {POLICIES.map((p) => (
                  <option key={p} value={p}>
                    {t(`creators.policy.${p}`)}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-1.5 text-xs text-muted">
              <input
                type="checkbox"
                checked={c.enabled}
                onChange={(e) => update.mutate({ id: c.id, patch: { enabled: e.target.checked } })}
                className="size-3.5 accent-accent"
              />
              {t('creators.watch')}
            </label>
            {!confirming ? (
              <Button
                size="sm"
                variant="ghost"
                className="hover:bg-danger/8 hover:text-danger"
                onClick={() => setConfirming(true)}
              >
                <Trash2 size={14} aria-hidden /> {t('creators.remove')}
              </Button>
            ) : (
              <span className="flex items-center gap-1.5 text-xs">
                {t('creators.removeConfirm')}
                <Button size="sm" variant="danger" onClick={() => del.mutate(c.id)}>
                  {t('creators.remove')}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>
                  {t('creators.keep')}
                </Button>
              </span>
            )}
          </div>
        </div>
      </div>
      {open && <Videos c={c} kind={open} />}
    </li>
  )
}

function Videos({ c, kind }: { c: Creator; kind: 'streams' | 'videos' }) {
  const { t } = useTranslation()
  const videos = useCreatorVideos(c.id, kind, true)
  const add = useAddSource()
  const [adding, setAdding] = useState<string | null>(null)
  const denied = c.clip_policy === 'denied'
  if (videos.isLoading)
    return (
      <p className="flex items-center gap-2 px-5 pb-4 text-xs text-muted">
        <Loader2 size={12} className="animate-spin" aria-hidden /> {t('creators.loading')}
      </p>
    )
  if (videos.error) return <p className="px-5 pb-4 text-xs text-danger">{videos.error.message}</p>
  const items = videos.data ?? []
  return (
    <div className="px-5 pb-4">
      {denied && <p className="mb-2 text-xs text-danger">{t('creators.deniedNote')}</p>}
      {items.length === 0 && <p className="text-xs text-muted">{t('creators.noVideos')}</p>}
      <ul className="grid gap-2 sm:grid-cols-2">
        {items.map((v) => (
          <li key={v.url} className="flex gap-3 rounded-lg border border-border p-2">
            {v.thumbnail ? (
              <img
                src={v.thumbnail}
                alt=""
                className="aspect-video w-28 shrink-0 rounded object-cover"
              />
            ) : (
              <span className="aspect-video w-28 shrink-0 rounded bg-surface-2" />
            )}
            <div className="min-w-0 flex-1">
              <a
                href={v.url}
                target="_blank"
                rel="noreferrer noopener"
                className="line-clamp-2 text-xs font-medium hover:underline"
                title={v.title}
              >
                {v.title}
              </a>
              <p className="mt-0.5 text-2xs text-muted">
                {[
                  v.live ? t('creators.live') : v.duration_s ? formatClock(v.duration_s) : null,
                  v.views != null ? t('creators.views', { n: compact(v.views) }) : null,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
              <div className="mt-1">
                {v.source_id ? (
                  <Link
                    to={`/sources/${v.source_id}`}
                    className="text-2xs text-accent hover:underline"
                  >
                    {t('creators.added')}
                  </Link>
                ) : (
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={denied || v.live || add.isPending}
                    onClick={() => {
                      setAdding(v.url)
                      add.mutate(
                        { url: v.url },
                        {
                          onSettled: () => {
                            setAdding(null)
                            void videos.refetch()
                          },
                        },
                      )
                    }}
                  >
                    {adding === v.url && <Loader2 size={12} className="animate-spin" aria-hidden />}
                    {t('creators.addSource')}
                  </Button>
                )}
              </div>
            </div>
          </li>
        ))}
      </ul>
      {add.error && <p className="mt-2 text-xs text-danger">{add.error.message}</p>}
    </div>
  )
}

/** Record by itself when this creator goes live (checked every few minutes while
 * "Watch" is on), optionally with Auto Shorts. */
function AutoRecord({ c }: { c: Creator }) {
  const { t } = useTranslation()
  const update = useUpdateCreator()
  const set = (patch: {
    auto_record?: boolean
    auto_shorts?: boolean
    auto_template?: TemplateChoice
  }) => update.mutate({ id: c.id, patch })
  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs">
      <label className="flex items-center gap-1.5 font-medium">
        <input
          type="checkbox"
          checked={!!c.auto_record}
          disabled={update.isPending}
          onChange={(e) => set({ auto_record: e.target.checked })}
          className="size-4 accent-accent"
        />
        <Radio size={12} className="text-danger" aria-hidden />
        {t('creators.autoRecord')}
      </label>
      {c.auto_record && (
        <AutoShorts
          enabled={!!c.auto_shorts}
          template={(c.auto_template ?? 'auto') as TemplateChoice}
          busy={update.isPending}
          onChange={(on, tpl) => set({ auto_shorts: on, auto_template: tpl })}
        />
      )}
      {c.auto_record && <span className="text-muted">{t('creators.autoRecordHelp')}</span>}
      {c.auto_record && !c.enabled && (
        <span className="text-warn">{t('creators.autoRecordNeedsWatch')}</span>
      )}
    </div>
  )
}
