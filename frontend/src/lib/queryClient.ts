import { QueryClient } from '@tanstack/react-query'
import { ApiError, OLD_SERVER } from './api/client'

export function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // an older server won't learn the route by asking again
        retry: (failures, error) =>
          failures < 1 && !(error instanceof ApiError && error.message === OLD_SERVER),
        refetchOnWindowFocus: false,
      },
    },
  })
}
