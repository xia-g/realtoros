'use client'
import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import Link from 'next/link'
import {
  listProperties,
  createProperty,
  deleteProperty,
} from '@/lib/api'
import type { PropertyResponse } from '@/types/api'
import { Sidebar } from '@/components/layout/sidebar'
import { toast } from '@/components/ui/toast'
import { RU, label } from '@/lib/i18n'
import { PROPERTY_STATUS, PROPERTY_TYPE } from '@/lib/i18n/codes'

export default function PropertiesPage() {
  const router = useRouter()
  const [orgId, setOrgId] = useState<string | undefined>(undefined)
  const queryClient = useQueryClient()

  const { data: properties, isLoading, error } = useQuery<PropertyResponse[]>({
    queryKey: ['properties', orgId],
    queryFn: () => listProperties(),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteProperty(id),
    onMutate: (id) => {
      const previous = queryClient.getQueryData<PropertyResponse[]>([
        'properties',
        orgId,
      ])
      queryClient.setQueryData<PropertyResponse[]>(['properties', orgId], (old) =>
        old ? old.filter((p) => p.id !== id) : old
      )
      return { previous }
    },
    onError: (err, id, context) => {
      queryClient.setQueryData<PropertyResponse[]>(
        ['properties', orgId],
        context?.previous
      )
      toast.error(
        err instanceof Error ? err.message : 'Не удалось удалить объект'
      )
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['properties', orgId] })
      toast.success('Объект удалён')
    },
  })

  if (isLoading) {
    return (
      <div className="flex h-screen">
        <Sidebar />
        <main className="flex-1 p-6">Загрузка…</main>
      </div>
    )
  }

  if (error) {
    toast.error(error instanceof Error ? error.message : 'Ошибка загрузки')
  }

  const items = (properties ?? []).slice()

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <div className="flex items-center justify-between mb-6">
          <div>
            <h1 className="text-2xl font-bold">Объекты недвижимости</h1>
            <p className="text-sm text-muted-foreground">
              Управление объектами агентства
            </p>
          </div>
          <div className="flex items-center gap-2">
            <select
              value={orgId ?? ''}
              onChange={(e) => setOrgId(e.target.value || undefined)}
              className="border px-2 py-1 rounded text-sm"
            >
              <option value="">Организация (любая)</option>
              <option value="org-a">Организация А</option>
              <option value="org-b">Организация Б</option>
            </select>
            <Link
              href="/properties/new"
              className="px-4 py-2 bg-brand-600 text-white rounded-lg text-sm hover:bg-brand-700"
            >
              Новый объект
            </Link>
          </div>
        </div>

        <div className="bg-white rounded-xl border">
          <table className="w-full text-sm">
            <thead className="border-b bg-gray-50">
              <tr>
                <th className="text-left p-3 font-medium">Адрес</th>
                <th className="text-left p-3 font-medium">Тип</th>
                <th className="text-left p-3 font-medium">Статус</th>
                <th className="text-right p-3 font-medium">Площадь</th>
                <th className="text-left p-3 font-medium">Действия</th>
              </tr>
            </thead>
            <tbody>
              {items.length === 0 ? (
                <tr>
                  <td colSpan={5} className="p-4 text-center text-muted-foreground">
                    Объектов не найдено
                  </td>
                </tr>
              ) : (
                items.map((p) => (
                  <tr key={p.id} className="border-b hover:bg-gray-50">
                    <td className="p-3">
                      <Link
                        href={`/properties/${p.id}`}
                        className="text-brand-600 hover:underline font-medium"
                      >
                        {p.address_raw || '—'}
                      </Link>
                    </td>
                    <td className="p-3" title={p.property_type || undefined}>
                      {p.property_type ? label(PROPERTY_TYPE, p.property_type) : RU.common.none}
                    </td>
                    <td className="p-3" title={p.status || undefined}>
                      {label(PROPERTY_STATUS, p.status)}
                    </td>
                    <td className="text-right p-3">
                      {p.total_area != null ? `${p.total_area} м²` : '—'}
                    </td>
                    <td className="p-3">
                      <button
                        onClick={() => deleteMutation.mutate(p.id)}
                        disabled={deleteMutation.isPending}
                        className="text-xs text-red-600 hover:underline"
                      >
                        Удалить
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </main>
    </div>
  )
}
