import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from './api/client'
import type { components } from './api/schema'
import { refreshShort } from './shorts'
import { toast } from './toast'

/** The posting schedule (Phase 9a). Times travel as UTC; the calendar shows local time. */
export type ScheduleEntry = components['schemas']['EntryOut']
export type ScheduleView = components['schemas']['ScheduleView']
export type PostPlatform = ScheduleEntry['platform']
export type AutoPlanIn = components['schemas']['AutoPlanIn']

export const POST_PLATFORMS: PostPlatform[] = ['youtube', 'tiktok', 'instagram', 'facebook', 'x']

export const userTimezone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'

// ------------------------------------------------------------------ dates (local time)
const DAY = 86_400_000

/** Monday 00:00 (local) of the week that holds `d`. */
export function weekStart(d: Date): Date {
  const x = new Date(d.getFullYear(), d.getMonth(), d.getDate())
  x.setDate(x.getDate() - ((x.getDay() + 6) % 7))
  return x
}

export function addDays(d: Date, n: number): Date {
  const x = new Date(d)
  x.setDate(x.getDate() + n)
  return x
}

/** `YYYY-MM-DD` of a local date. */
export function dayKey(d: Date): string {
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

/** Value for <input type="datetime-local"> (local, minutes). */
export function toLocalInput(d: Date): string {
  const p = (n: number) => String(n).padStart(2, '0')
  return `${dayKey(d)}T${p(d.getHours())}:${p(d.getMinutes())}`
}

/** `day` at the time of day of `time` (both local): moving a post keeps its hour. */
export function onDay(day: Date, time: Date): Date {
  return new Date(
    day.getFullYear(),
    day.getMonth(),
    day.getDate(),
    time.getHours(),
    time.getMinutes(),
  )
}

/** Entries by local day, each day in time order. */
export function byDay(entries: ScheduleEntry[]): Map<string, ScheduleEntry[]> {
  const out = new Map<string, ScheduleEntry[]>()
  for (const e of [...entries].sort((a, b) =>
    a.scheduled_at_utc.localeCompare(b.scheduled_at_utc),
  )) {
    const k = dayKey(new Date(e.scheduled_at_utc))
    out.set(k, [...(out.get(k) ?? []), e])
  }
  return out
}

/** A planned post whose Short was re-rendered (or re-opened) waits for approval again. */
export const needsApproval = (e: ScheduleEntry) =>
  (e.status === 'planned' || e.status === 'approved') &&
  e.short != null &&
  e.short.status !== 'scheduled'

export const csvUrl = (start: Date, end: Date) =>
  `/api/v1/schedule.csv?start=${encodeURIComponent(start.toISOString())}&end=${encodeURIComponent(end.toISOString())}`

export const isWeekLong = (start: Date, end: Date) => Math.round((+end - +start) / DAY) === 7

// ------------------------------------------------------------------ data
const keys = {
  all: ['schedule'] as const,
  range: (start: string, end: string) => ['schedule', start, end] as const,
}

export function useSchedule(start: Date, end: Date) {
  const s = start.toISOString()
  const e = end.toISOString()
  return useQuery({
    queryKey: keys.range(s, e),
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/schedule', { params: { query: { start: s, end: e } } })),
    placeholderData: keepPreviousData,
  })
}

function useRefresh() {
  const qc = useQueryClient()
  return (shortId?: string) => {
    void qc.invalidateQueries({ queryKey: keys.all })
    refreshShort(qc, shortId ?? null)
  }
}

const fail = (e: Error) => toast.error(e.message)

export function usePlanPost() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (body: {
      short_id: string
      at: Date
      platform?: PostPlatform
      caption?: string | null
    }) =>
      unwrap(
        await api.POST('/api/v1/schedule', {
          body: {
            short_id: body.short_id,
            at: body.at.toISOString(),
            timezone: userTimezone(),
            platform: body.platform ?? 'youtube',
            caption: body.caption ?? null,
          },
        }),
      ),
    onSuccess: (e) => refresh(e.short_id),
    onError: fail,
  })
}

export function useMovePost() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async ({ id, at, caption }: { id: string; at?: Date; caption?: string }) =>
      unwrap(
        await api.PATCH('/api/v1/schedule/{entry_id}', {
          params: { path: { entry_id: id } },
          body: {
            at: at ? at.toISOString() : null,
            timezone: at ? userTimezone() : null,
            caption: caption ?? null,
          },
        }),
      ),
    onSuccess: (e) => refresh(e.short_id),
    onError: fail,
  })
}

export function useCancelPost() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.POST('/api/v1/schedule/{entry_id}/cancel', {
          params: { path: { entry_id: id } },
        }),
      ),
    onSuccess: (e) => refresh(e.short_id),
    onError: fail,
  })
}

/** The post's video as a download (Post helper). */
export const postVideoUrl = (entryId: string) => `/api/v1/schedule/${entryId}/video`

/** Where each platform's upload page is (Post helper). */
export const UPLOAD_PAGES: Partial<Record<PostPlatform, string>> = {
  tiktok: 'https://www.tiktok.com/tiktokstudio/upload',
  instagram: 'https://www.instagram.com/',
  facebook: 'https://www.facebook.com/reels/create',
  x: 'https://x.com/compose/post',
}

/** Posted by hand: the post counts as sent (with its link, when given). */
export function useMarkPosted() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async ({ id, url }: { id: string; url: string | null }) =>
      unwrap(
        await api.POST('/api/v1/schedule/{entry_id}/posted', {
          params: { path: { entry_id: id } },
          body: { url },
        }),
      ),
    onSuccess: (e) => refresh(e.short_id),
    onError: fail,
  })
}

export function useAutoPlan() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (body: AutoPlanIn) =>
      unwrap(await api.POST('/api/v1/schedule/auto-plan', { body })),
    onSuccess: (r) => {
      if (r.created?.length) refresh()
    },
  })
}
