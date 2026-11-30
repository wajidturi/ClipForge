import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { LiveSession } from '@/lib/api/client'
import { makeQueryClient } from '@/lib/queryClient'
import { mockApi } from '@/test/fetchMock'
import { Live } from './Live'

const REC: LiveSession = {
  id: '01900000-0000-7000-8000-0000000000d1',
  creator_id: null,
  creator_name: 'kaicenat',
  url: 'https://www.twitch.tv/kaicenat',
  platform: 'twitch',
  status: 'recording',
  title: 'GTA 6 WITH SPEED',
  error: null,
  started_at: '2026-11-29T18:00:00Z',
  ended_at: null,
  buffer_s: 900,
  running: true,
  state: 'recording',
  buffered_s: 754,
  buffer_end: '2026-11-29T18:12:34Z',
  buffer_bytes: 820 * 1024 * 1024,
  chat: {
    state: 'reading',
    error: null,
    messages: 1234,
    rate: 312,
    baseline: 60,
    history: [40, 60, 312],
    threshold: [null, 45, 45],
    history_end: '2026-11-29T18:10:10Z',
  },
  spikes: 1,
  created_at: '2026-11-29T18:00:00Z',
}

afterEach(() => vi.restoreAllMocks())

function setup(extra: Parameters<typeof mockApi>[0] = []) {
  const api = mockApi([
    ...extra,
    { method: 'GET', path: /\/live$/, handler: () => [REC] },
    { method: 'GET', path: /\/creators$/, handler: () => [] },
  ])
  render(
    <QueryClientProvider client={makeQueryClient()}>
      <MemoryRouter>
        <Live />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return api
}

describe('Live page', () => {
  it('shows a recording session and clips its last seconds', async () => {
    const api = setup([
      {
        method: 'POST',
        path: /\/live\/.+\/clip$/,
        status: 201,
        handler: () => ({
          source_id: '01900000-0000-7000-8000-0000000000aa',
          title: 'kaicenat live 2026-11-29 18.12.04',
        }),
      },
    ])
    const row = await screen.findByTestId('live-row')
    expect(within(row).getByText('● Recording')).toBeInTheDocument()
    expect(within(row).getByText('kaicenat · GTA 6 WITH SPEED')).toBeInTheDocument()
    expect(within(row).getByText(/12:34 on disk \(keeps 15:00\) · 820 MB/)).toBeInTheDocument()
    await userEvent.selectOptions(within(row).getByLabelText('Clip length'), '60')
    await userEvent.click(within(row).getByRole('button', { name: /clip it/i }))
    expect(await within(row).findByText('kaicenat live 2026-11-29 18.12.04')).toBeInTheDocument()
    expect(api.calls.find((c) => c.method === 'POST')?.body).toEqual({
      before_s: 60,
      after_s: 0,
    })
    expect(within(row).getByRole('button', { name: /stop/i })).toBeInTheDocument()
  })

  it('shows the chat rate and clips a chat spike', async () => {
    const api = setup([
      {
        method: 'GET',
        path: /\/live\/.+\/spikes$/,
        handler: () => [
          {
            id: '01900000-0000-7000-8000-0000000000e1',
            t: '2026-11-29T18:10:00Z',
            rate: 312,
            baseline: 60,
            ratio: 5.2,
            top_lines: [{ text: 'lmaoo', count: 40 }],
            source_id: null,
          },
        ],
      },
      {
        method: 'POST',
        path: /\/spikes\/.+\/clip$/,
        status: 201,
        handler: () => ({ source_id: '01900000-0000-7000-8000-0000000000ab', title: 'x' }),
      },
    ])
    const row = await screen.findByTestId('live-row')
    expect(within(row).getByTestId('chat-rate')).toHaveTextContent('312/min')
    expect(within(row).getByText('usual 60/min')).toBeInTheDocument()
    const spike = await within(row).findByTestId('spike-row')
    expect(within(spike).getByText('5.2× · 312/min')).toBeInTheDocument()
    expect(within(spike).getByText('lmaoo')).toBeInTheDocument()
    // the big graph: rate, spike line and the spike inside its time range
    const graph = within(row).getByTestId('chat-graph')
    expect(within(graph).getByRole('img')).toHaveAccessibleName(
      'Chat now 312 messages per minute, peak 312, 1 spikes in the last minutes',
    )
    await userEvent.click(within(spike).getByRole('button', { name: /clip this moment/i }))
    await vi.waitFor(() =>
      expect(api.calls.some((c) => c.method === 'POST' && /spikes/.test(c.path))).toBe(true),
    )
  })

  it('shows an Auto Short on its way and turns Auto Shorts on', async () => {
    const base = {
      t: '2026-11-29T18:10:00Z',
      rate: 300,
      baseline: 60,
      ratio: 5,
      top_lines: [],
      source_id: '01900000-0000-7000-8000-0000000000ac',
      source_status: 'analyzing',
      auto: true,
      run_id: null,
    }
    const api = setup([
      {
        method: 'GET',
        path: /\/live\/.+\/spikes$/,
        handler: () => [
          { ...base, id: '01900000-0000-7000-8000-0000000000e2' },
          {
            ...base,
            id: '01900000-0000-7000-8000-0000000000e3',
            source_status: 'ready',
            run_id: '01900000-0000-7000-8000-0000000000f1',
          },
        ],
      },
      { method: 'PATCH', path: /\/live\/[^/]+$/, handler: () => REC },
      { method: 'GET', path: /\/render\/options$/, handler: () => ({ templates: [] }) },
    ])
    const row = await screen.findByTestId('live-row')
    const [making, done] = await within(row).findAllByTestId('spike-row')
    expect(within(making).getByText('Making the Short…')).toBeInTheDocument()
    expect(within(done).getByRole('link', { name: 'View Short' })).toHaveAttribute(
      'href',
      '/runs/01900000-0000-7000-8000-0000000000f1',
    )
    await userEvent.click(within(row).getByRole('checkbox', { name: /auto shorts/i }))
    await vi.waitFor(() =>
      expect(api.calls.find((c) => c.method === 'PATCH')?.body).toEqual({
        auto_shorts: true,
        template: 'auto',
      }),
    )
  })

  it('starts recording a link', async () => {
    const api = setup([{ method: 'POST', path: /\/live$/, status: 201, handler: () => REC }])
    await userEvent.type(await screen.findByLabelText('Live stream link'), 'twitch.tv/kaicenat')
    await userEvent.click(screen.getByRole('button', { name: /start recording/i }))
    await vi.waitFor(() =>
      expect(api.calls.find((c) => c.method === 'POST')?.body).toEqual({
        url: 'twitch.tv/kaicenat',
        buffer_min: 15,
      }),
    )
  })
})
