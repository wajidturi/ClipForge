import { describe, expect, it, vi } from 'vitest'
import type { Layer } from '@/lib/api/client'
import { fitParts, parseClock, type FormatInfo } from '@/lib/formats'
import { drawBar } from './compositor'

const F = (min: number, max: number): FormatInfo => ({
  id: 'x',
  name: 'x',
  tagline: '',
  min_parts: min,
  max_parts: max,
  ordered: true,
  payoff: false,
})

describe('formats', () => {
  it('reads clock times', () => {
    expect(parseClock('62.5')).toBe(62.5)
    expect(parseClock('1:02')).toBe(62)
    expect(parseClock('1:02:03')).toBe(3723)
    expect(parseClock('abc')).toBeNaN()
    expect(parseClock('1::2')).toBeNaN()
  })

  it('keeps the part count inside the format limits', () => {
    const one = [{ start: 10, end: 20, label: '' }]
    const two = fitParts(one, F(2, 2))
    expect(two).toEqual([one[0], { start: 50, end: 60, label: '' }])
    expect(fitParts(two, F(1, 1))).toEqual([one[0]])
  })

  it('draws a bar that fills between start and end (scene_render twin)', () => {
    const rects: [string, number, number, number, number][] = []
    const fake = {
      save: vi.fn(),
      restore: vi.fn(),
      globalAlpha: 1,
      fillStyle: '',
      fillRect: (x: number, y: number, w: number, h: number) => {
        rects.push([fake.fillStyle, x, y, w, h])
      },
    }
    const bar = {
      kind: 'bar',
      x: 0.5,
      y: 0.155,
      max_width: 0.6,
      size: 16,
      start: 0,
      end: 8,
      color: '#FFE135',
      shape_color: '#00000099',
    } as Layer
    const box = drawBar(fake as unknown as CanvasRenderingContext2D, bar, 2, 10, 1080, 1920)
    expect(box).toEqual({ x: 216, y: 290, w: 648, h: 16 })
    expect(rects).toEqual([
      ['#00000099', 216, 290, 648, 16],
      ['#FFE135', 216, 290, 162, 16],
    ])
  })
})
