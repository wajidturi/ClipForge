import { CircleStop, Loader2, MessageSquare, Radio, Scissors, Trash2, Zap } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, Card, CardHeader, type Tone } from '@/components/ui'
import type { ChatSpike, LiveChat, LiveSession, TemplateChoice } from '@/lib/api/client'
import { useCreators } from '@/lib/creators'
import {
  useClipLive,
  useClipSpike,
  useDeleteLive,
  useLiveSessions,
  useLiveSpikes,
  usePatchLive,
  useStartLive,
  useStopLive,
} from '@/lib/live'
import { useRenderOptions } from '@/lib/runs'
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
  const [autoShorts, setAutoShorts] = useState(false)
  const [template, setTemplate] = useState<TemplateChoice>('auto')
  const list = sessions.data ?? []
  const choices = (creators.data ?? []).filter((c) => c.clip_policy !== 'denied')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    start.mutate(
      {
        ...(creatorId ? { creator_id: creatorId } : { url: url.trim() }),
        buffer_min: buffer,
        ...(autoShorts ? { auto_shorts: true, template } : {}),
      },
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
            <AutoShorts
              enabled={autoShorts}
              template={template}
              onChange={(on, tpl) => {
                setAutoShorts(on)
                setTemplate(tpl)
              }}
            />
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
  const patch = usePatchLive()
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
      {s.chat && <ChatLine chat={s.chat} />}
      {active && (
        <div className="mt-1.5">
          <AutoShorts
            enabled={!!s.auto_shorts}
            template={s.template ?? 'auto'}
            busy={patch.isPending}
            onChange={(on, tpl) => patch.mutate({ id: s.id, auto_shorts: on, template: tpl })}
          />
        </div>
      )}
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
      {(s.spikes ?? 0) > 0 && <Spikes sessionId={s.id} count={s.spikes ?? 0} />}
    </li>
  )
}

function ChatLine({ chat }: { chat: LiveChat }) {
  const { t } = useTranslation()
  const reading = chat.state === 'reading'
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
      <MessageSquare size={12} aria-hidden />
      <span>{t('live.chat.label')}:</span>
      {reading ? (
        <>
          <span data-testid="chat-rate" className="font-medium text-fg">
            {t('live.chat.rate', { rate: Math.round(chat.rate) })}
          </span>
          <span>
            {chat.baseline == null
              ? t('live.chat.warming')
              : t('live.chat.usual', { n: Math.round(chat.baseline) })}
          </span>
          <span>· {t('live.chat.messages', { n: chat.messages })}</span>
          <Sparkline points={chat.history} label={t('live.chat.graph')} />
        </>
      ) : (
        <span>{t(`live.chat.${chat.state}`, { defaultValue: chat.state })}</span>
      )}
      {chat.error && !reading && <span className="text-danger">{chat.error}</span>}
    </div>
  )
}

function Sparkline({ points, label }: { points: number[]; label: string }) {
  if (points.length < 2) return null
  const w = 160
  const h = 22
  const max = Math.max(...points, 1)
  const step = w / (points.length - 1)
  const d = points
    .map(
      (p, i) =>
        `${i ? 'L' : 'M'}${(i * step).toFixed(1)},${(h - (p / max) * (h - 2) - 1).toFixed(1)}`,
    )
    .join(' ')
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} role="img" aria-label={label}>
      <path d={d} fill="none" stroke="currentColor" strokeWidth={1.25} className="text-accent" />
    </svg>
  )
}

function Spikes({ sessionId, count }: { sessionId: string; count: number }) {
  const { t } = useTranslation()
  const spikes = useLiveSpikes(sessionId, count)
  const clip = useClipSpike()
  return (
    <div className="mt-3 rounded-lg border border-border bg-surface-2/50 p-3">
      <h4 className="flex items-center gap-1.5 text-xs font-medium">
        <Zap size={12} className="text-warn" aria-hidden /> {t('live.spikes', { n: count })}
      </h4>
      <p className="mt-0.5 text-[11px] text-muted">{t('live.spikesHelp')}</p>
      <ul className="mt-2 grid gap-2">
        {(spikes.data ?? []).map((sp) => (
          <li
            key={sp.id}
            data-testid="spike-row"
            className="flex flex-wrap items-center gap-2 text-xs"
          >
            <span className="tabular-nums text-muted">{new Date(sp.t).toLocaleTimeString()}</span>
            <Badge tone="warn">
              {t('live.spikeRate', { ratio: sp.ratio.toFixed(1), rate: Math.round(sp.rate) })}
            </Badge>
            <span className="flex min-w-0 flex-1 flex-wrap gap-1">
              {sp.top_lines.slice(0, 3).map(({ text: line, count: n }) => (
                <span
                  key={line}
                  className="max-w-48 truncate rounded bg-surface px-1.5 py-0.5"
                  title={`${line} ×${n}`}
                >
                  {line} <span className="text-muted">×{n}</span>
                </span>
              ))}
            </span>
            {sp.source_id ? (
              <SpikeDone sp={sp} />
            ) : (
              <Button
                size="sm"
                variant="secondary"
                disabled={clip.isPending}
                onClick={() => clip.mutate({ id: sessionId, spikeId: sp.id })}
              >
                <Scissors size={12} aria-hidden /> {t('live.clipSpike')}
              </Button>
            )}
          </li>
        ))}
      </ul>
      {clip.error && <p className="mt-2 text-xs text-danger">{clip.error.message}</p>}
    </div>
  )
}

function AutoShorts({
  enabled,
  template,
  busy,
  onChange,
}: {
  enabled: boolean
  template: TemplateChoice
  busy?: boolean
  onChange: (enabled: boolean, template: TemplateChoice) => void
}) {
  const { t } = useTranslation()
  const opts = useRenderOptions()
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      <label className="flex items-center gap-1.5 font-medium" title={t('live.auto.help')}>
        <input
          type="checkbox"
          checked={enabled}
          disabled={busy}
          onChange={(e) => onChange(e.target.checked, template)}
          className="size-4 accent-accent"
        />
        <Zap size={12} className="text-warn" aria-hidden />
        {t('live.auto.label')}
      </label>
      {enabled && (
        <select
          aria-label={t('live.auto.template')}
          value={template}
          disabled={busy}
          onChange={(e) => onChange(true, e.target.value as TemplateChoice)}
          className="h-8 rounded-md border border-border bg-surface-2 px-1.5 text-xs"
        >
          <option value="auto">{t('live.auto.automatic')}</option>
          {(opts.data?.templates ?? []).map((tp) => (
            <option key={tp.id} value={tp.id}>
              {tp.name}
            </option>
          ))}
        </select>
      )}
      {enabled && <span className="text-muted">{t('live.auto.help')}</span>}
    </div>
  )
}

function SpikeDone({ sp }: { sp: ChatSpike }) {
  const { t } = useTranslation()
  return (
    <span className="flex items-center gap-2">
      <Link to={`/sources/${sp.source_id}`} className="text-accent hover:underline">
        {t('live.openClip')}
      </Link>
      {sp.run_id ? (
        <Link to={`/runs/${sp.run_id}`} className="font-medium text-accent hover:underline">
          {t('live.auto.viewShort')}
        </Link>
      ) : sp.auto && sp.source_status === 'failed' ? (
        <span className="text-danger">{t('live.auto.failed')}</span>
      ) : sp.auto ? (
        <span className="flex items-center gap-1 text-muted">
          <Loader2 size={12} className="animate-spin" aria-hidden /> {t('live.auto.making')}
        </span>
      ) : null}
    </span>
  )
}
