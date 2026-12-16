'use client'
import React from 'react'
import { useParams } from 'next/navigation'
import { useRouter } from 'next/navigation'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import Link from 'next/link'
import {
  getProperty,
  updateProperty,
  deleteProperty,
} from '@/lib/api'
import type { PropertyResponse, PropertyUpdateRequest } from '@/types/api'
import { Sidebar } from '@/components/layout/sidebar'
import { toast } from '@/components/ui/toast'
import { date, label, money, num } from '@/lib/i18n'
import { PROPERTY_ATTRIBUTES, PROPERTY_STATUS, PROPERTY_TYPE } from '@/lib/i18n/codes'

export default function PropertyDetailPage() {
  const params = useParams()
  const router = useRouter()
  const id = params.id as string
  const queryClient = useQueryClient()

  const [editing, setEditing] = React.useState(false)

  const { data: property, isLoading, error } = useQuery<PropertyResponse>({
    queryKey: ['property', id],
    queryFn: () => getProperty(id),
    enabled: !!id,
  })

  const updateMutation = useMutation({
    mutationFn: (body: PropertyUpdateRequest) => updateProperty(id, body),
    onSuccess: (res) => {
      queryClient.setQueryData<PropertyResponse>(['property', id], res)
      queryClient.invalidateQueries({ queryKey: ['properties'] })
      setEditing(false)
      toast.success('Объект обновлён')
    },
    onError: (err) => {
      toast.error(
        err instanceof Error ? err.message : 'Не удалось обновить объект'
      )
    },
  })

  if (isLoading) {
    return <LoadingPage />
  }
  if (!property) {
    return <NotFoundPage message="Объект не найден" />
  }
  if (error) {
    toast.error(error instanceof Error ? error.message : 'Ошибка загрузки')
  }

  const handleDelete = async () => {
    if (!window.confirm('Удалить объект?')) return
    try {
      await deleteProperty(id)
      toast.success('Объект удалён')
      router.push('/properties')
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Не удалось удалить')
    }
  }

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <Header property={property} router={router} />
        <Card property={property} />
        {editing && (
          <EditForm
            property={property}
            updateMutation={updateMutation}
            setEditing={setEditing}
          />
        )}
      </main>
    </div>
  )
}

function Header({
  property,
  router,
}: {
  property: PropertyResponse
  router: any
}) {
  return (
    <div className="flex items-center justify-between mb-6">
      <div>
        <Link href="/properties" className="text-sm text-brand-600 hover:underline">
          ← Объекты
        </Link>
        <h1 className="text-2xl font-bold mt-2">Объект недвижимости</h1>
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

function Card({ property }: { property: PropertyResponse }) {
  return (
    <div className="bg-white rounded-xl border p-6">
      <dl className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="col-span-2">
          <dt className="text-xs font-semibold text-muted-foreground">Адрес</dt>
          <dd className="text-lg font-medium">
            {property.address_raw || '—'}
          </dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Тип</dt>
          <dd>{label(PROPERTY_TYPE, property.property_type)}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Статус</dt>
          <dd>{label(PROPERTY_STATUS, property.status)}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Кадастровый номер</dt>
          <dd>{property.cadastral_number || '—'}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Общая площадь</dt>
          <dd>
            {property.total_area != null ? `${property.total_area} м²` : '—'}
          </dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Жилая площадь</dt>
          <dd>
            {property.area_living != null ? `${property.area_living} м²` : '—'}
          </dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Этаж</dt>
          <dd>{property.floor != null ? property.floor : '—'}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Всего этажей</dt>
          <dd>{property.floors_total != null ? property.floors_total : '—'}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Создал</dt>
          <dd>{property.created_by || '—'}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold text-muted-foreground">Создан</dt>
          <dd>{property.created_at || '—'}</dd>
        </div>
      </dl>

      {/* Характеристики из документов: кадастровая стоимость, обременения,
          реквизиты права, для транспорта — VIN и ПТС. */}
      {Object.keys(property.attributes || {}).length > 0 && (
        <div className="mt-6 pt-5 border-t">
          <h3 className="text-sm font-semibold mb-3">Характеристики из документов</h3>
          <dl className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {Object.entries(property.attributes as Record<string, unknown>).map(([key, value]) => {
              const meta = PROPERTY_ATTRIBUTES[key]
              const shown =
                meta?.kind === 'money' ? money(Number(value))
                : meta?.kind === 'date' ? date(String(value))
                : meta?.kind === 'number' ? num(Number(value))
                : Array.isArray(value) ? value.map(String).join('; ')
                : String(value ?? '—')
              return (
                <div key={key}>
                  <dt className="text-xs font-semibold text-muted-foreground">
                    {meta?.label ?? key}
                    {!meta && <span className="ml-1 font-normal">(нет описания)</span>}
                  </dt>
                  <dd className={meta?.kind === 'code' ? 'font-mono text-xs' : ''}>{shown}</dd>
                </div>
              )
            })}
          </dl>
        </div>
      )}
    </div>
  )
}

function EditForm({
  property,
  updateMutation,
  setEditing,
}: {
  property: PropertyResponse
  updateMutation: any
  setEditing: (v: boolean) => void
}) {
  const [formValues, setFormValues] = React.useState<PropertyUpdateRequest>({
    status: property.status || '',
    address_raw: property.address_raw || '',
    total_area: undefined,
  })

  return (
    <div className="mt-6 bg-white rounded-xl border p-6">
      <h2 className="text-lg font-bold mb-4">Редактировать объект</h2>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          const fd = new FormData(e.currentTarget)
          setFormValues({
            status: (fd.get('status') as string) || undefined,
            address_raw: (fd.get('address_raw') as string) || undefined,
            total_area:
              (fd.get('total_area') as string) !== ''
                ? Number(fd.get('total_area'))
                : undefined,
          })
          updateMutation.mutate(formValues)
        }}
        className="space-y-3"
      >
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div>
            <label className="block text-sm font-medium mb-1">Статус</label>
            <input
              name="status"
              defaultValue={property.status || ''}
              className="w-full px-3 py-2 border rounded-lg"
            />
          </div>
          <div>
            <label className="block text-sm font-medium mb-1">Адрес</label>
            <input
              name="address_raw"
              defaultValue={property.address_raw || ''}
              className="w-full px-3 py-2 border rounded-lg"
            />
          </div>
          <div>
            <label className="block text-sm font-medium mb-1">
              Общая площадь (м²)
            </label>
            <input
              name="total_area"
              type="number"
              step="0.01"
              defaultValue={
                property.total_area != null
                  ? String(property.total_area)
                  : ''
              }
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
