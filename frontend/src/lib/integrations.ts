import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from './api/client'
import type { components } from './api/schema'
import { applyJobEvent } from './jobs'
import { toast } from './toast'

/** YouTube connection (Phase 9b) and sending planned posts. */
export type YouTubeIntegration = components['schemas']['YouTubeOut']
export type SendPreview = components['schemas']['SendPreview']

const key = ['integrations', 'youtube'] as const

export function useYouTube() {
  return useQuery({
    queryKey: key,
    queryFn: async () => unwrap(await api.GET('/api/v1/integrations/youtube')),
  })
}

function useSetYouTube() {
  const qc = useQueryClient()
  return (data: YouTubeIntegration) => qc.setQueryData(key, data)
}

export function useSaveYouTubeClient() {
  const set = useSetYouTube()
  return useMutation({
    mutationFn: async (body: { client_id: string; client_secret: string | null }) =>
      unwrap(await api.PUT('/api/v1/integrations/youtube/client', { body })),
    onSuccess: set,
  })
}

/** Opens Google's consent page; Google sends the browser back to Settings. */
export function useConnectYouTube() {
  return useMutation({
    mutationFn: async () => unwrap(await api.POST('/api/v1/integrations/youtube/connect')),
    onSuccess: ({ url }) => {
      window.location.assign(url)
    },
    onError: (e: Error) => toast.error(e.message),
  })
}

export function useTestYouTube() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST('/api/v1/integrations/youtube/test')),
    onSettled: () => void qc.invalidateQueries({ queryKey: key }),
  })
}

export function useDisconnectYouTube() {
  const set = useSetYouTube()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST('/api/v1/integrations/youtube/disconnect')),
    onSuccess: set,
  })
}

export function useSendPreview(entryId: string | null) {
  return useQuery({
    queryKey: ['schedule', 'send', entryId],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/schedule/{entry_id}/send', {
          params: { path: { entry_id: entryId! } },
        }),
      ),
    enabled: entryId != null,
    staleTime: 0,
  })
}

export function useConfirmSend() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (entryId: string) =>
      unwrap(
        await api.POST('/api/v1/schedule/{entry_id}/send', {
          params: { path: { entry_id: entryId } },
          body: { confirm: true },
        }),
      ),
    onSuccess: (job) => {
      applyJobEvent(qc, job)
      void qc.invalidateQueries({ queryKey: ['schedule'] })
    },
    onError: (e: Error) => toast.error(e.message),
  })
}
