import { describe, expect, it } from 'vitest'
import { translatedOverrides } from '@/lib/translate'
import { isRtl, noSpace } from './scripts'

describe('caption scripts', () => {
  it('finds right-to-left and space-less captions like the renderer', () => {
    expect(isRtl('یہ بالکل پاگل ہے')).toBe(true)
    expect(isRtl('שלום')).toBe(true)
    expect(isRtl('GG یہ insane words')).toBe(false)
    expect(isRtl('123')).toBe(false)
    expect(noSpace('这太疯狂')).toBe(true)
    expect(noSpace('すごい')).toBe(true)
    expect(noSpace('한국어')).toBe(false)
    expect(noSpace('hello')).toBe(false)
  })

  it('reads the caption fixes out of a translation job', () => {
    expect(translatedOverrides({ overrides: { '1.00': 'یہ', '1.50': '' } })).toEqual({
      '1.00': 'یہ',
      '1.50': '',
    })
    expect(translatedOverrides(null)).toBeNull()
    expect(translatedOverrides({})).toBeNull()
  })
})
