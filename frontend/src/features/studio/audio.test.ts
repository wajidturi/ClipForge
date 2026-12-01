import { describe, expect, it, vi } from 'vitest'
import type { Scene } from '@/lib/api/client'
import {
  AudioPreview,
  VOICE_RAMP_S,
  audioOf,
  clipGainAt,
  decayAt,
  memeZoomAt,
  sfxUrl,
  visualTimes,
  voiceUrl,
} from './audio'

const scene = (memes: Scene['audio']['memes'], bed = 'none') =>
  ({
    audio: { memes, music: { bed, volume: -16, duck: true } },
  }) as unknown as Scene

const meme = (t: number, sfx = 'boom', visual = 'zoom') =>
  ({ id: `m${t}`, t, mood: 'shock', sfx, visual, volume: 0 }) as Scene['audio']['memes'][number]

describe('meme visuals (scene_render twin)', () => {
  it('decays and zooms like the renderer', () => {
    expect(decayAt([2], 2.25, 0.5)).toBeCloseTo(0.5)
    expect(decayAt([2], 3, 0.5)).toBe(0)
    expect(memeZoomAt([3], 3)).toBeCloseTo(1.15) // full push-in at the hit
    expect(memeZoomAt([3], 2.82)).toBeCloseTo(1) // starts 0.12 s before
    expect(memeZoomAt([3], 4.0)).toBeCloseTo(1) // gone after hold + fall
    expect(memeZoomAt([], 3)).toBe(1)
    const memes = [meme(1, 'boom', 'shake'), meme(5, 'boom', 'zoom'), meme(20, 'boom', 'shake')]
    expect(visualTimes(memes, 'shake', 10)).toEqual([1])
  })

  it('gives old scenes an empty audio part', () => {
    expect(audioOf({} as Scene)).toEqual({
      memes: [],
      music: { bed: 'none', volume: -16, duck: true },
      voices: [],
      voice_duck: -12,
    })
  })
})

describe('preview player', () => {
  it('starts a sound when the playhead reaches it, from the right offset', () => {
    const p = new AudioPreview()
    p.setHits({ drumroll: 1.8 })
    const play = vi.fn(() => null)
    ;(p as unknown as { play: typeof play }).play = play
    const s = scene([meme(3), meme(5, 'drumroll')])
    p.tick(2.9, s, false)
    expect(play).not.toHaveBeenCalled()
    p.tick(3.02, s, false)
    expect(play).toHaveBeenCalledTimes(1)
    expect(play.mock.calls[0]).toEqual([sfxUrl('boom'), expect.closeTo(0.02, 5), -6])
    p.tick(3.21, s, false) // the drum roll starts 1.8 s before its hit (5 s)
    expect(play).toHaveBeenLastCalledWith(sfxUrl('drumroll'), expect.closeTo(0.01, 5), -6)
    play.mockClear()
    p.tick(4, s, true) // muted: nothing
    expect(play).not.toHaveBeenCalled()
  })
})

describe('voice-over (8e)', () => {
  const withVoices = (voices: { t: number; seconds: number }[], duck = -12) =>
    ({
      audio: {
        memes: [],
        music: { bed: 'none', volume: -16, duck: true },
        voices: voices.map((v, i) => ({ id: `v${i}`, asset_id: `a${i}`, volume: 0, ...v })),
        voice_duck: duck,
      },
    }) as unknown as Scene

  it('dips the clip like the renderer (voice_gain_expr)', () => {
    const s = withVoices([{ t: 2, seconds: 2 }])
    const low = 10 ** (-12 / 20)
    expect(clipGainAt(s, 1)).toBe(1)
    expect(clipGainAt(s, 3)).toBeCloseTo(low)
    expect(clipGainAt(s, 2 - VOICE_RAMP_S / 2)).toBeCloseTo((1 + low) / 2) // half way down
    expect(clipGainAt(s, 4 + VOICE_RAMP_S + 0.01)).toBe(1)
    expect(clipGainAt(s, 3, 1.5)).toBe(1) // starts after the end of the Short
    expect(clipGainAt({} as Scene, 3)).toBe(1)
  })

  it('plays takes from where the playhead is', () => {
    const p = new AudioPreview()
    const play = vi.fn(() => null)
    ;(p as unknown as { play: typeof play }).play = play
    const s = withVoices([{ t: 2, seconds: 3 }])
    p.tick(1.9, s, false)
    p.tick(2.05, s, false)
    expect(play).toHaveBeenLastCalledWith(voiceUrl('a0'), expect.closeTo(0.05, 5), 0)
  })

  it('fills in voices for scenes saved in 8d', () => {
    const a = audioOf({ audio: { memes: [], music: { bed: 'hype' } } } as unknown as Scene)
    expect(a.voices).toEqual([])
    expect(a.voice_duck).toBe(-12)
    expect(a.music.bed).toBe('hype')
  })
})
