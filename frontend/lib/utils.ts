import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'
import { num } from '@/lib/i18n'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function formatDate(date: string | Date): string {
  return new Date(date).toLocaleDateString('ru-RU', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  })
}

export function formatCurrency(amount: number): string {
  // Единое форматирование чисел — lib/i18n (Intl ru-RU), чтобы суммы не
  // выглядели по-разному на разных экранах.
  return num(amount, 0) + ' ₽'
}

export function formatScore(score: number): string {
  return Math.round(score * 100) + '%'
}

export function truncate(str: string, max: number): string {
  return str.length > max ? str.slice(0, max) + '…' : str
}
