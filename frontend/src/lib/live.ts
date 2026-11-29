import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api, unwrap, type LiveSession } from './api/client'

export const liveKeys = {
  all: ['live'] as const,
  list: () => [...liveKeys.all, 'list'] as const,
}

const active = (s: LiveSession) => s.status === 'recording' || s.status === 'waiting'

/** Sessions; re-read every 3 s while one is recording (buffer size, state). */
export function useLiveSessions() {
  return useQuery({
    queryKey: liveKeys.list(),
    queryFn: async () => unwrap(await api.GET('/api/v1/live')),
    refetchInterval: (q) => ((q.state.data ?? []).some(active) ? 3000 : 30_000),
  })
}

export function useStartLive() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: { url?: string; creator_id?: string; buffer_min?: number }) =>
      unwrap(await api.POST('/api/v1/live', { body })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: liveKeys.list() }),
  })
}

export function useStopLive() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.POST('/api/v1/live/{session_id}/stop', { params: { path: { session_id: id } } }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: liveKeys.list() }),
  })
}

export function useDeleteLive() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => {
      const r = await api.DELETE('/api/v1/live/{session_id}', {
        params: { path: { session_id: id } },
      })
      if (!r.response.ok)
        throw new ApiError(`Delete failed (${r.response.status})`, r.response.status)
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: liveKeys.list() }),
  })
}

export function useClipLive() {
  return useMutation({
    mutationFn: async ({ id, before_s }: { id: string; before_s: number }) =>
      unwrap(
        await api.POST('/api/v1/live/{session_id}/clip', {
          params: { path: { session_id: id } },
          body: { before_s, after_s: 0 },
        }),
      ),
  })
}
