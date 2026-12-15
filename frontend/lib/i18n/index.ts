// Точка входа локализации панели: подписи для кодов API, статический текст и
// форматирование чисел/дат по-русски.
//
//   import { label, t, money, date, plural } from '@/lib/i18n'
//   import { DEAL_STAGE } from '@/lib/i18n/codes'
//
//   label(DEAL_STAGE, deal.deal_stage)   // 'Черновик' (или сам код, если новый)
//   t('deals.newDeal')                   // 'Новая сделка'
//   money(deal.price)                    // '18 178 000,00 ₽'

import { RU } from './ru'

export { RU } from './ru'
export * as codes from './codes'
export * from './codes'

// ── Подписи для кодов ─────────────────────────────────────────────────────────

/**
 * Русская подпись для кода API.
 *
 * Никогда не возвращает пустую строку: если код неизвестен (бэкенд добавил
 * новое значение), возвращается сам код — оператор увидит его и сможет назвать
 * поддержке, а колонка не останется пустой. Для типизированных карт
 * (`Record<DealStage, string>`) неизвестный код — ошибка сборки, поэтому фолбэк
 * здесь только страховка для свободных строк.
 */
export function label(map: Record<string, string>, code?: string | null): string {
  if (code === null || code === undefined || code === '') return RU.common.none
  const key = String(code)
  return map[key] ?? map[key.toLowerCase()] ?? key
}

/**
 * Подпись вместе с сырым кодом — для мест, где оператор сверяет значение
 * с документом: «Черновик (DRAFT)». Код показывается мелким серым на месте.
 */
export function labelWithCode(map: Record<string, string>, code?: string | null): {
  text: string
  code: string
} {
  const key = code == null ? '' : String(code)
  return { text: label(map, key), code: key }
}

// ── Статический текст ─────────────────────────────────────────────────────────

type Primitive = string | number | boolean
type Paths<T> = {
  [K in keyof T & string]: T[K] extends Primitive ? K : `${K}.${Paths<T[K]>}`
}[keyof T & string]

/** Текст из словаря по пути: `t('deals.obligations')`. Неизвестный путь — ошибка типов. */
export function t(path: Paths<typeof RU>): string {
  const value = path
    .split('.')
    .reduce<unknown>(
      (acc, key) =>
        acc && typeof acc === 'object' ? (acc as Record<string, unknown>)[key] : undefined,
      RU
    )
  return typeof value === 'string' ? value : path
}

// ── Форматирование ────────────────────────────────────────────────────────────

const moneyFormatters = new Map<string, Intl.NumberFormat>()

function moneyFormatter(currency: string): Intl.NumberFormat {
  let formatter = moneyFormatters.get(currency)
  if (!formatter) {
    formatter = new Intl.NumberFormat('ru-RU', {
      style: 'currency',
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    })
    moneyFormatters.set(currency, formatter)
  }
  return formatter
}

function toNumber(value: number | string | null | undefined): number | null {
  if (value === null || value === undefined || value === '') return null
  const num = typeof value === 'number' ? value : Number(String(value).replace(/\s|\u00a0/g, '').replace(',', '.'))
  return Number.isFinite(num) ? num : null
}

/** Сумма по-русски: `money(18178000)` → `18 178 000,00 ₽`. */
export function money(value: number | string | null | undefined, currency = 'RUB'): string {
  const num = toNumber(value)
  return num === null ? RU.common.none : moneyFormatter(currency).format(num)
}

/** Число с разделителями разрядов и нужным количеством знаков. */
export function num(value: number | string | null | undefined, digits = 0): string {
  const parsed = toNumber(value)
  if (parsed === null) return RU.common.none
  return new Intl.NumberFormat('ru-RU', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(parsed)
}

/** Площадь и подобные величины: `area(78.5)` → `78,50 м²`. */
export function area(value: number | string | null | undefined, unit = 'м²'): string {
  const parsed = toNumber(value)
  return parsed === null ? RU.common.none : `${num(parsed, 2)} ${unit}`
}

/** Дата: `date('2026-05-26')` → `26.05.2026`. Невалидное значение возвращается как есть. */
export function date(value: string | Date | null | undefined): string {
  if (!value) return RU.common.none
  const parsed = value instanceof Date ? value : new Date(value)
  if (Number.isNaN(parsed.getTime())) return String(value)
  return new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short' }).format(parsed)
}

/** Дата и время: `26.05.2026, 20:15`. */
export function dateTime(value: string | Date | null | undefined): string {
  if (!value) return RU.common.none
  const parsed = value instanceof Date ? value : new Date(value)
  if (Number.isNaN(parsed.getTime())) return String(value)
  return new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' }).format(parsed)
}

/** Доля в процентах: `pct(0.928)` → `92,8 %`. Принимает и 92.8, и 0.928. */
export function pct(value: number | string | null | undefined, fraction = true): string {
  const parsed = toNumber(value)
  if (parsed === null) return RU.common.none
  const normalized = fraction && parsed <= 1 ? parsed : parsed / 100
  return new Intl.NumberFormat('ru-RU', {
    style: 'percent',
    minimumFractionDigits: 0,
    maximumFractionDigits: 1,
  }).format(normalized)
}

/** Русское склонение по числу: `plural(3, ['день', 'дня', 'дней'])` → `дня`. */
export function plural(count: number, forms: [string, string, string]): string {
  const abs = Math.abs(count) % 100
  const last = abs % 10
  if (abs > 10 && abs < 20) return forms[2]
  if (last > 1 && last < 5) return forms[1]
  if (last === 1) return forms[0]
  return forms[2]
}

/** Число вместе с существительным: `pluralize(2, ['документ', 'документа', 'документов'])`. */
export function pluralize(
  count: number,
  forms: [string, string, string],
  options?: { withNumber?: boolean }
): string {
  const word = plural(count, forms)
  return options?.withNumber === false ? word : `${num(count)} ${word}`
}
