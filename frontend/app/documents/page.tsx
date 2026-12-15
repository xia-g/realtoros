'use client'
// Документы: список распознанных файлов с действиями по строке.
//
// Раньше строка была только ссылкой на карточку: нельзя было открыть исходник,
// создать сделку по данным документа или удалить ошибочную загрузку. Теперь у
// каждой строки есть «Исходник» (тот файл, который читал OCR), «Создать сделку»
// (данные уже извлечены — сделка создаётся по нажатию) и «Удалить» (мягкое
// удаление: файл и аудит остаются в системе).

import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { toast } from 'sonner'
import { api, endpoints, getAuthToken, getOrganizationId } from '@lib/api-client'
import { Sidebar } from '@/components/layout/sidebar'
import type { DocumentListResponse } from '@/lib/api'

const STATE_STYLES: Record<string, string> = {
  UPLOADED: 'bg-gray-100 text-gray-700',
  VALIDATED: 'bg-sky-100 text-sky-700',
  ACCEPTED: 'bg-blue-100 text-blue-700',
  PROCESSING: 'bg-yellow-100 text-yellow-700',
  ANALYZED: 'bg-purple-100 text-purple-700',
  READY: 'bg-green-100 text-green-700',
  ROUTED: 'bg-indigo-100 text-indigo-700',
  ARCHIVED: 'bg-gray-200 text-gray-600',
}

// Сделка создаётся только из распознанного документа: до ANALYZED данных нет.
const CAN_CREATE_DEAL = new Set(['ANALYZED', 'READY', 'ROUTED'])

