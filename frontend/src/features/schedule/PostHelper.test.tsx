import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { makeQueryClient } from '@/lib/queryClient'
import type { ScheduleEntry } from '@/lib/schedule'
import { mockApi } from '@/test/fetchMock'
import { PostHelper } from './PostHelper'

const entry = {
  id: 'e1',
  short_id: 's1',
  short_version_id: 'v1',
  platform: 'tiktok',
  scheduled_at_utc: '2026-12-03T10:00:00Z',
  timezone: 'UTC',
  caption_text: 'Big escape\n\n#gaming',
  status: 'planned',
  external_url: null,
  error: null,
} as ScheduleEntry

afterEach(() => vi.restoreAllMocks())

describe('Post helper', () => {
  it('gives the video, the caption and the upload page, then marks it posted', async () => {
    const api = mockApi([
      {
        method: 'POST',
        path: /\/schedule\/e1\/posted$/,
        handler: () => ({ ...entry, status: 'sent' }),
      },
    ])
    const write = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: write },
      configurable: true,
    })
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <PostHelper entry={entry} onBack={() => {}} />
      </QueryClientProvider>,
    )
    expect(screen.getByRole('link', { name: /Download the video/ })).toHaveAttribute(
      'href',
      '/api/v1/schedule/e1/video',
    )
    expect(screen.getByRole('link', { name: /Open TikTok/ })).toHaveAttribute(
      'href',
      'https://www.tiktok.com/tiktokstudio/upload',
    )
    await userEvent.click(screen.getByRole('button', { name: /Copy the caption/ }))
    expect(write).toHaveBeenCalledWith('Big escape\n\n#gaming')
    expect(await screen.findByText('Caption copied')).toBeInTheDocument()
    await userEvent.type(screen.getByRole('textbox'), 'https://www.tiktok.com/@me/video/1')
    await userEvent.click(screen.getByRole('button', { name: /I posted it/ }))
    await vi.waitFor(() =>
      expect(api.calls.find((c) => c.method === 'POST')?.body).toEqual({
        url: 'https://www.tiktok.com/@me/video/1',
      }),
    )
  })
})
