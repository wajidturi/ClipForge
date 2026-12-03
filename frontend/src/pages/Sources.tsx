import { LibraryBig, Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Card, CardHeader, EmptyState, PageHeader, Skeleton } from '@/components/ui'
import { AddSource } from '@/features/sources/AddSource'
import { SourceRow } from '@/features/sources/SourceRow'
import { usePlatforms, useSources } from '@/lib/sources'
import { formatBytes } from '@/lib/utils'

export function Sources() {
  const { t } = useTranslation()
  const sources = useSources()
  const platforms = usePlatforms()
  const [q, setQ] = useState('')

  const names = useMemo(() => {
    const m: Record<string, string> = { file: t('sources.uploaded'), other: t('sources.otherSite') }
    for (const p of platforms.data ?? []) m[p.id] = p.name
    return m
  }, [platforms.data, t])

  const items = (sources.data?.items ?? []).filter((s) => {
    const needle = q.trim().toLowerCase()
    return (
      !needle || `${s.title ?? ''} ${s.channel_name ?? ''} ${s.url}`.toLowerCase().includes(needle)
    )
  })

  const total = (sources.data?.items ?? []).reduce((n, s) => n + (s.disk_bytes ?? 0), 0)
  return (
    <div className="mx-auto w-full max-w-6xl px-5 pt-8 sm:px-8 lg:px-10 pb-16">
      <PageHeader title={t('sources.title')} subtitle={t('sources.subtitle')} />
      <div className="grid gap-6">
        <AddSource />
        <Card>
          <CardHeader
            title={
              <>
                {t('sources.library', { n: sources.data?.items.length ?? 0 })}
                {total > 0 && (
                  <span className="ml-2 text-xs font-normal text-muted">
                    {t('sources.storage', { size: formatBytes(total) })}
                  </span>
                )}
              </>
            }
            action={
              <label className="relative">
                <Search
                  size={14}
                  className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted"
                  aria-hidden
                />
                <input
                  value={q}
                  onChange={(e) => setQ(e.target.value)}
                  placeholder={t('sources.search')}
                  aria-label={t('sources.search')}
                  className="field h-8 w-56 pr-2 pl-8 text-sm max-sm:w-40"
                />
              </label>
            }
          />
          {sources.isError && <p className="px-5 py-4 text-sm text-danger">{t('error.generic')}</p>}
          {sources.isLoading ? (
            <ul className="divide-y divide-border" aria-busy="true">
              {Array.from({ length: 3 }, (_, i) => (
                <li key={i} className="flex gap-4 px-5 py-4">
                  <Skeleton className="aspect-video w-32" />
                  <div className="flex-1 space-y-2 pt-1">
                    <Skeleton className="h-4 w-2/3" />
                    <Skeleton className="h-3 w-1/3" />
                  </div>
                </li>
              ))}
            </ul>
          ) : items.length === 0 ? (
            <EmptyState icon={<LibraryBig size={18} aria-hidden />}>
              {q ? t('sources.noMatch') : t('sources.empty')}
            </EmptyState>
          ) : (
            <ul className="divide-y divide-border">
              {items.map((s) => (
                <SourceRow key={s.id} src={s} platformName={names[s.platform] ?? s.platform} />
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  )
}
