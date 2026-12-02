import { CheckCircle2, ExternalLink, Loader2, Plug, Unplug, XCircle } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { Trans, useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { Badge, Button, Card, CardHeader } from '@/components/ui'
import {
  useConnectYouTube,
  useDisconnectYouTube,
  useSaveYouTubeClient,
  useTestYouTube,
  useYouTube,
} from '@/lib/integrations'
import { toast } from '@/lib/toast'

const input = 'h-9 w-full rounded-lg border border-border bg-surface-2 px-3 text-sm'
const CONSOLE = 'https://console.cloud.google.com/'
const STEPS = ['project', 'api', 'consent', 'publish', 'client', 'paste'] as const

/** Settings › YouTube: the user's own Google OAuth client, then Connect. */
export function YouTubeCard() {
  const { t } = useTranslation()
  const yt = useYouTube()
  const save = useSaveYouTubeClient()
  const connect = useConnectYouTube()
  const test = useTestYouTube()
  const disconnect = useDisconnectYouTube()
  const [params, setParams] = useSearchParams()
  const [clientId, setClientId] = useState<string | null>(null)
  const [secret, setSecret] = useState('')
  const d = yt.data

  // Google sent the browser back here: say how it went, once
  useEffect(() => {
    const ok = params.get('youtube')
    const err = params.get('youtube_error')
    if (!ok && !err) return
    if (ok) toast.ok(t('youtube.connected'))
    if (err)
      toast.error(err === 'access_denied' ? t('youtube.denied') : t('youtube.failed', { err }))
    params.delete('youtube')
    params.delete('youtube_error')
    setParams(params, { replace: true })
    document.getElementById('youtube')?.scrollIntoView()
  }, [params, setParams, t])

  const submit = (e: FormEvent) => {
    e.preventDefault()
    save.mutate(
      { client_id: (clientId ?? d?.client_id ?? '').trim(), client_secret: secret.trim() || null },
      {
        onSuccess: () => {
          setSecret('')
          setClientId(null)
          toast.ok(t('youtube.saved'))
        },
      },
    )
  }

  const statusBadge = !d ? null : d.connected ? (
    d.status === 'error' ? (
      <Badge tone="danger">{t('youtube.status.error')}</Badge>
    ) : (
      <Badge tone="ok">{t('youtube.status.ok')}</Badge>
    )
  ) : (
    <Badge>{t('youtube.status.off')}</Badge>
  )

  return (
    <Card id="youtube">
      <CardHeader title={t('youtube.title')} action={statusBadge} />
      <div className="space-y-5 p-5 text-sm">
        <p className="text-xs text-muted">{t('youtube.intro')}</p>

        {d?.connected && d.channel && (
          <div className="flex flex-wrap items-center gap-3 rounded-lg border border-border p-3">
            <CheckCircle2 size={16} className="text-ok" aria-hidden />
            <div className="min-w-0 flex-1">
              <p className="font-medium">{d.channel.title}</p>
              <p className="text-xs text-muted">{d.channel.handle || d.channel.id}</p>
            </div>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => test.mutate()}
              disabled={test.isPending}
            >
              {test.isPending && <Loader2 size={13} className="animate-spin" aria-hidden />}
              {t('youtube.test')}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => disconnect.mutate()}
              disabled={disconnect.isPending}
            >
              <Unplug size={13} aria-hidden />
              {t('youtube.disconnect')}
            </Button>
          </div>
        )}
        {d?.connected && !d.analytics && (
          <p className="rounded-md bg-warn/10 p-2 text-xs text-warn">
            {t('youtube.needAnalytics')}
          </p>
        )}
        {test.isSuccess && <p className="text-xs text-ok">{t('youtube.testOk')}</p>}
        {(test.error || d?.error) && (
          <p className="flex items-start gap-1.5 text-xs text-danger">
            <XCircle size={14} className="mt-px shrink-0" aria-hidden />
            {test.error?.message ?? d?.error}
          </p>
        )}

        <details className="rounded-lg border border-border p-3" open={!d?.client_id}>
          <summary className="cursor-pointer font-medium">{t('youtube.howTitle')}</summary>
          <ol className="mt-3 list-decimal space-y-2 pl-5 text-xs text-muted">
            {STEPS.map((s) => (
              <li key={s}>
                <Trans
                  i18nKey={`youtube.how.${s}`}
                  values={{ uri: d?.redirect_uri ?? '' }}
                  components={{
                    b: <b className="text-fg" />,
                    code: <code className="break-all text-fg" />,
                  }}
                />
              </li>
            ))}
          </ol>
          <a
            href={CONSOLE}
            target="_blank"
            rel="noreferrer"
            className="mt-3 inline-flex items-center gap-1 text-xs font-medium text-accent hover:underline"
          >
            {t('youtube.openConsole')} <ExternalLink size={12} aria-hidden />
          </a>
          <p className="mt-3 rounded-md bg-warn/10 p-2 text-xs text-warn">{t('youtube.private')}</p>
        </details>

        <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
          <label className="block space-y-1">
            <span className="text-xs font-medium">{t('youtube.clientId')}</span>
            <input
              value={clientId ?? d?.client_id ?? ''}
              onChange={(e) => setClientId(e.target.value)}
              placeholder="1234-abc.apps.googleusercontent.com"
              autoComplete="off"
              spellCheck={false}
              className={input}
            />
          </label>
          <label className="block space-y-1">
            <span className="text-xs font-medium">{t('youtube.secret')}</span>
            <input
              type="password"
              value={secret}
              onChange={(e) => setSecret(e.target.value)}
              placeholder={d?.has_client_secret ? t('youtube.secretKept') : 'GOCSPX-…'}
              autoComplete="off"
              className={input}
            />
          </label>
          {save.error && <p className="text-xs text-danger sm:col-span-2">{save.error.message}</p>}
          <div className="flex flex-wrap gap-2 sm:col-span-2">
            <Button
              type="submit"
              variant="secondary"
              disabled={save.isPending || !(clientId ?? d?.client_id)}
            >
              {t('youtube.saveClient')}
            </Button>
            <Button
              type="button"
              onClick={() => connect.mutate()}
              disabled={connect.isPending || !d?.client_id || !d.has_client_secret}
            >
              {connect.isPending ? (
                <Loader2 size={14} className="animate-spin" aria-hidden />
              ) : (
                <Plug size={14} aria-hidden />
              )}
              {d?.connected ? t('youtube.reconnect') : t('youtube.connect')}
            </Button>
          </div>
        </form>
      </div>
    </Card>
  )
}
