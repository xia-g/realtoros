'use client'
// Рабочее место сделки.
//
// Раньше страница показывала только номер и стадию: объект, участники и сами
// документы лежали в соседних таблицах, и после «Создать сделку» экран выглядел
// пустым. Теперь «Обзор» собирает то, что пришло из документа (объект, цена,
// участники, документы-источники), а список документов открывает исходник.

import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useParams } from 'next/navigation'
import { toast } from 'sonner'
import { api, endpoints, getAuthToken, getOrganizationId } from '@lib/api-client'
import { Sidebar } from '@/components/layout/sidebar'
import { DealHeader } from '@/components/deal/deal-header'
import { CopilotDrawer } from '@/components/copilot/copilot-drawer'

const TABS = ['Обзор', 'Участники', 'Документы', 'Workflow', 'Условия',
  'Риски', 'Таймлайн', 'Операции', 'AI Copilot', 'Аудит']

const ROLE_LABELS: Record<string, string> = {
  BUYER: 'Покупатель',
  SELLER: 'Продавец',
  BUYER_AGENT: 'Агент покупателя',
  SELLER_AGENT: 'Агент продавца',
  TENANT: 'Арендатор',
  LANDLORD: 'Арендодатель',
  representative: 'Представитель',
  buyer: 'Покупатель',
  seller: 'Продавец',
}

const OBLIGATION_TYPE_LABELS: Record<string, string> = {
  payment: 'Оплата по договору',
  deposit: 'Задаток',
  registration: 'Регистрация права',
  transfer: 'Передача по акту',
  handover: 'Передача по акту',
  deal_event: 'Событие календаря',
  other: 'Прочее',
  tax: 'Налог',
  tax_usn: 'УСН',
  vat_payable: 'НДС к уплате',
}

const TAX_KIND_LABELS: Record<string, string> = {
  vat_agent: 'НДС (налоговый агент)',
  vat_seller: 'НДС продавца',
  vat_exempt: 'НДС не облагается',
  vat_zero: 'НДС 0%',
  usn: 'УСН',
  ndfl: 'НДФЛ',
  profit_tax: 'Налог на прибыль',
  property_tax: 'Налог на имущество',
  land_tax: 'Земельный налог',
  transport_tax: 'Транспортный налог',
  duty: 'Госпошлина',
  other: 'Прочее',
}

const TAX_PAYER_LABELS: Record<string, string> = {
  buyer: 'покупатель',
  seller: 'продавец',
  tenant: 'арендатор',
}

const money = (value: unknown) => {
  const n = Number(value)
  if (!Number.isFinite(n) || n <= 0) return '—'
  return n.toLocaleString('ru-RU') + ' ₽'
}

const orDash = (value: unknown) => {
  const s = value === null || value === undefined ? '' : String(value).trim()
  return s || '—'
}

