/** Studio Audio tab, voice-over: record takes over the playing preview. */
import { Loader2, Mic, Play, Square, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui'
import { uploadVoice } from '@/lib/audio'
import { type Voice, audioOf, micError, voiceUrl } from './audio'
import { Row, Section, Slider } from './controls'
import type { Edit } from './edit'

const MAX_TAKES = 8
const MAX_SECONDS = 115 // the server takes up to 2 minutes
const newId = () => Math.random().toString(16).slice(2, 12)

function setVoices(e: Edit, fn: (v: Voice[]) => Voice[], transient = false) {
  e.update((s) => {
    const a = audioOf(s)
    return { ...s, audio: { ...a, voices: fn(a.voices) } }
  }, transient)
}

export function VoiceSection({ e }: { e: Edit }) {
  const { t } = useTranslation()
  const audio = audioOf(e.scene)
  const [rec, setRec] = useState<{ r: MediaRecorder; at: number } | null>(null)
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const chunks = useRef<Blob[]>([])
  const started = useRef(false) // the preview has started playing for this take

  const stop = () => {
    if (rec && rec.r.state !== 'inactive') rec.r.stop()
    setRec(null)
    e.pause?.()
  }

  // the take ends when the preview stops (paused, or the Short ended)
  const playing = !!e.playing
  useEffect(() => {
    if (!rec) return
    if (playing) started.current = true
    else if (started.current) {
      if (rec.r.state !== 'inactive') rec.r.stop()
      setRec(null)
    }
  }, [playing, rec])
  useEffect(() => {
    if (!rec) return
    const timer = setTimeout(() => {
      if (rec.r.state !== 'inactive') rec.r.stop()
    }, MAX_SECONDS * 1000)
    return () => clearTimeout(timer)
  }, [rec])

  const record = async () => {
    setErr(null)
    if (!e.shortId) return
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setErr(t('audio.voice.unsupported'))
      return
    }
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true },
      })
    } catch (x) {
      setErr(t(micError(x)))
      return
    }
    // where the take starts: the preview's exact position; at the very end the
    // preview would start over, so the take does too
    let at = Math.round((e.now?.() ?? e.time) * 100) / 100
    if (at >= e.duration - 0.25) {
      e.seek?.(0)
      at = 0
    }
    const shortId = e.shortId
    const r = new MediaRecorder(stream)
    chunks.current = []
    r.ondataavailable = (ev) => {
      if (ev.data.size) chunks.current.push(ev.data)
    }
    r.onstop = () => {
      for (const tr of stream.getTracks()) tr.stop()
      const blob = new Blob(chunks.current, { type: r.mimeType || 'audio/webm' })
      setSaving(true)
      uploadVoice(shortId, blob)
        .then((take) => {
          const v: Voice = {
            id: newId(),
            asset_id: take.asset_id,
            t: at,
            seconds: take.seconds,
            volume: 0,
          }
          setVoices(e, (vs) => [...vs, v].sort((x, y) => x.t - y.t))
          void e.player?.load(voiceUrl(take.asset_id))
        })
        .catch((x: unknown) => setErr(x instanceof Error ? x.message : String(x)))
        .finally(() => setSaving(false))
    }
    started.current = false
    r.start(250)
    setRec({ r, at })
    e.play?.()
  }

  const full = audio.voices.length >= MAX_TAKES
  return (
    <Section title={t('audio.voice.title')}>
      <p className="text-2xs text-muted">{t('audio.voice.help')}</p>
      {rec ? (
        <Button size="sm" variant="danger" onClick={stop}>
          <Square size={13} aria-hidden />
          {t('audio.voice.stop', { s: Math.max(0, e.time - rec.at).toFixed(1) })}
        </Button>
      ) : (
        <Button
          size="sm"
          variant="secondary"
          disabled={full || saving || !e.shortId}
          onClick={() => void record()}
        >
          {saving ? (
            <Loader2 size={13} className="animate-spin" aria-hidden />
          ) : (
            <Mic size={13} aria-hidden />
          )}
          {saving ? t('audio.voice.saving') : t('audio.voice.record', { t: e.time.toFixed(1) })}
        </Button>
      )}
      {err && (
        <p role="alert" className="text-2xs text-danger">
          {err}
        </p>
      )}
      {audio.voices.length > 0 && (
        <>
          <ul className="space-y-2">
            {audio.voices.map((v, i) => (
              <li key={v.id} className="space-y-1.5 rounded-lg border border-border p-2">
                <div className="flex items-center gap-2 text-xs">
                  <Mic size={12} aria-hidden className="text-muted" />
                  <span className="font-medium">{t('audio.voice.take', { n: i + 1 })}</span>
                  <button
                    type="button"
                    className="text-accent tabular-nums hover:underline"
                    onClick={() => e.seek?.(Math.max(0, v.t - 1))}
                    title={t('audio.jump')}
                  >
                    {v.t.toFixed(1)}s
                  </button>
                  <span className="text-2xs text-muted">
                    {t('audio.voice.length', { s: v.seconds.toFixed(1) })}
                  </span>
                  <span className="ml-auto flex gap-0.5">
                    <button
                      type="button"
                      className="rounded p-1 text-muted hover:bg-surface-2 hover:text-fg"
                      aria-label={t('audio.listen')}
                      onClick={() => void e.player?.audition(voiceUrl(v.asset_id), v.volume)}
                    >
                      <Play size={13} />
                    </button>
                    <button
                      type="button"
                      className="rounded p-1 text-muted hover:bg-danger/8 hover:text-danger"
                      aria-label={t('cz.delete')}
                      onClick={() => setVoices(e, (vs) => vs.filter((x) => x.id !== v.id))}
                    >
                      <Trash2 size={13} />
                    </button>
                  </span>
                </div>
                <Row label={t('audio.time')}>
                  <Slider
                    label={t('audio.time')}
                    value={v.t}
                    min={0}
                    max={Math.max(0.1, e.duration - 0.1)}
                    step={0.05}
                    format={(x) => `${x.toFixed(2)}s`}
                    onChange={(x) =>
                      setVoices(
                        e,
                        (vs) => vs.map((y) => (y.id === v.id ? { ...y, t: x } : y)),
                        true,
                      )
                    }
                    onCommit={e.commit}
                  />
                </Row>
                <Row label={t('audio.volume')}>
                  <Slider
                    label={t('audio.volume')}
                    value={v.volume}
                    min={-18}
                    max={6}
                    format={(x) => `${x > 0 ? '+' : ''}${x}dB`}
                    onChange={(x) =>
                      setVoices(
                        e,
                        (vs) => vs.map((y) => (y.id === v.id ? { ...y, volume: x } : y)),
                        true,
                      )
                    }
                    onCommit={e.commit}
                  />
                </Row>
              </li>
            ))}
          </ul>
          <Row label={t('audio.voice.duck')}>
            <Slider
              label={t('audio.voice.duck')}
              value={audio.voice_duck}
              min={-30}
              max={0}
              format={(x) => `${x}dB`}
              onChange={(x) =>
                e.update((s) => ({ ...s, audio: { ...audioOf(s), voice_duck: x } }), true)
              }
              onCommit={e.commit}
            />
          </Row>
        </>
      )}
    </Section>
  )
}
