// P0.6-G — Environment configuration (no secrets)
// NEXT_PUBLIC_API_URL points to the real backend (backend.main:app at 127.0.0.1:8090).
// Next.js rewrite proxies /api/v1/:path* -> http://127.0.0.1:8090/api/v1/:path*

export const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8090'

export const isDev = process.env.NODE_ENV === 'development'

export const AUTH_STORAGE_KEY = 'realtor-auth'
