// P0.6-G — Vitest setup (frontend tests)
// NOTE: vitest/jsdom/@testing-library packages could not be installed (npm install
// blocked by user consent). These test files are deliverables; they can be executed
// once the dev dependencies are added:
//   npm install --save-dev vitest @testing-library/react @testing-library/jest-dom
//     @testing-library/user-event jsdom
import '@testing-library/jest-dom'
import { Blob as NodeBlob, File as NodeFile } from 'node:buffer'

// Environment
process.env.NEXT_PUBLIC_API_URL = 'http://127.0.0.1:8090'

// ── Realm alignment for multipart uploads (P0.6-M5) ───────────────────────
// jsdom installs its own FormData/File/Blob classes, but the global `fetch`
// is Node's undici implementation, which only serializes its own realm's
// FormData (a jsdom FormData is stringified as "[object FormData]"). Real
// browsers are unaffected; this only makes the API-level tests exercise the
// exact same `uploadDocument()` code path the browser uses.
const nativeFormDataCtor = (
  await new Response('a=1', {
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
  }).formData()
).constructor as typeof FormData

Object.defineProperty(globalThis, 'FormData', {
  value: nativeFormDataCtor,
  configurable: true,
  writable: true,
})
Object.defineProperty(globalThis, 'File', {
  value: NodeFile,
  configurable: true,
  writable: true,
})
Object.defineProperty(globalThis, 'Blob', {
  value: NodeBlob,
  configurable: true,
  writable: true,
})

// ── Node 20 compatibility for the vitest error reporter ───────────────────
// Vitest 5's reporter uses Map.groupBy (Node 22+). Without it, any failing
// test crashes the reporter instead of printing the failure.
if (typeof (Map as unknown as { groupBy?: unknown }).groupBy !== 'function') {
  ;(Map as unknown as { groupBy: unknown }).groupBy = function groupBy(
    items: Iterable<unknown>,
    keyFn: unknown
  ): Map<string, unknown[]> {
    // eslint-disable-next-line no-unused-vars -- base rule false positive on function-type parameters
    const keyOf = keyFn as (entry: unknown) => string
    const out = new Map<string, unknown[]>()
    for (const entry of items) {
      const key = keyOf(entry)
      const bucket = out.get(key)
      if (bucket) bucket.push(entry)
      else out.set(key, [entry])
    }
    return out
  }
}
