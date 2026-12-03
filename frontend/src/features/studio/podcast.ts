/**
 * Podcast layouts in the live preview: what each frame shows, piece by piece. A
 * line-by-line port of backend `pipeline/render/podtrack.py` (face_crop,
 * single_pieces, person_pieces, frame_people, frame_specs) - change both sides
 * together. The pod data (people, shots, faces, turns, timelines) comes from the
 * cut (`speakers.py`).
 */
import type { Cut, Scene } from '@/lib/api/client'
import { POD_PANELS, even, podRects, type Rect, type View } from './draw'

export type Pod = Cut['pod']
export type Crop = [number, number, number, number]
export type Piece = {
  t0: number
  t1: number
  src0: number
  crop: Crop | null // null: the whole picture, fitted on a blur
  panFrom: Crop | null // Single Screen: eased move from this crop
  file: number // 0: the clip, 1: the footage around it (pod.ctx)
  rev: boolean // plays backwards, from src0 + its length to src0
}
export type FrameSpec = { rect: Rect; person: number; pieces: Piece[] }

export const FACE_ROOM = 3.2
export const FACE_AT = 0.42
export const MAX_UPSCALE = 2.0
export const MIN_CROP = 0.35
export const PAN_S = 0.5

type Box = { x: number; y: number; w: number; h: number }

export function faceOf(pod: Pod, shot: number, person: number, file = 0): Box | null {
  const faces = file === 0 ? pod.faces : (pod.ctx?.faces ?? [])
  for (const [s, p, x, y, w, h] of faces) if (s === shot && p === person) return { x, y, w, h }
  return null
}

export function shotFaceH(pod: Pod, shot: number): number | null {
  const hs = pod.faces.filter((f) => f[0] === shot).map((f) => f[5])
  return hs.length ? Math.max(...hs) : null
}

/** Like podtrack.face_crop. */
export function faceCrop(
  box: Box,
  aspect: number,
  srcW: number,
  srcH: number,
  outH: number,
  view: View | null = null,
  faceH: number | null = null,
): Crop {
  let ch = (faceH || box.h) * srcH * FACE_ROOM
  const floor = Math.min(srcH, Math.max(MIN_CROP * srcH, outH / MAX_UPSCALE))
  ch = Math.min(Math.max(ch, floor), srcH)
  let cw = ch * aspect
  if (cw > srcW) {
    cw = srcW
    ch = srcW / aspect
  }
  if (view && view.zoom !== 1) {
    cw /= view.zoom
    ch /= view.zoom
    if (cw > srcW) {
      cw = srcW
      ch = srcW / aspect
    }
    if (ch > srcH) {
      cw = srcH * aspect
      ch = srcH
    }
  }
  const dx = view ? view.x - 0.5 : 0
  const dy = view ? view.y - 0.5 : 0
  const cx = (box.x + box.w / 2 + dx) * srcW
  const cy = (box.y + box.h / 2 + dy) * srcH + (0.5 - FACE_AT) * ch
  const w = even(cw)
  const h = even(ch)
  const x = Math.min(Math.max(cx - w / 2, 0), srcW - w)
  const y = Math.min(Math.max(cy - h / 2, 0), srcH - h)
  return [Math.trunc(x), Math.trunc(y), w, h]
}

type Views = Record<string, View | undefined>
const viewOf = (views: Views, person: number) => views[`cam${person}`] ?? null

function sameShot(pod: Pod, a: number, b: number): boolean {
  for (const [s0, s1] of pod.shots) if (s0 <= a && a < s1) return s0 <= b && b < s1
  return false
}

/** Like podtrack.single_pieces. */
export function singlePieces(
  pod: Pod,
  rect: Rect,
  srcW: number,
  srcH: number,
  views: Views,
): Piece[] {
  const out: Piece[] = []
  const aspect = rect.w / rect.h
  for (const [t0, t1, person, shot] of pod.single) {
    const box = person >= 0 ? faceOf(pod, shot, person) : null
    if (!box) {
      out.push({ t0, t1, src0: t0, crop: null, panFrom: null, file: 0, rev: false })
      continue
    }
    const crop = faceCrop(
      box,
      aspect,
      srcW,
      srcH,
      rect.h,
      viewOf(views, person),
      shotFaceH(pod, shot),
    )
    const prev = out[out.length - 1]
    let pan: Crop | null = null
    if (
      prev?.crop &&
      Math.abs(prev.t1 - t0) < 1e-3 &&
      Math.abs(prev.src0 + (prev.t1 - prev.t0) - t0) < 1e-3 &&
      prev.crop[2] === crop[2] &&
      prev.crop[3] === crop[3] &&
      (prev.crop[0] !== crop[0] || prev.crop[1] !== crop[1]) &&
      sameShot(pod, prev.t0, t0)
    )
      pan = prev.crop
    out.push({ t0, t1, src0: t0, crop, panFrom: pan, file: 0, rev: false })
  }
  return out
}

