import { describe, expect, it } from 'vitest'
import { micError } from './audio'

const err = (name: string, message = '') => Object.assign(new Error(message), { name })

describe('micError', () => {
  it('names the real reason the microphone would not open', () => {
    expect(micError(err('NotAllowedError', 'Permission denied'))).toBe('audio.voice.denied')
    expect(micError(err('NotAllowedError', 'Permission denied by system'))).toBe(
      'audio.voice.system',
    )
    expect(micError(err('NotFoundError', 'Requested device not found'))).toBe('audio.voice.noMic')
    expect(micError(err('NotReadableError', 'Could not start audio source'))).toBe(
      'audio.voice.busy',
    )
    expect(micError('odd')).toBe('audio.voice.denied')
  })
})
