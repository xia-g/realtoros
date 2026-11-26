'use client'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { useRouter } from 'next/navigation'
import Link from 'next/link'
import { createClient } from '@/lib/api'
import type { ClientResponse } from '@/types/api'
import { clientCreateSchema } from '@/schemas/clients'
import { z } from 'zod'
import { Sidebar } from '@/components/layout/sidebar'
import { toast } from '@/components/ui/toast'

export default function NewClientPage() {
  const router = useRouter()

  const form = useForm<z.infer<typeof clientCreateSchema>>({
    resolver: zodResolver(clientCreateSchema),
    defaultValues: { first_name: '', last_name: '', phone: '', email: '' },
  })

  const onSubmit = async (values: z.infer<typeof clientCreateSchema>) => {
    try {
      const res: ClientResponse = await createClient({
        first_name: values.first_name,
        last_name: values.last_name,
        phone: values.phone,
        email: values.email || null,
      })
      toast.success(`Клиент ${res.full_name} создан`)
      router.push(`/clients/${res.id}`)
    } catch (err: unknown) {
      if (err instanceof Error && 'status' in err) {
        toast.error(
          err.status === 403
            ? 'Нет доступа к созданию клиентов'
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
          <Link href="/clients" className="text-sm text-brand-600 hover:underline">
            ← Назад к клиентам
          </Link>
          <h1 className="text-2xl font-bold mt-2">Новый клиент</h1>
        </div>

        <form onSubmit={form.handleSubmit(onSubmit)} className="max-w-2xl space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block text-sm font-medium mb-1">Имя</label>
              <input
                {...form.register('first_name')}
                className="w-full px-3 py-2 border rounded-lg"
                required
              />
              {form.formState.errors.first_name && (
                <p className="text-xs text-red-600">
                  {form.formState.errors.first_name.message}
                </p>
              )}
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">Фамилия</label>
              <input
                {...form.register('last_name')}
                className="w-full px-3 py-2 border rounded-lg"
                required
              />
              {form.formState.errors.last_name && (
                <p className="text-xs text-red-600">
                  {form.formState.errors.last_name.message}
                </p>
              )}
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">Телефон</label>
              <input
                {...form.register('phone')}
                className="w-full px-3 py-2 border rounded-lg"
                required
              />
              {form.formState.errors.phone && (
                <p className="text-xs text-red-600">
                  {form.formState.errors.phone.message}
                </p>
              )}
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">Email</label>
              <input
                {...form.register('email')}
                type="email"
                className="w-full px-3 py-2 border rounded-lg"
              />
              {form.formState.errors.email && (
                <p className="text-xs text-red-600">
                  {form.formState.errors.email.message}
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
              {form.formState.isSubmitting ? 'Создание…' : 'Создать клиента'}
            </button>
            <Link
              href="/clients"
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
