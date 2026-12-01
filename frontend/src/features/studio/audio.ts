/**
 * Meme sounds and music in the studio: the visual hits (twin of backend
 * scene_render meme visuals) and a small Web Audio player for the live preview.
 * The preview plays the music at its level; ducking under speech happens in the
 * rendered video only.
 */
import type { Scene } from '@/lib/api/client'

export const MEME_ZOOM = 0.15
export const MEME_VIGNETTE_S = 1.4
export const MEME_SHAKE_S = 0.5
export const MEME_FLASH_S = 0.2
export const SFX_DB = -6

type Meme = Scene['audio']['memes'][number]
type Audio = Scene['audio']

/** A scene's audio, with defaults for scenes saved before 8d. */
export const audioOf = (scene: Scene): Audio =>
  scene.audio ?? { memes: [], music: { bed: 'none', volume: -16, duck: true } }

/** Sum of decaying windows (backend _decay). */
export function decayAt(times: number[], t: number, len: number): number {
  return times.reduce((a, x) => a + (t >= x && t <= x + len ? 1 - (t - x) / len : 0), 0)
}

/** Push-in of the meme "zoom" visual (backend zoom_expression 0.12/0.7/0.3). */
export function memeZoomAt(times: number[], t: number): number {
  if (!times.length) return 1
  const clip = (v: number) => Math.min(1, Math.max(0, v))
  let s = 0
  for (const p of times) s += clip((t - (p - 0.12)) / 0.12) * clip((p + 0.7 + 0.3 - t) / 0.3)
  return 1 + MEME_ZOOM * Math.min(1, s)
}

export const visualTimes = (memes: Meme[], visual: string, d: number) =>
  memes.filter((m) => m.visual === visual && m.t >= 0 && m.t < d).map((m) => m.t)

export const sfxUrl = (id: string) => `/api/v1/audio/sfx/${id}.wav`
export const bedUrl = (id: string) => `/api/v1/audio/music/${id}.wav`
const db = (v: number) => 10 ** (v / 20)

/** Plays meme sounds and the music bed in step with the preview video. */
export class AudioPreview {
  private ctx: AudioContext | null = null
  private buffers = new Map<string, Promise<AudioBuffer | null>>()
  private ready = new Map<string, AudioBuffer>()
  private live: AudioBufferSourceNode[] = []
  private music: AudioBufferSourceNode | null = null
  private last = -1
  private hits: Record<string, number> = {}

  /** seconds into each sound that land on the meme time (catalogue) */
  setHits(hits: Record<string, number>) {
    this.hits = hits
  }

  private context(): AudioContext | null {
    if (typeof AudioContext === 'undefined') return null
    this.ctx ??= new AudioContext()
    return this.ctx
  }

  /** Fetch and decode a sound once (kept for the session). */
  load(url: string): Promise<AudioBuffer | null> {
    let p = this.buffers.get(url)
    if (!p) {
      const ctx = this.context()
      p = ctx
        ? fetch(url)
            .then((r) => r.arrayBuffer())
            .then((b) => ctx.decodeAudioData(b))
            .then((buf) => {
              this.ready.set(url, buf)
              return buf
            })
            .catch(() => null)
        : Promise.resolve(null)
      this.buffers.set(url, p)
    }
    return p
  }

  /** Warm up everything a scene uses, so playback starts without a gap. */
  prepare(scene: Scene) {
    const a = audioOf(scene)
    for (const m of a.memes) void this.load(sfxUrl(m.sfx))
    if (a.music.bed !== 'none') void this.load(bedUrl(a.music.bed))
  }

  private play(url: string, offset: number, gainDb: number, loop = false) {
    const ctx = this.context()
    const buf = this.ready.get(url)
    if (!ctx || !buf) return null
    void ctx.resume()
    const src = ctx.createBufferSource()
    src.buffer = buf
    src.loop = loop
    const g = ctx.createGain()
    g.gain.value = db(gainDb)
    src.connect(g).connect(ctx.destination)
    src.start(0, loop ? offset % buf.duration : Math.max(0, offset))
    src.onended = () => (this.live = this.live.filter((s) => s !== src))
    return src
  }

  /** One-off preview of a sound or a bed (buttons in the Audio panel). */
  async audition(url: string, gainDb = 0) {
    await this.load(url)
    this.stop()
    const s = this.play(url, 0, gainDb)
    if (s) this.live.push(s)
  }

  /** Playback started (or jumped) at time t. */
  start(t: number, scene: Scene, muted: boolean) {
    this.stop()
    this.last = t
    if (muted) return
    const mu = audioOf(scene).music
    if (mu.bed !== 'none') this.music = this.play(bedUrl(mu.bed), t, mu.volume, true)
    // sounds that were already playing at t
    for (const m of audioOf(scene).memes) {
      const s0 = m.t - (this.hits[m.sfx] ?? 0)
      const buf = this.ready.get(sfxUrl(m.sfx))
      if (buf && s0 <= t && t < s0 + buf.duration) {
        const src = this.play(sfxUrl(m.sfx), t - s0, SFX_DB + m.volume)
        if (src) this.live.push(src)
      }
    }
  }

  /** Called every frame while playing: start the sounds whose time has come. */
  tick(t: number, scene: Scene, muted: boolean) {
    if (this.last < 0) this.last = t
    if (!muted)
      for (const m of audioOf(scene).memes) {
        const s0 = m.t - (this.hits[m.sfx] ?? 0)
        if (this.last < s0 && s0 <= t) {
          const src = this.play(sfxUrl(m.sfx), t - s0, SFX_DB + m.volume)
          if (src) this.live.push(src)
        }
      }
    this.last = t
  }

  stop() {
    for (const s of this.live) s.stop()
    this.live = []
    this.music?.stop()
    this.music = null
    this.last = -1
  }
}