export default function DealWorkspacePage() {
  const { id } = useParams<{ id: string }>()
  const [activeTab, setActiveTab] = useState('Обзор')
  const [busyDoc, setBusyDoc] = useState<string | null>(null)

  const { data: overview, isLoading } = useQuery<any>({
    queryKey: ['deal-overview', id],
    queryFn: () => api.get(endpoints.dealOverview(id)),
    enabled: !!id,
  })

  const { data: deal } = useQuery<any>({
    queryKey: ['deal', id],
    queryFn: () => api.get(endpoints.deal(id)),
    enabled: !!id,
  })

  const { data: timeline } = useQuery<any>({
    queryKey: ['deal-timeline', id],
    queryFn: () => api.get(endpoints.dealTimeline(id)),
    enabled: !!id,
  })

  const { data: requirements } = useQuery<any>({
    queryKey: ['deal-requirements', id],
    queryFn: () => api.get(`/api/v1/deals/${id}/requirements`),
    enabled: !!id,
  })

  const d = overview?.deal || deal
  const property = overview?.property
  const parties: any[] = overview?.parties || []
  const documents: any[] = overview?.documents || []
  const obligations: any[] = overview?.obligations || []
  const taxNotes: any[] = overview?.tax_notes || []
  const TAX_TYPES = new Set(['tax_usn', 'vat_payable', 'tax'])
  const taxes = obligations.filter((o) => TAX_TYPES.has(o.obligation_type))

  const downloadSource = async (docId: string, title?: string) => {
    setBusyDoc(docId)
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
          /* not json */
        }
        throw new Error(message || `HTTP ${res.status}`)
      }
      const disposition = res.headers.get('content-disposition') || ''
      const utf8 = /filename\*=utf-8''([^;]+)/i.exec(disposition)
      const name = utf8 ? decodeURIComponent(utf8[1]) : title || `${docId}.pdf`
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
      setBusyDoc(null)
    }
  }

  if (isLoading && !deal) {
    return <div className="flex h-screen items-center justify-center">Loading...</div>
  }

  const card = (label: string, value: React.ReactNode) => (
    <div key={label} className="p-4 bg-white rounded-lg border">
      <p className="text-sm text-gray-500">{label}</p>
      <p className="text-lg font-semibold tabular-nums break-words">{value}</p>
    </div>
  )

  const overviewTab = (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3">
        {card('Номер сделки', orDash(d?.deal_number || d?.title))}
        {card('Стадия', orDash(d?.deal_stage || d?.status))}
        {card('Цена сделки', money(d?.price ?? (d as any)?.transaction_price))}
        {card('Документов-источников', documents.length)}
      </div>

      <div>
        <h3 className="font-semibold mb-2">Объект</h3>
        {property ? (
          <div className="grid grid-cols-2 gap-3">
            {card('Адрес', orDash(property.address_raw))}
            {card('Кадастровый номер', orDash(property.cadastral_number))}
            {card('Площадь, м²', orDash(property.total_area))}
            {card('Тип / статус', [property.property_type, property.status].filter(Boolean).join(' · ') || '—')}
          </div>
        ) : (
          <p className="text-sm text-gray-500">Объект не привязан к сделке.</p>
        )}
      </div>

      <div>
        <h3 className="font-semibold mb-2">Участники ({parties.length})</h3>
        {parties.length === 0 ? (
          <p className="text-sm text-gray-500">Участники не записаны.</p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {parties.map((p, i) => (
              <span key={i} className="text-xs bg-blue-50 text-blue-700 rounded px-2 py-1">
                {ROLE_LABELS[p.role] || p.role}: {orDash(p.name)}
              </span>
            ))}
          </div>
        )}
      </div>

      <div>
        <h3 className="font-semibold mb-2">Налоги сделки</h3>
        {taxNotes.length > 0 && (
          <div className="grid gap-2 mb-3">
            {taxNotes.map((n, i) => (
              <div key={i} className="p-2 border rounded-lg bg-amber-50/40">
                <p className="text-sm font-medium">
                  {TAX_KIND_LABELS[n.kind] || n.kind || 'Налог'}
                  {n.amount ? ` · ${money(n.amount)}` : ''}
                </p>
                <p className="text-xs text-gray-600">
                  Плательщик: {TAX_PAYER_LABELS[n.payer] || orDash(n.payer)}
                  {n.legal_basis ? ` · основание: ${n.legal_basis}` : ''}
                </p>
                {n.quote && (
                  <p className="text-xs text-gray-500 mt-1 line-clamp-3">«{n.quote}»</p>
                )}
              </div>
            ))}
          </div>
        )}
        {taxes.length === 0 ? (
          <p className="text-sm text-gray-500">
            {taxNotes.length > 0
              ? 'Начисления в календарь не созданы: у агентства не заполнен налоговый режим (app.tax_regimes) или выключен «НДС/УСН сделки» в настройках распознавания.'
              : 'Налоги по сделке не начислены. Они появляются после разбора договора, когда у агентства заполнен налоговый режим (app.tax_regimes) и включён «НДС/УСН сделки» в настройках распознавания. НДС как налоговый агент начисляется, если продавцом в документе выступает госорган (п. 3 ст. 161 НК).'}
          </p>
        ) : (
          <div className="grid gap-2">
            {taxes.map((o) => (
              <a
                key={o.id}
                href={`/obligations?deal_id=${id}&highlight=${o.id}`}
                className="flex items-center justify-between gap-3 p-2 border rounded-lg hover:bg-gray-50"
              >
                <div className="min-w-0">
                  <p className="text-sm font-medium truncate">
                    {OBLIGATION_TYPE_LABELS[o.obligation_type] || o.obligation_type}
                    {o.title ? ` · ${o.title}` : ''}
                  </p>
                  <p className="text-xs text-gray-500">
                    {o.status || '—'}
                    {o.reminder_days ? ` · напомнить за ${o.reminder_days} дн.` : ''}
                  </p>
                  {o.description && (
                    <p className="text-xs text-gray-400 line-clamp-2">{o.description}</p>
                  )}
                </div>
                <div className="text-right shrink-0">
                  <p className="text-sm font-semibold tabular-nums">{money(o.amount)}</p>
                  <p className="text-xs text-gray-500">
                    {o.due_date ? new Date(o.due_date + 'T00:00:00').toLocaleDateString('ru-RU') : 'без срока'}
                  </p>
                </div>
              </a>
            ))}
          </div>
        )}
      </div>

      <div>
        <div className="flex items-center justify-between mb-2">
          <h3 className="font-semibold">Обязательства и календарь ({obligations.length})</h3>
          <a className="text-xs text-blue-600 underline" href={`/obligations?deal_id=${id}`}>
            все записи сделки →
          </a>
        </div>
        {obligations.length === 0 ? (
          <p className="text-sm text-gray-500">
            По документам сделки не создано ни одной записи: включите «Автосоздание обязанностей» и
            «Автосоздание событий календаря» в настройках распознавания и перераспознайте документ.
          </p>
        ) : (
          <div className="grid gap-2">
            {obligations.map((o) => (
              <a
                key={o.id}
                href={`/obligations?deal_id=${id}&highlight=${o.id}`}
                className="flex items-center justify-between gap-3 p-2 border rounded-lg hover:bg-gray-50"
              >
                <div className="min-w-0">
                  <p className="text-sm font-medium truncate">{o.title}</p>
                  <p className="text-xs text-gray-500">
                    {OBLIGATION_TYPE_LABELS[o.obligation_type] || o.obligation_type}
                    {o.document_id ? ' · документ сделки' : ''}
                    {o.reminder_days ? ` · напомнить за ${o.reminder_days} дн.` : ''}
                  </p>
                </div>
                <div className="text-right shrink-0">
                  <p className="text-sm tabular-nums">{money(o.amount)}</p>
                  <p className="text-xs text-gray-500">
                    {o.due_date ? new Date(o.due_date + 'T00:00:00').toLocaleDateString('ru-RU') : 'без срока'}
                  </p>
                </div>
              </a>
            ))}
          </div>
        )}
      </div>

      <div>
        <h3 className="font-semibold mb-2">Документы сделки ({documents.length})</h3>
        {documents.length === 0 ? (
          <p className="text-sm text-gray-500">К сделке не приложено ни одного документа.</p>
        ) : (
          <div className="grid gap-2">
            {documents.map((doc) => (
              <div key={doc.document_id} className="flex items-center justify-between gap-3 p-2 border rounded-lg">
                <div className="min-w-0">
                  <p className="text-sm font-medium truncate">{orDash(doc.title)}</p>
                  <p className="text-xs text-gray-500">
                    {orDash(doc.document_type)} · {orDash(doc.lifecycle_state)}
                  </p>
                </div>
                <button
                  onClick={() => downloadSource(doc.document_id, doc.title)}
                  disabled={busyDoc === doc.document_id}
                  className="px-3 py-1.5 text-xs rounded-lg border hover:bg-gray-50 disabled:opacity-50 shrink-0"
                >
                  {busyDoc === doc.document_id ? '…' : 'Исходник'}
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )

  const partiesTab = (
    <div>
      <h3 className="font-semibold mb-3">Участники сделки</h3>
      {parties.length === 0 ? (
        <p className="text-sm text-gray-500">Участники не записаны.</p>
      ) : (
        <table className="w-full text-sm">
          <thead className="bg-gray-50 text-left text-xs uppercase text-gray-500">
            <tr>
              <th className="px-3 py-2">Роль</th>
              <th className="px-3 py-2">Имя</th>
              <th className="px-3 py-2">ИНН</th>
              <th className="px-3 py-2">Доля</th>
            </tr>
          </thead>
          <tbody>
            {parties.map((p, i) => (
              <tr key={i} className="border-t">
                <td className="px-3 py-2">{ROLE_LABELS[p.role] || p.role}</td>
                <td className="px-3 py-2 font-medium">{orDash(p.name)}</td>
                <td className="px-3 py-2 font-mono text-xs">{orDash(p.client_inn || p.counterparty_inn)}</td>
                <td className="px-3 py-2">{p.share_percentage ? `${p.share_percentage}%` : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )

  const documentsTab = (
    <div className="space-y-3">
      <h3 className="font-semibold mb-1">Документы сделки</h3>
      {documents.length > 0 && (
        <div className="grid gap-2">
          {documents.map((doc) => (
            <div key={doc.document_id} className="flex items-center justify-between gap-3 p-3 rounded-lg border bg-white">
              <div className="min-w-0">
                <p className="text-sm font-medium truncate">{orDash(doc.title)}</p>
                <p className="text-xs text-gray-500">
                  {orDash(doc.document_type)} · {orDash(doc.lifecycle_state)}
                </p>
              </div>
              <button
                onClick={() => downloadSource(doc.document_id, doc.title)}
                disabled={busyDoc === doc.document_id}
                className="px-3 py-1.5 text-xs rounded-lg border hover:bg-gray-50 disabled:opacity-50 shrink-0"
              >
                {busyDoc === doc.document_id ? '…' : 'Исходник'}
              </button>
            </div>
          ))}
        </div>
      )}

      <h3 className="font-semibold mt-4 mb-1">Требования к пакету</h3>
      {Array.isArray(requirements) && requirements.length > 0 ? (
        <div className="grid gap-2">
          {requirements.map((req: any) => (
            <div
              key={req.package_id}
              className={`flex items-center justify-between p-3 rounded-lg border ${
                req.status === 'verified' ? 'bg-green-50 border-green-200' : 'bg-white border-gray-200'
              }`}
            >
              <div className="flex items-center gap-3">
                <span
                  className={`w-2 h-2 rounded-full ${
                    req.status === 'verified' ? 'bg-green-500' : req.status === 'requested' ? 'bg-amber-400' : 'bg-gray-300'
                  }`}
                />
                <div>
                  <p className="text-sm font-medium">{req.label}</p>
                  <p className="text-xs text-gray-500">{req.document_role || req.document_type}</p>
                </div>
              </div>
              <span
                className={`text-xs px-2 py-0.5 rounded-full ${
                  req.status === 'verified' ? 'bg-green-100 text-green-700' : 'bg-amber-50 text-amber-600'
                }`}
              >
                {req.status === 'verified' ? '✓ Получен' : req.status === 'requested' ? '⏳ Ожидается' : req.status}
              </span>
            </div>
          ))}
        </div>
      ) : (
        <p className="text-sm text-gray-500">Требования не загружены.</p>
      )}

      <div className="flex gap-2 mt-4">
        <a
          href={`/imports/documents?deal_id=${id}`}
          className="px-4 py-2 bg-blue-600 text-white rounded-lg text-sm font-medium hover:bg-blue-700 inline-block"
        >
          + Загрузить документ
        </a>
      </div>
    </div>
  )

  const renderTabContent = () => {
    switch (activeTab) {
      case 'Обзор':
        return overviewTab
      case 'Участники':
        return partiesTab
      case 'Документы':
        return documentsTab
      case 'Таймлайн':
        return (
          <div>
            <h3 className="font-semibold mb-3">Таймлайн</h3>
            {timeline && Array.isArray(timeline) && timeline.length > 0 ? (
              timeline.slice(0, 20).map((event: any) => (
                <div key={event.event_id || event.id} className="flex gap-3 py-2 border-l-2 border-blue-300 pl-3 ml-2">
                  <div>
                    <p className="text-sm font-medium">{event.title || event.event_type}</p>
                    <p className="text-xs text-gray-500">
                      {event.created_at ? new Date(event.created_at).toLocaleString('ru-RU') : ''}
                    </p>
                    {event.description && <p className="text-xs text-gray-400 mt-0.5">{event.description}</p>}
                  </div>
                </div>
              ))
            ) : (
              <p className="text-sm text-gray-500">Событий пока нет</p>
            )}
          </div>
        )
      case 'Условия':
        return d ? (
          <div className="grid grid-cols-2 gap-3">
            {card('Цена сделки', money(d?.price ?? (d as any)?.transaction_price))}
            {card('Задаток', money((d as any)?.deposit_amount))}
            {card('Стадия', orDash(d?.deal_stage))}
            {card('Номер', orDash(d?.deal_number))}
          </div>
        ) : (
          <p className="text-sm text-gray-500">Сделка не загружена</p>
        )
      default:
        return <p className="text-sm text-gray-500">Вкладка в разработке</p>
    }
  }

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 overflow-auto">
        <DealHeader
          deal={
            (d
              ? {
                  id: d.id || id,
                  title: d.title || d.deal_number || 'Сделка #' + String(id).slice(0, 8),
                  type: d.deal_type || '—',
                  stage: d.deal_stage || '—',
                  status: 'active',
                }
              : { id, title: 'Сделка #' + String(id).slice(0, 8), type: '—', stage: '—', status: 'active' }) as any
          }
        />

        <div className="flex gap-1 px-4 py-2 border-b overflow-x-auto">
          {TABS.map((tab) => (
            <button
              key={tab}
              onClick={() => setActiveTab(tab)}
              className={`px-3 py-1.5 text-sm rounded-md whitespace-nowrap transition-colors ${
                activeTab === tab ? 'bg-blue-50 text-blue-700 font-medium' : 'text-gray-600 hover:bg-gray-100'
              }`}
            >
              {tab}
            </button>
          ))}
        </div>

        <div className="grid grid-cols-3 gap-4 p-4">
          <div className="col-span-2 space-y-4">
            <div className="p-4 bg-white rounded-xl border">{renderTabContent()}</div>
          </div>
          <div className="col-span-1">
            <CopilotDrawer dealId={id} />
          </div>
        </div>
      </main>
    </div>
  )
}