export default function DocumentsPage() {
  const qc = useQueryClient()
  const router = useRouter()
  const [busyId, setBusyId] = useState<string | null>(null)

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['documents'],
    queryFn: () => api.get<DocumentListResponse>(endpoints.documents),
  })

  const docs = data?.items ?? []
  const refresh = () => qc.invalidateQueries({ queryKey: ['documents'] })

  // Скачивание исходника: токен живёт в localStorage и в <a href> не попадает,
  // поэтому файл забирается blob'ом и отдаётся браузеру через object URL.
  const downloadSource = async (docId: string) => {
    setBusyId(docId)
    try {
      const token = getAuthToken()
      const organizationId = getOrganizationId()
      const res = await fetch(endpoints.documentSource(docId), {
        headers: {
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(organizationId ? { 'X-Organization-ID': organizationId } : {}),
        },
      })
      if (!res.ok) {
        const body = await res.text()
        let message = body
        try {
          const parsed = JSON.parse(body)
          message = parsed?.error?.message || parsed?.detail || body
        } catch {
          /* тело не JSON — показываем как есть */
        }
        throw new Error(message || `HTTP ${res.status}`)
      }
      const disposition = res.headers.get('content-disposition') || ''
      const utf8 = /filename\*=utf-8''([^;]+)/i.exec(disposition)
      const plain = /filename="?([^";]+)"?/i.exec(disposition)
      const name = utf8 ? decodeURIComponent(utf8[1]) : plain ? plain[1] : `${docId}.pdf`
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = name
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 4000)
    } catch (e: any) {
      toast.error(`Не удалось открыть исходник: ${e?.message || e}`)
    } finally {
      setBusyId(null)
    }
  }

  const createDeal = useMutation({
    mutationFn: (docId: string) => api.post<any>(endpoints.documentCreateDeal(docId)),
    onSuccess: (res: any) => {
      if (res?.applied) {
        toast.success(
          `Создана сделка${res?.deal_number ? ` ${res.deal_number}` : ''}${
            res?.parties?.deal_parties?.length ? ` · участников: ${res.parties.deal_parties.length}` : ''
          }`,
        )
      } else {
        toast.warning(`Сделка не создана: ${(res?.plan?.reasons || [res?.status]).join(', ')}`)
      }
      refresh()
      qc.invalidateQueries({ queryKey: ['deals'] })
      // Оператор только что создал сделку — открываем её рабочее место, чтобы
      // сразу было видно, что перенеслось из документа.
      if (res?.applied && res?.deal_id) router.push(`/deals/${res.deal_id}`)
    },
    onError: (e: any) => toast.error(e?.message || 'Не удалось создать сделку'),
    onSettled: () => setBusyId(null),
  })

  const removeDoc = useMutation({
    mutationFn: (docId: string) => api.delete(endpoints.document(docId)),
    onSuccess: () => {
      toast.success('Документ удалён')
      refresh()
    },
    onError: (e: any) => toast.error(e?.message || 'Не удалось удалить документ'),
    onSettled: () => setBusyId(null),
  })

  const onDelete = (doc: any) => {
    const name = doc.title || doc.file?.file_name || doc.document_id.slice(0, 8)
    if (!window.confirm(`Удалить документ «${name}»? Файл и история аудита останутся в системе.`)) return
    setBusyId(doc.document_id)
    removeDoc.mutate(doc.document_id)
  }

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <div className="flex items-center justify-between mb-6">
          <h1 className="text-2xl font-bold">Документы</h1>
          <Link
            href="/documents/upload"
            className="px-4 py-2 bg-brand-600 text-white rounded-lg text-sm"
          >
            Загрузить документ
          </Link>
        </div>

        {isLoading && (
          <div className="space-y-3" aria-busy="true">
            {[0, 1, 2].map((i) => (
              <div key={i} className="h-16 bg-gray-100 rounded-xl animate-pulse" />
            ))}
          </div>
        )}

        {isError && (
          <div className="p-4 border border-red-200 bg-red-50 rounded-xl text-sm text-red-700">
            Не удалось загрузить список документов:{' '}
            {error instanceof Error ? error.message : 'неизвестная ошибка'}
          </div>
        )}

        {!isLoading && !isError && docs.length === 0 && (
          <div className="p-10 border border-dashed rounded-xl text-center text-sm text-gray-500">
            Документов пока нет.{' '}
            <Link href="/documents/upload" className="text-brand-600 hover:underline">
              Загрузите первый документ
            </Link>
            .
          </div>
        )}

        {!isLoading && !isError && docs.length > 0 && (
          <div className="grid grid-cols-1 gap-3">
            {docs.map((doc) => {
              const busy = busyId === doc.document_id
              const canCreateDeal = !doc.deal_id && CAN_CREATE_DEAL.has(doc.lifecycle_state)
              return (
                <div
                  key={doc.document_id}
                  className="p-4 bg-white rounded-xl border flex flex-wrap items-center justify-between gap-4"
                >
                  <div className="min-w-0 flex-1">
                    <Link
                      href={'/documents/' + doc.document_id}
                      className="font-medium text-brand-600 hover:underline truncate block"
                    >
                      {doc.title || doc.file?.file_name || 'Документ #' + doc.document_id.slice(0, 8)}
                    </Link>
                    <p className="text-sm text-muted-foreground truncate">
                      {doc.document_type || '—'} · {doc.file?.file_name || '—'} ·{' '}
                      {formatBytes(doc.file?.file_size_bytes)}
                    </p>
                    {doc.deal_id && (
                      <Link
                        href={'/deals/' + doc.deal_id}
                        className="text-xs text-brand-600 hover:underline"
                      >
                        Сделка {doc.deal_id.slice(0, 8)}
                      </Link>
                    )}
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    {doc.recognition_job_id && (
                      <Link
                        href={`/imports/documents?job=${doc.recognition_job_id}&doc=${doc.document_id}`}
                        className="px-3 py-1.5 text-xs rounded-lg border border-brand-600 text-brand-600 hover:bg-brand-50"
                        title="Открыть мастер обработки этого документа"
                      >
                        Открыть мастер
                      </Link>
                    )}
                    <button
                      onClick={() => downloadSource(doc.document_id)}
                      disabled={busy}
                      className="px-3 py-1.5 text-xs rounded-lg border border-gray-300 hover:bg-gray-50 disabled:opacity-50"
                      title="Файл, который читал OCR"
                    >
                      {busy ? '…' : 'Исходник'}
                    </button>
                    <button
                      onClick={() => {
                        setBusyId(doc.document_id)
                        createDeal.mutate(doc.document_id)
                      }}
                      disabled={busy || !canCreateDeal || createDeal.isPending}
                      className="px-3 py-1.5 text-xs rounded-lg bg-brand-600 text-white hover:opacity-90 disabled:opacity-40"
                      title={
                        doc.deal_id
                          ? 'Документ уже привязан к сделке'
                          : canCreateDeal
                            ? 'Создать сделку по данным документа'
                            : 'Сначала документ должен быть распознан (ANALYZED)'
                      }
                    >
                      Создать сделку
                    </button>
                    <button
                      onClick={() => onDelete(doc)}
                      disabled={busy || removeDoc.isPending}
                      className="px-3 py-1.5 text-xs rounded-lg border border-red-200 text-red-600 hover:bg-red-50 disabled:opacity-40"
                    >
                      Удалить
                    </button>
                    <span
                      className={
                        'px-2 py-1 rounded-full text-xs font-medium ' +
                        (STATE_STYLES[doc.lifecycle_state] || 'bg-gray-100 text-gray-500')
                      }
                    >
                      {doc.lifecycle_state || '—'}
                    </span>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </main>
    </div>
  )
}

function formatBytes(bytes: number | undefined): string {
  if (!bytes || bytes <= 0) return '—'
  const units = ['Б', 'КБ', 'МБ', 'ГБ']
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`
}
