'use client'
import { useQuery } from '@tanstack/react-query'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useState, type FormEvent } from 'react'
import { Sidebar } from '@/components/layout/sidebar'
import { uploadDocument, listDeals } from '@/lib/api'

const DOCUMENT_TYPES = [
  { value: 'contract', label: 'Договор' },
  { value: 'invoice', label: 'Счёт' },
  { value: 'act', label: 'Акт' },
  { value: 'receipt', label: 'Квитанция' },
  { value: 'passport', label: 'Паспорт' },
  { value: 'power_of_attorney', label: 'Доверенность' },
  { value: 'other', label: 'Другое' },
]

const ACCEPT = '.pdf,.jpg,.jpeg,.png,.webp,.doc,.docx,.xls,.xlsx,.txt,.csv,.md,.log'

export default function DocumentUploadPage() {
  const router = useRouter()
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')
  const [documentType, setDocumentType] = useState('contract')
  const [dealId, setDealId] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const { data: deals } = useQuery({
    queryKey: ['deals', 'upload-select'],
    queryFn: () => listDeals(),
  })

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting) return
    if (!file) {
      setError('Выберите файл для загрузки')
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      const created = await uploadDocument({
        file,
        title: title.trim() || undefined,
        documentType,
        dealId: dealId || undefined,
      })
      router.push(`/documents/${created.document_id}`)
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? humanizeUploadError(err.message)
          : 'Не удалось загрузить документ'
      )
      setSubmitting(false)
    }
  }

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <div className="max-w-2xl mx-auto">
          <div className="mb-6">
            <Link href="/documents" className="text-sm text-gray-500 hover:text-brand-600">
              &larr; Документы
            </Link>
            <h1 className="text-2xl font-bold mt-1">Загрузка документа</h1>
            <p className="text-sm text-gray-500 mt-1">
              PDF, изображения и офисные документы до 25 МБ. Сделка указывается
              сразу либо документ можно привязать позже.
            </p>
          </div>

          <form
            onSubmit={onSubmit}
            className="space-y-4 border rounded-xl bg-white p-5"
            data-testid="document-upload-form"
          >
            <div>
              <label htmlFor="document-file" className="block text-sm font-medium mb-1">
                Файл
              </label>
              <input
                id="document-file"
                type="file"
                accept={ACCEPT}
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                className="block w-full text-sm border rounded-lg p-2"
                required
              />
              {file && (
                <p className="text-xs text-gray-500 mt-1">
                  {file.name} · {formatBytes(file.size)}
                </p>
              )}
            </div>

            <div>
              <label htmlFor="document-title" className="block text-sm font-medium mb-1">
                Название
              </label>
              <input
                id="document-title"
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Например: Договор купли-продажи"
                className="w-full text-sm border rounded-lg p-2"
                maxLength={255}
              />
            </div>

            <div>
              <label htmlFor="document-type" className="block text-sm font-medium mb-1">
                Тип документа
              </label>
              <select
                id="document-type"
                value={documentType}
                onChange={(e) => setDocumentType(e.target.value)}
                className="w-full text-sm border rounded-lg p-2"
              >
                {DOCUMENT_TYPES.map((t) => (
                  <option key={t.value} value={t.value}>
                    {t.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor="document-deal" className="block text-sm font-medium mb-1">
                Сделка (необязательно)
              </label>
              <select
                id="document-deal"
                value={dealId}
                onChange={(e) => setDealId(e.target.value)}
                className="w-full text-sm border rounded-lg p-2"
              >
                <option value="">Без сделки</option>
                {(deals?.items ?? []).map((deal) => (
                  <option key={deal.id} value={deal.id}>
                    {deal.deal_number || deal.title || deal.id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </div>

            {error && (
              <div className="p-3 border border-red-200 bg-red-50 rounded-lg text-sm text-red-700">
                {error}
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="px-4 py-2 bg-brand-600 text-white rounded-lg text-sm disabled:opacity-50"
            >
              {submitting ? 'Загрузка…' : 'Загрузить'}
            </button>
          </form>
        </div>
      </main>
    </div>
  )
}

function formatBytes(bytes: number): string {
  const units = ['Б', 'КБ', 'МБ', 'ГБ']
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`
}

function humanizeUploadError(raw: string): string {
  try {
    const parsed = JSON.parse(raw)
    const code = parsed?.error?.code
    const message = parsed?.error?.message
    const map: Record<string, string> = {
      FILE_TOO_LARGE: 'Файл превышает допустимый размер (25 МБ)',
      UNSUPPORTED_FILE_EXTENSION: 'Недопустимое расширение файла',
      UNSUPPORTED_MIME_TYPE: 'Недопустимый тип файла',
      MIME_EXTENSION_MISMATCH: 'Тип файла не совпадает с расширением',
      FILE_CONTENT_MISMATCH: 'Содержимое файла не совпадает с заявленным типом',
      EMPTY_FILE: 'Файл пустой',
    }
    if (code && map[code]) return map[code]
    if (message) return String(message)
  } catch {
    // Not a JSON error payload — fall through to the raw text.
  }
  return raw
}
