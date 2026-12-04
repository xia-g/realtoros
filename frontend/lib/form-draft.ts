// Unsaved form data across a session expiry.
//
// A 60-minute access token (P0-C3) expires in the middle of a working session,
// and the user must not lose what they typed. On expiry the current screen's
// fields are snapshotted into sessionStorage, keyed by pathname; after signing
// in again the same screen restores them. Password and file inputs are never
// captured, and the snapshot is removed as soon as it is applied.

export const DRAFT_PREFIX = 'realtor-draft:'

export interface FieldDraft {
  key: string
  value: string
}

const SKIP_TYPES = new Set(['password', 'file', 'hidden', 'submit', 'button', 'reset', 'image'])

function fieldKey(el: Element): string | null {
  const id = el.getAttribute('id')
  if (id) return `#${id}`
  const name = el.getAttribute('name')
  if (name) return `[name="${name}"]`
  return null
}

export function captureFormDrafts(doc: Document = document): FieldDraft[] {
  const drafts: FieldDraft[] = []
  const fields = doc.querySelectorAll('input, textarea, select')
  fields.forEach((el) => {
    if (el instanceof HTMLInputElement) {
      const type = (el.type || 'text').toLowerCase()
      if (SKIP_TYPES.has(type) || el.disabled || el.readOnly) return
      const key = fieldKey(el)
      if (!key) return
      if (type === 'checkbox' || type === 'radio') {
        if (el.checked) drafts.push({ key, value: el.value })
        return
      }
    } else if (el instanceof HTMLTextAreaElement) {
      if (el.disabled || el.readOnly) return
    } else if (el instanceof HTMLSelectElement) {
      if (el.disabled) return
    }
    const key = fieldKey(el)
    if (!key) return
    const value = (el as HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement).value
    if (value === '' || value == null) return
    if (drafts.some((d) => d.key === key)) return
    drafts.push({ key, value })
  })
  return drafts
}

export function saveDraft(path: string, drafts: FieldDraft[]): void {
  if (typeof window === 'undefined' || drafts.length === 0) return
  try {
    window.sessionStorage.setItem(DRAFT_PREFIX + path, JSON.stringify(drafts))
  } catch {
    // storage full or blocked — losing a draft is not worth breaking the redirect
  }
}

export function loadDraft(path: string): FieldDraft[] {
  if (typeof window === 'undefined') return []
  try {
    const raw = window.sessionStorage.getItem(DRAFT_PREFIX + path)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? (parsed as FieldDraft[]) : []
  } catch {
    return []
  }
}

export function clearDraft(path: string): void {
  if (typeof window === 'undefined') return
  try {
    window.sessionStorage.removeItem(DRAFT_PREFIX + path)
  } catch {
    // nothing to do
  }
}

function setNativeValue(el: Element, value: string): void {
  const proto =
    el instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement.prototype
      : el instanceof HTMLSelectElement
        ? HTMLSelectElement.prototype
        : HTMLInputElement.prototype
  const descriptor = Object.getOwnPropertyDescriptor(proto, 'value')
  const setter = descriptor?.set
  if (!setter) return
  setter.call(el, value)
  // React listens to its own synthetic event; the native one wakes it up.
  el.dispatchEvent(new Event('input', { bubbles: true }))
  el.dispatchEvent(new Event('change', { bubbles: true }))
}

/** Restores the saved snapshot into the current document; returns fields filled. */
export function restoreDraft(path: string, doc: Document = document): number {
  const drafts = loadDraft(path)
  if (drafts.length === 0) return 0
  let restored = 0
  for (const draft of drafts) {
    const el = doc.querySelector(draft.key)
    if (!el) continue
    if (el instanceof HTMLInputElement && (el.type === 'checkbox' || el.type === 'radio')) {
      if (el.value === draft.value) {
        el.checked = true
        el.dispatchEvent(new Event('change', { bubbles: true }))
        restored += 1
      }
      continue
    }
    if (!(el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement)) {
      continue
    }
    if (el.value === draft.value) continue
    setNativeValue(el, draft.value)
    restored += 1
  }
  if (restored > 0) clearDraft(path)
  return restored
}

export const SESSION_EXPIRED_EVENT = 'auth:expired'

export const DEFAULT_AFTER_LOGIN = '/clients'

/** Only same-origin app paths may be used as a post-login destination. */
export function safeReturnTo(path: string | null | undefined): string {
  if (!path || !path.startsWith('/') || path.startsWith('//')) return DEFAULT_AFTER_LOGIN
  if (path === '/login' || path.startsWith('/login?') || path.startsWith('/login/')) {
    return DEFAULT_AFTER_LOGIN
  }
  return path
}

/** Snapshot the screen, then tell the app the session is gone. */
export function handleSessionExpired(path: string): void {
  if (typeof window === 'undefined') return
  saveDraft(path, captureFormDrafts())
  window.dispatchEvent(new CustomEvent(SESSION_EXPIRED_EVENT, { detail: { returnTo: path } }))
}
