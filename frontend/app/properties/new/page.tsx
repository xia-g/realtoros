'use client'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { useRouter } from 'next/navigation'
import Link from 'next/link'
import { createProperty } from '@/lib/api'
import type { PropertyCreateRequest, PropertyResponse } from '@/types/api'
import { propertyCreateSchema } from '@/schemas/properties'
import { z } from 'zod'
import { Sidebar } from '@/components/layout/sidebar'
import { toast } from '@/components/ui/toast'
import { label } from '@/lib/i18n'
import { PROPERTY_STATUS } from '@/lib/i18n/codes'

export default function NewPropertyPage() {
  const router = useRouter()

  const form = useForm<z.infer<typeof propertyCreateSchema>>({
    resolver: zodResolver(propertyCreateSchema),
    defaultValues: {
      property_type: '',
      status: '',
      cadastral_number: '',
      address_raw: '',
      total_area: undefined,
      area_living: undefined,
      floor: undefined,
      floors_total: undefined,
    },
  })

  const onSubmit = async (values: z.infer<typeof propertyCreateSchema>) => {
    try {
      const body: PropertyCreateRequest = {
        property_type: values.property_type,
        status: values.status,
        cadastral_number: values.cadastral_number || null,
        address_raw: values.address_raw || null,
        total_area: values.total_area,
        area_living: values.area_living,
        floor: values.floor,
        floors_total: values.floors_total,
      }
      const res: PropertyResponse = await createProperty(body)
      toast.success(`Объект ${res.id} создан`)
      router.push(`/properties/${res.id}`)
    } catch (err: unknown) {
      if (err instanceof Error && 'status' in err) {
        toast.error(
          err.status === 403
            ? 'Нет доступа к созданию объектов'
            : `Ошибка (${err.status})`
        )
      } else {
        toast.error(err instanceof Error ? err.message : 'Ошибка создания')
      }
    }
  }

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <div className="mb-6">
          <Link href="/properties" className="text-sm text-brand-600 hover:underline">
            ← Назад к объектам
          </Link>
          <h1 className="text-2xl font-bold mt-2">Новый объект недвижимости</h1>
        </div>

        <form onSubmit={form.handleSubmit(onSubmit)} className="max-w-2xl space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block text-sm font-medium mb-1">Тип объекта</label>
              <input
                {...form.register('property_type')}
                placeholder="Например, Квартира"
                className="w-full px-3 py-2 border rounded-lg"
                required
              />
              {form.formState.errors.property_type && (
                <p className="text-xs text-red-600">
                  {form.formState.errors.property_type.message}
                </p>
              )}
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">Статус</label>
              <input
                {...form.register('status')}
                placeholder={`Например: ${label(PROPERTY_STATUS, 'ACTIVE')}`}
                className="w-full px-3 py-2 border rounded-lg"
                required
              />
              {form.formState.errors.status && (
                <p className="text-xs text-red-600">
                  {form.formState.errors.status.message}
                </p>
              )}
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">Кадастровый номер</label>
              <input
                {...form.register('cadastral_number')}
                placeholder="77:01:0001001:1234"
                className="w-full px-3 py-2 border rounded-lg"
              />
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">Адрес</label>
              <input
                {...form.register('address_raw')}
                placeholder="г. Москва, ул. Примерная, д. 1"
                className="w-full px-3 py-2 border rounded-lg"
              />
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">Общая площадь (м²)</label>
              <input
                {...form.register('total_area')}
                type="number"
                step="0.01"
                className="w-full px-3 py-2 border rounded-lg"
              />
              {form.formState.errors.total_area && (
                <p className="text-xs text-red-600">
                  {form.formState.errors.total_area.message}
                </p>
              )}
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">Жилая площадь (м²)</label>
              <input
                {...form.register('area_living')}
                type="number"
                step="0.01"
                className="w-full px-3 py-2 border rounded-lg"
              />
              {form.formState.errors.area_living && (
                <p className="text-xs text-red-600">
                  {form.formState.errors.area_living.message}
                </p>
              )}
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">Этаж</label>
              <input
                {...form.register('floor')}
                type="number"
                className="w-full px-3 py-2 border rounded-lg"
              />
              {form.formState.errors.floor && (
                <p className="text-xs text-red-600">
                  {form.formState.errors.floor.message}
                </p>
              )}
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">Всего этажей</label>
              <input
                {...form.register('floors_total')}
                type="number"
                className="w-full px-3 py-2 border rounded-lg"
              />
              {form.formState.errors.floors_total && (
                <p className="text-xs text-red-600">
                  {form.formState.errors.floors_total.message}
                </p>
              )}
            </div>
          </div>

          <div className="flex items-center gap-3">
            <button
              type="submit"
              className="px-4 py-2 bg-brand-600 text-white rounded-lg hover:bg-brand-700 disabled:opacity-50"
              disabled={form.formState.isSubmitting}
            >
              {form.formState.isSubmitting ? 'Создание…' : 'Создать объект'}
            </button>
            <Link
              href="/properties"
              className="px-4 py-2 border rounded-lg text-sm hover:bg-gray-100"
            >
              Отмена
            </Link>
          </div>
        </form>
      </main>
    </div>
  )
}
