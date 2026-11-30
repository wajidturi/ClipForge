import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api, unwrap, type LiveSession, type TemplateChoice } from './api/client'

export const liveKeys = {
  all: ['live'] as const,
  list: () => [...liveKeys.all, 'list'] as const,
  spikes: (id: string) => [...liveKeys.all, 'spikes', id] as const,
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
    mutationFn: async (body: {
      url?: string
      creator_id?: string
      buffer_min?: number
      auto_shorts?: boolean
      template?: TemplateChoice
    }) => unwrap(await api.POST('/api/v1/live', { body })),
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

/** A session's chat spikes, newest first; re-read when the session counts a new one. */
export function useLiveSpikes(id: string, count: number) {
  return useQuery({
    queryKey: [...liveKeys.spikes(id), count],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/live/{session_id}/spikes', {
          params: { path: { session_id: id } },
        }),
      ),
    enabled: count > 0,
    // an Auto Short on its way: watch until its run exists
    refetchInterval: (q) =>
      (q.state.data ?? []).some((sp) => sp.auto && !sp.run_id && sp.source_status !== 'failed')
        ? 4000
        : false,
  })
}

export function useClipSpike() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, spikeId }: { id: string; spikeId: string }) =>
      unwrap(
        await api.POST('/api/v1/live/{session_id}/spikes/{spike_id}/clip', {
          params: { path: { session_id: id, spike_id: spikeId } },
        }),
      ),
    onSuccess: (_d, v) => void qc.invalidateQueries({ queryKey: liveKeys.spikes(v.id) }),
  })
}

export function usePatchLive() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({
      id,
      ...body
    }: {
      id: string
      auto_shorts?: boolean
      template?: TemplateChoice
    }) =>
      unwrap(
        await api.PATCH('/api/v1/live/{session_id}', {
          params: { path: { session_id: id } },
          body,
        }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: liveKeys.list() }),
  })
}
