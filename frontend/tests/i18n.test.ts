import { describe, expect, it } from 'vitest'
import { date, label, money, num, pct, plural, pluralize, t } from '@/lib/i18n'
import { DEAL_STAGE, DOCUMENT_LIFECYCLE, PARTY_ROLE, PROPERTY_STATUS } from '@/lib/i18n/codes'

// Панель одноязычная: словарь — обычный модуль, а не фреймворк локализации.
// Тест держит два обещания: коды переводятся, а неизвестный код не превращается
// в пустое место (оператор должен увидеть значение и сообщить его поддержке).

describe('подписи кодов API', () => {
  it('переводит стадии сделки и состояния документа', () => {
    expect(label(DEAL_STAGE, 'DRAFT')).toBe('Черновик')
    expect(label(DEAL_STAGE, 'INITIATION')).toBe('Подготовка')
    expect(label(DOCUMENT_LIFECYCLE, 'ANALYZED')).toBe('Разобран')
    expect(label(PROPERTY_STATUS, 'SOLD')).toBe('Продан')
  })

  it('понимает роли сторон из анализа (строчные коды)', () => {
    expect(label(PARTY_ROLE, 'buyer')).toBe('Покупатель')
    expect(label(PARTY_ROLE, 'representative')).toBe('Представитель')
    expect(label(PARTY_ROLE, 'BUYER')).toBe('Покупатель')
  })

  it('возвращает сам код, когда бэкенд прислал неизвестное значение', () => {
    expect(label(DEAL_STAGE, 'SOMETHING_NEW')).toBe('SOMETHING_NEW')
    expect(label(PROPERTY_STATUS, 'weirdStatus')).toBe('weirdStatus')
  })

  it('пустой код — прочерк, а не пустая строка', () => {
    expect(label(DEAL_STAGE, null)).toBe('—')
    expect(label(DEAL_STAGE, '')).toBe('—')
  })
})

describe('текст интерфейса', () => {
  it('отдаёт строку словаря по пути', () => {
    expect(t('deals.title')).toBe('Сделки')
    expect(t('nav.importsDocuments')).toBe('Документы')
    expect(t('common.loading')).toBe('Загрузка…')
  })
})

describe('форматирование по-русски', () => {
  it('суммы', () => {
    expect(money(18178000)).toMatch(/18\s?178\s?000,00\s?₽/)
    expect(money(null)).toBe('—')
  })

  it('числа и проценты', () => {
    expect(num(18178000)).toMatch(/18\s?178\s?000/)
    expect(pct(0.928)).toMatch(/92,8\s?%/)
    expect(num(12.5, 2)).toBe('12,50')
  })

  it('даты', () => {
    expect(date('2026-05-26')).toBe('26.05.2026')
    expect(date(null)).toBe('—')
    expect(date('не дата')).toBe('не дата')
  })

  it('склонения', () => {
    expect(plural(1, ['день', 'дня', 'дней'])).toBe('день')
    expect(plural(3, ['день', 'дня', 'дней'])).toBe('дня')
    expect(plural(5, ['день', 'дня', 'дней'])).toBe('дней')
    expect(pluralize(2, ['документ', 'документа', 'документов'])).toMatch(/^2\s?документа$/)
  })
})
