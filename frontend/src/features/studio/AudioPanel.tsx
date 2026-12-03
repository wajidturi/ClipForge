/** Studio "Audio" tab: meme moments (sound + visual hit), voice-over and a music bed. */
import { Play, Plus, Trash2, Wand2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui'
import type { Scene } from '@/lib/api/client'
import type { AudioCatalog } from '@/lib/audio'
import { cn } from '@/lib/utils'
import { SFX_DB, audioOf, bedUrl, sfxUrl } from './audio'
import { Row, Section, Select, Slider, Toggle } from './controls'
import type { Edit } from './edit'
import { VoiceSection } from './VoiceSection'

type Audio = Scene['audio']
type Meme = Audio['memes'][number]

const newId = () => Math.random().toString(16).slice(2, 12)

function setAudio(e: Edit, fn: (a: Audio) => Audio, transient = false) {
  e.update((s) => ({ ...s, audio: fn(audioOf(s)) }), transient)
}

export function AudioPanel({ e, catalog }: { e: Edit; catalog: AudioCatalog }) {
  const { t } = useTranslation()
  const audio = audioOf(e.scene)
  const mu = audio.music
  const moodOf = (id: string) => catalog.moods.find((m) => m.id === id)

  const addMeme = (mood: string, at: number) => {
    const m = moodOf(mood)
    if (!m) return
    const meme: Meme = {
      id: newId(),
      t: Math.round(Math.max(0, Math.min(e.duration - 0.1, at)) * 100) / 100,
      mood: m.id as Meme['mood'],
      sfx: m.sfx as Meme['sfx'],
      visual: m.visual as Meme['visual'],
      volume: 0,
    }
    setAudio(e, (a) => ({ ...a, memes: [...a.memes, meme].sort((x, y) => x.t - y.t) }))
    void e.player?.load(sfxUrl(meme.sfx))
  }
  // the user's own sound files (data/sounds): added as a plain sound, no visual hit
  const mine = catalog.sfx.filter((x) => x.id.startsWith('mine_'))
  const soundName = (id: string) => catalog.sfx.find((x) => x.id === id)?.name ?? id
  const addSound = (sfx: string, at: number) => {
    const meme: Meme = {
      id: newId(),
      t: Math.round(Math.max(0, Math.min(e.duration - 0.1, at)) * 100) / 100,
      mood: 'funny',
      sfx: sfx as Meme['sfx'],
      visual: 'none',
      volume: 0,
    }
    setAudio(e, (a) => ({ ...a, memes: [...a.memes, meme].sort((x, y) => x.t - y.t) }))
    void e.player?.load(sfxUrl(sfx))
  }
  const setMeme = (id: string, p: Partial<Meme>, transient = false) =>
    setAudio(
      e,
      (a) => ({ ...a, memes: a.memes.map((m) => (m.id === id ? { ...m, ...p } : m)) }),
      transient,
    )
  const peak = e.peaks?.[0]
  const suggested = (e.reaction && catalog.reaction_moods[e.reaction]) || 'shock'
  const full = audio.memes.length >= 12

  return (
    <>
      <Section title={t('audio.memes')}>
        <p className="text-2xs text-muted">{t('audio.memesHelp', { t: e.time.toFixed(1) })}</p>
        <div className="grid grid-cols-3 gap-1.5">
          {catalog.moods.map((m) => (
            <button
              key={m.id}
              type="button"
              disabled={full}
              onClick={() => addMeme(m.id, e.time)}
              className="flex items-center gap-1 rounded-md border border-border px-1.5 py-1 text-2xs hover:border-accent hover:bg-accent/8 disabled:opacity-40"
              title={t('audio.addAt', { t: e.time.toFixed(1) })}
            >
              <span aria-hidden>{m.emoji}</span>
              <span className="truncate">{t(`audio.mood.${m.id}`, { defaultValue: m.name })}</span>
            </button>
          ))}
        </div>
        {peak != null && (
          <Button
            size="sm"
            variant="secondary"
            disabled={full}
            onClick={() => addMeme(suggested, peak)}
          >
            <Wand2 size={13} aria-hidden />
            {t('audio.atPeak', {
              mood: moodOf(suggested)?.emoji ?? '',
              t: peak.toFixed(1),
            })}
          </Button>
        )}
        {mine.length > 0 && (
          <div className="space-y-1.5 border-t border-border pt-3">
            <p className="text-xs font-medium">{t('audio.mySounds')}</p>
            <ul className="grid grid-cols-2 gap-1.5">
              {mine.map((x) => (
                <li
                  key={x.id}
                  className="flex min-w-0 items-center rounded-md border border-border transition-colors hover:border-accent/60"
                >
                  <button
                    type="button"
                    className="shrink-0 rounded-l-md p-1.5 text-muted hover:bg-surface-2 hover:text-fg"
                    aria-label={t('audio.listenTo', { name: x.name })}
                    onClick={() => void e.player?.audition(sfxUrl(x.id), SFX_DB)}
                  >
                    <Play size={12} aria-hidden />
                  </button>
                  <button
                    type="button"
                    disabled={full}
                    onClick={() => addSound(x.id, e.time)}
                    title={t('audio.addSound', { name: x.name, t: e.time.toFixed(1) })}
                    className="flex min-w-0 flex-1 items-center gap-1 rounded-r-md py-1 pr-1.5 text-left text-2xs hover:bg-accent/8 disabled:opacity-40"
                  >
                    <span className="truncate">{x.name}</span>
                    <Plus size={11} className="ml-auto shrink-0 text-muted" aria-hidden />
                  </button>
                </li>
              ))}
            </ul>
            <p className="text-2xs text-muted">{t('audio.mySoundsHelp')}</p>
          </div>
        )}
        {audio.memes.length > 0 && (
          <ul className="space-y-2">
            {audio.memes.map((m) => (
              <li key={m.id} className="space-y-1.5 rounded-lg border border-border p-2">
                <div className="flex items-center gap-2 text-xs">
                  {m.sfx.startsWith('mine_') ? (
                    <span className="truncate font-medium">{soundName(m.sfx)}</span>
                  ) : (
                    <>
                      <span aria-hidden>{moodOf(m.mood)?.emoji}</span>
                      <span className="font-medium">
                        {t(`audio.mood.${m.mood}`, { defaultValue: moodOf(m.mood)?.name })}
                      </span>
                    </>
                  )}
                  <button
                    type="button"
                    className="text-accent tabular-nums hover:underline"
                    onClick={() => e.seek?.(Math.max(0, m.t - 1))}
                    title={t('audio.jump')}
                  >
                    {m.t.toFixed(1)}s
                  </button>
                  <span className="ml-auto flex gap-0.5">
                    <button
                      type="button"
                      className="rounded p-1 text-muted hover:bg-surface-2 hover:text-fg"
                      aria-label={t('audio.listen')}
                      onClick={() => void e.player?.audition(sfxUrl(m.sfx), SFX_DB + m.volume)}
                    >
                      <Play size={13} />
                    </button>
                    <button
                      type="button"
                      className="rounded p-1 text-muted hover:bg-danger/8 hover:text-danger"
                      aria-label={t('cz.delete')}
                      onClick={() =>
                        setAudio(e, (a) => ({ ...a, memes: a.memes.filter((x) => x.id !== m.id) }))
                      }
                    >
                      <Trash2 size={13} />
                    </button>
                  </span>
                </div>
                <Row label={t('audio.time')}>
                  <Slider
                    label={t('audio.time')}
                    value={m.t}
                    min={0}
                    max={Math.max(0.1, e.duration - 0.1)}
                    step={0.05}
                    format={(v) => `${v.toFixed(2)}s`}
                    onChange={(v) => setMeme(m.id, { t: v }, true)}
                    onCommit={e.commit}
                  />
                </Row>
                <Row label={t('audio.sound')}>
                  <Select
                    label={t('audio.sound')}
                    value={m.sfx}
                    options={catalog.sfx.map((s) => ({
                      id: s.id as Meme['sfx'],
                      label: t(`audio.sfx.${s.id}`, { defaultValue: s.name }),
                    }))}
                    onChange={(v) => {
                      setMeme(m.id, { sfx: v })
                      void e.player?.load(sfxUrl(v))
                    }}
                  />
                </Row>
                <Row label={t('audio.visual')}>
                  <Select
                    label={t('audio.visual')}
                    value={m.visual}
                    options={catalog.visuals.map((v) => ({
                      id: v as Meme['visual'],
                      label: t(`audio.visuals.${v}`),
                    }))}
                    onChange={(v) => setMeme(m.id, { visual: v })}
                  />
                </Row>
                <Row label={t('audio.volume')}>
                  <Slider
                    label={t('audio.volume')}
                    value={m.volume}
                    min={-18}
                    max={6}
                    format={(v) => `${v > 0 ? '+' : ''}${v}dB`}
                    onChange={(v) => setMeme(m.id, { volume: v }, true)}
                    onCommit={e.commit}
                  />
                </Row>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <VoiceSection e={e} />

      <Section title={t('audio.music')}>
        <div className="grid grid-cols-5 gap-1" role="radiogroup" aria-label={t('audio.music')}>
          {(['none', ...catalog.beds.map((b) => b.id)] as Audio['music']['bed'][]).map((id) => (
            <button
              key={id}
              type="button"
              role="radio"
              aria-checked={mu.bed === id}
              onClick={() => {
                setAudio(e, (a) => ({ ...a, music: { ...a.music, bed: id } }))
                if (id !== 'none') void e.player?.load(bedUrl(id))
              }}
              className={cn(
                'rounded-md border px-1 py-1.5 text-2xs font-medium transition',
                mu.bed === id
                  ? 'border-accent bg-accent/10 text-fg'
                  : 'border-border text-muted hover:text-fg',
              )}
            >
              {t(`audio.bed.${id}`)}
            </button>
          ))}
        </div>
        {mu.bed !== 'none' && (
          <>
            <Row label={t('audio.volume')}>
              <Slider
                label={t('audio.volume')}
                value={mu.volume}
                min={-30}
                max={0}
                format={(v) => `${v}dB`}
                onChange={(v) =>
                  setAudio(e, (a) => ({ ...a, music: { ...a.music, volume: v } }), true)
                }
                onCommit={e.commit}
              />
            </Row>
            <Row label={t('audio.duck')}>
              <Toggle
                label={t('audio.duck')}
                checked={mu.duck}
                onChange={(v) => setAudio(e, (a) => ({ ...a, music: { ...a.music, duck: v } }))}
              />
            </Row>
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant="secondary"
                onClick={() => void e.player?.audition(bedUrl(mu.bed), mu.volume + 10)}
              >
                <Play size={13} aria-hidden /> {t('audio.listen')}
              </Button>
              <span className="text-2xs text-muted">{t('audio.duckHelp')}</span>
            </div>
          </>
        )}
        {audio.memes.length === 0 && mu.bed === 'none' && (
          <p className="text-2xs text-muted">
            <Plus size={11} className="inline" aria-hidden /> {t('audio.empty')}
          </p>
        )}
      </Section>
    </>
  )
}
