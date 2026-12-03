import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowRight } from 'lucide-react'
import { Link } from 'react-router'
import { useTranslation } from 'react-i18next'
import { Badge, Card, CardHeader, Page, PageHeader, Skeleton } from '@/components/ui'
import { api, unwrap } from '@/lib/api/client'
import { splitJobs, useJobs } from '@/lib/jobs'
import { useStats } from '@/lib/shorts'
import { ActiveJobs } from './Jobs'

function Stat({ label, value, warn }: { label: string; value: string; warn?: boolean }) {
  return (
    <div>
      <dt className="text-xs text-muted">{label}</dt>
      <dd
        className={
          warn ? 'mt-1 truncate text-sm font-medium text-warn' : 'mt-1 truncate text-sm font-medium'
        }
        title={value}
      >
        {value}
      </dd>
    </div>
  )
}

function SystemCard() {
  const { t } = useTranslation()
  const sys = useQuery({
    queryKey: ['system'],
    queryFn: async () => unwrap(await api.GET('/api/v1/system')),
    staleTime: 60_000,
  })
  const doc = useQuery({
    queryKey: ['doctor'],
    queryFn: async () => unwrap(await api.GET('/api/v1/system/doctor')),
    staleTime: 60_000,
  })
  const s = sys.data
  const failing = doc.data?.checks.filter((c) => !c.ok && c.required) ?? []

  return (
    <Card>
      <CardHeader
        title={t('dashboard.system')}
        action={
          doc.data &&
          (doc.data.ok ? (
            <Badge tone="ok">{t('system.allGood')}</Badge>
          ) : (
            <Badge tone="danger">{t('system.needsAttention')}</Badge>
          ))
        }
      />
      <div className="p-5">
        {sys.isError && <p className="text-sm text-danger">{t('error.generic')}</p>}
        {!s && !sys.isError && (
          <div className="grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-3" aria-busy="true">
            {Array.from({ length: 6 }, (_, i) => (
              <div key={i}>
                <Skeleton className="h-3 w-16" />
                <Skeleton className="mt-2 h-4 w-32" />
              </div>
            ))}
          </div>
        )}
        {s && (
          <dl className="grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-3">
            <Stat
              label={t('system.gpu')}
              value={s.gpus.length ? s.gpus.map((g) => g.name).join(', ') : t('system.noGpu')}
            />
            <Stat
              label={t('system.ram')}
              value={`${s.ram_gb} GB`}
              warn={s.light_mode_recommended}
            />
            <Stat label={t('system.disk')} value={`${s.disk_free_gb} GB`} />
            <Stat
              label={t('system.ffmpeg')}
              value={s.ffmpeg ?? t('system.missing')}
              warn={!s.ffmpeg}
            />
            <Stat label={t('system.database')} value={s.database} />
            <Stat label="Python" value={s.python} />
          </dl>
        )}
        {failing.length > 0 && (
          <ul className="mt-5 space-y-2">
            {failing.map((c) => (
              <li key={c.name} className="flex gap-2 rounded-lg bg-danger/10 p-3 text-sm">
                <AlertTriangle size={16} className="mt-0.5 shrink-0 text-danger" aria-hidden />
                <div>
                  <div className="font-medium">
                    {c.name}: {c.detail}
                  </div>
                  {c.fix && <div className="text-xs text-muted">{c.fix}</div>}
                </div>
              </li>
            ))}
          </ul>
        )}
        {s?.light_mode_recommended && (
          <p className="mt-4 text-xs text-warn">{t('system.lightMode')}</p>
        )}
      </div>
    </Card>
  )
}

function JobsCard() {
  const { t } = useTranslation()
  const jobs = useJobs()
  const { active, finished } = splitJobs(jobs.data?.items ?? [])
  return (
    <ActiveJobs
      jobs={active}
      footer={
        <Link
          to="/jobs"
          className="flex items-center justify-between rounded-b-xl border-t border-border px-5 py-3 text-xs text-muted transition-colors hover:bg-surface-2/60 hover:text-fg"
        >
          {t('jobs.viewAll', { count: finished.length })}
          <ArrowRight size={14} aria-hidden />
        </Link>
      }
    />
  )
}

function Tile({
  to,
  label,
  value,
  tone,
}: {
  to: string
  label: string
  value: number
  tone?: string
}) {
  return (
    <Link
      to={to}
      className="group rounded-xl border border-border bg-surface px-4 py-4 shadow-card transition-colors hover:border-border-strong hover:bg-surface-2/50"
    >
      <p className="truncate text-xs text-muted">{label}</p>
      <p className={`mt-2 text-2xl leading-none font-semibold tabular-nums ${tone ?? ''}`}>
        {value}
      </p>
    </Link>
  )
}

function Overview() {
  const { t } = useTranslation()
  const stats = useStats()
  const d = stats.data
  if (!d)
    return (
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5" aria-busy="true">
        {Array.from({ length: 5 }, (_, i) => (
          <div key={i} className="rounded-xl border border-border bg-surface px-4 py-4">
            <Skeleton className="h-3 w-20" />
            <Skeleton className="mt-3 h-6 w-10" />
          </div>
        ))}
      </div>
    )
  const sh = d.shorts
  return (
    <div
      className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5"
      aria-label={t('dashboard.overview')}
    >
      <Tile to="/sources" label={t('dashboard.tiles.sources')} value={d.sources_ready} />
      <Tile
        to="/shorts?tab=picked"
        label={t('dashboard.tiles.picked')}
        value={(sh.picked ?? 0) + (sh.rendering ?? 0)}
      />
      <Tile
        to="/review"
        label={t('dashboard.tiles.review')}
        value={sh.review ?? 0}
        tone={(sh.review ?? 0) > 0 ? 'text-accent' : undefined}
      />
      <Tile
        to="/shorts?tab=approved"
        label={t('dashboard.tiles.approved')}
        value={sh.approved ?? 0}
      />
      <Tile
        to="/shorts?qc=fail"
        label={t('dashboard.tiles.qcFail')}
        value={d.qc.fail ?? 0}
        tone={(d.qc.fail ?? 0) > 0 ? 'text-danger' : undefined}
      />
    </div>
  )
}

export function Dashboard() {
  const { t } = useTranslation()
  return (
    <Page>
      <PageHeader title={t('dashboard.title')} subtitle={t('dashboard.subtitle')} />
      <div className="grid grid-cols-1 gap-6">
        <Overview />
        <SystemCard />
        <JobsCard />
      </div>
    </Page>
  )
}
