/** Gaming or Podcast: how moments are picked and which templates fit (Add source, Create). */
import { Gamepad2, Mic } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { segmented } from '@/components/styles'
import type { ContentType } from '@/lib/api/client'
import { cn } from '@/lib/utils'

const CONTENT_TYPES: ContentType[] = ['gaming', 'podcast']

export function ContentTypePicker({
  value,
  onChange,
  help = true,
}: {
  value: ContentType
  onChange: (v: ContentType) => void
  help?: boolean
}) {
  const { t } = useTranslation()
  return (
    <div className="text-sm">
      <span className="mb-1 block font-medium">{t('content.label')}</span>
      <div role="radiogroup" aria-label={t('content.label')} className={segmented.group}>
        {CONTENT_TYPES.map((c) => (
          <button
            key={c}
            type="button"
            role="radio"
            aria-checked={value === c}
            onClick={() => onChange(c)}
            className={cn(segmented.item(value === c), 'h-8 gap-1.5 px-3 text-sm')}
          >
            {c === 'podcast' ? <Mic size={14} aria-hidden /> : <Gamepad2 size={14} aria-hidden />}
            {t(`content.${c}`)}
          </button>
        ))}
      </div>
      {help && <span className="mt-1 block text-xs text-muted">{t(`content.help.${value}`)}</span>}
    </div>
  )
}
