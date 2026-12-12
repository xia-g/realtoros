// Client-side activity trail for the panel.
//
// Every route change is reported to POST /api/v1/activity/events, which lands in
// audit.access_log next to the server-side API rows the backend records itself.
// Events are buffered and flushed in small batches so navigation stays cheap;
// failures are silent by design — telemetry must never block the UI.

const FLUSH_INTERVAL_MS = 5000
const MAX_BUFFER = 40

export type ActivityChannel = 'web' | 'telegram' | 'email' | 'mcp'

export interface ActivityEvent {
  event_type: string
  channel?: ActivityChannel
  path?: string
  entity_type?: string
  entity_id?: string
  outcome?: 'ok' | 'denied' | 'error'
  detail?: Record<string, unknown>
}

let buffer: ActivityEvent[] = []
let timer: ReturnType<typeof setTimeout> | null = null

function endpoint(): string {
  return `${process.env.NEXT_PUBLIC_API_URL || ''}/api/v1/activity/events`
}

function authHeaders(): Record<string, string> {
  try {
    const raw = localStorage.getItem('realtor-auth')
    if (!raw) return {}
    const parsed = JSON.parse(raw)
    const token = parsed?.state?.token
    const organizationId = parsed?.state?.organization_id
    return {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(organizationId ? { 'X-Organization-ID': organizationId } : {}),
    }
  } catch {
    return {}
  }
}

export async function flushActivity(): Promise<void> {
  if (buffer.length === 0) return
  if (timer) {
    clearTimeout(timer)
    timer = null
  }
  const events = buffer.slice(0, MAX_BUFFER)
  buffer = buffer.slice(events.length)
  const headers = authHeaders()
  if (!headers.Authorization) return
  try {
    await fetch(endpoint(), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...headers },
      body: JSON.stringify({ events }),
      keepalive: true,
    })
  } catch {
    // Drop the batch: an access log entry is not worth retrying a user's page.
  }
}

export function trackActivity(event: ActivityEvent): void {
  if (typeof window === 'undefined') return
  buffer.push({ channel: 'web', path: window.location.pathname, ...event })
  if (buffer.length >= MAX_BUFFER) {
    void flushActivity()
    return
  }
  if (!timer) {
    timer = setTimeout(() => {
      timer = null
      void flushActivity()
    }, FLUSH_INTERVAL_MS)
  }
}
