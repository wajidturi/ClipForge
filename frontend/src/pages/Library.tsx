import { Check, Loader2, Search, Trash2, X } from 'lucide-react'
import { useDeferredValue, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Button, Card, EmptyState, PageHeader, Skeleton } from '@/components/ui'
import { segmented } from '@/components/styles'
import { DeleteShortsDialog } from '@/features/shorts/DeleteShorts'
import { ShortTile } from '@/features/shorts/ShortTile'
import type { ShortStatus } from '@/lib/api/client'
import { useBulkReview, useShorts, type LibraryFilter } from '@/lib/shorts'
import { cn } from '@/lib/utils'

const TABS: { key: string; status?: ShortStatus[] }[] = [
  { key: 'all' },
  { key: 'review', status: ['review'] },
  { key: 'approved', status: ['approved'] },
  { key: 'picked', status: ['picked', 'rendering'] },
  { key: 'rejected', status: ['rejected'] },
  { key: 'failed', status: ['failed'] },
]
const QC = ['pass', 'warn', 'fail'] as const

export function Library() {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const tab = TABS.find((x) => x.key === params.get('tab')) ?? TABS[0]!
  const qc = (QC as readonly string[]).includes(params.get('qc') ?? '')
    ? (params.get('qc') as LibraryFilter['qc'])
    : undefined
  const [q, setQ] = useState('')
  const deferredQ = useDeferredValue(q)
  const filter = useMemo<LibraryFilter>(
    () => ({ status: tab.status, qc, q: deferredQ || undefined }),
    [tab, qc, deferredQ],
  )
  const shorts = useShorts(filter)
  const items = shorts.data?.pages.flatMap((p) => p.items) ?? []
  const total = shorts.data?.pages[0]?.total ?? 0
  const [selected, setSelected] = useState<string[]>([])
  const bulk = useBulkReview()
  const [toDelete, setToDelete] = useState<{ ids: string[]; name?: string | null }>({ ids: [] })

  const setParam = (k: string, v: string | null) => {
    const next = new URLSearchParams(params)
    if (v) next.set(k, v)
    else next.delete(k)
    setParams(next, { replace: true })
    setSelected([])
  }
  const toggle = (id: string) =>
    setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]))
  const act = (action: 'approve' | 'reject') =>
    bulk.mutate({ ids: selected, action }, { onSuccess: () => setSelected([]) })

  return (
    <div className="mx-auto w-full max-w-6xl px-5 pt-8 sm:px-8 lg:px-10 pb-16">
      <PageHeader title={t('shorts.title')} subtitle={t('shorts.subtitle')} />
      <div className="mb-5 flex flex-wrap items-center gap-3">
        <div className={cn(segmented.group, 'flex-wrap')} role="tablist">
          {TABS.map((x) => (
            <button
              key={x.key}
              role="tab"
              aria-selected={x.key === tab.key}
              onClick={() => setParam('tab', x.key === 'all' ? null : x.key)}
              className={segmented.item(x.key === tab.key)}
            >
              {t(`shorts.tabs.${x.key}`)}
            </button>
          ))}
        </div>
        <select
          value={qc ?? ''}
          onChange={(e) => setParam('qc', e.target.value || null)}
          aria-label={t('shorts.qcFilter')}
          className="field h-8 px-2.5 text-xs"
        >
          <option value="">{t('shorts.qcAny')}</option>
          {QC.map((v) => (
            <option key={v} value={v}>
              QC {t(`render.qc.${v}`)}
            </option>
          ))}
        </select>
        <label className="relative ml-auto">
          <Search
            size={14}
            className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted"
            aria-hidden
          />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={t('shorts.search')}
            aria-label={t('shorts.search')}
            className="field h-8 w-64 pr-2 pl-8 text-sm max-sm:w-full"
          />
        </label>
      </div>

      {selected.length > 0 && (
        <Card className="sticky top-3 z-10 mb-4 flex flex-wrap items-center gap-3 px-4 py-2.5 text-sm shadow-pop">
          <span className="font-medium">{t('shorts.selected', { n: selected.length })}</span>
          <Button size="sm" onClick={() => act('approve')} disabled={bulk.isPending}>
            <Check size={14} aria-hidden /> {t('review.approve')}
          </Button>
          <Button
            size="sm"
            variant="danger"
            onClick={() => act('reject')}
            disabled={bulk.isPending}
          >
            <X size={14} aria-hidden /> {t('review.reject')}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setToDelete({ ids: selected })}>
            <Trash2 size={14} aria-hidden /> {t('shorts.delete.confirm')}
          </Button>
          <button
            className="ml-auto text-xs text-muted hover:text-fg"
            onClick={() => setSelected([])}
          >
            {t('shorts.clear')}
          </button>
          {bulk.data && bulk.data.skipped.length > 0 && (
            <span className="text-xs text-warn">
              {t('shorts.skipped', { n: bulk.data.skipped.length })}
            </span>
          )}
        </Card>
      )}

      {shorts.isLoading ? (
        <div aria-busy="true">
          <Skeleton className="mb-3 h-4 w-20" />
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
            {Array.from({ length: 5 }, (_, i) => (
              <div key={i} className="overflow-hidden rounded-xl border border-border bg-surface">
                <Skeleton className="aspect-[9/16] rounded-none" />
                <div className="space-y-2 p-3">
                  <Skeleton className="h-4 w-4/5" />
                  <Skeleton className="h-3 w-1/2" />
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : items.length === 0 ? (
        <Card>
          <EmptyState>
            {q || qc || tab.status ? (
              t('shorts.noMatch')
            ) : (
              <>
                {t('shorts.empty')}{' '}
                <Link to="/create" className="font-medium text-accent hover:underline">
                  {t('nav.create')}
                </Link>
              </>
            )}
          </EmptyState>
        </Card>
      ) : (
        <>
          <p className="mb-3 h-4 text-xs text-muted tabular-nums">
            {t('shorts.count', { n: total })}
          </p>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
            {items.map((s) => (
              <ShortTile
                key={s.id}
                short={s}
                selected={selected.includes(s.id)}
                onToggle={() => toggle(s.id)}
                onDelete={() => setToDelete({ ids: [s.id], name: s.hook || s.title })}
              />
            ))}
          </div>
          {shorts.hasNextPage && (
            <div className="mt-6 text-center">
              <Button
                variant="secondary"
                onClick={() => void shorts.fetchNextPage()}
                disabled={shorts.isFetchingNextPage}
              >
                {shorts.isFetchingNextPage && (
                  <Loader2 size={14} className="animate-spin" aria-hidden />
                )}
                {t('shorts.more')}
              </Button>
            </div>
          )}
        </>
      )}
      <DeleteShortsDialog
        ids={toDelete.ids}
        name={toDelete.name}
        onClose={() => setToDelete({ ids: [] })}
        onDeleted={(gone) => setSelected((s) => s.filter((id) => !gone.includes(id)))}
      />
    </div>
  )
}
