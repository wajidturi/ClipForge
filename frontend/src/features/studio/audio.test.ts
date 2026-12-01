import { describe, expect, it, vi } from 'vitest'
import type { Scene } from '@/lib/api/client'
import { AudioPreview, audioOf, decayAt, memeZoomAt, sfxUrl, visualTimes } from './audio'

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
