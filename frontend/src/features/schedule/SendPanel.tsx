import { useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ExternalLink, Loader2, Send } from 'lucide-react'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, Progress } from '@/components/ui'
import { useConfirmSend, useSendPreview } from '@/lib/integrations'
import { useJob } from '@/lib/jobs'
import type { ScheduleEntry } from '@/lib/schedule'
import { formatBytes } from '@/lib/utils'

/** Where a post stands once it has been confirmed (sending, sent, failed). */
export function SendState({ entry }: { entry: ScheduleEntry }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const job = useJob(entry.send_job_id)
  const running = job.data && (job.data.status === 'queued' || job.data.status === 'running')
  const done = job.data?.status
  useEffect(() => {
    // the job ended: the post's row changed (sent / failed)
    if (done && done !== 'queued' && done !== 'running')
      void qc.invalidateQueries({ queryKey: ['schedule'] })
  }, [done, qc])

  if (entry.status === 'sent')
    return (
      <div className="space-y-1 rounded-lg border border-ok/40 bg-ok/8 p-3 text-xs">
        <Badge tone="ok">{t('schedule.send.sent')}</Badge>
        {entry.external_url && (
          <a
            href={entry.external_url}
            target="_blank"
            rel="noreferrer"
            className="flex items-center gap-1 font-medium text-accent hover:underline"
          >
            {t('schedule.send.open')} <ExternalLink size={12} aria-hidden />
          </a>
        )}
      </div>
    )
  if (entry.status === 'sending' || entry.status === 'approved' || running)
    return (
      <div className="space-y-2 rounded-lg border border-border p-3 text-xs">
        <p>{t('schedule.send.sending', { pct: Math.round(job.data?.progress ?? 0) })}</p>
        <Progress value={job.data?.progress ?? 0} />
      </div>
    )
  if (entry.status === 'failed')
    return (
      <p className="flex items-start gap-1.5 rounded-lg border border-danger/40 bg-danger/8 p-3 text-xs text-danger">
        <AlertTriangle size={14} className="mt-px shrink-0" aria-hidden />
        <span>
          <b>{t('schedule.send.failed')}:</b> {entry.error}
        </span>
      </p>
    )
  return null
}

/** What a confirm would send; nothing goes out before "Confirm send". */
export function SendPanel({ entry, onBack }: { entry: ScheduleEntry; onBack: () => void }) {
  const { t, i18n } = useTranslation()
  const preview = useSendPreview(entry.id)
  const send = useConfirmSend()
  const p = preview.data
  const row = (label: string, value: React.ReactNode) => (
    <div className="grid grid-cols-[6.5rem_1fr] gap-2">
      <dt className="text-muted">{label}</dt>
      <dd className="min-w-0 break-words whitespace-pre-line">{value}</dd>
    </div>
  )
  return (
    <div className="space-y-3 text-xs">
      {preview.isLoading && <p className="text-muted">{t('schedule.send.loading')}</p>}
      {preview.error && <p className="text-danger">{preview.error.message}</p>}
      {p && (
        <>
          <dl className="max-h-72 space-y-2 overflow-y-auto">
            {row(t('schedule.send.channel'), p.channel?.title ?? '—')}
            {row(t('schedule.send.titleLabel'), p.title)}
            {row(t('schedule.send.description'), p.description || '—')}
            {row(t('schedule.send.tags'), p.tags.join(', ') || '—')}
            {row(
              t('schedule.send.when'),
              p.publish_at
                ? t('schedule.send.whenScheduled', {
                    when: new Date(p.publish_at).toLocaleString(i18n.language, {
                      dateStyle: 'medium',
                      timeStyle: 'short',
                    }),
                  })
                : t('schedule.send.whenNow'),
            )}
            {row(t('schedule.send.size'), formatBytes(p.video_bytes))}
          </dl>
          {p.problems.length > 0 ? (
            <div className="rounded-lg border border-warn/40 bg-warn/8 p-2 text-warn">
              <p className="font-medium">{t('schedule.send.blocked')}</p>
              <ul className="mt-1 list-disc pl-4">
                {p.problems.map((x) => (
                  <li key={x}>{x}</li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="text-muted">{t('schedule.send.privateNote')}</p>
          )}
        </>
      )}
      <div className="flex gap-2">
        <Button
          size="sm"
          disabled={!p || p.problems.length > 0 || send.isPending}
          onClick={() => send.mutate(entry.id, { onSuccess: onBack })}
        >
          {send.isPending ? (
            <Loader2 size={13} className="animate-spin" aria-hidden />
          ) : (
            <Send size={13} aria-hidden />
          )}
          {t('schedule.send.confirm')}
        </Button>
        <Button size="sm" variant="ghost" onClick={onBack}>
          {t('schedule.send.back')}
        </Button>
      </div>
    </div>
  )
}
