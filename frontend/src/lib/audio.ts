import { useQuery } from '@tanstack/react-query'
import { ApiError, api, unwrap } from './api/client'
import type { components } from './api/schema'

export type AudioCatalog = components['schemas']['AudioCatalog']

export function useAudioCatalog() {
  return useQuery({
    queryKey: ['audio', 'catalog'],
    staleTime: Infinity,
    queryFn: async () => unwrap(await api.GET('/api/v1/audio')),
  })
}

export type VoiceTake = components['schemas']['VoiceTakeOut']

/** Upload a voice-over take recorded in the studio (WebM/Ogg/WAV). */
export async function uploadVoice(shortId: string, blob: Blob): Promise<VoiceTake> {
  const form = new FormData()
  const ext = blob.type.includes('ogg') ? 'ogg' : blob.type.includes('wav') ? 'wav' : 'webm'
  form.append('file', blob, `take.${ext}`)
  const r = await globalThis.fetch(`/api/v1/shorts/${shortId}/voice`, {
    method: 'POST',
    body: form,
  })
  const data = (await r.json().catch(() => ({}))) as VoiceTake & { detail?: string }
  if (!r.ok) throw new ApiError(data.detail ?? `Upload failed (${r.status})`, r.status)
  return data
}
