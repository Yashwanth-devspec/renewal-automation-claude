/**
 * api.ts — central fetch wrapper for all API calls.
 *
 * • Reads VITE_API_URL from env (set in .env.local for dev, Cloudflare Pages env for prod)
 * • Attaches Authorization: Bearer <token> header automatically
 * • On 401 → clears token + redirects to /login
 */

export const API_BASE = (import.meta.env.VITE_API_URL as string) || 'http://localhost:8000'

export function getToken(): string | null {
  return localStorage.getItem('auth_token')
}

export function setToken(token: string) {
  localStorage.setItem('auth_token', token)
}

export function clearToken() {
  localStorage.removeItem('auth_token')
  localStorage.removeItem('advisor_name')
}

/** Build EventSource URL with token as query param (EventSource can't send headers). */
export function sseUrl(path: string): string {
  const token = getToken()
  const base = `${API_BASE}${path}`
  return token ? `${base}?token=${encodeURIComponent(token)}` : base
}

export async function apiFetch(
  path: string,
  options: RequestInit = {}
): Promise<Response> {
  const token = getToken()
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(options.headers as Record<string, string> | undefined),
    },
  })

  if (response.status === 401) {
    clearToken()
    window.location.href = '/login'
    throw new Error('Session expired — redirecting to login')
  }

  return response
}
