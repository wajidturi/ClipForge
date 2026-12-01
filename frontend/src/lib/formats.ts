import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from './api/client'
import type { components } from './api/schema'
import { refreshShort } from './shorts'

export type FormatInfo = components['schemas']['FormatOut']
export type FormatSet = components['schemas']['FormatSet']
export type FormatSuggestions = components['schemas']['FormatSuggestions']

export const formatPreviewUrl = (id: string) => `/api/v1/render/formats/${id}.png`

export function useFormats() {
  return useQuery({
    queryKey: ['formats'],
    staleTime: Infinity,
    queryFn: async () => unwrap(await api.GET('/api/v1/formats')),
  })
}

export function useFormatSuggestions(id: string) {
  return useQuery({
    queryKey: ['shorts', 'format-suggestions', id],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/shorts/{short_id}/format/suggestions', {
          params: { path: { short_id: id } },
        }),
      ),
  })
}

export function useSetFormat(id: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: FormatSet) =>
      unwrap(
        await api.PUT('/api/v1/shorts/{short_id}/format', {
          params: { path: { short_id: id } },
          body,
        }),
      ),
    onSuccess: (s) => refreshShort(qc, s.id, s.run_id),
  })
}

/** "1:02.5" / "62.5" / "1:02:03" -> seconds (NaN if not a time). */
export function parseClock(text: string): number {
  const parts = text.trim().split(':')
  if (!parts.length || parts.length > 3 || parts.some((p) => !/^\d+(\.\d+)?$/.test(p))) return NaN
  return parts.reduce((acc, p) => acc * 60 + Number(p), 0)
}

export type DraftPart = { start: number; end: number; label: string }

/** Keep the part count inside the format's limits (new parts follow the last). */
export function fitParts(parts: DraftPart[], f: FormatInfo): DraftPart[] {
  const out = parts.slice(0, f.max_parts)
  while (out.length < f.min_parts) {
    const last = out[out.length - 1] ?? { start: 0, end: 0, label: '' }
    const len = Math.max(5, Math.min(15, last.end - last.start))
    out.push({ start: last.end + 30, end: last.end + 30 + len, label: '' })
  }
  return out
}
