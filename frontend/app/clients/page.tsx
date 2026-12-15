'use client'
import React from 'react'
import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import Link from 'next/link'
import {
  listClients,
  createClient,
  deleteClient,
} from '@/lib/api'
import type { ClientResponse } from '@/types/api'
import { useAuthStore } from '@/store/auth'
import { Sidebar } from '@/components/layout/sidebar'
import { RU } from '@/lib/i18n'
import { toast } from '@/components/ui/toast'

export default function ClientsPage() {
  const store = useAuthStore()
  const isAuthenticated = store.isAuthenticated
  const logout = store.logout
  const router = useRouter()
  const [orgId, setOrgId] = useState<string | undefined>(undefined)
  const queryClient = useQueryClient()
  // Auth state only exists in the browser; redirecting during the server
  // render would touch `location` and throw.
  const [mounted, setMounted] = useState(false)
  useEffect(() => setMounted(true), [])
  useEffect(() => {
    if (mounted && !isAuthenticated) router.push('/login')
  }, [mounted, isAuthenticated, router])

  const { data: clients, isLoading, error } = useQuery<ClientResponse[]>({
    queryKey: ['clients', orgId],
    queryFn: () => listClients(),
    enabled: mounted && isAuthenticated,
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteClient(id),
    onMutate: (id) => {
      const previous = queryClient.getQueryData<ClientResponse[]>([
        'clients',
        orgId,
      ])
      queryClient.setQueryData<ClientResponse[]>(['clients', orgId], (old) =>
        old ? old.filter((c) => c.id !== id) : old
      )
      return { previous }
    },
    onError: (err, id, context) => {
      queryClient.setQueryData<ClientResponse[]>(
        ['clients', orgId],
        context?.previous
      )
      toast.error(
        err instanceof Error ? err.message : 'Не удалось удалить клиента'
      )
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['clients', orgId] })
      toast.success('Клиент удалён')
    },
  })

  if (!mounted || !isAuthenticated) return null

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

  const items = (clients ?? []).slice()

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <div className="flex items-center justify-between mb-6">
          <div>
            <h1 className="text-2xl font-bold">Клиенты</h1>
            <p className="text-sm text-muted-foreground">
              Управление клиентами агентства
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
              href="/clients/new"
              className="px-4 py-2 bg-brand-600 text-white rounded-lg text-sm hover:bg-brand-700"
            >
              Новый клиент
            </Link>
          </div>
        </div>

        <div className="bg-white rounded-xl border">
          <table className="w-full text-sm">
            <thead className="border-b bg-gray-50">
              <tr>
                <th className="text-left p-3 font-medium text-slate-700">Имя</th>
                <th className="text-left p-3 font-medium text-slate-700">Телефон</th>
                <th className="text-left p-3 font-medium text-slate-700">{RU.clients.email}</th>
                <th className="text-left p-3 font-medium text-slate-700">Статус</th>
                <th className="text-left p-3 font-medium text-slate-700">Действия</th>
              </tr>
            </thead>
            <tbody>
              {items.length === 0 ? (
                <tr>
                  <td colSpan={5} className="p-4 text-center text-muted-foreground">
                    Клиентов не найдено
                  </td>
                </tr>
              ) : (
                items.map((c) => (
                  <tr key={c.id} className="border-b hover:bg-gray-50">
                    <td className="p-3">
                      <Link
                        href={`/clients/${c.id}`}
                        className="text-brand-600 hover:underline font-medium"
                      >
                        {c.full_name || '—'}
                      </Link>
                    </td>
                    <td className="p-3">{c.phone || '—'}</td>
                    <td className="p-3">{c.email || '—'}</td>
                    <td className="p-3">{c.status || '—'}</td>
                    <td className="p-3">
                      <button
                        onClick={() => deleteMutation.mutate(c.id)}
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
