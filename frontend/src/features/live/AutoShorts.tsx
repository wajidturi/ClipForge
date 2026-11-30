import { Zap } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { TemplateChoice } from '@/lib/api/client'
import { useRenderOptions } from '@/lib/runs'

/** Auto Shorts switch and template: every chat spike becomes a Short. */
export function AutoShorts({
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
