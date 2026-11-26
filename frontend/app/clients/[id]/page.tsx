'use client'
import React from 'react'
import { useParams } from 'next/navigation'
import { useRouter } from 'next/navigation'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import Link from 'next/link'
import {
  getClient,
  updateClient,
  deleteClient,
} from '@/lib/api'
import type { ClientResponse, ClientUpdateRequest } from '@/types/api'
import { Sidebar } from '@/components/layout/sidebar'
import { toast } from '@/components/ui/toast'

export default function ClientDetailPage() {
  const params = useParams()
  const router = useRouter()
  const id = params.id as string
  const queryClient = useQueryClient()

  const [editing, setEditing] = useEditingState(false)
  const [formValues, setFormValues] = useFormValues<ClientUpdateRequest>({
    phone: '',
    email: '',
    status: '',
    notes: '',
  })

  const { data: client, isLoading, error } = useQuery<ClientResponse>({
    queryKey: ['client', id],
    queryFn: () => getClient(id),
    enabled: !!id,
  })

  const updateMutation = useMutation({
    mutationFn: (body: ClientUpdateRequest) => updateClient(id, body),
    onSuccess: (res) => {
      queryClient.setQueryData<ClientResponse>(['client', id], res)
      queryClient.invalidateQueries({ queryKey: ['clients'] })
      setEditing(false)
      toast.success('Клиент обновлён')
    },
    onError: (err) => {
      toast.error(
        err instanceof Error ? err.message : 'Не удалось обновить клиента'
      )
    },
  })

  if (isLoading) {
    return <LoadingPage />
  }
  if (!client) {
    return <NotFoundPage message="Клиент не найден" />
  }
  if (error) {
    toast.error(error instanceof Error ? error.message : 'Ошибка загрузки')
  }

  const handleDelete = async () => {
    if (!window.confirm('Удалить клиента?')) return
    try {
      await deleteClient(id)
      toast.success('Клиент удалён')
      router.push('/clients')
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Не удалось удалить')
    }
  }

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <Header client={client} router={router} />
        <Card client={client} />
        {editing && (
          <EditForm
            client={client}
            formValues={formValues}
            setFormValues={setFormValues}
            updateMutation={updateMutation}
            setEditing={setEditing}
          />
        )}
      </main>
    </div>
  )
}

function useEditingState(initial: boolean) {
  const [editing, setEditing] = React.useState(initial)
  return [editing, setEditing] as const
}

function useFormValues<T>(initial: T) {
  const [values, setValues] = React.useState<T>(initial)
  return [values, setValues] as const
}

function Header({ client, router }: { client: ClientResponse; router: any }) {
  return (
    <div className="flex items-center justify-between mb-6">
      <div>
        <Link href="/clients" className="text-sm text-brand-600 hover:underline">
          ← Клиенты
        </Link>
        <h1 className="text-2xl font-bold mt-2">{client.full_name}</h1>
      </div>
      <div className="flex gap-2">
        <button className="px-3 py-1 border rounded text-sm hover:bg-gray-50">
          Редактировать
        </button>
        <button className="px-3 py-1 text-red-600 border border-red-100 rounded text-sm hover:bg-red-50">
          Удалить
        </button>
      </div>
    </div>
  )
}

function Card({ client }: { client: ClientResponse }) {
  return (
    <div className="bg-white rounded-xl border p-6">
      <dl className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="col-span-2">
          <dt className="text-xs font-semibold text-muted-foreground">Имя</dt>
          <dd className="text-lg font-medium">{client.full_name}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Телефон</dt>
          <dd>{client.phone || '—'}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Email</dt>
          <dd>{client.email || '—'}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Статус</dt>
          <dd>{client.status || '—'}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Источник</dt>
          <dd>{client.source || '—'}</dd>
        </div>
        <div className="col-span-2">
          <dt className="text-xs font-semibold text-muted-foreground">Примечания</dt>
          <dd>{client.notes || '—'}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Создал</dt>
          <dd>{client.created_by || '—'}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Создан</dt>
          <dd>{client.created_at || '—'}</dd>
        </div>
      </dl>
    </div>
  )
}

function EditForm({
  client,
  formValues,
  setFormValues,
  updateMutation,
  setEditing,
}: {
  client: ClientResponse
  formValues: ClientUpdateRequest
  setFormValues: (v: ClientUpdateRequest) => void
  updateMutation: any
  setEditing: (v: boolean) => void
}) {
  return (
    <div className="mt-6 bg-white rounded-xl border p-6">
      <h2 className="text-lg font-bold mb-4">Редактировать клиента</h2>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          const fd = new FormData(e.currentTarget)
          setFormValues({
            phone: (fd.get('phone') as string) || undefined,
            email: (fd.get('email') as string) || undefined,
            status: (fd.get('status') as string) || undefined,
            notes: (fd.get('notes') as string) || undefined,
          })
          updateMutation.mutate(formValues)
        }}
        className="space-y-3"
      >
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div>
            <label className="block text-sm font-medium mb-1">Телефон</label>
            <input
              name="phone"
              defaultValue={client.phone || ''}
              className="w-full px-3 py-2 border rounded-lg"
            />
          </div>
          <div>
            <label className="block text-sm font-medium mb-1">Email</label>
            <input
              name="email"
              type="email"
              defaultValue={client.email || ''}
              className="w-full px-3 py-2 border rounded-lg"
            />
          </div>
          <div>
            <label className="block text-sm font-medium mb-1">Статус</label>
            <input
              name="status"
              defaultValue={client.status || ''}
              className="w-full px-3 py-2 border rounded-lg"
            />
          </div>
          <div>
            <label className="block text-sm font-medium mb-1">Примечания</label>
            <textarea
              name="notes"
              defaultValue={client.notes || ''}
              className="w-full px-3 py-2 border rounded-lg"
            />
          </div>
        </div>
        <div className="flex items-center gap-3 pt-4">
          <button
            type="submit"
            disabled={updateMutation.isPending}
            className="px-4 py-2 bg-brand-600 text-white rounded-lg hover:bg-brand-700 disabled:opacity-50"
          >
            {updateMutation.isPending ? 'Сохранение…' : 'Сохранить'}
          </button>
          <button
            type="button"
            onClick={() => setEditing(false)}
            className="px-4 py-2 border rounded-lg text-sm hover:bg-gray-100"
          >
            Отмена
          </button>
        </div>
      </form>
    </div>
  )
}

function LoadingPage() {
  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6">Загрузка…</main>
    </div>
  )
}

function NotFoundPage({ message }: { message: string }) {
  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6">{message}</main>
    </div>
  )
}
