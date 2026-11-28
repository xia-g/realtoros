// P0.6-G — Environment configuration (no secrets)
// Empty base = same origin: the Next.js rewrite proxies /api/v1/:path* to
// BACKEND_ORIGIN, so no host is baked into the bundle. Set NEXT_PUBLIC_API_URL
// only to talk to a backend on another origin (e.g. a cross-domain API).

export const API_URL = process.env.NEXT_PUBLIC_API_URL || ''

export const isDev = process.env.NODE_ENV === 'development'

export const AUTH_STORAGE_KEY = 'realtor-auth'
