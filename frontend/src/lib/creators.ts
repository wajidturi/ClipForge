import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api, unwrap, type ClipPolicy, type CreatorPatch } from './api/client'

export const creatorKeys = {
  all: ['creators'] as const,
  list: () => [...creatorKeys.all, 'list'] as const,
  videos: (id: string, kind: string) => [...creatorKeys.all, 'videos', id, kind] as const,
}

/** The list (re-read every minute: the server checks who is live in the background). */
export function useCreators() {
  return useQuery({
    queryKey: creatorKeys.list(),
    queryFn: async () => unwrap(await api.GET('/api/v1/creators')),
    refetchInterval: 60_000,
  })
}

export function useAddCreator() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: { url: string; clip_policy?: ClipPolicy }) =>
      unwrap(await api.POST('/api/v1/creators', { body })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: creatorKeys.list() }),
  })
}

export function useUpdateCreator() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, patch }: { id: string; patch: CreatorPatch }) =>
      unwrap(
        await api.PATCH('/api/v1/creators/{creator_id}', {
          params: { path: { creator_id: id } },
          body: patch,
        }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: creatorKeys.list() }),
  })
}

export function useDeleteCreator() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => {
      const r = await api.DELETE('/api/v1/creators/{creator_id}', {
        params: { path: { creator_id: id } },
      })
      if (!r.response.ok)
        throw new ApiError(`Delete failed (${r.response.status})`, r.response.status)
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: creatorKeys.list() }),
  })
}

export function useCheckLive() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.POST('/api/v1/creators/{creator_id}/check-live', {
          params: { path: { creator_id: id } },
        }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: creatorKeys.list() }),
  })
}

export function useCreatorVideos(id: string, kind: 'streams' | 'videos', enabled: boolean) {
  return useQuery({
    queryKey: creatorKeys.videos(id, kind),
    enabled,
    staleTime: 5 * 60_000,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/creators/{creator_id}/videos', {
          params: { path: { creator_id: id }, query: { kind } },
        }),
      ),
  })
}
