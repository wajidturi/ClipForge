import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from './api/client'
import type { components } from './api/schema'
import { applyJobEvent } from './jobs'

/** Autopilot (Phase 9c): when to run, what to make, preview and Run now. */
export type Autopilot = components['schemas']['AutopilotOut']
export type AutopilotIn = components['schemas']['AutopilotIn']
export type AutopilotParams = components['schemas']['ParamsModel']
export type AutopilotPreview = components['schemas']['AutopilotPreview']

const key = ['autopilot'] as const

export function useAutopilot() {
  return useQuery({
    queryKey: key,
    queryFn: async () => unwrap(await api.GET('/api/v1/autopilot')),
    // a round moves on by itself (finding -> waiting -> done): follow it while busy
    refetchInterval: (q) => (q.state.data?.phase ? 15_000 : false),
  })
}

export function useSaveAutopilot() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: AutopilotIn) => unwrap(await api.PUT('/api/v1/autopilot', { body })),
    onSuccess: (data) => qc.setQueryData(key, data),
  })
}

export function useAutopilotPreview() {
  return useMutation({
    /** `body`: the form as it is now, saved or not */
    mutationFn: async (body: AutopilotIn) =>
      unwrap(await api.POST('/api/v1/autopilot/preview', { body })),
  })
}

export function useRunAutopilot() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST('/api/v1/autopilot/run')),
    onSuccess: (job) => {
      applyJobEvent(qc, job)
      void qc.invalidateQueries({ queryKey: key })
    },
  })
}
