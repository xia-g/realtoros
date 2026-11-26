'use client'
import Link from 'next/link'
import { Sidebar } from '@/components/layout/sidebar'

export default function DashboardPage() {
  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <h1 className="text-2xl font-bold mb-6">Дашборд</h1>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <a
            href="/clients"
            className="p-6 bg-white rounded-xl border flex flex-col gap-2 hover:bg-brand-50 transition"
          >
            <div className="text-brand-600 font-semibold">Клиенты</div>
            <div className="text-sm text-muted-foreground">Список клиентов, создание и редактирование</div>
          </a>
          <a
            href="/properties"
            className="p-6 bg-white rounded-xl border flex flex-col gap-2 hover:bg-brand-50 transition"
          >
            <div className="text-brand-600 font-semibold">Объекты недвижимости</div>
            <div className="text-sm text-muted-foreground">Список объектов, создание и редактирование</div>
          </a>
          <a
            href="/login"
            className="p-6 bg-white rounded-xl border flex flex-col gap-2 hover:bg-brand-50 transition"
          >
            <div className="text-brand-600 font-semibold">Войти</div>
            <div className="text-sm text-muted-foreground">Аутентификация и сессия</div>
          </a>
        </div>
        <p className="mt-8 text-sm text-muted-foreground">
          RealtorOS — интерфейс недвижимостного агентства. Бэкенд:
          backend.main:app (FastAPI, PostgreSQL 17).
        </p>
      </main>
    </div>
  )
}
