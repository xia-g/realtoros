// P0.6-M5 — Document upload / promote tests
// Verifies the canonical document contract against the real backend
// (backend.main:app on :8090). No mocked backend; no in-memory fallback.
import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import {
  listDocuments,
  getDocument,
  getDocumentStatus,
  promoteDocumentToDeal,
  uploadDocument,
  login,
} from '@/lib/api'
import { endpoints } from '@/lib/api-client'

const PDF_BYTES = new Uint8Array([
  0x25, 0x50, 0x44, 0x46, 0x2d, 0x31, 0x2e, 0x37, 0x0a, // %PDF-1.7\n
  0x6d, 0x35, 0x20, 0x74, 0x65, 0x73, 0x74, 0x0a,
])

function persistAuth(token: string) {
  localStorage.setItem(
    'realtor-auth',
    JSON.stringify({ state: { token, user: { id: 'test-dev' } } })
  )
}

async function authenticate() {
  const res = await login('test@example.com', 'password123')
  persistAuth(res.token)
}

function pdfFile(name = 'm5-contract.pdf'): File {
  return new File([PDF_BYTES], name, { type: 'application/pdf' })
}

describe('M5 Documents', () => {
  beforeEach(async () => {
    localStorage.removeItem('realtor-auth')
    await authenticate()
  })

  afterEach(() => {
    localStorage.removeItem('realtor-auth')
  })

  it('document endpoints are built correctly', () => {
    expect(endpoints.documents).toBe('/api/v1/documents')
    expect(endpoints.document('abc')).toBe('/api/v1/documents/abc')
    expect(endpoints.documentStatus('abc')).toBe('/api/v1/documents/abc/status')
    expect(endpoints.promoteToDeal('abc')).toBe(
      '/api/v1/documents/abc/promote-to-deal'
    )
  })

  it('lists documents with a paginated canonical contract', async () => {
    const res = await listDocuments()
    expect(Array.isArray(res.items)).toBe(true)
    expect(typeof res.total).toBe('number')
    expect(typeof res.limit).toBe('number')
    expect(typeof res.offset).toBe('number')
  })

  it('uploads a PDF and persists canonical metadata', async () => {
    const created = await uploadDocument({
      file: pdfFile(),
      documentType: 'contract',
      title: 'M5 upload test',
    })

    expect(created.document_id).toBeTruthy()
    expect(created.lifecycle_state).toBe('UPLOADED')
    expect(created.document_type).toBe('contract')
    expect(created.title).toBe('M5 upload test')
    expect(created.file.file_name).toBe('m5-contract.pdf')
    expect(created.file.mime_type).toBe('application/pdf')
    expect(created.file.file_size_bytes).toBe(PDF_BYTES.byteLength)
    // SHA-256 of the uploaded bytes (hex, 64 chars).
    expect(created.file.sha256_hash).toMatch(/^[0-9a-f]{64}$/)

    const detail = await getDocument(created.document_id)
    expect(detail.document_id).toBe(created.document_id)
    expect(detail.file.sha256_hash).toBe(created.file.sha256_hash)

    const listed = await listDocuments()
    expect(listed.items.map((d) => d.document_id)).toContain(created.document_id)

    const status = await getDocumentStatus(created.document_id)
    expect(status.lifecycle_state).toBe('UPLOADED')
    expect(status.allowed_transitions).toContain('VALIDATED')
  })

  it('rejects an unsupported file type (422)', async () => {
    const bad = new File([new Uint8Array([1, 2, 3])], 'notes.txt', {
      type: 'text/plain',
    })
    await expect(
      uploadDocument({ file: bad, documentType: 'other' })
    ).rejects.toMatchObject({ status: 422 })
  })

  it('returns 404 for an unknown document id', async () => {
    await expect(
      getDocument('00000000-0000-0000-0000-000000000000')
    ).rejects.toMatchObject({ status: 404 })
  })

  it('refuses promotion to an unknown deal (404)', async () => {
    const created = await uploadDocument({
      file: pdfFile('m5-promote.pdf'),
      documentType: 'contract',
    })
    await expect(
      promoteDocumentToDeal(
        created.document_id,
        '00000000-0000-0000-0000-000000000000'
      )
    ).rejects.toMatchObject({ status: 404 })
  })
})
