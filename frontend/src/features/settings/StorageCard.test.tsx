import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Toaster } from '@/components/feedback'
import { makeQueryClient } from '@/lib/queryClient'
import { mockApi } from '@/test/fetchMock'
import { StorageCard } from './StorageCard'

const MB = 1024 * 1024
const view = {
  usage: {
    folders: { sources: 4600 * MB, renders: 30 * MB, models: 900 * MB, tmp: 0 },
    database: 7 * MB,
    total: 5537 * MB,
    disk_free: 80 * 1024 * MB,
    disk_total: 475 * 1024 * MB,
  },
  retention_days: 14,
  archived: 0,
  last: null,
}
const report = (dry_run: boolean) => ({
  at: '2026-12-02T20:00:00Z',
  days: 14,
  dry_run,
  bytes: 300 * MB,
  counts: { trash: 1, source: 1, cache: 0, leftover: 0 },
  items: [
    { kind: 'source', label: 'Old stream', bytes: 299 * MB, ref: 's1' },
    { kind: 'trash', label: 'Bad Short', bytes: MB, ref: 'x1' },
  ],
})

afterEach(() => vi.restoreAllMocks())

describe('Storage card', () => {
  it('shows what takes space, previews a cleanup and cleans up on request', async () => {
    const api = mockApi([
      { method: 'GET', path: /\/storage$/, handler: () => view },
      {
        method: 'POST',
        path: /\/storage\/cleanup$/,
        handler: async (req) => report(((await req.json()) as { dry_run: boolean }).dry_run),
      },
    ])
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <StorageCard />
        <Toaster />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Source videos')).toBeInTheDocument()
    expect(screen.queryByText('Temporary files')).not.toBeInTheDocument() // empty folders hidden
    await userEvent.click(screen.getByRole('button', { name: /Preview cleanup/ }))
    expect(await screen.findByText('Old stream')).toBeInTheDocument()
    expect(api.calls.filter((c) => c.method === 'POST')).toHaveLength(1) // nothing removed yet
    await userEvent.click(screen.getByRole('button', { name: /Clean up now/ }))
    expect(await screen.findByText(/Cleaned up: 300/)).toBeInTheDocument()
    expect(api.calls.filter((c) => c.method === 'POST').map((c) => c.body)).toEqual([
      { dry_run: true },
      { dry_run: false },
    ])
  })
})
