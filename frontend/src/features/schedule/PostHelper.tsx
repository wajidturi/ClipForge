import { Check, Copy, Download, ExternalLink } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui'
import { postVideoUrl, UPLOAD_PAGES, useMarkPosted, type ScheduleEntry } from '@/lib/schedule'
import { toast } from '@/lib/toast'

const step =
  'flex h-9 w-full items-center gap-2 rounded-lg border border-border bg-surface-2 px-3 text-xs font-medium hover:bg-surface'

/** TikTok, Instagram, Facebook, X: get the video and caption, post there, then say so. */
export function PostHelper({ entry, onBack }: { entry: ScheduleEntry; onBack: () => void }) {
  const { t } = useTranslation()
  const posted = useMarkPosted()
  const [copied, setCopied] = useState(false)
  const [url, setUrl] = useState('')
  const name = t(`schedule.platform.${entry.platform}`)
  const page = UPLOAD_PAGES[entry.platform]

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(entry.caption_text ?? '')
      setCopied(true)
    } catch {
      toast.error(t('schedule.helper.copyFailed'))
    }
  }

  return (
    <div className="space-y-2">
      <p className="text-muted">{t('schedule.helper.intro', { name })}</p>
      <a href={postVideoUrl(entry.id)} download className={step}>
        <span className="text-muted">1</span>
        <Download size={13} aria-hidden />
        {t('schedule.helper.download')}
      </a>
      <button type="button" onClick={() => void copy()} className={step}>
        <span className="text-muted">2</span>
        {copied ? (
          <Check size={13} className="text-ok" aria-hidden />
        ) : (
          <Copy size={13} aria-hidden />
        )}
        {copied ? t('schedule.helper.copied') : t('schedule.helper.copy')}
      </button>
      {page && (
        <a href={page} target="_blank" rel="noreferrer" className={step}>
          <span className="text-muted">3</span>
          <ExternalLink size={13} aria-hidden />
          {t('schedule.helper.open', { name })}
        </a>
      )}
      <p className="text-muted">
        {t(`schedule.helper.tip.${entry.platform}`, { defaultValue: '' })}
      </p>
      <div className="space-y-1.5 border-t border-border pt-2">
        <label className="block space-y-1">
          <span className="text-muted">{t('schedule.helper.link')}</span>
          <input
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://…"
            className="h-8 w-full rounded-md border border-border bg-surface px-2 text-xs"
          />
        </label>
        <div className="flex gap-1.5">
          <Button
            size="sm"
            onClick={() => posted.mutate({ id: entry.id, url: url.trim() || null })}
            disabled={posted.isPending}
          >
            <Check size={13} aria-hidden />
            {t('schedule.helper.done')}
          </Button>
          <Button size="sm" variant="ghost" onClick={onBack}>
            {t('schedule.send.back')}
          </Button>
        </div>
      </div>
    </div>
  )
}
