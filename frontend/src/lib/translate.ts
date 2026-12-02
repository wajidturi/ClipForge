import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from './api/client'
import { applyJobEvent } from './jobs'

/** Caption translation (Phase 8f): the languages, and a job that translates a Short. */
export function useTranslateInfo(shortId: string) {
  return useQuery({
    queryKey: ['translate', shortId],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/shorts/{short_id}/translate', {
          params: { path: { short_id: shortId } },
        }),
      ),
  })
}

export function useStartTranslate(shortId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (target: string) =>
      unwrap(
        await api.POST('/api/v1/shorts/{short_id}/translate', {
          params: { path: { short_id: shortId } },
          body: { target },
        }),
      ),
    onSuccess: (job) => applyJobEvent(qc, job),
  })
}

/** The caption fixes a finished translation job returned. */
export function translatedOverrides(result: unknown): Record<string, string> | null {
  const o = (result as { overrides?: unknown } | null)?.overrides
  if (!o || typeof o !== 'object') return null
  return Object.fromEntries(Object.entries(o).map(([k, v]) => [k, String(v)]))
}
