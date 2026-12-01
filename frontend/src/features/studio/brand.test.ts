import { describe, expect, it, vi } from 'vitest'
import type { Brand } from '@/lib/api/client'
import {
  BOUNCE_V,
  MARGIN,
  drawBrand,
  endCardLayers,
  endCardStart,
  watermarkLayer,
  watermarkXY,
} from './brand'

const KIT: Brand = {
  watermark: {
    kind: 'none',
    text: '',
    asset_id: null,
    font: 'segoe_black',
    color: '#FFFFFF',
    position: 'top_right',
    opacity: 0.7,
    size: 1,
  },
  progress: { visible: false, color: '#FF0000', height: 10, position: 'bottom', track: true },
  end_card: {
    visible: false,
    text: 'Follow for more!',
    subtext: '',
    seconds: 2.5,
    font: 'segoe_black',
    color: '#FFFFFF',
    accent: '#8B5CF6',
    dim: 0.55,
  },
}

describe('brand overlays (twin of backend brand.py)', () => {
  it('places the watermark like the renderer', () => {
    expect(watermarkXY('top_left', 200, 60, 1080, 1920, 0)).toEqual([MARGIN, MARGIN])
    expect(watermarkXY('bottom_right', 200, 60, 1080, 1920, 0)).toEqual([
      1080 - 200 - MARGIN,
      1920 - 60 - MARGIN,
    ])
    expect(watermarkXY('top', 201, 60, 1080, 1920, 0)[0]).toBe(439) // floor like Python //
  })

  it('bounces inside the frame', () => {
    const span = 1080 - 200 - 2 * MARGIN
    expect(watermarkXY('bounce', 200, 60, 1080, 1920, 0)).toEqual([MARGIN, MARGIN])
    expect(watermarkXY('bounce', 200, 60, 1080, 1920, span / BOUNCE_V[0])[0]).toBeCloseTo(
      MARGIN + span,
    )
    expect(watermarkXY('bounce', 200, 60, 1080, 1920, (2 * span) / BOUNCE_V[0])[0]).toBeCloseTo(
      MARGIN,
    )
    for (let t = 0; t < 60; t += 0.37) {
      const [x, y] = watermarkXY('bounce', 200, 60, 1080, 1920, t)
      expect(x).toBeGreaterThanOrEqual(MARGIN - 1e-9)
      expect(x).toBeLessThanOrEqual(1080 - 200 - MARGIN + 1e-9)
      expect(y).toBeLessThanOrEqual(1920 - 60 - MARGIN + 1e-9)
    }
  })

  it('builds the same layers', () => {
    expect(watermarkLayer(KIT.watermark)).toBeNull()
    const t = watermarkLayer({ ...KIT.watermark, kind: 'text', text: '@me', size: 1.5 })
    expect(t).toMatchObject({ id: 'brand_wm', size: 60, stroke: 3, upper: false, opacity: 0.7 })
    const i = watermarkLayer({ ...KIT.watermark, kind: 'image', asset_id: 'x', size: 2 })
    expect(i?.width).toBeCloseTo(0.32)
    const ec = { ...KIT.end_card, visible: true, subtext: '@me', seconds: 3 }
    expect(endCardStart(ec, 10)).toBe(7)
    expect(endCardLayers(ec, 10).map((l) => [l.id, l.start, l.y])).toEqual([
      ['brand_end_text', 7, 0.44],
      ['brand_end_sub', 7.15, 0.53],
    ])
  })

  it('fills the progress bar with time and dims for the end card', () => {
    const calls: [string, number, number, number, number][] = []
    const fake = {
      save: vi.fn(),
      restore: vi.fn(),
      drawImage: vi.fn(),
      globalAlpha: 1,
      fillStyle: '',
      fillRect: (x: number, y: number, w: number, h: number) => {
        calls.push([fake.fillStyle, x, y, w, h])
      },
    }
    const ctx = fake as unknown as CanvasRenderingContext2D
    const kit: Brand = {
      ...KIT,
      progress: { ...KIT.progress, visible: true, track: false },
      end_card: { ...KIT.end_card, visible: true, text: '' },
    }
    drawBrand(ctx, kit, 5, 10, 1080, 1920, () => null)
    expect(calls).toEqual([['#FF0000', 0, 1910, 540, 10]])
    calls.length = 0
    drawBrand(ctx, kit, 9, 10, 1080, 1920, () => null)
    expect(calls[0]).toEqual(['#000', 0, 0, 1080, 1920]) // end card dim
    expect(calls[1]![3]).toBeCloseTo(972)
  })
})