/** Like podtrack.person_pieces. */
export function personPieces(
  pod: Pod,
  person: number,
  rect: Rect,
  srcW: number,
  srcH: number,
  views: Views,
): Piece[] {
  const track = pod.tracks[person]
  if (!track) return []
  return track
    .filter(([t0, t1]) => Math.round(t1 * 30) > Math.round(t0 * 30)) // slivers: no frame
    .map(([t0, t1, src0, shot, file, rev]) => {
      const box = faceOf(pod, shot, person, file)
      const crop = box
        ? faceCrop(box, rect.w / rect.h, srcW, srcH, rect.h, viewOf(views, person))
        : null
      return { t0, t1, src0, crop, panFrom: null, file, rev: rev === 1 }
    })
}

/** Like podtrack.frame_people: the user's choice, else who matters most (talk +
 * half the screen time), in the order of how much they talk. */
export function framePeople(scene: Scene, pod: Pod): number[] {
  const n = pod.people.length
  const want = Math.min(POD_PANELS[scene.template] ?? 1, n)
  const chosen: number[] = []
  for (const p of scene.regions.people ?? [])
    if (p >= 0 && p < n && !chosen.includes(p)) chosen.push(p)
  const score = (p: number) => pod.people[p]!.talk + 0.5 * pod.people[p]!.seen
  const weight = [...Array(n).keys()].sort((a, b) => score(b) - score(a) || a - b)
  const auto = weight
    .filter((q) => !chosen.includes(q))
    .slice(0, Math.max(0, want - chosen.length))
    .sort((a, b) => a - b)
  return [...chosen, ...auto].slice(0, want)
}

/** Like podtrack.frame_specs. */
export function frameSpecs(scene: Scene, pod: Pod, srcW: number, srcH: number): FrameSpec[] {
  const views = (scene.regions.views ?? {}) as Views
  if (scene.template === 'pod_single') {
    const rect = podRects(scene, 1)[0]!
    return [{ rect, person: -1, pieces: singlePieces(pod, rect, srcW, srcH, views) }]
  }
  const people = framePeople(scene, pod)
  if (!people.length) {
    const rect = podRects(scene, 1)[0]!
    const d = pod.shots.length ? pod.shots[pod.shots.length - 1]![1] : 0
    const whole = { t0: 0, t1: d, src0: 0, crop: null, panFrom: null, file: 0, rev: false }
    return [{ rect, person: -1, pieces: [whole] }]
  }
  const rects = podRects(scene, people.length)
  return people.map((p, i) => ({
    rect: rects[i]!,
    person: p,
    pieces: personPieces(pod, p, rects[i]!, srcW, srcH, views),
  }))
}

export function pieceAt(pieces: Piece[], t: number): Piece | null {
  for (const pc of pieces) if (t < pc.t1) return pc
  return pieces[pieces.length - 1] ?? null
}

/** The source time a piece shows at t (backwards pieces count down). */
export function sourceAt(pc: Piece, t: number): number {
  return pc.rev ? pc.src0 + (pc.t1 - t) : pc.src0 + (t - pc.t0)
}

/** The crop at time t (Single Screen moves ease in over PAN_S, like the renderer). */
export function cropAt(pc: Piece, t: number): Crop | null {
  if (!pc.crop || !pc.panFrom) return pc.crop
  const u = Math.min(1, Math.max(0, (t - pc.t0) / PAN_S))
  const e = u * u * (3 - 2 * u)
  const [x, y, w, h] = pc.crop
  const [ax, ay] = pc.panFrom
  return [ax + (x - ax) * e, ay + (y - ay) * e, w, h]
}

/** Who is talking at t (-1: nobody yet). */
export function talkerAt(pod: Pod, t: number): number {
  for (const [a, b, p] of pod.turns) if (a <= t && t < b) return p
  return pod.turns.length ? pod.turns[pod.turns.length - 1]![2] : -1
}
