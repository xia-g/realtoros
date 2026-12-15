'use client'
import { useQuery } from '@tanstack/react-query'
import Link from 'next/link'
import { api, endpoints } from '@lib/api-client'
import { Sidebar } from '@/components/layout/sidebar'
import { RU, label } from '@/lib/i18n'
import { DEAL_STAGE, PROPERTY_TYPE } from '@/lib/i18n/codes'

export default function DealsPage() {
  const { data } = useQuery({
    queryKey: ['deals'],
    queryFn: () => api.get(endpoints.deals),
  })

  const deals = Array.isArray(data) ? data : (data as any)?.items || []

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <div className="flex items-center justify-between mb-6">
          <h1 className="text-2xl font-bold">{RU.deals.title}</h1>
          <Link href="/deals/new" className="px-4 py-2 bg-brand-600 text-white rounded-lg text-sm">
            {RU.deals.newDeal}
          </Link>
        </div>
        <div className="bg-white rounded-xl border">
          <table className="w-full text-sm">
            <thead className="border-b bg-gray-50">
              <tr>
                <th className="text-left p-3 font-medium">{RU.deals.number}</th>
                <th className="text-left p-3 font-medium">{RU.common.type}</th>
                <th className="text-left p-3 font-medium">{RU.common.stage}</th>
                <th className="text-left p-3 font-medium">{RU.common.status}</th>
                <th className="text-left p-3 font-medium">{RU.deals.client}</th>
              </tr>
            </thead>
            <tbody>
              {deals.length === 0 && (
                <tr>
                  <td className="p-3 text-muted-foreground" colSpan={5}>
                    {RU.deals.empty}
                  </td>
                </tr>
              )}
              {deals.map((deal: any) => (
                <tr key={deal.id} className="border-b hover:bg-gray-50">
                  <td className="p-3">
                    <Link href={'/deals/' + deal.id} className="text-brand-600 hover:underline font-medium">
                      {deal.deal_number || deal.id?.slice(0, 8) || RU.common.none}
                    </Link>
                  </td>
                  <td className="p-3" title={deal.deal_type || undefined}>
                    {deal.deal_type ? label(PROPERTY_TYPE, deal.deal_type) : RU.common.none}
                  </td>
                  <td className="p-3" title={deal.deal_stage || deal.lifecycle_stage || deal.status || undefined}>
                    {label(DEAL_STAGE, deal.deal_stage || deal.lifecycle_stage || deal.status)}
                  </td>
                  <td className="p-3" title={deal.status || undefined}>
                    {deal.status ? label(DEAL_STAGE, deal.status) : RU.common.none}
                  </td>
                  <td className="p-3">{deal.client_name || deal.title || RU.common.none}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </main>
    </div>
  )
}
