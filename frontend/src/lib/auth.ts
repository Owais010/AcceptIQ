import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query"
import { AxiosError } from "axios"
import { api } from "@/lib/api"
import type { MeInfo } from "@/client"

export const AUTH_ME_KEY = ["me"] as const
const ACTIVE_ORG_STORAGE_KEY = "acceptiq_active_org"

export function hasSessionCookieHint(): boolean {
  if (typeof document === "undefined") return false
  return document.cookie.split("; ").some((entry) => entry.startsWith("acceptiq_csrf="))
}

export function isAuthStatusError(error: unknown): boolean {
  if (!(error instanceof AxiosError)) return false
  const status = error.response?.status
  return status === 401 || status === 403
}

export function shouldRetryAuthQuery(failureCount: number, error: unknown): boolean {
  if (error instanceof AxiosError) {
    const status = error.response?.status
    if (status && [400, 401, 403, 404, 422].includes(status)) return false
  }
  return failureCount < 2
}

export function useAuthSession(options?: { enabled?: boolean }) {
  const queryClient = useQueryClient()
  return useQuery<MeInfo>({
    queryKey: AUTH_ME_KEY,
    queryFn: api.me,
    enabled: options?.enabled ?? true,
    staleTime: 2 * 60_000,
    gcTime: 15 * 60_000,
    retry: shouldRetryAuthQuery,
    refetchOnWindowFocus: false,
    initialData: () => queryClient.getQueryData<MeInfo>(AUTH_ME_KEY),
  })
}

export function useOptionalAuth() {
  const queryClient = useQueryClient()
  const cached = queryClient.getQueryData<MeInfo>(AUTH_ME_KEY)
  const hint = hasSessionCookieHint()
  const query = useAuthSession({ enabled: hint || !!cached })
  return {
    ...query,
    user: query.data ?? cached,
    isAuthenticated: Boolean((query.data ?? cached)?.id),
  }
}

export function clearPrivateSessionState(queryClient: QueryClient) {
  void queryClient.cancelQueries()
  queryClient.clear()
  try {
    localStorage.removeItem(ACTIVE_ORG_STORAGE_KEY)
  } catch {
    // Ignore restricted storage environments
  }
}
