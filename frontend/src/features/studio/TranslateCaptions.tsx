/** Caption words tab: translate the captions offline (Phase 8f). The result becomes the
 * tab's draft of caption fixes: the word list shows it, any word can be fixed, and it
 * is kept only when rendered. */
import { Languages, Loader2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui'
import { useJob } from '@/lib/jobs'
import { translatedOverrides, useStartTranslate, useTranslateInfo } from '@/lib/translate'

export function TranslateCaptions({
  shortId,
  onResult,
  hasFixes,
}: {
  shortId: string
  onResult: (overrides: Record<string, string>) => void
  hasFixes: boolean
}) {
  const { t } = useTranslation()
  const info = useTranslateInfo(shortId)
  const start = useStartTranslate(shortId)
  const [jobId, setJobId] = useState<string | null>(null)
  const [target, setTarget] = useState<string | null>(null)
  const job = useJob(jobId)
  const applied = useRef<string | null>(null) // the job whose result is in the draft

  const source = info.data?.source ?? 'en'
  const langs = (info.data?.languages ?? []).filter((l) => l.code !== source)
  const chosen = target ?? (source === 'ur' ? 'en' : 'ur')

  const status = job.data?.status
  const refetch = info.refetch
  useEffect(() => {
    if (!jobId || status !== 'succeeded' || applied.current === jobId) return
    const o = translatedOverrides(job.data?.result)
    if (o) onResult(o)
    applied.current = jobId
    void refetch() // the model is there now
  }, [jobId, status, job.data?.result, onResult, refetch])

  const running = start.isPending || status === 'queued' || status === 'running'
  const pct = Math.round(job.data?.progress ?? 0)
  return (
    <div className="space-y-2 rounded-lg border border-border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Languages size={14} aria-hidden className="text-muted" />
        <span className="text-sm font-medium">{t('studio.translate.title')}</span>
        <select
          aria-label={t('studio.translate.language')}
          value={chosen}
          onChange={(e) => setTarget(e.target.value)}
          disabled={running || !langs.length}
          className="h-8 rounded-md border border-border bg-surface-2 px-2 text-xs"
        >
          {langs.map((l) => (
            <option key={l.code} value={l.code}>
              {l.name}
            </option>
          ))}
        </select>
        <Button
          size="sm"
          variant="secondary"
          disabled={running || !langs.length}
          onClick={() =>
            start.mutate(chosen, {
              onSuccess: (j) => setJobId(j.id),
            })
          }
        >
          {running && <Loader2 size={13} className="animate-spin" aria-hidden />}
          {running
            ? `${job.data?.step ?? t('studio.translate.waiting')} ${pct}%`
            : t('studio.translate.go')}
        </Button>
        {hasFixes && !running && (
          <Button size="sm" variant="ghost" onClick={() => onResult({})}>
            {t('studio.translate.original')}
          </Button>
        )}
      </div>
      <p className="text-[11px] text-muted">
        {t('studio.translate.help')}
        {info.data && !info.data.model_ready && ` ${t('studio.translate.download')}`}
      </p>
      {(start.error || status === 'failed') && (
        <p role="alert" className="text-[11px] text-danger">
          {status === 'failed' ? job.data?.error : String(start.error)}
        </p>
      )}
    </div>
  )
}
