import { describe, expect, it } from 'vitest'
import type { Scene } from '@/lib/api/client'
import sceneJson from '@/test/scene.cinematic.json'
import { camList, frameRects, panels, podRects } from './draw'
import {
  cropAt,
  faceCrop,
  faceOf,
  framePeople,
  frameSpecs,
  type Pod,
  singlePieces,
  sourceAt,
} from './podcast'

const base = sceneJson as unknown as Scene
const pod = (template: string, split: number, gap: number, people?: number[]) =>
  ({
    ...base,
    template,
    regions: {
      ...base.regions,
      split,
      people,
      frame: { ...base.regions.frame, style: 'solid', gap },
    },
  }) as unknown as Scene
const box = (x: number, y: number, w: number, h: number) => ({ x, y, w, h })

// Two shots: 0-4 s a wide shot of persons 0 and 1, 4-8 s a close-up of person 2.
const data: Pod = {
  ready: true,
  people: [
    { talk: 3, seen: 8 },
    { talk: 4, seen: 4 },
    { talk: 1, seen: 1 },
  ],
  shots: [
    [0, 4],
    [4, 8],
  ],
  faces: [
    [0, 0, 0.2, 0.2, 0.1, 0.15],
    [0, 1, 0.6, 0.2, 0.1, 0.15],
    [1, 2, 0.45, 0.2, 0.1, 0.15],
  ],
  turns: [
    [0, 2, 1],
    [2, 4, 0],
    [4, 8, 2],
  ],
  single: [
    [0, 2, 1, 0],
    [2, 4, 0, 0],
    [4, 8, 2, 1],
  ],
  tracks: [
    [[0, 8, 0, 0, 0, 0]],
    [[0, 8, 0, 0, 0, 0]],
    [
      [0, 1.5, 20, 3, 1, 0], // listening footage from around the clip...
      [1.5, 3, 20, 3, 1, 1], // ...played back
      [3, 4, 4, 1, 0, 0],
      [4, 8, 4, 1, 0, 0],
    ],
  ],
  ctx: { asset: 'c', shots: [], faces: [[3, 2, 0.5, 0.25, 0.1, 0.15]] },
} as unknown as Pod

describe('podcast frames (same numbers as scene.pod_rects)', () => {
  it('splits Double Screen at the split line, inset by the gap', () => {
    expect(podRects(pod('pod_double', 0.5, 16))).toEqual([
      box(16, 16, 1048, 936),
      box(16, 968, 1048, 936),
    ])
    expect(podRects(pod('pod_double', 0.42, 16))).toEqual([
      box(16, 16, 1048, 782),
      box(16, 814, 1048, 1090),
    ])
  })

  it('stacks three equal frames for Triple Screen', () => {
    const s = pod('pod_triple', 0.5, 12)
    expect(podRects(s)).toEqual([
      box(12, 12, 1056, 622),
      box(12, 646, 1056, 628),
      box(12, 1286, 1056, 622),
    ])
    expect(frameRects(s)).toEqual(podRects(s))
    expect(podRects(s, 2)).toHaveLength(2)
  })

  it('fills the canvas for Single Screen and uses no classic panels', () => {
    const s = pod('pod_single', 0.5, 16)
    expect(podRects(s)).toEqual([box(0, 0, 1080, 1920)])
    expect(panels(s)).toEqual({ game: box(0, 0, 1080, 1920) })
    expect(camList({ cams: [box(0, 0, 1, 1)] } as never, 'pod_double')).toEqual([])
  })
})

describe('podcast crops (same numbers as podtrack.face_crop)', () => {
  const face = { x: 0.4, y: 0.2, w: 0.1, h: 0.15 }
  it('frames head and shoulders', () => {
    expect(faceCrop(face, 1048 / 936, 1920, 1080, 936)).toEqual([574, 79, 580, 518])
  })
  it('moves and zooms with the person view', () => {
    expect(faceCrop(face, 1048 / 936, 1920, 1080, 936, { x: 0.6, y: 0.5, zoom: 1.5 })).toEqual([
      863, 151, 386, 346,
    ])
  })
})

describe('podcast timelines', () => {
  it('picks the people who matter most, in talk order, unless the user chose', () => {
    expect(framePeople(pod('pod_double', 0.5, 16), data)).toEqual([0, 1])
    expect(framePeople(pod('pod_double', 0.5, 16, [2]), data)).toEqual([2, 0])
    expect(framePeople(pod('pod_triple', 0.5, 16), data)).toEqual([0, 1, 2])
  })

  it('gives every frame its person and pieces', () => {
    const specs = frameSpecs(pod('pod_triple', 0.5, 12), data, 1920, 1080)
    expect(specs.map((f) => f.person)).toEqual([0, 1, 2])
    expect(specs[2]!.pieces.map((p) => p.src0)).toEqual([20, 20, 4, 4])
  })

  it('shows listening footage from around the clip, forward then back', () => {
    const [fwd, back] = frameSpecs(pod('pod_triple', 0.5, 12), data, 1920, 1080)[2]!.pieces
    expect(faceOf(data, 3, 2, 1)).toEqual({ x: 0.5, y: 0.25, w: 0.1, h: 0.15 })
    expect(fwd!.file).toBe(1)
    expect(back!.rev).toBe(true)
    expect(sourceAt(fwd!, 1.5)).toBeCloseTo(21.5) // forward ends at 21.5 s...
    expect(sourceAt(back!, 1.5)).toBeCloseTo(21.5) // ...and back starts there
    expect(sourceAt(back!, 3)).toBeCloseTo(20)
  })

  it('eases a change of speaker inside a shot', () => {
    const rect = box(0, 0, 1080, 1920)
    const pieces = singlePieces(data, rect, 1920, 1080, {})
    expect(pieces).toHaveLength(3)
    const move = pieces[1]!
    expect(move.panFrom).toEqual(pieces[0]!.crop)
    expect(pieces[2]!.panFrom).toBeNull() // a new shot cuts
    expect(cropAt(move, move.t0)).toEqual(pieces[0]!.crop)
    expect(cropAt(move, move.t0 + 1)).toEqual(move.crop)
  })
})
