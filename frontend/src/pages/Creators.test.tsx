import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Creator } from '@/lib/api/client'
import { makeQueryClient } from '@/lib/queryClient'
import { mockApi } from '@/test/fetchMock'
import { makeSource } from '@/test/fixtures'
import { Creators } from './Creators'

const base = {
  enabled: true,
  policy_note: null,
  created_at: '2026-11-29T10:00:00Z',
}
const SPEED: Creator = {
  ...base,
  id: '01900000-0000-7000-8000-0000000000c1',
  platform: 'youtube',
  handle: '@IShowSpeed',
  url: 'https://www.youtube.com/@IShowSpeed',
  display_name: 'IShowSpeed',
  avatar_url: null,
  clip_policy: 'unknown',
  live: { live: false, checked_at: '2026-11-29T10:00:00Z' },
}
const KAI: Creator = {
  ...base,
  id: '01900000-0000-7000-8000-0000000000c2',
  platform: 'twitch',
  handle: 'kaicenat',
  url: 'https://www.twitch.tv/kaicenat',
  display_name: 'kaicenat',
  avatar_url: null,
  clip_policy: 'allowed',
  live: {
    live: true,
    title: 'GTA 6 WITH SPEED',
    viewers: 120000,
    url: 'https://www.twitch.tv/kaicenat',
    checked_at: '2026-11-29T10:00:00Z',
  },
}
const VIDEOS = [
  {
    url: 'https://www.youtube.com/watch?v=91c96JtcIFg',
    title: 'FIRST TO MAKE $1 MILLION',
    duration_s: 17551,
    views: 6300000,
    thumbnail: null,
    live: false,
    source_id: null,
  },
]

afterEach(() => vi.restoreAllMocks())

function setup(extra: Parameters<typeof mockApi>[0] = []) {
  const api = mockApi([
    ...extra,
    { method: 'GET', path: /\/creators$/, handler: () => [SPEED, KAI] },
    { method: 'GET', path: /\/creators\/.+\/videos$/, handler: () => VIDEOS },
  ])
  render(
    <QueryClientProvider client={makeQueryClient()}>
      <MemoryRouter>
        <Creators />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return api
}

describe('Creators page', () => {
  it('shows who is live first and adds a past stream as a source', async () => {
    const api = setup([
      {
        method: 'POST',
        path: /\/sources$/,
        status: 201,
        handler: () => ({ source: makeSource(), created: true, job_id: null }),
      },
    ])
    const rows = await screen.findAllByTestId('creator-row')
    expect(within(rows[0]).getByText('kaicenat')).toBeInTheDocument()
    expect(within(rows[0]).getByText(/LIVE · 120K/)).toBeInTheDocument()
    expect(within(rows[0]).getByText('GTA 6 WITH SPEED')).toBeInTheDocument()
    expect(screen.getByText('1 live now')).toBeInTheDocument()
    await userEvent.click(within(rows[1]).getByRole('button', { name: /past streams/i }))
    expect(await within(rows[1]).findByText('FIRST TO MAKE $1 MILLION')).toBeInTheDocument()
    expect(within(rows[1]).getByText(/4:52:31 · 6.3M views/)).toBeInTheDocument()
    await userEvent.click(within(rows[1]).getByRole('button', { name: /add as source/i }))
    await vi.waitFor(() => {
      const post = api.calls.find((c) => c.method === 'POST')
      expect(post?.body).toEqual({ url: 'https://www.youtube.com/watch?v=91c96JtcIFg' })
    })
  })

  it('adds a creator by channel link and changes the clip policy', async () => {
    const api = setup([
      { method: 'POST', path: /\/creators$/, status: 201, handler: () => SPEED },
      {
        method: 'PATCH',
        path: /\/creators\/.+/,
        handler: () => ({ ...SPEED, clip_policy: 'ask' }),
      },
    ])
    await userEvent.type(screen.getByLabelText('Channel link'), 'youtube.com/@IShowSpeed')
    await userEvent.click(screen.getByRole('button', { name: /add creator/i }))
    await vi.waitFor(() =>
      expect(api.calls.find((c) => c.method === 'POST')?.body).toEqual({
        url: 'youtube.com/@IShowSpeed',
      }),
    )
    const rows = await screen.findAllByTestId('creator-row')
    await userEvent.selectOptions(within(rows[1]).getByRole('combobox'), 'ask')
    await vi.waitFor(() =>
      expect(api.calls.find((c) => c.method === 'PATCH')?.body).toEqual({ clip_policy: 'ask' }),
    )
  })

  it('records a creator by itself when they go live', async () => {
    const api = setup([
      {
        method: 'PATCH',
        path: /\/creators\/.+/,
        handler: () => ({ ...KAI, auto_record: true }),
      },
    ])
    const rows = await screen.findAllByTestId('creator-row')
    const kai = rows.find((r) => within(r).queryByText('kaicenat', { selector: 'h3' }))!
    await userEvent.click(within(kai).getByLabelText(/record when they go live/i))
    await vi.waitFor(() =>
      expect(api.calls.find((c) => c.method === 'PATCH')?.body).toEqual({ auto_record: true }),
    )
  })
})
