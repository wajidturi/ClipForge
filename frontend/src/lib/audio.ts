import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from './api/client'
import type { components } from './api/schema'

export type AudioCatalog = components['schemas']['AudioCatalog']

export function useAudioCatalog() {
  return useQuery({
    queryKey: ['audio', 'catalog'],
    staleTime: Infinity,
    queryFn: async () => unwrap(await api.GET('/api/v1/audio')),
  })
}
