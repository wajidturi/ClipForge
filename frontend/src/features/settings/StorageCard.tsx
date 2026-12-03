import { useQueryClient } from '@tanstack/react-query'
import { Eye, HardDrive, Loader2, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, Card, CardHeader } from '@/components/ui'
import { useSaveSettings } from '@/lib/settings'
import { refreshStorage, useCleanup, useStorage, type CleanupReport } from '@/lib/storage'
import { toast } from '@/lib/toast'
import { formatBytes } from '@/lib/utils'

const DAYS = [7, 14, 30, 60, 90, 0] as const
const KINDS = ['trash', 'source', 'cache', 'leftover'] as const

/** Settings › Storage: what takes space, when Cutify cleans up, and a cleanup now. */
export function StorageCard() {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const st = useStorage()
  const save = useSaveSettings()
  const preview = useCleanup()
  const clean = useCleanup()
  const d = st.data
  if (!d) return null
  const folders = Object.entries(d.usage.folders)
    .filter(([, b]) => b > 0)
    .sort((a, b) => b[1] - a[1])
  const when = (iso: string) =>
    new Date(iso).toLocaleString(i18n.language, { dateStyle: 'medium', timeStyle: 'short' })

  const setDays = (days: number) =>
    save.mutate(
      { values: { retention_days: days } },
      {
        onSuccess: () => {
          refreshStorage(qc)
          preview.reset()
          toast.ok(t('storage.saved'))
        },
        onError: (e) => toast.error(e.message),
      },
    )

  const cleanNow = () =>
    clean.mutate(false, {
      onSuccess: (r) => {
        preview.reset()
        toast.ok(t('storage.cleaned', { size: formatBytes(r.bytes) }))
      },
      onError: (e) => toast.error(e.message),
    })

  return (
    <Card id="storage">
      <CardHeader title={t('storage.title')} action={<Badge>{formatBytes(d.usage.total)}</Badge>} />
      <div className="space-y-5 p-5 text-sm">
        <p className="text-xs text-muted">{t('storage.intro')}</p>

        <dl className="grid grid-cols-2 gap-x-6 gap-y-1.5 text-xs sm:grid-cols-3">
          {folders.map(([name, bytes]) => (
            <div key={name} className="flex justify-between gap-2">
              <dt className="text-muted">{t(`storage.folders.${name}`, { defaultValue: name })}</dt>
              <dd className="tabular-nums">{formatBytes(bytes)}</dd>
            </div>
          ))}
          <div className="flex justify-between gap-2">
            <dt className="text-muted">{t('storage.database')}</dt>
            <dd className="tabular-nums">{formatBytes(d.usage.database)}</dd>
          </div>
        </dl>
        <p className="flex items-center gap-1.5 text-xs text-muted">
          <HardDrive size={13} aria-hidden />
          {t('storage.free', {
            free: formatBytes(d.usage.disk_free),
            total: formatBytes(d.usage.disk_total),
          })}
        </p>

        <label className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-medium">{t('storage.after')}</span>
          <select
            value={d.retention_days}
            onChange={(e) => setDays(Number(e.target.value))}
            disabled={save.isPending}
            className="h-9 rounded-lg border border-border bg-surface-2 px-3 text-sm"
          >
            {DAYS.map((n) => (
              <option key={n} value={n}>
                {n ? t('storage.days', { count: n }) : t('storage.never')}
              </option>
            ))}
          </select>
        </label>
        <p className="text-xs text-muted">{t('storage.rules')}</p>
        {d.archived > 0 && (
          <p className="text-xs text-muted">{t('storage.archived', { count: d.archived })}</p>
        )}
        {d.last && !d.last.dry_run && (
          <p className="text-xs text-muted">
            {t('storage.last', { at: when(d.last.at), size: formatBytes(d.last.bytes) })}
          </p>
        )}

        <div className="flex flex-wrap gap-2">
          <Button
            variant="secondary"
            onClick={() => preview.mutate(true, { onError: (e) => toast.error(e.message) })}
            disabled={preview.isPending || d.retention_days === 0}
            title={d.retention_days === 0 ? t('storage.offHint') : undefined}
          >
            {preview.isPending ? (
              <Loader2 size={14} className="animate-spin" aria-hidden />
            ) : (
              <Eye size={14} aria-hidden />
            )}
            {t('storage.preview')}
          </Button>
        </div>

        {preview.data && <Preview r={preview.data} onClean={cleanNow} busy={clean.isPending} />}
      </div>
    </Card>
  )
}

function Preview({ r, onClean, busy }: { r: CleanupReport; onClean: () => void; busy: boolean }) {
  const { t } = useTranslation()
  if (!r.items?.length)
    return (
      <p className="rounded-lg border border-border p-3 text-xs text-muted">
        {t('storage.nothing')}
      </p>
    )
  return (
    <div className="space-y-3 rounded-lg border border-border p-3 text-xs">
      {KINDS.filter((k) => r.counts[k]).map((k) => {
        const items = (r.items ?? []).filter((i) => i.kind === k)
        return (
          <div key={k}>
            <p className="font-medium">
              {t(`storage.kinds.${k}`, { count: items.length })} ·{' '}
              {formatBytes(items.reduce((s, i) => s + i.bytes, 0))}
            </p>
            <ul className="mt-0.5 space-y-0.5 text-muted">
              {items.slice(0, 5).map((i) => (
                <li key={i.ref} className="flex justify-between gap-3">
                  <span className="truncate">{i.label}</span>
                  <span className="shrink-0 tabular-nums">{formatBytes(i.bytes)}</span>
                </li>
              ))}
              {items.length > 5 && <li>{t('storage.more', { count: items.length - 5 })}</li>}
            </ul>
          </div>
        )
      })}
      <Button onClick={onClean} disabled={busy}>
        {busy ? (
          <Loader2 size={14} className="animate-spin" aria-hidden />
        ) : (
          <Trash2 size={14} aria-hidden />
        )}
        {t('storage.cleanNow', { size: formatBytes(r.bytes) })}
      </Button>
    </div>
  )
}
