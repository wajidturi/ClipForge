import { CircleStop, Loader2, Radio, Scissors, Trash2 } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, Card, CardHeader, type Tone } from '@/components/ui'
import type { LiveSession } from '@/lib/api/client'
import { useCreators } from '@/lib/creators'
import { useClipLive, useDeleteLive, useLiveSessions, useStartLive, useStopLive } from '@/lib/live'
import { formatBytes, formatClock } from '@/lib/utils'
import { PageHeader } from './Dashboard'

const BUFFERS = [5, 15, 30, 60]
const CLIP_LENGTHS = [15, 30, 60, 120]

export function Live() {
  const { t } = useTranslation()
  const sessions = useLiveSessions()
  const creators = useCreators()
  const start = useStartLive()
  const [url, setUrl] = useState('')
  const [creatorId, setCreatorId] = useState('')
  const [buffer, setBuffer] = useState(15)
  const list = sessions.data ?? []
  const choices = (creators.data ?? []).filter((c) => c.clip_policy !== 'denied')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    start.mutate(
      creatorId
        ? { creator_id: creatorId, buffer_min: buffer }
        : { url: url.trim(), buffer_min: buffer },
      { onSuccess: () => setUrl('') },
    )
  }
  return (
    <div className="mx-auto max-w-5xl px-8 py-8">
      <PageHeader title={t('live.title')} subtitle={t('live.subtitle')} />
      <div className="grid gap-6">
        <Card className="p-5">
          <form onSubmit={submit} className="grid gap-3">
            <div className="flex flex-wrap gap-2">
              <select
                aria-label={t('live.creator')}
                value={creatorId}
                onChange={(e) => setCreatorId(e.target.value)}
                className="h-9 rounded-lg border border-border bg-surface-2 px-2 text-sm"
              >
                <option value="">{t('live.byLink')}</option>
                {choices.map((c) => (
                  <option key={c.id} value={c.id}>
                    {(c.live?.live ? '● ' : '') + (c.display_name ?? c.handle)}
                  </option>
                ))}
              </select>
              {!creatorId && (
                <input
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  placeholder={t('live.urlPh')}
                  aria-label={t('live.url')}
                  className="h-9 min-w-64 flex-1 rounded-lg border border-border bg-surface-2 px-3 text-sm"
                />
              )}
              <label className="flex items-center gap-1.5 text-xs text-muted">
                {t('live.keep')}
                <select
                  value={buffer}
                  onChange={(e) => setBuffer(Number(e.target.value))}
                  className="h-9 rounded-lg border border-border bg-surface-2 px-2 text-sm text-fg"
                >
                  {BUFFERS.map((m) => (
                    <option key={m} value={m}>
                      {t('live.minutes', { n: m })}
                    </option>
                  ))}
                </select>
              </label>
              <Button type="submit" disabled={start.isPending || (!creatorId && !url.trim())}>
                {start.isPending ? (
                  <Loader2 size={14} className="animate-spin" aria-hidden />
                ) : (
                  <Radio size={14} aria-hidden />
                )}
                {t('live.start')}
              </Button>
            </div>
            <p className="text-xs text-muted">{t('live.help')}</p>
            {start.error && (
              <p role="alert" className="text-sm text-danger">
                {start.error.message}
              </p>
            )}
          </form>
        </Card>

        <Card>
          <CardHeader title={t('live.sessions', { n: list.length })} />
          {list.length === 0 && !sessions.isLoading ? (
            <p className="px-5 py-10 text-center text-sm text-muted">{t('live.empty')}</p>
          ) : (
            <ul className="divide-y divide-border">
              {list.map((s) => (
                <SessionRow key={s.id} s={s} />
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  )
}

function stateOf(s: LiveSession): { tone: Tone; key: string } {
  if (s.status === 'failed') return { tone: 'danger', key: 'failed' }
  if (s.status === 'stopped') return { tone: 'neutral', key: 'stopped' }
  if (s.state === 'reconnecting') return { tone: 'warn', key: 'reconnecting' }
  if (s.status === 'waiting' || s.state === 'starting') return { tone: 'info', key: 'starting' }
  return { tone: 'danger', key: 'recording' }
}

function SessionRow({ s }: { s: LiveSession }) {
  const { t } = useTranslation()
  const stop = useStopLive()
  const del = useDeleteLive()
  const clip = useClipLive()
  const [len, setLen] = useState(30)
  const [confirming, setConfirming] = useState(false)
  const st = stateOf(s)
  const active = s.status === 'recording' || s.status === 'waiting'
  return (
    <li data-testid="live-row" className="px-5 py-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={st.tone}>{t(`live.state.${st.key}`)}</Badge>
        <h3 className="min-w-0 flex-1 truncate text-sm font-medium" title={s.title ?? s.url}>
          {s.creator_name ? `${s.creator_name} · ` : ''}
          {s.title ?? s.url}
        </h3>
      </div>
      <p className="mt-1 text-xs text-muted">
        {t('live.buffered', {
          have: formatClock(s.buffered_s),
          keep: formatClock(s.buffer_s),
          size: formatBytes(s.buffer_bytes),
        })}
        {s.started_at &&
          ` · ${t('live.since', { time: new Date(s.started_at).toLocaleTimeString() })}`}
      </p>
      {s.error && <p className="mt-1 text-xs text-danger">{s.error}</p>}
      <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
        <label className="flex items-center gap-1 text-xs text-muted">
          <select
            aria-label={t('live.clipLength')}
            value={len}
            onChange={(e) => setLen(Number(e.target.value))}
            className="h-8 rounded-md border border-border bg-surface-2 px-1.5 text-xs text-fg"
          >
            {CLIP_LENGTHS.map((n) => (
              <option key={n} value={n}>
                {t('live.lastSeconds', { n })}
              </option>
            ))}
          </select>
        </label>
        <Button
          size="sm"
          disabled={clip.isPending || s.buffered_s < 5}
          onClick={() => clip.mutate({ id: s.id, before_s: len })}
        >
          {clip.isPending ? (
            <Loader2 size={14} className="animate-spin" aria-hidden />
          ) : (
            <Scissors size={14} aria-hidden />
          )}
          {t('live.clip')}
        </Button>
        {active && (
          <Button size="sm" variant="secondary" onClick={() => stop.mutate(s.id)}>
            <CircleStop size={14} aria-hidden /> {t('live.stop')}
          </Button>
        )}
        {!confirming ? (
          <Button
            size="sm"
            variant="ghost"
            className="text-danger hover:bg-danger/10"
            onClick={() => setConfirming(true)}
          >
            <Trash2 size={14} aria-hidden /> {t('live.delete')}
          </Button>
        ) : (
          <span className="flex items-center gap-1.5 text-xs">
            {t('live.deleteConfirm')}
            <Button size="sm" variant="danger" onClick={() => del.mutate(s.id)}>
              {t('live.delete')}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>
              {t('live.keepIt')}
            </Button>
          </span>
        )}
      </div>
      {clip.data && (
        <p className="mt-2 text-xs text-ok">
          {t('live.clipped')}{' '}
          <Link to={`/sources/${clip.data.source_id}`} className="text-accent hover:underline">
            {clip.data.title}
          </Link>
        </p>
      )}
      {clip.error && <p className="mt-2 text-xs text-danger">{clip.error.message}</p>}
    </li>
  )
}
