import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from './api/client'
import type { components } from './api/schema'

/** Storage (Phase 10a): disk use and the cleanup. */
export type StorageView = components['schemas']['StorageOut']
export type CleanupReport = components['schemas']['CleanupReport']

const key = ['storage'] as const

export function useStorage() {
  return useQuery({
    queryKey: key,
    queryFn: async () => unwrap(await api.GET('/api/v1/storage')),
  })
}

/** `dry_run`: only list what would go. Otherwise clean up and refresh what changed. */
export function useCleanup() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (dry_run: boolean) =>
      unwrap(await api.POST('/api/v1/storage/cleanup', { body: { dry_run } })),
    onSuccess: (r) => {
      if (r.dry_run) return
      void qc.invalidateQueries({ queryKey: key })
      void qc.invalidateQueries({ queryKey: ['sources'] })
      void qc.invalidateQueries({ queryKey: ['shorts'] })
    },
  })
}

export function refreshStorage(qc: ReturnType<typeof useQueryClient>) {
  void qc.invalidateQueries({ queryKey: key })
}
