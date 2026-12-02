import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from './api/client'
import type { components } from './api/schema'
import { applyJobEvent } from './jobs'

/** Insights (Phase 9d): numbers per post, diagnosis and learned rules. */
export type Insights = components['schemas']['InsightsOut']
export type InsightPost = components['schemas']['PostOut']
export type LearnedRule = components['schemas']['RuleOut']
export type Diagnosis = components['schemas']['DiagnosisOut']
export type LinkPostIn = components['schemas']['LinkIn']
export type NumbersIn = components['schemas']['NumbersIn']

const key = ['insights'] as const

export function useInsights() {
  return useQuery({
    queryKey: key,
    queryFn: async () => unwrap(await api.GET('/api/v1/insights')),
    // while numbers are being fetched, look again until the job is done
    refetchInterval: (q) => (q.state.data?.refresh_job_id ? 5_000 : false),
  })
}

function useSetInsights() {
  const qc = useQueryClient()
  return (data: Insights) => qc.setQueryData(key, data)
}

export function useRefreshInsights() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST('/api/v1/insights/refresh')),
    onSuccess: (job) => {
      applyJobEvent(qc, job)
      void qc.invalidateQueries({ queryKey: key })
    },
  })
}

export function useLinkPost() {
  const set = useSetInsights()
  return useMutation({
    mutationFn: async (body: LinkPostIn) =>
      unwrap(await api.POST('/api/v1/insights/posts', { body })),
    onSuccess: set,
  })
}

export function useUnlinkPost() {
  const set = useSetInsights()
  return useMutation({
    mutationFn: async (entryId: string) =>
      unwrap(
        await api.DELETE('/api/v1/insights/posts/{entry_id}', {
          params: { path: { entry_id: entryId } },
        }),
      ),
    onSuccess: set,
  })
}

export function useSetNumbers() {
  const set = useSetInsights()
  return useMutation({
    mutationFn: async ({ entryId, body }: { entryId: string; body: NumbersIn }) =>
      unwrap(
        await api.PUT('/api/v1/insights/posts/{entry_id}/numbers', {
          params: { path: { entry_id: entryId } },
          body,
        }),
      ),
    onSuccess: set,
  })
}

export function useDiagnose() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (entryId: string) =>
      unwrap(
        await api.POST('/api/v1/insights/posts/{entry_id}/diagnose', {
          params: { path: { entry_id: entryId } },
        }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: key }),
  })
}

export function useSetRule() {
  const set = useSetInsights()
  return useMutation({
    mutationFn: async ({ id, status }: { id: string; status: LearnedRule['status'] }) =>
      unwrap(
        await api.PUT('/api/v1/insights/rules/{rule_id}', {
          params: { path: { rule_id: id } },
          body: { status: status as 'suggested' | 'on' | 'off' | 'dismissed' },
        }),
      ),
    onSuccess: set,
  })
}
