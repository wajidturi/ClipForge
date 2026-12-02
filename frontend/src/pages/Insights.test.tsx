import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Toaster } from '@/components/feedback'
import type { Insights as InsightsData } from '@/lib/insights'
import { makeQueryClient } from '@/lib/queryClient'
import { mockApi } from '@/test/fetchMock'
import { Insights } from './Insights'

function data(over: Partial<InsightsData> = {}): InsightsData {
  return {
    connected: true,
    analytics: false,
    channel: { id: 'UC1', title: 'Test Chan', handle: '@t' },
    channel_stats: { subscribers: 1200, views: 99000, videos: 40 },
    refreshed_at: '2026-12-02T10:00:00Z',
    warnings: [],
    refresh_job_id: null,
    totals: { posts: 1, views: 5000, likes: 250, median_views: 5000 },
    posts: [
      {
        entry_id: 'e1',
        short_id: 's1',
        title: 'Typical Gamer Steals a Car',
        format: 'moment',
        platform: 'youtube',
        url: 'https://youtube.com/shorts/aaaaaaaaaaa',
        posted_at: '2026-11-27T10:00:00Z',
        length_s: 40,
        views: 5000,
        likes: 250,
        comments: 3,
        avg_view_pct: 70.5,
        avg_view_s: 21,
        subscribers: 2,
        views_per_day: 1000,
        numbers_at: '2026-12-02T10:00:00Z',
        numbers_by: 'youtube',
        diagnosis: null,
      },
    ],
    rules: [
      {
        id: 'r1',
        feature: 'hook',
        value: 'question',
        effect: 1.6,
        posts: 3,
        status: 'suggested',
        ranking: true,
        text: 'Shorts with a question hook get 60% more views than usual (3 posts)',
        evidence: {},
      },
      {
        id: 'r2',
        feature: 'time',
        value: 'evening',
        effect: 1.4,
        posts: 4,
        status: 'suggested',
        ranking: false,
        text: 'Posts in the evening get 40% more views than usual (4 posts)',
        evidence: {},
      },
    ],
    learning: { posts_needed: 6, posts_usable: 7 },
    ...over,
  }
}

function renderPage() {
  render(
    <QueryClientProvider client={makeQueryClient()}>
      <MemoryRouter>
        <Insights />
        <Toaster />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

describe('Insights page', () => {
  it('shows the numbers, asks for watch time and turns a rule on', async () => {
    const api = mockApi([
      { method: 'GET', path: /\/insights$/, handler: () => data() },
      {
        method: 'PUT',
        path: /\/insights\/rules\/r1$/,
        handler: () => {
          const d = data()
          d.rules[0]!.status = 'on'
          return d
        },
      },
    ])
    renderPage()
    expect(await screen.findByText('Typical Gamer Steals a Car')).toBeInTheDocument()
    expect(screen.getByText('71%')).toBeInTheDocument()
    expect(screen.getByText(/Watch time is missing/)).toBeInTheDocument()
    // a tip can't change the ranking: no switch for it
    expect(screen.getByText('Tip')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Use in ranking' })).toHaveLength(1)
    await userEvent.click(screen.getByRole('button', { name: 'Use in ranking' }))
    expect(await screen.findByText('On')).toBeInTheDocument()
    expect(api.calls.find((c) => c.method === 'PUT')?.body).toEqual({ status: 'on' })
  })

  it('says how many posts learning still needs', async () => {
    mockApi([
      {
        method: 'GET',
        path: /\/insights$/,
        handler: () =>
          data({ connected: false, rules: [], learning: { posts_needed: 6, posts_usable: 2 } }),
      },
    ])
    renderPage()
    expect(await screen.findByText(/once 6 posts are at least 2 days old/)).toBeInTheDocument()
    expect(screen.getByText(/2 so far/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Fetch numbers' })).toBeDisabled()
  })

  it('says when the server is older than the page', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(
      async () =>
        new Response('<!doctype html><html></html>', {
          status: 200,
          headers: { 'content-type': 'text/html; charset=utf-8' },
        }),
    )
    renderPage()
    expect(await screen.findByText(/running an older version/)).toBeInTheDocument()
  })
})
